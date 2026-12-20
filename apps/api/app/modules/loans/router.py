from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import func, select

from app.modules.core.models import Organization
from app.modules.finance.models import Party
from app.modules.finance.router import Db, log, missing, problem, write
from app.modules.finance.schemas import Currency, Data, Name, Nonnegative, PositiveMoney
from app.modules.finance.settlement import Key, account_for, finish, request_record
from app.modules.finance.transactions import Payment
from app.modules.inventory.router import FIN, Auth, scope, view
from app.modules.loans.models import Entry, Installment, Loan, Version

router = APIRouter(prefix="/loans", tags=["financial loans"])


class Terms(Data):
    lender_party_id: UUID
    reference: Name
    principal: PositiveMoney
    currency: Currency = "EUR"
    disbursement_date: date
    maturity_date: date
    interest_terms: str = ""
    fees_terms: str = ""
    frequency: str = "manual"


class Due(Data):
    due_date: date
    principal_due: Nonnegative
    interest_due: Nonnegative
    fees_due: Nonnegative


class Schedule(Data):
    effective_from: date
    installments: Annotated[list[Due], Field(min_length=1, max_length=600)]


class Posting(Data):
    cash_account_id: UUID
    day: date
    kind: Literal["disbursement", "repayment"]
    principal: Nonnegative
    interest: Nonnegative = Decimal(0)
    fee: Nonnegative = Decimal(0)


class Correction(Data):
    day: date
    reason: Name


def access(db: Db, auth: Auth, key: UUID) -> tuple[Loan, Party]:
    loan = db.get(Loan, key, with_for_update=True)
    if not loan:
        raise missing()
    p = db.get_one(Party, loan.lender_party_id)
    scope(db, auth, p.organization_id, FIN)
    return loan, p


def active_entries(db: Db, key: UUID) -> list[Entry]:
    reversed_ids = select(Entry.reverses_id).where(
        Entry.loan_id == key, Entry.reverses_id.is_not(None)
    )
    return list(
        db.scalars(
            select(Entry).where(
                Entry.loan_id == key, Entry.reverses_id.is_(None), ~Entry.id.in_(reversed_ids)
            )
        )
    )


def totals(entries: list[Entry]) -> dict[str, Decimal]:
    result = dict.fromkeys(
        ("disbursement", "principal_repayment", "interest", "fee"), Decimal("0.00")
    )
    for e in entries:
        result[e.type] += e.amount
    result["outstanding_principal"] = result["disbursement"] - result["principal_repayment"]
    return result


@router.get("")
def listing(org: UUID, db: Db, auth: Auth) -> list[dict[str, Any]]:
    scope(db, auth, org, FIN)
    return [
        {**view(loan), **{k: str(v) for k, v in totals(active_entries(db, loan.id)).items()}}
        for loan in db.scalars(
            select(Loan)
            .join(Party, Party.id == Loan.lender_party_id)
            .where(Party.organization_id == org)
            .order_by(Loan.reference)
        )
    ]


@router.post("", dependencies=write)
def create(b: Terms, db: Db, auth: Auth, request: Request) -> dict[str, Any]:
    p = db.get(Party, b.lender_party_id, with_for_update=True)
    if not p or p.type != "lender":
        raise missing()
    ctx = scope(db, auth, p.organization_id, FIN)
    if b.maturity_date < b.disbursement_date or db.scalar(
        select(Loan.id).where(Loan.lender_party_id == p.id, Loan.reference == b.reference)
    ):
        raise problem("Check maturity date and unique lender reference.")
    loan = Loan(**b.model_dump())
    db.add(loan)
    db.flush()
    log(db, ctx, request, "loan.created", loan.id, p.organization_id)
    db.commit()
    return view(loan)


@router.get("/{key}")
def detail(key: UUID, auth: Auth, db: Db) -> dict[str, Any]:
    loan, party = access(db, auth, key)
    versions = list(
        db.scalars(select(Version).where(Version.loan_id == key).order_by(Version.version.desc()))
    )
    today = datetime.now(ZoneInfo(db.get_one(Organization, party.organization_id).timezone)).date()
    current = next((v for v in versions if v.effective_from <= today), None)
    entries = active_entries(db, key)
    remaining = []
    if current:
        # Revisions replace the remaining plan from their effective date. Earlier cash
        # is already reflected in that plan; never apply the same repayment twice.
        credit = totals([e for e in entries if e.date >= current.effective_from])
        for line in db.scalars(
            select(Installment)
            .where(Installment.version_id == current.id)
            .order_by(Installment.due_date)
        ):
            parts = {}
            for kind, amount in (
                ("principal_repayment", line.principal_due),
                ("interest", line.interest_due),
                ("fee", line.fees_due),
            ):
                used = min(credit[kind], amount)
                credit[kind] -= used
                parts[kind] = str(amount - used)
            remaining.append({"due_date": line.due_date, **parts})
    return {
        **view(loan),
        "actual": {k: str(v) for k, v in totals(entries).items()},
        "remaining_installments": remaining,
        "versions": [
            {
                **view(v),
                "installments": [
                    view(i)
                    for i in db.scalars(
                        select(Installment)
                        .where(Installment.version_id == v.id)
                        .order_by(Installment.due_date)
                    )
                ],
            }
            for v in versions
        ],
        "transactions": [
            view(e)
            for e in db.scalars(
                select(Entry).where(Entry.loan_id == key).order_by(Entry.date, Entry.id)
            )
        ],
    }


@router.post("/{key}/schedules", dependencies=write)
def schedule(key: UUID, b: Schedule, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    loan, p = access(db, auth, key)
    last = db.scalar(
        select(Version).where(Version.loan_id == key).order_by(Version.version.desc()).limit(1)
    )
    dates = [i.due_date for i in b.installments]
    if (
        len(set(dates)) != len(dates)
        or min(dates) < b.effective_from
        or b.effective_from < loan.disbursement_date
        or (last and b.effective_from < last.effective_from)
        or max(dates) > loan.maturity_date
    ):
        raise problem("Check effective date and installment dates.")
    v = Version(
        loan_id=key,
        version=last.version + 1 if last else 1,
        effective_from=b.effective_from,
        source="revised" if last else "manual",
        created_by=auth.user.id,
    )
    db.add(v)
    db.flush()
    db.add_all([Installment(version_id=v.id, **i.model_dump()) for i in b.installments])
    log(
        db,
        scope(db, auth, p.organization_id, FIN),
        request,
        "loan.schedule_revised",
        key,
        p.organization_id,
    )
    db.commit()
    return view(v)


def check_date(db: Db, loan: Loan, p: Party, day: date) -> datetime:
    zone = ZoneInfo(db.get_one(Organization, p.organization_id).timezone)
    latest = db.scalar(select(func.max(Entry.date)).where(Entry.loan_id == loan.id))
    if day < loan.disbursement_date or day > datetime.now(zone).date() or (latest and day < latest):
        raise problem("Actual posting date cannot be future or precede earlier loan entries.")
    return datetime.combine(day, time(12), zone).astimezone(UTC)


@router.post("/{key}/transactions", dependencies=write)
def post(key: UUID, b: Posting, auth: Auth, db: Db, request: Request, token: Key) -> dict[str, Any]:
    loan, p = access(db, auth, key)
    ctx = scope(db, auth, p.organization_id, FIN)
    rec = request_record(db, ctx, request, token, b)
    if rec.result:
        return rec.result
    account = account_for(db, p, b.cash_account_id)
    actual = totals(active_entries(db, key))
    draw = b.kind == "disbursement"
    amount = b.principal + b.interest + b.fee
    if (
        account.currency != loan.currency
        or b.day < account.opening_date
        or amount <= 0
        or (draw and (b.interest or b.fee or actual["disbursement"] + b.principal > loan.principal))
        or (not draw and b.principal > actual["outstanding_principal"])
    ):
        raise problem("Invalid currency, amount or outstanding principal.")
    pay = Payment(
        party_id=p.id,
        cash_account_id=account.id,
        currency=loan.currency,
        paid_at=check_date(db, loan, p, b.day),
        direction="in" if draw else "out",
        amount=amount,
        method="loan",
        reference=loan.reference,
        recorded_by=auth.user.id,
    )
    db.add(pay)
    db.flush()
    for kind, value in (
        ("disbursement" if draw else "principal_repayment", b.principal),
        ("interest", b.interest),
        ("fee", b.fee),
    ):
        if value:
            db.add(Entry(loan_id=key, payment_id=pay.id, type=kind, amount=value, date=b.day))
    log(db, ctx, request, "loan.posted", key, p.organization_id)
    return finish(db, rec, {"payment_id": str(pay.id)})


@router.post("/{key}/transactions/{pid}/reverse", dependencies=write)
def reverse(
    key: UUID, pid: UUID, b: Correction, auth: Auth, db: Db, request: Request, token: Key
) -> dict[str, Any]:
    loan, p = access(db, auth, key)
    ctx = scope(db, auth, p.organization_id, FIN)
    rec = request_record(db, ctx, request, token, b)
    if rec.result:
        return rec.result
    es = [e for e in active_entries(db, key) if e.payment_id == pid]
    if not es:
        raise problem("No unreversed loan posting.")
    orig = db.get_one(Payment, pid, with_for_update=True)
    if (
        orig.direction == "in"
        and orig.amount > totals(active_entries(db, key))["outstanding_principal"]
    ):
        raise problem("Reverse the dependent principal repayment first.")
    pay = Payment(
        party_id=p.id,
        cash_account_id=orig.cash_account_id,
        currency=loan.currency,
        paid_at=check_date(db, loan, p, b.day),
        direction="out" if orig.direction == "in" else "in",
        amount=orig.amount,
        method="loan",
        reference=b.reason,
        recorded_by=auth.user.id,
        original_payment_id=pid,
    )
    db.add(pay)
    db.flush()
    orig.reversed_by_payment_id = pay.id
    db.add_all(
        [
            Entry(
                loan_id=key,
                payment_id=pay.id,
                type="reversal",
                amount=e.amount,
                date=b.day,
                reverses_id=e.id,
            )
            for e in es
        ]
    )
    log(db, ctx, request, "loan.reversed", key, p.organization_id)
    return finish(db, rec, {"payment_id": str(pay.id)})
