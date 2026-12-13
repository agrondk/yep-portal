"""Staff hours and monthly pay. Only approved statements post costs."""

import csv
from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from io import StringIO
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.authorization import PermissionContext, current_assignments
from app.modules.catalog.models import Offering, Program
from app.modules.core.auth_dependencies import AuthContext, current_auth
from app.modules.core.models import Location, User
from app.modules.finance.billing import linked
from app.modules.finance.models import CashAccount, DocumentLine, FinancialDocument
from app.modules.finance.router import Db, log, post_document, write
from app.modules.finance.schemas import Data
from app.modules.finance.transactions import Payment, PaymentAllocation
from app.modules.learning.models import SessionDelivery
from app.modules.scheduling.models import ClassSession, Cohort, CohortInstructor
from app.modules.staff.models import PayRate, PayStatement, StaffProfile, TimesheetEntry
from app.modules.staff.router import Admin, Finance, fail, fields, missing, orgs

router = APIRouter(tags=["staff hours and pay"])
Auth = Annotated[AuthContext, Depends(current_auth)]


def context(db: Session, auth: AuthContext) -> PermissionContext:
    return PermissionContext(auth, current_assignments(db, auth.user.id))


def permitted(ctx: PermissionContext, p: StaffProfile, rates: bool = False) -> bool:
    ids = orgs(ctx, rates)
    return None in ids or p.organization_id in ids


def period(month: str) -> tuple[date, date]:
    try:
        start = date.fromisoformat(month + "-01")
        return start, start.replace(day=monthrange(start.year, start.month)[1])
    except ValueError as exc:
        raise fail("Expected month YYYY-MM.") from exc


def statement(db: Session, p: StaffProfile, day: date) -> PayStatement | None:
    return db.scalar(
        select(PayStatement).where(
            PayStatement.staff_id == p.id, PayStatement.period_month == day.replace(day=1)
        )
    )


def unlocked(db: Session, p: StaffProfile, day: date) -> None:
    s = statement(db, p, day)
    if s and s.status != "draft":
        raise fail("The monthly statement is locked.")


def capture(
    db: Session, p: StaffProfile, d: SessionDelivery, s: ClassSession, c: Cohort, o: Offering
) -> None:
    if not p.start_date <= s.session_date <= (p.end_date or date.max):
        return
    if db.scalar(select(TimesheetEntry.id).where(TimesheetEntry.session_id == s.id)):
        return
    posting_day = s.session_date
    while (closed := statement(db, p, posting_day)) and closed.status != "draft":
        posting_day = posting_day.replace(
            day=monthrange(posting_day.year, posting_day.month)[1]
        ) + timedelta(days=1)
    lead = db.scalar(
        select(CohortInstructor.user_id)
        .where(
            CohortInstructor.cohort_id == c.id,
            CohortInstructor.role == "lead",
            CohortInstructor.valid_from <= s.session_date,
            or_(CohortInstructor.valid_to.is_(None), CohortInstructor.valid_to >= s.session_date),
            CohortInstructor.removed_at.is_(None),
        )
        .limit(1)
    )
    db.execute(
        insert(TimesheetEntry)
        .values(
            staff_id=p.id,
            day=posting_day,
            type="substitution" if lead and lead != d.delivered_by else "session",
            program_id=o.program_id,
            session_id=s.id,
            minutes=max(1, int((s.end_at - s.start_at).total_seconds() // 60)),
            status="submitted",
        )
        .on_conflict_do_nothing()
    )


def on_delivery(db: Session, d: SessionDelivery, s: ClassSession) -> None:
    c = db.get_one(Cohort, s.cohort_id)
    o = db.get_one(Offering, c.offering_id)
    p = db.scalar(
        select(StaffProfile)
        .where(
            StaffProfile.user_id == d.delivered_by,
            StaffProfile.organization_id == db.get_one(Location, c.location_id).organization_id,
        )
        .with_for_update()
    )
    if p:
        capture(db, p, d, s, c, o)


def sync(db: Session, p: StaffProfile, first: date, last: date) -> None:
    rows = db.execute(
        select(SessionDelivery, ClassSession, Cohort, Offering)
        .join(ClassSession, ClassSession.id == SessionDelivery.session_id)
        .join(Cohort, Cohort.id == ClassSession.cohort_id)
        .join(Offering, Offering.id == Cohort.offering_id)
        .join(Location, Location.id == Cohort.location_id)
        .where(
            ClassSession.status == "delivered",
            ClassSession.session_date.between(first, last),
            Location.organization_id == p.organization_id,
            SessionDelivery.delivered_by == p.user_id,
        )
    )
    for d, s, c, o in rows:
        capture(db, p, d, s, c, o)


def entry(e: TimesheetEntry) -> dict[str, Any]:
    return fields(
        e, "id", "staff_id", "day", "type", "session_id", "program_id", "minutes", "note", "status"
    )


def rowview(s: PayStatement, amounts: bool) -> dict[str, Any]:
    out = fields(s, "id", "staff_id", "period_month", "status")
    out["minutes"] = sum(i["minutes"] for i in s.snapshot)
    if amounts:
        out.update(
            fields(s, "currency", "total", "snapshot", "financial_document_id", "payment_id")
        )
    return out


@router.get("/my/timesheet")
def mine(auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [
        entry(e)
        for e in db.scalars(
            select(TimesheetEntry).join(StaffProfile).where(StaffProfile.user_id == auth.user.id)
        )
    ]


@router.get("/my/pay-statements")
def my_statements(auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [
        rowview(s, True)
        for s in db.scalars(
            select(PayStatement)
            .join(StaffProfile)
            .where(
                StaffProfile.user_id == auth.user.id, PayStatement.status.in_(["approved", "paid"])
            )
        )
    ]


@router.get("/my/staff-profiles")
def my_profiles(auth: Auth, db: Db) -> list[UUID]:
    return list(db.scalars(select(StaffProfile.id).where(StaffProfile.user_id == auth.user.id)))


@router.get("/timesheets")
def entries(ctx: Admin, db: Db) -> list[dict[str, Any]]:
    ids = orgs(ctx)
    q = select(TimesheetEntry).join(StaffProfile)
    return [
        entry(e)
        for e in db.scalars(q if None in ids else q.where(StaffProfile.organization_id.in_(ids)))
    ]


class Manual(Data):
    staff_id: UUID
    day: date
    type: Literal["training", "event", "prep", "other"]
    minutes: Annotated[int, Field(gt=0, le=1440)]
    note: Annotated[str, Field(max_length=600)] = ""
    program_id: UUID | None = None


@router.post("/timesheets", dependencies=write)
def create(body: Manual, auth: Auth, db: Db) -> dict[str, Any]:
    p = db.get(StaffProfile, body.staff_id, with_for_update=True)
    if not p or (p.user_id != auth.user.id and not permitted(context(db, auth), p)):
        raise missing()
    if not p.start_date <= body.day <= min(date.today(), p.end_date or date.max):
        raise fail("Outside employment or future work.")
    if body.program_id and not db.get(Program, body.program_id):
        raise missing()
    unlocked(db, p, body.day)
    e = TimesheetEntry(**body.model_dump(), status="draft")
    db.add(e)
    db.commit()
    return entry(e)


@router.post("/timesheets/{key}/{action}", dependencies=write)
def transition(
    key: UUID, action: Literal["submit", "approve", "reject"], auth: Auth, db: Db, request: Request
) -> dict[str, Any]:
    e = db.get(TimesheetEntry, key)
    if not e:
        raise missing()
    p = db.get_one(StaffProfile, e.staff_id, with_for_update=True)
    db.refresh(e)
    ctx = context(db, auth)
    if not permitted(ctx, p) and not (action == "submit" and p.user_id == auth.user.id):
        raise missing()
    unlocked(db, p, e.day)
    if action == "submit" and e.status in ("draft", "rejected"):
        e.status = "submitted"
    elif action in ("approve", "reject") and e.status == "submitted":
        e.status = "approved" if action == "approve" else "rejected"
    else:
        raise fail("Invalid timesheet transition.")
    log(db, ctx, request, "timesheet." + e.status, key, p.organization_id)
    db.commit()
    return entry(e)


@router.post("/staff/{key}/sync-hours", dependencies=write)
def backfill(key: UUID, month: str, ctx: Admin, db: Db) -> dict[str, bool]:
    p = db.get(StaffProfile, key, with_for_update=True)
    if not p or not permitted(ctx, p):
        raise missing()
    sync(db, p, *period(month))
    db.commit()
    return {"synced": True}


def calculate(
    db: Session, p: StaffProfile, first: date, last: date
) -> tuple[list[dict[str, Any]], str, Decimal]:
    work = list(
        db.scalars(
            select(TimesheetEntry)
            .where(TimesheetEntry.staff_id == p.id, TimesheetEntry.day.between(first, last))
            .order_by(TimesheetEntry.day, TimesheetEntry.id)
        )
    )
    if any(e.status in ("draft", "submitted") for e in work):
        raise fail("Review outstanding hours first.")
    rates = list(
        db.scalars(
            select(PayRate).where(
                PayRate.organization_id == p.organization_id,
                or_(PayRate.staff_id == p.id, PayRate.staff_id.is_(None)),
            )
        )
    )
    result = []
    currencies = set()
    fixed = set()
    fixed_programs: dict[UUID | None, UUID] = {}
    total = Decimal("0.00")
    for e in work:
        if e.status != "approved":
            continue
        earned = db.get_one(ClassSession, e.session_id).session_date if e.session_id else e.day
        matches = [
            r
            for r in rates
            if r.program_id in (None, e.program_id)
            and r.valid_from <= earned <= (r.valid_to or date.max)
            and (r.basis != "per_session" or e.session_id)
        ]
        if not matches:
            raise fail("Missing effective pay rate for approved work.")

        def specificity(r: PayRate) -> tuple[bool, bool]:
            return r.staff_id is not None, r.program_id is not None

        matches.sort(key=specificity, reverse=True)
        r = matches[0]
        if len(matches) > 1 and specificity(matches[1]) == specificity(r):
            raise fail("Ambiguous effective pay rates.")
        currencies.add(r.currency)
        if r.basis == "monthly_fixed" and fixed_programs.setdefault(r.program_id, r.id) != r.id:
            raise fail("Multiple fixed rates in one month; review the effective dates.")
        units = (
            Decimal(e.minutes) / 60
            if r.basis == "per_hour"
            else Decimal(0 if r.basis == "monthly_fixed" and r.id in fixed else 1)
        )
        fixed.add(r.id)
        amount = (units * r.amount).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        total += amount
        result.append(
            {
                "entry": str(e.id),
                "type": e.type,
                "minutes": e.minutes,
                "rate_id": str(r.id),
                "basis": r.basis,
                "unit_price": str(r.amount),
                "amount": str(amount),
                "day": str(e.day),
                "program_id": str(e.program_id) if e.program_id else None,
            }
        )
    # A person-wide salary is due even in a month with no session entries.
    active_day = min(last, p.end_date or last)
    base_rates = sorted(
        (
            r
            for r in rates
            if r.program_id is None and r.valid_from <= active_day <= (r.valid_to or date.max)
        ),
        key=lambda r: r.staff_id is not None,
        reverse=True,
    )
    if p.start_date <= active_day and active_day >= first and base_rates:
        base = base_rates[0]
        if base.basis == "monthly_fixed" and base.id not in fixed:
            if None in fixed_programs:
                raise fail("Multiple fixed rates in one month; review the effective dates.")
            currencies.add(base.currency)
            total += base.amount
            result.append(
                {
                    "entry": None,
                    "type": "monthly_fixed",
                    "minutes": 0,
                    "rate_id": str(base.id),
                    "basis": base.basis,
                    "unit_price": str(base.amount),
                    "amount": str(base.amount),
                    "day": str(active_day),
                    "program_id": None,
                }
            )
    if total > Decimal("9999999999.99"):
        raise fail("Statement exceeds the supported amount.")
    if len(currencies) > 1:
        raise fail("Cannot combine currencies.")
    return result, next(iter(currencies), "EUR"), total


@router.get("/pay-statements")
def statements(auth: Auth, db: Db) -> list[dict[str, Any]]:
    ctx = context(db, auth)
    ids = orgs(ctx) + orgs(ctx, True)
    q = select(PayStatement, StaffProfile).join(StaffProfile)
    return [
        rowview(s, permitted(ctx, p, True))
        for s, p in db.execute(q if None in ids else q.where(StaffProfile.organization_id.in_(ids)))
    ]


@router.post("/pay-statements/generate", dependencies=write)
def generate(
    month: str,
    ctx: Admin,
    db: Db,
    request: Request,
    commit: bool = False,
    staff_id: UUID | None = None,
) -> list[dict[str, Any]]:
    first, last = period(month)
    ids = orgs(ctx)
    q = select(StaffProfile).order_by(StaffProfile.id)
    if None not in ids:
        q = q.where(StaffProfile.organization_id.in_(ids))
    if staff_id:
        q = q.where(StaffProfile.id == staff_id)
    out = []
    for p in db.scalars(q.with_for_update()):
        s = statement(db, p, first)
        if not s or s.status == "draft":
            sync(db, p, first, last)
            lines, cur, total = calculate(db, p, first, last)
            if not lines:
                continue
            s = s or PayStatement(staff_id=p.id, period_month=first, status="draft")
            s.snapshot, s.total, s.currency = lines, total, cur
            if commit:
                db.add(s)
                db.flush()
                log(db, ctx, request, "pay_statement.generated", s.id, p.organization_id)
        out.append(rowview(s, permitted(ctx, p, True)))
    if commit:
        db.commit()
    else:
        db.rollback()
    return out


@router.post("/pay-statements/{key}/{action}", dependencies=write)
def approve(
    key: UUID, action: Literal["submit", "approve"], ctx: Admin, db: Db, request: Request
) -> dict[str, Any]:
    s = db.get(PayStatement, key)
    if not s:
        raise missing()
    p = db.get_one(StaffProfile, s.staff_id, with_for_update=True)
    db.refresh(s)
    if not permitted(ctx, p):
        raise missing()
    if action == "submit":
        if s.status != "draft":
            raise fail("Only drafts can be submitted.")
        first, last = period(s.period_month.strftime("%Y-%m"))
        sync(db, p, first, last)
        lines, cur, total = calculate(db, p, first, last)
        if not lines:
            raise fail("No approved work.")
        s.snapshot, s.currency, s.total = lines, cur, total
        s.status = "submitted"
    else:
        if ctx.auth.user.id == p.user_id:
            raise fail("Self approval is prohibited.")
        if s.status in ("approved", "paid"):
            return rowview(s, permitted(ctx, p, True))
        if s.status != "submitted":
            raise fail("Submit before approval.")
        party = linked(db, p.organization_id, "staff", p.user_id, db.get_one(User, p.user_id).email)
        today = date.today()
        d = FinancialDocument(
            type="pay_statement",
            status="draft",
            source_type="pay_statement",
            source_id=s.id,
            party_id=party.id,
            currency=s.currency,
            total=s.total,
            year=today.year,
            issue_date=today,
            due_date=today,
            party_snapshot={"name": party.display_name},
        )
        db.add(d)
        db.flush()
        for pos, item in enumerate(s.snapshot, 1):
            amt = Decimal(item["amount"])
            db.add(
                DocumentLine(
                    document_id=d.id,
                    position=pos,
                    quantity=1,
                    description=item["day"] + " / " + item["type"],
                    unit_price=amt,
                    line_total=amt,
                    tax_amount=0,
                    tax_rate=0,
                    discount_amount=0,
                    account_category="staff_cost",
                    program_id=UUID(item["program_id"]) if item["program_id"] else None,
                    price_snapshot=item,
                )
            )
        db.flush()
        post_document(db, ctx, request, d, "PAY")
        s.status, s.financial_document_id = "approved", d.id
    log(db, ctx, request, "pay_statement." + s.status, s.id, p.organization_id)
    db.commit()
    return rowview(s, permitted(ctx, p, True))


class Disbursement(Data):
    cash_account_id: UUID
    reference: Annotated[str, Field(min_length=1, max_length=150)]


@router.post("/finance/pay-statements/{key}/pay", dependencies=write)
def pay(key: UUID, body: Disbursement, ctx: Finance, db: Db, request: Request) -> dict[str, Any]:
    s = db.get(PayStatement, key, with_for_update=True)
    if not s:
        raise missing()
    p = db.get_one(StaffProfile, s.staff_id)
    if not permitted(ctx, p, True):
        raise missing()
    if s.status == "paid":
        return rowview(s, True)
    if s.status != "approved" or not s.financial_document_id:
        raise fail("Statement is not approved.")
    d = db.get_one(FinancialDocument, s.financial_document_id)
    a = db.get(CashAccount, body.cash_account_id)
    if not a or a.organization_id != p.organization_id or not a.active or a.currency != s.currency:
        raise fail("Invalid disbursement account.")
    if s.total:
        payment = Payment(
            party_id=d.party_id,
            cash_account_id=a.id,
            amount=s.total,
            currency=s.currency,
            direction="out",
            method="cash" if a.type == "cash" else "bank_transfer",
            reference=body.reference,
            recorded_by=ctx.auth.user.id,
            paid_at=datetime.now(UTC),
        )
        db.add(payment)
        db.flush()
        db.add(PaymentAllocation(payment_id=payment.id, document_id=d.id, amount=s.total))
        s.payment_id = payment.id
        log(db, ctx, request, "payment.recorded", payment.id, p.organization_id)
    s.status = d.status = "paid"
    log(db, ctx, request, "pay_statement.paid", s.id, p.organization_id)
    db.commit()
    return rowview(s, True)


@router.get("/payroll/export")
def export(month: str, ctx: Finance, db: Db, request: Request) -> Response:
    first, _ = period(month)
    ids = orgs(ctx, True)
    q = (
        select(PayStatement, StaffProfile)
        .join(StaffProfile)
        .where(PayStatement.period_month == first, PayStatement.status.in_(["approved", "paid"]))
    )
    buf = StringIO()
    w = csv.writer(buf)
    w.writerow(["statement_id", "staff_id", "month", "minutes", "amount", "currency", "status"])
    for s, p in db.execute(q if None in ids else q.where(StaffProfile.organization_id.in_(ids))):
        w.writerow(
            [
                s.id,
                p.id,
                month,
                sum(i["minutes"] for i in s.snapshot),
                s.total,
                s.currency,
                s.status,
            ]
        )
        log(db, ctx, request, "export.payroll", s.id, p.organization_id)
    db.commit()
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="payroll-{month}.csv"'},
    )
