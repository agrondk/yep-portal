"""Accounts payable on the shared ledger. Approval never creates cash movements."""

from calendar import monthrange
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.catalog.models import Program
from app.modules.core.models import FileObject, Organization, Role, Setting
from app.modules.expenses.models import Bill, Budget, Category, Decision, Policy, Run, Template
from app.modules.finance.models import DocumentLine, FinancialDocument, Party
from app.modules.finance.router import Db, log, missing, post_document, problem, write
from app.modules.finance.schemas import Data, Name, Nonnegative, PositiveMoney
from app.modules.finance.settlement import Key, account_for, finish, paid, request_record
from app.modules.finance.transactions import Payment, PaymentAllocation
from app.modules.inventory.router import FIN, OPS, TEACH, Auth, loc, party, scope, view

router = APIRouter(tags=["expenses"])
CENT = Decimal(".01")


class Line(Data):
    description: Name
    category_id: UUID
    amount: Nonnegative
    tax: Nonnegative = Decimal(0)
    location_id: UUID | None = None
    program_id: UUID | None = None
    campaign_id: UUID | None = None


class Draft(Data):
    supplier_party_id: UUID
    issue_date: date
    due_date: date
    lines: Annotated[list[Line], Field(min_length=1, max_length=100)]


class Supplier(Data):
    display_name: Name
    billing_email: str | None = None
    tax_no: str | None = None


class PolicyIn(Data):
    min_amount: Nonnegative
    max_amount: Nonnegative | None = None
    approver_role: Literal["finance_officer", "owner_admin", "operations_coordinator"]
    allow_self_approval: bool = False
    delegate_user_id: UUID | None = None


class Reason(Data):
    reason: Annotated[str, Field(max_length=500)] = ""


class Pay(Data):
    cash_account_id: UUID
    amount: PositiveMoney
    reference: Name


class Recurring(Data):
    supplier_party_id: UUID
    category_id: UUID
    amount: PositiveMoney | None = None
    frequency: Literal["monthly", "quarterly", "yearly"]
    next_run_date: date
    day_of_month: Annotated[int, Field(ge=1, le=31)]


class Limit(Data):
    year: Annotated[int, Field(ge=2000, le=2200)]
    month: Annotated[int, Field(ge=1, le=12)] | None = None
    category_id: UUID
    location_id: UUID | None = None
    program_id: UUID | None = None
    amount: Nonnegative


def category(db: Session, key: UUID) -> Category:
    c = db.get(Category, key)
    if not c or not c.active:
        raise missing()
    return c


def dimensions(db: Session, org: UUID, line: UUID | None, p: UUID | None) -> None:
    if line:
        loc(db, org, line)
    if p and not db.get(Program, p):
        raise missing()


def lines_for(db: Session, key: UUID) -> list[DocumentLine]:
    return list(
        db.scalars(
            select(DocumentLine)
            .where(DocumentLine.document_id == key)
            .order_by(DocumentLine.position)
        )
    )


def fill(db: Session, org: UUID, d: FinancialDocument, lines: list[Line]) -> None:
    total = Decimal(0)
    for n, line in enumerate(lines, 1):
        c = category(db, line.category_id)
        dimensions(db, org, line.location_id, line.program_id)
        amount = line.amount + line.tax
        if line.tax and not line.amount:
            raise problem("Tax requires a positive base.")
        db.add(
            DocumentLine(
                document_id=d.id,
                position=n,
                description=line.description,
                quantity=1,
                unit_price=line.amount,
                discount_amount=0,
                tax_rate=(100 * line.tax / line.amount).quantize(CENT) if line.tax else 0,
                tax_amount=line.tax,
                line_total=amount,
                account_category=c.kind,
                location_id=line.location_id,
                program_id=line.program_id,
                price_snapshot={
                    "category_id": str(c.id),
                    "category": c.name_en,
                    "campaign_id": str(line.campaign_id) if line.campaign_id else None,
                },
            )
        )
        total += amount
    if total > Decimal("9999999999.99"):
        raise problem("Bill exceeds ledger limit.")
    d.total = total


def draft(db: Session, b: Draft, p: Party, user: UUID) -> Bill:
    if b.issue_date > b.due_date:
        raise problem("Due date precedes issue date.")
    d = FinancialDocument(
        id=uuid4(),
        type="supplier_bill",
        status="draft",
        source_type="expense",
        party_id=p.id,
        issue_date=b.issue_date,
        due_date=b.due_date,
        year=b.issue_date.year,
        currency="EUR",
        total=0,
        party_snapshot={"name": p.display_name},
    )
    db.add(d)
    db.flush()
    fill(db, p.organization_id, d, b.lines)
    w = Bill(
        document_id=d.id,
        organization_id=p.organization_id,
        created_by=user,
        status="draft",
        policy={},
    )
    db.add(w)
    db.flush()
    return w


def get(db: Session, key: UUID) -> Bill:
    w = db.scalar(select(Bill).where(Bill.document_id == key).with_for_update())
    if not w:
        raise missing()
    return w


def result(db: Session, w: Bill) -> dict[str, Any]:
    d = db.get_one(FinancialDocument, w.document_id)
    amount = paid(db, d)
    status = (
        "paid"
        if amount >= d.total and w.status == "approved"
        else "partially_paid"
        if amount
        else "unpaid"
    )
    return {
        "id": d.id,
        "supplier_id": d.party_id,
        "approval": w.status,
        "payment": status,
        "overdue": w.status == "approved" and status != "paid" and d.due_date < date.today(),
        "total": d.total,
        "paid": amount,
        "balance": d.total - amount,
        "type": d.type,
        "number": d.number,
        "issue_date": d.issue_date,
        "due_date": d.due_date,
        "created_by": w.created_by,
        "attachment_id": w.attachment_id,
        "lines": [view(line) for line in lines_for(db, d.id)],
    }


def claims_access(db: Session, auth: Auth, org: UUID) -> None:
    key = db.get(Setting, "expense.claims." + str(org))
    scope(db, auth, org, FIN | OPS | (TEACH if key and key.value.get("enabled") else set()))


def own(db: Session, auth: Auth, w: Bill) -> None:
    if w.created_by != auth.user.id:
        scope(db, auth, w.organization_id, FIN)
    else:
        claims_access(db, auth, w.organization_id)


@router.post("/expenses/claims-setting", dependencies=write)
def enable(org: UUID, enabled: bool, auth: Auth, db: Db, request: Request) -> dict[str, bool]:
    ctx = scope(db, auth, org, {Role.OWNER_ADMIN})
    db.merge(
        Setting(
            key="expense.claims." + str(org),
            value={"enabled": enabled},
            updated_by=auth.user.id,
            updated_at=datetime.now(UTC),
        )
    )
    log(db, ctx, request, "expense.claims_configured", org, org)
    db.commit()
    return {"enabled": enabled}


@router.get("/expense-categories")
def categories(auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [
        view(c)
        for c in db.scalars(select(Category).where(Category.active).order_by(Category.name_en))
    ]


@router.get("/suppliers")
def suppliers(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    claims_access(db, auth, org)
    return [
        {"id": p.id, "display_name": p.display_name}
        for p in db.scalars(
            select(Party).where(Party.organization_id == org, Party.type == "supplier")
        )
    ]


@router.post("/suppliers", dependencies=write)
def add_supplier(org: UUID, b: Supplier, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, FIN)
    p = Party(organization_id=org, type="supplier", **b.model_dump())
    db.add(p)
    db.flush()
    log(db, ctx, request, "supplier.created", p.id, org)
    out = view(p)
    db.commit()
    return out


@router.put("/suppliers/{key}", dependencies=write)
def edit_supplier(
    key: UUID, org: UUID, b: Supplier, auth: Auth, db: Db, request: Request
) -> dict[str, Any]:
    ctx = scope(db, auth, org, FIN)
    p = party(db, key, org)
    for field, value in b.model_dump().items():
        setattr(p, field, value)
    log(db, ctx, request, "supplier.edited", key, org)
    db.commit()
    return view(p)


@router.get("/bills")
def bills(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    scope(db, auth, org, FIN)
    return [result(db, w) for w in db.scalars(select(Bill).where(Bill.organization_id == org))]


@router.get("/my/expense-claims")
def mine(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    claims_access(db, auth, org)
    return [
        result(db, w)
        for w in db.scalars(
            select(Bill).where(Bill.organization_id == org, Bill.created_by == auth.user.id)
        )
    ]


@router.post("/bills", dependencies=write)
def bill(org: UUID, b: Draft, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    claims_access(db, auth, org)
    ctx = scope(db, auth, org, FIN | OPS | TEACH)
    p = party(db, b.supplier_party_id, org)
    w = draft(db, b, p, auth.user.id)
    log(db, ctx, request, "bill.created", w.document_id, org)
    out = result(db, w)
    db.commit()
    return out


@router.put("/bills/{key}", dependencies=write)
def edit(key: UUID, b: Draft, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    w = get(db, key)
    own(db, auth, w)
    d = db.get_one(FinancialDocument, key)
    if (
        w.status not in ("draft", "rejected")
        or d.type != "supplier_bill"
        or b.supplier_party_id != d.party_id
        or b.due_date < b.issue_date
    ):
        raise problem("Invalid draft edit.")
    db.execute(delete(DocumentLine).where(DocumentLine.document_id == key))
    fill(db, w.organization_id, d, b.lines)
    d.issue_date = b.issue_date
    d.year = b.issue_date.year
    d.due_date = b.due_date
    w.status = "draft"
    db.commit()
    return result(db, w)


@router.post("/bills/{key}/attach", dependencies=write)
def attach(key: UUID, file_id: UUID, auth: Auth, db: Db) -> dict[str, Any]:
    w = get(db, key)
    own(db, auth, w)
    f = db.get(FileObject, file_id)
    if (
        w.status not in ("draft", "rejected")
        or not f
        or f.deleted_at
        or f.uploaded_by != auth.user.id
        or f.owner_entity_id != key
        or f.owner_entity_type != "expense_bill"
    ):
        raise missing()
    w.attachment_id = f.id
    db.commit()
    return result(db, w)


@router.get("/approval-policies")
def policies(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    scope(db, auth, org, FIN)
    return [
        view(p)
        for p in db.scalars(
            select(Policy).where(Policy.organization_id == org).order_by(Policy.min_amount)
        )
    ]


@router.post("/approval-policies", dependencies=write)
def policy(org: UUID, b: PolicyIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, {Role.OWNER_ADMIN})
    db.get_one(Organization, org, with_for_update=True)
    if b.max_amount is not None and b.max_amount < b.min_amount:
        raise problem("Invalid thresholds.")
    q = select(Policy.id).where(
        Policy.organization_id == org,
        (Policy.max_amount.is_(None)) | (Policy.max_amount >= b.min_amount),
    )
    if b.max_amount is not None:
        q = q.where(Policy.min_amount <= b.max_amount)
    if db.scalar(q):
        raise problem("Threshold overlaps existing policy.")
    if b.delegate_user_id:
        from app.core.authorization import current_assignments
        from app.modules.core.models import ScopeType

        if not any(
            a.role in FIN | OPS
            and a.scope_type == ScopeType.ORGANIZATION
            and a.scope_id in (None, org)
            for a in current_assignments(db, b.delegate_user_id)
        ):
            raise missing()
    p = Policy(organization_id=org, **b.model_dump())
    db.add(p)
    db.flush()
    log(db, ctx, request, "approval_policy.changed", p.id, org)
    out = view(p)
    db.commit()
    return out


def route(db: Session, w: Bill, d: FinancialDocument) -> dict[str, Any]:
    p = db.scalar(
        select(Policy).where(
            Policy.organization_id == w.organization_id,
            Policy.min_amount <= d.total,
            (Policy.max_amount.is_(None)) | (Policy.max_amount >= d.total),
        )
    )
    return {
        "role": p.approver_role if p else "owner_admin",
        "delegate": str(p.delegate_user_id) if p and p.delegate_user_id else None,
        "self": p.allow_self_approval if p else False,
    }


@router.get("/expenses/approvals")
def inbox(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    ctx = scope(db, auth, org, FIN | OPS)
    return [
        result(db, w)
        for w in db.scalars(
            select(Bill).where(Bill.organization_id == org, Bill.status == "submitted")
        )
        if authorized(ctx, w)
    ]


def authorized(ctx: Any, w: Bill) -> bool:
    from app.modules.core.models import ScopeType

    return w.policy.get("delegate") == str(ctx.auth.user.id) or any(
        a.role.value == w.policy.get("role")
        and a.scope_type == ScopeType.ORGANIZATION
        and a.scope_id in (None, w.organization_id)
        for a in ctx.assignments
    )


@router.post("/bills/{key}/decision/{action}", dependencies=write)
def transition(
    key: UUID,
    action: Literal["submit", "approve", "reject", "cancel"],
    auth: Auth,
    db: Db,
    request: Request,
    b: Reason | None = None,
) -> dict[str, Any]:
    w = get(db, key)
    org = w.organization_id
    ctx = scope(db, auth, org, FIN | OPS | TEACH)
    d = db.get_one(FinancialDocument, key)
    if action in ("submit", "cancel"):
        own(db, auth, w)
        if action == "submit":
            if w.status not in ("draft", "rejected") or d.total <= 0:
                raise problem("A positive draft is required.")
            w.policy = route(db, w, d)
            w.status = "submitted"
        elif w.status in ("draft", "submitted", "rejected"):
            w.status = "cancelled"
        else:
            raise problem("Approved bills cannot be cancelled.")
    else:
        if (
            w.status != "submitted"
            or not authorized(ctx, w)
            or (w.created_by == auth.user.id and not w.policy.get("self"))
        ):
            raise problem("Approval route or separation of duties prevents this decision.")
        if action == "reject" and not (b and b.reason):
            raise problem("Rejection requires a reason.")
        w.status = "approved" if action == "approve" else "rejected"
        db.add(
            Decision(
                document_id=key,
                approver_id=auth.user.id,
                decision=w.status,
                reason=b.reason if b else "",
                decided_at=datetime.now(UTC),
            )
        )
        if action == "approve":
            post_document(db, ctx, request, d, "BILL" if d.type == "supplier_bill" else "SCR")
    log(db, ctx, request, "bill." + w.status, key, org)
    out = result(db, w)
    db.commit()
    return out


@router.post("/bills/{key}/pay", dependencies=write)
def pay(key: UUID, b: Pay, idem: Key, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    w = get(db, key)
    ctx = scope(db, auth, w.organization_id, FIN)
    rec = request_record(db, ctx, request, idem, b)
    if rec.result:
        return rec.result
    d = db.get_one(FinancialDocument, key)
    p = db.get_one(Party, d.party_id)
    a = account_for(db, p, b.cash_account_id)
    if w.status != "approved" or b.amount > d.total - paid(db, d) or a.currency != d.currency:
        raise problem("Check approval, outstanding balance and currency.")
    payment = Payment(
        party_id=p.id,
        cash_account_id=a.id,
        direction="out" if d.type == "supplier_bill" else "in",
        method="cash" if a.type == "cash" else "bank_transfer",
        currency=a.currency,
        amount=b.amount,
        paid_at=datetime.now(UTC),
        recorded_by=auth.user.id,
        reference=b.reference,
    )
    db.add(payment)
    db.flush()
    db.add(PaymentAllocation(payment_id=payment.id, document_id=key, amount=b.amount))
    db.flush()
    d.status = "paid" if paid(db, d) == d.total else "partially_paid"
    log(db, ctx, request, "bill.paid", key, w.organization_id)
    return finish(db, rec, {"id": str(payment.id), "status": d.status, "paid": str(paid(db, d))})


@router.post("/bills/{key}/credit", dependencies=write)
def credit(key: UUID, b: Reason, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    w = get(db, key)
    ctx = scope(db, auth, w.organization_id, FIN)
    d = db.get_one(FinancialDocument, key)
    if (
        d.type != "supplier_bill"
        or w.status != "approved"
        or not b.reason
        or db.scalar(
            select(FinancialDocument.id).where(
                FinancialDocument.source_type == "supplier_credit",
                FinancialDocument.source_id == key,
            )
        )
    ):
        raise problem("An approved bill, a reason and no previous credit are required.")
    ls = [
        Line(
            category_id=UUID(line.price_snapshot["category_id"]),
            amount=line.unit_price,
            tax=line.tax_amount,
            description=line.description,
            location_id=line.location_id,
            program_id=line.program_id,
            campaign_id=line.price_snapshot.get("campaign_id"),
        )
        for line in lines_for(db, key)
    ]
    today = date.today()
    new = draft(
        db,
        Draft(supplier_party_id=d.party_id, issue_date=today, due_date=today, lines=ls),
        db.get_one(Party, d.party_id),
        auth.user.id,
    )
    adj = db.get_one(FinancialDocument, new.document_id)
    adj.type = adj.source_type = "supplier_credit"
    adj.source_id = key
    adj.notes = b.reason
    log(db, ctx, request, "bill.created", adj.id, w.organization_id)
    db.commit()
    return result(db, new)


@router.post("/recurring-bills", dependencies=write)
def recurring(org: UUID, b: Recurring, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, FIN)
    party(db, b.supplier_party_id, org)
    category(db, b.category_id)
    t = Template(created_by=auth.user.id, **b.model_dump())
    db.add(t)
    db.flush()
    log(db, ctx, request, "recurring.created", t.id, org)
    out = view(t)
    db.commit()
    return out


def cycle(db: Session, t: Template, until: date) -> list[UUID]:
    p = db.get_one(Party, t.supplier_party_id)
    out = []
    while t.next_run_date <= until:
        day = t.next_run_date
        period = day.replace(day=1)
        if not db.scalar(select(Run.id).where(Run.template_id == t.id, Run.period == period)):
            c = category(db, t.category_id)
            w = draft(
                db,
                Draft(
                    supplier_party_id=p.id,
                    issue_date=day,
                    due_date=day,
                    lines=[
                        Line(category_id=c.id, amount=t.amount or Decimal(0), description=c.name_en)
                    ],
                ),
                p,
                t.created_by,
            )
            db.add(Run(template_id=t.id, period=period, document_id=w.document_id))
            out.append(w.document_id)
            from app.core import audit

            audit.record(
                db,
                audit.AuditInput(
                    action="recurring.generated",
                    actor_id=t.created_by,
                    entity_type="bill",
                    entity_id=w.document_id,
                    scope_refs={"organization": str(p.organization_id)},
                    correlation_id=uuid4(),
                ),
            )
        nxt = (
            day.year * 12
            + day.month
            - 1
            + {"monthly": 1, "quarterly": 3, "yearly": 12}[t.frequency]
        )
        y, m = divmod(nxt, 12)
        t.next_run_date = date(y, m + 1, min(t.day_of_month, monthrange(y, m + 1)[1]))
    return out


def bounds(period: str) -> tuple[date, date]:
    try:
        if len(period) == 4:
            return date(int(period), 1, 1), date(int(period), 12, 31)
        first = date.fromisoformat(period + "-01")
        return first, first.replace(day=monthrange(first.year, first.month)[1])
    except ValueError as exc:
        raise problem("Expected YYYY or YYYY-MM.") from exc


@router.post("/recurring-bills/run", dependencies=write)
def run(org: UUID, period: str, auth: Auth, db: Db) -> list[UUID]:
    scope(db, auth, org, FIN)
    first, last = bounds(period)
    if len(period) != 7 or first > date.today().replace(day=1):
        raise problem("Choose a current or past month.")
    out = []
    for t in db.scalars(
        select(Template)
        .join(Party)
        .where(Party.organization_id == org, Template.active, Template.next_run_date <= last)
        .order_by(Template.id)
        .with_for_update(of=Template)
    ):
        out.extend(cycle(db, t, last))
    db.commit()
    return out


@router.get("/recurring-bills")
def templates(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    scope(db, auth, org, FIN)
    return [
        dict(
            view(t), runs=[view(r) for r in db.scalars(select(Run).where(Run.template_id == t.id))]
        )
        for t in db.scalars(select(Template).join(Party).where(Party.organization_id == org))
    ]


@router.post("/budgets", dependencies=write)
def budget(org: UUID, b: Limit, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, FIN)
    db.get_one(Organization, org, with_for_update=True)
    category(db, b.category_id)
    dimensions(db, org, b.location_id, b.program_id)
    dim = ":".join(str(x) for x in [b.year, b.month, b.category_id, b.location_id, b.program_id])
    row = db.scalar(select(Budget).where(Budget.organization_id == org, Budget.dimension == dim))
    if row:
        row.amount = b.amount
    else:
        row = Budget(organization_id=org, dimension=dim, **b.model_dump())
        db.add(row)
    db.flush()
    log(db, ctx, request, "budget.changed", row.id, org)
    out = view(row)
    db.commit()
    return out


def actuals(
    db: Session, org: UUID, first: date, last: date, basis: str
) -> list[tuple[DocumentLine, Decimal]]:
    out: list[tuple[DocumentLine, Decimal]] = []
    for _w, d in db.execute(
        select(Bill, FinancialDocument)
        .join(FinancialDocument, FinancialDocument.id == Bill.document_id)
        .where(Bill.organization_id == org, Bill.status == "approved")
    ):
        sign = 1 if d.type == "supplier_bill" else -1
        if basis == "incurred":
            if first <= d.issue_date <= last:
                out.extend((line, sign * line.line_total) for line in lines_for(db, d.id))
        else:
            ls = lines_for(db, d.id)
            before = Decimal(0)
            for allocation, payment in db.execute(
                select(PaymentAllocation, Payment)
                .join(Payment)
                .where(
                    PaymentAllocation.document_id == d.id, Payment.reversed_by_payment_id.is_(None)
                )
                .order_by(Payment.paid_at, Payment.id)
            ):
                after = before + allocation.amount
                if first <= payment.paid_at.date() <= last:
                    # Difference of cumulative rounded shares conserves cents across installments.
                    old = new = Decimal(0)
                    for line in ls:
                        old += line.line_total
                        part1 = (after * old / d.total).quantize(CENT, rounding=ROUND_HALF_UP) - (
                            before * old / d.total
                        ).quantize(CENT, rounding=ROUND_HALF_UP)
                        part0 = (after * new / d.total).quantize(CENT, rounding=ROUND_HALF_UP) - (
                            before * new / d.total
                        ).quantize(CENT, rounding=ROUND_HALF_UP)
                        out.append((line, sign * (part1 - part0)))
                        new = old
                before = after
    return out


@router.get("/expenses/summary")
def summary(
    org: UUID,
    period: str,
    auth: Auth,
    db: Db,
    basis: Literal["incurred", "paid"] = "incurred",
    groupBy: Literal["category", "kind", "location", "program", "campaign"] = "kind",
) -> dict[str, Any]:
    scope(db, auth, org, FIN)
    first, last = bounds(period)
    totals: dict[str, Decimal] = {}
    for line, v in actuals(db, org, first, last, basis):
        k = str(
            {
                "kind": line.account_category,
                "category": line.price_snapshot["category"],
                "location": line.location_id,
                "program": line.program_id,
                "campaign": line.price_snapshot.get("campaign_id"),
            }[groupBy]
            or "Unassigned"
        )
        totals[k] = totals.get(k, Decimal(0)) + v
    return {
        "period": period,
        "basis": basis,
        "currency": "EUR",
        "groupBy": groupBy,
        "totals": totals,
    }


@router.get("/budgets")
def budgets(org: UUID, year: int, auth: Auth, db: Db) -> list[dict[str, Any]]:
    scope(db, auth, org, FIN)
    out = []
    for b in db.scalars(select(Budget).where(Budget.organization_id == org, Budget.year == year)):
        first, last = bounds(f"{year}-{b.month:02}" if b.month else str(year))
        used = sum(
            v
            for line, v in actuals(db, org, first, last, "incurred")
            if line.price_snapshot["category_id"] == str(b.category_id)
            and (not b.location_id or b.location_id == line.location_id)
            and (not b.program_id or b.program_id == line.program_id)
        )
        out.append(dict(view(b), actual=used, remaining=b.amount - used))
    return out


@router.get("/suppliers/{key}/balance")
def balance(key: UUID, org: UUID, auth: Auth, db: Db) -> dict[str, Any]:
    scope(db, auth, org, FIN)
    party(db, key, org)
    total = sum(
        (d.total - paid(db, d)) * (1 if d.type == "supplier_bill" else -1)
        for d in db.scalars(
            select(FinancialDocument)
            .join(Bill, Bill.document_id == FinancialDocument.id)
            .where(FinancialDocument.party_id == key, Bill.status == "approved")
        )
    )
    return {"supplier_id": key, "balance": total, "currency": "EUR"}
