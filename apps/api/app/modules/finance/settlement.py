from datetime import UTC, date, datetime
from decimal import Decimal
from hashlib import sha256
from typing import Annotated, Any, Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, Header, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.modules.core.models import Role, ScopeType
from app.modules.finance import schemas as s
from app.modules.finance.models import (
    CashAccount,
    DocumentLine,
    FinancialDocument,
    Installment,
    Party,
)
from app.modules.finance.router import (
    Db,
    Staff,
    docs,
    document,
    log,
    missing,
    organizations,
    parties_query,
    post_document,
    problem,
    save_draft,
    view,
    write,
)
from app.modules.finance.transactions import (
    AccountTransfer,
    FamilyCharge,
    FundingReceipt,
    LedgerRequest,
    Payment,
    PaymentAllocation,
)

router = APIRouter(prefix="/finance", tags=["payments and receivables"])
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=150)]
ZERO = Decimal("0.00")


class PaymentProvider(Protocol):
    def checkout(self, amount: Decimal, currency: str) -> dict[str, str]: ...


class TestPaymentProvider:
    def checkout(self, amount: Decimal, currency: str) -> dict[str, str]:
        return {
            "adapter": "test only",
            "status": "not charged",
            "amount": str(amount),
            "currency": currency,
        }


class Allocate(s.Data):
    document_id: UUID
    amount: s.PositiveMoney
    installment_id: UUID | None = None


class Allocations(s.Data):
    allocations: list[Allocate]


class NewPayment(Allocations):
    party_id: UUID
    cash_account_id: UUID
    method: Literal["cash", "bank_transfer"]
    amount: s.PositiveMoney
    reference: s.Name | None = None
    allocations: list[Allocate] = Field(default_factory=list)


class Reason(s.Data):
    reason: s.Name


class Refund(Reason):
    amount: s.PositiveMoney


class Transfer(s.Data):
    from_account_id: UUID
    to_account_id: UUID
    amount: s.PositiveMoney
    day: date
    reference: s.Name


@router.post("/transfers", dependencies=write)
def transfer(body: Transfer, key: Key, ctx: Staff, db: Db, request: Request) -> dict[str, Any]:
    accounts = list(
        db.scalars(
            select(CashAccount)
            .where(
                CashAccount.id.in_([body.from_account_id, body.to_account_id]),
                CashAccount.organization_id.in_(organizations(ctx)),
                CashAccount.active,
            )
            .order_by(CashAccount.id)
            .with_for_update()
        )
    )
    if len(accounts) != 2:
        raise problem("Choose two different accessible accounts.")
    a, b = accounts
    if a.organization_id != b.organization_id or a.currency != b.currency:
        raise problem("Account transfer requires the same organization and currency.")
    rec = request_record(db, ctx, request, key, body)
    if rec.result:
        return rec.result
    row = AccountTransfer(**body.model_dump())
    db.add(row)
    db.flush()
    log(db, ctx, request, "account.transferred", row.id, a.organization_id)
    return finish(db, rec, {"id": str(row.id), "currency": a.currency, "amount": str(body.amount)})


@router.get("/account-balances")
def balances(db: Db, ctx: Staff) -> list[dict[str, Any]]:
    result = []
    for a in db.scalars(
        select(CashAccount).where(CashAccount.organization_id.in_(organizations(ctx)))
    ):

        def movements(direction: str, account_id: UUID = a.id) -> Decimal:
            return (
                db.scalar(
                    select(func.sum(Payment.amount)).where(
                        Payment.cash_account_id == account_id, Payment.direction == direction
                    )
                )
                or ZERO
            )

        inbound = (
            db.scalar(
                select(func.sum(AccountTransfer.amount)).where(
                    AccountTransfer.to_account_id == a.id
                )
            )
            or ZERO
        )
        outbound = (
            db.scalar(
                select(func.sum(AccountTransfer.amount)).where(
                    AccountTransfer.from_account_id == a.id
                )
            )
            or ZERO
        )
        result.append(
            {
                "id": a.id,
                "name": a.name,
                "currency": a.currency,
                "balance": str(
                    a.opening_balance + movements("in") - movements("out") + inbound - outbound
                ),
            }
        )
    return result


def require_finance(ctx: Staff, org: UUID) -> None:
    if not any(
        a.role == Role.FINANCE_OFFICER
        and a.scope_type == ScopeType.ORGANIZATION
        and a.scope_id in (None, org)
        for a in ctx.assignments
    ):
        raise problem("A finance officer for this organization must approve.")


def lock_party(db: Session, ctx: Staff, key: UUID) -> Party:
    p = db.scalar(parties_query(ctx).where(Party.id == key).with_for_update())
    if not p:
        raise missing()
    return p


def request_record(db: Session, ctx: Staff, req: Request, key: str, body: s.Data) -> LedgerRequest:
    route = req.url.path
    digest = sha256(body.model_dump_json().encode()).hexdigest()
    db.execute(
        insert(LedgerRequest)
        .values(user_id=ctx.auth.user.id, route=route, key=key, digest=digest, result={})
        .on_conflict_do_nothing()
    )
    rec = db.get_one(LedgerRequest, (ctx.auth.user.id, route, key), with_for_update=True)
    if rec.digest != digest:
        raise problem("Idempotency key already used for different input.")
    return rec


def finish(db: Session, r: LedgerRequest, out: dict[str, Any]) -> dict[str, Any]:
    r.result = out
    db.commit()
    return out


def account_for(db: Session, p: Party, key: UUID) -> CashAccount:
    a = db.get(CashAccount, key)
    if not a or a.organization_id != p.organization_id or not a.active:
        raise missing()
    return a


def paid(db: Session, d: FinancialDocument, term: UUID | None = None) -> Decimal:
    q = (
        select(func.sum(PaymentAllocation.amount))
        .join(Payment, Payment.id == PaymentAllocation.payment_id)
        .where(PaymentAllocation.document_id == d.id, Payment.reversed_by_payment_id.is_(None))
    )
    if term:
        q = q.where(PaymentAllocation.installment_id == term)
    return db.scalar(q) or ZERO


def available(db: Session, p: Payment) -> Decimal:
    if p.direction != "in" or p.reversed_by_payment_id or p.method == "loan":
        return ZERO
    used = (
        db.scalar(
            select(func.sum(PaymentAllocation.amount))
            .join(FinancialDocument, FinancialDocument.id == PaymentAllocation.document_id)
            .where(PaymentAllocation.payment_id == p.id, FinancialDocument.status != "void")
        )
        or ZERO
    )
    refunded = (
        db.scalar(
            select(func.sum(Payment.amount)).where(
                Payment.original_payment_id == p.id, Payment.refund_document_id.is_not(None)
            )
        )
        or ZERO
    )
    return p.amount - used - refunded


def remaining(db: Session, d: FinancialDocument) -> Decimal:
    return ZERO if d.status == "void" else d.total - paid(db, d)


def refresh(db: Session, d: FinancialDocument) -> None:
    if d.status in ("void", "draft") or d.type != "customer_invoice":
        return
    due = remaining(db, d)
    terms = list(db.scalars(select(Installment).where(Installment.document_id == d.id)))
    late = (
        any(t.due_date < date.today() and paid(db, d, t.id) < t.amount for t in terms)
        if terms
        else d.due_date < date.today()
    )
    previous = d.status
    d.status = (
        "paid"
        if due == 0
        else "overdue"
        if late
        else "partially_paid"
        if due < d.total
        else "issued"
    )
    db.flush()
    if d.status == "overdue" and previous != "overdue":
        from app.modules.comms.service import invoice

        invoice(db, d, "invoice.overdue")
    if d.source_type == "enrollment" and d.source_id:
        from app.modules.admissions.models import Enrollment
        from app.modules.admissions.workflow import refresh_requirements

        en = db.get(Enrollment, d.source_id, with_for_update=True)
        if en and en.offer_id:
            refresh_requirements(db, en, None)


def payment_view(db: Session, p: Payment) -> dict[str, Any]:
    return {
        "id": str(p.id),
        "party_id": str(p.party_id),
        "cash_account_id": str(p.cash_account_id),
        "direction": p.direction,
        "amount": str(p.amount),
        "currency": p.currency,
        "paid_at": p.paid_at.isoformat(),
        "method": p.method,
        "reference": p.reference,
        "reversed": bool(p.reversed_by_payment_id),
        "unallocated": str(available(db, p)),
        "allocations": [
            {
                "document_id": str(a.document_id),
                "amount": str(a.amount),
                "installment_id": str(a.installment_id) if a.installment_id else None,
            }
            for a in db.scalars(
                select(PaymentAllocation).where(PaymentAllocation.payment_id == p.id)
            )
        ],
    }


def get_payment(db: Session, ctx: Staff, key: UUID) -> tuple[Payment, Party]:
    p = db.scalar(
        select(Payment).where(
            Payment.id == key, Payment.party_id.in_(parties_query(ctx).with_only_columns(Party.id))
        )
    )
    if not p:
        raise missing()
    party = lock_party(db, ctx, p.party_id)
    db.refresh(p)
    if p.method == "loan":
        raise problem("Use the financial loan register for this payment.")
    return p, party


def allocate(
    db: Session, ctx: Staff, req: Request, p: Payment, party: Party, items: list[Allocate]
) -> None:
    if (
        p.direction != "in"
        or p.reversed_by_payment_id
        or sum(a.amount for a in items) > available(db, p)
    ):
        raise problem("Payment has insufficient available credit.")
    for item in items:
        d = document(db, ctx, item.document_id, True)
        if (
            d.type != "customer_invoice"
            or d.status in ("draft", "void")
            or d.party_id != party.id
            or d.currency != p.currency
            or remaining(db, d) < item.amount
        ):
            raise problem("Allocation exceeds the balance or does not match this payment.")
        terms = list(
            db.scalars(
                select(Installment)
                .where(Installment.document_id == d.id)
                .order_by(Installment.sequence)
            )
        )
        if item.installment_id:
            terms = [t for t in terms if t.id == item.installment_id]
            if not terms:
                raise missing()
        left = item.amount
        parts: list[tuple[UUID | None, Decimal]] = []
        for t in terms:
            amount = min(left, t.amount - paid(db, d, t.id))
            if amount > 0:
                parts.append((t.id, amount))
                left -= amount
        if terms and left:
            raise problem("Installment allocation exceeds its balance.")
        if not terms:
            parts.append((None, left))
        for term, amt in parts:
            a = PaymentAllocation(
                payment_id=p.id, document_id=d.id, installment_id=term, amount=amt
            )
            db.add(a)
            db.flush()
            charge = db.scalar(select(FamilyCharge).where(FamilyCharge.document_id == d.id))
            if charge and charge.commitment_id:
                db.add(FundingReceipt(commitment_id=charge.commitment_id, allocation_id=a.id))
        refresh(db, d)
        log(db, ctx, req, "payment.allocated", p.id, party.organization_id)


@router.get("/payments")
def payments(db: Db, ctx: Staff) -> list[dict[str, Any]]:
    return [
        payment_view(db, p)
        for p in db.scalars(
            select(Payment)
            .where(Payment.party_id.in_(parties_query(ctx).with_only_columns(Party.id)))
            .order_by(Payment.paid_at.desc())
        )
    ]


@router.post("/payments", dependencies=write)
def record(body: NewPayment, key: Key, db: Db, ctx: Staff, request: Request) -> dict[str, Any]:
    party = lock_party(db, ctx, body.party_id)
    r = request_record(db, ctx, request, key, body)
    if r.result:
        return r.result
    a = account_for(db, party, body.cash_account_id)
    if (body.method == "cash") != (a.type == "cash"):
        raise problem("Payment method must match the account.")
    p = Payment(
        party_id=party.id,
        cash_account_id=a.id,
        amount=body.amount,
        currency=a.currency,
        method=body.method,
        direction="in",
        reference=body.reference,
        paid_at=datetime.now(UTC),
        recorded_by=ctx.auth.user.id,
    )
    db.add(p)
    db.flush()
    allocate(db, ctx, request, p, party, body.allocations)
    log(db, ctx, request, "payment.recorded", p.id, party.organization_id)
    return finish(db, r, payment_view(db, p))


@router.post("/payments/{pid}/allocate", dependencies=write)
def apply_credit(
    pid: UUID, body: Allocations, key: Key, db: Db, ctx: Staff, request: Request
) -> dict[str, Any]:
    p, party = get_payment(db, ctx, pid)
    r = request_record(db, ctx, request, key, body)
    if r.result:
        return r.result
    allocate(db, ctx, request, p, party, body.allocations)
    return finish(db, r, payment_view(db, p))


def outgoing(
    db: Session, ctx: Staff, p: Payment, amount: Decimal, reason: str, refund_id: UUID | None = None
) -> Payment:
    out = Payment(
        direction="out",
        party_id=p.party_id,
        cash_account_id=p.cash_account_id,
        amount=amount,
        currency=p.currency,
        paid_at=datetime.now(UTC),
        method=p.method,
        reference=reason,
        recorded_by=ctx.auth.user.id,
        original_payment_id=p.id,
        refund_document_id=refund_id,
    )
    db.add(out)
    db.flush()
    return out


@router.post("/payments/{pid}/reverse", dependencies=write)
def reverse(
    pid: UUID, body: Reason, key: Key, db: Db, ctx: Staff, request: Request
) -> dict[str, Any]:
    p, party = get_payment(db, ctx, pid)
    r = request_record(db, ctx, request, key, body)
    if r.result:
        return r.result
    if (
        p.direction != "in"
        or p.reversed_by_payment_id
        or db.scalar(select(Payment.id).where(Payment.original_payment_id == pid).limit(1))
        or db.scalar(
            select(PaymentAllocation.id)
            .join(FinancialDocument, FinancialDocument.id == PaymentAllocation.document_id)
            .where(PaymentAllocation.payment_id == pid, FinancialDocument.type == "supplier_credit")
            .limit(1)
        )
    ):
        raise problem("Cannot reverse this payment.")
    out = outgoing(db, ctx, p, p.amount, body.reason)
    p.reversed_by_payment_id = out.id
    db.flush()
    for did in db.scalars(
        select(PaymentAllocation.document_id).where(PaymentAllocation.payment_id == pid).distinct()
    ):
        refresh(db, document(db, ctx, did, True))
    log(db, ctx, request, "payment.reversed", pid, party.organization_id)
    return finish(db, r, payment_view(db, out))


@router.post("/payments/{pid}/refunds", dependencies=write)
def request_refund(
    pid: UUID, body: Refund, key: Key, db: Db, ctx: Staff, request: Request
) -> dict[str, Any]:
    p, party = get_payment(db, ctx, pid)
    r = request_record(db, ctx, request, key, body)
    if r.result:
        return r.result
    if body.amount > available(db, p):
        raise problem("Refund only available credit; credit the invoice first if needed.")
    draft = s.InvoiceDraft(
        party_id=p.party_id,
        currency=p.currency,
        issue_date=date.today(),
        due_date=date.today(),
        lines=[s.DraftLine(description=body.reason, quantity=Decimal(1), unit_price=body.amount)],
    )
    v = save_draft(draft, db, ctx, request, commit=False)
    d = db.get_one(FinancialDocument, v.id)
    d.type, d.source_type, d.source_id = "refund", "payment", pid
    log(db, ctx, request, "refund.requested", d.id, party.organization_id)
    return finish(db, r, {"id": str(d.id), "status": "draft"})


@router.post("/refunds/{did}/approve", dependencies=write)
def approve(did: UUID, key: Key, db: Db, ctx: Staff, request: Request) -> dict[str, Any]:
    d = document(db, ctx, did)
    if d.type != "refund" or not d.source_id:
        raise missing()
    p, party = get_payment(db, ctx, d.source_id)
    require_finance(ctx, party.organization_id)
    r = request_record(db, ctx, request, key, s.Data())
    if r.result:
        return r.result
    db.refresh(d)
    if d.status != "draft" or d.total > available(db, p):
        raise problem("Refund no longer available.")
    post_document(db, ctx, request, d, "REF")
    out = outgoing(
        db,
        ctx,
        p,
        d.total,
        db.scalars(select(DocumentLine.description).where(DocumentLine.document_id == did)).one(),
        did,
    )
    log(db, ctx, request, "refund.approved", did, party.organization_id)
    log(db, ctx, request, "refund.paid", did, party.organization_id)
    return finish(db, r, payment_view(db, out))


@router.post("/documents/{did}/void", dependencies=write)
@router.post("/documents/{did}/credit-note", dependencies=write)
def credit(did: UUID, body: Reason, db: Db, ctx: Staff, request: Request) -> s.DocumentView:
    original = document(db, ctx, did)
    party = lock_party(db, ctx, original.party_id)
    original = document(db, ctx, did, True)
    db.refresh(original)
    if original.voided_by_document_id:
        return view(db, db.get_one(FinancialDocument, original.voided_by_document_id))
    if original.type != "customer_invoice" or original.status == "draft":
        raise problem("Only posted invoices can be credited.")
    d = FinancialDocument(
        type="credit_note",
        status="draft",
        party_id=party.id,
        issue_date=date.today(),
        due_date=date.today(),
        year=date.today().year,
        total=original.total,
        notes=body.reason,
        source_type="invoice",
        source_id=did,
        currency=original.currency,
        party_snapshot=original.party_snapshot,
    )
    db.add(d)
    db.flush()
    for line in db.scalars(select(DocumentLine).where(DocumentLine.document_id == did)):
        db.add(
            DocumentLine(
                document_id=d.id,
                **{
                    c.name: getattr(line, c.name)
                    for c in DocumentLine.__table__.columns
                    if c.name not in ("id", "document_id")
                },
            )
        )
    db.flush()
    post_document(db, ctx, request, d, "CR")
    original.status = "void"
    original.voided_by_document_id = d.id
    if original.source_type == "enrollment" and original.source_id:
        from app.modules.admissions.models import Enrollment
        from app.modules.admissions.workflow import refresh_requirements

        en = db.get(Enrollment, original.source_id, with_for_update=True)
        if en and en.offer_id:
            refresh_requirements(db, en, None)
    log(db, ctx, request, "document.credited", did, party.organization_id)
    log(db, ctx, request, "document.voided", did, party.organization_id)
    db.commit()
    return view(db, d)


@router.get("/receivables")
def aging(db: Db, ctx: Staff) -> list[dict[str, Any]]:
    out = []
    for d in db.scalars(
        docs(ctx).where(
            FinancialDocument.type == "customer_invoice",
            ~FinancialDocument.status.in_(["draft", "void"]),
        )
    ):
        bal = remaining(db, d)
        if bal <= 0:
            continue
        terms = list(db.scalars(select(Installment).where(Installment.document_id == d.id)))
        for due, open_amount in [(t.due_date, t.amount - paid(db, d, t.id)) for t in terms] or [
            (d.due_date, bal)
        ]:
            if open_amount > 0:
                days = max(0, (date.today() - due).days)
                out.append(
                    {
                        "document_id": str(d.id),
                        "number": d.number,
                        "party_id": str(d.party_id),
                        "balance": str(open_amount),
                        "currency": d.currency,
                        "due_date": str(due),
                        "days_overdue": days,
                        "bucket": "current"
                        if not days
                        else "1-30"
                        if days <= 30
                        else "31-60"
                        if days <= 60
                        else "61+",
                    }
                )
    return out
