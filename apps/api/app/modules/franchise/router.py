from calendar import monthrange
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import Field
from sqlalchemy import func, select

from app.modules.core.models import Role
from app.modules.expenses.models import Category
from app.modules.expenses.router import Draft, Line, draft
from app.modules.finance.models import Party
from app.modules.finance.router import Db, log, missing, problem, write
from app.modules.finance.schemas import Data
from app.modules.franchise.models import Agreement, Calculation, Report, Rule
from app.modules.franchise.service import snapshot
from app.modules.inventory.router import FIN, Auth, scope, view

router = APIRouter(prefix="/franchise", tags=["franchise"])
OWNER = {Role.OWNER_ADMIN}


class AgreementIn(Data):
    franchisor_party_id: UUID
    start_date: date
    end_date: date | None = None
    notes: str = ""
    currency: Literal["EUR"] = "EUR"


class RuleIn(Data):
    agreement_id: UUID
    type: Literal[
        "fixed_periodic", "percent_of_revenue", "per_student", "per_group", "per_kit", "other"
    ]
    basis: Literal[
        "period", "invoiced", "paid", "children", "groups", "kits", "sessions", "enrollments"
    ]
    basis_definition: Annotated[str, Field(min_length=1, max_length=400)]
    rate_or_amount: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=4)]
    period: Literal["monthly", "quarterly", "yearly"]
    valid_from: date
    valid_to: date | None = None


def agreement(db: Db, auth: Auth, key: UUID, owner: bool = False) -> Agreement:
    a = db.get(Agreement, key, with_for_update=True)
    if not a:
        raise missing()
    scope(db, auth, a.organization_id, OWNER if owner else FIN)
    return a


def record(db: Db, auth: Auth, req: Request, action: str, key: UUID, a: Agreement) -> None:
    log(
        db,
        scope(db, auth, a.organization_id, FIN),
        req,
        "franchise." + action,
        key,
        a.organization_id,
    )
    db.commit()


@router.get("/agreements")
def agreements(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    scope(db, auth, org, FIN)
    return [view(a) for a in db.scalars(select(Agreement).where(Agreement.organization_id == org))]


@router.post("/agreements", dependencies=write)
def configure(org: UUID, b: AgreementIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    scope(db, auth, org, OWNER)
    p = db.get(Party, b.franchisor_party_id)
    if not p or p.type != "supplier" or p.organization_id != org:
        raise missing()
    if b.end_date and b.end_date < b.start_date:
        raise problem("Agreement end precedes its start.")
    a = Agreement(organization_id=org, **b.model_dump())
    db.add(a)
    db.flush()
    record(db, auth, request, "agreement_created", a.id, a)
    return view(a)


@router.post("/rules", dependencies=write)
def configure_rule(b: RuleIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    a = agreement(db, auth, b.agreement_id, True)
    bases = {
        "fixed_periodic": ["period"],
        "per_student": ["children"],
        "per_group": ["groups"],
        "per_kit": ["kits"],
        "percent_of_revenue": ["paid", "invoiced"],
        "other": ["sessions", "enrollments"],
    }
    if (
        b.basis not in bases[b.type]
        or b.valid_from < a.start_date
        or (b.valid_to and b.valid_to < b.valid_from)
        or (a.end_date and b.valid_from > a.end_date)
    ):
        raise problem("Check rule basis and effective dates.")
    rule = Rule(**b.model_dump())
    db.add(rule)
    db.flush()
    record(db, auth, request, "rule_changed", rule.id, a)
    return view(rule)


@router.get("/rules")
def rules(agreement_id: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    agreement(db, auth, agreement_id)
    return [view(r) for r in db.scalars(select(Rule).where(Rule.agreement_id == agreement_id))]


@router.get("/reports")
def history(agreement_id: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    agreement(db, auth, agreement_id)
    return [
        view(r)
        for r in db.scalars(
            select(Report)
            .where(Report.agreement_id == agreement_id)
            .order_by(Report.period_end.desc(), Report.version.desc())
        )
    ]


def matches(period: str, first: date, last: date) -> bool:
    months = {"monthly": 1, "quarterly": 3, "yearly": 12}[period]
    return (
        first.day == 1
        and (first.month - 1) % months == 0
        and first.year == last.year
        and last.month == first.month + months - 1
        and last.day == monthrange(last.year, last.month)[1]
    )


@router.post("/reports/generate", dependencies=write)
def generate(
    agreement_id: UUID,
    first: Annotated[date, Query(alias="from")],
    last: Annotated[date, Query(alias="to")],
    auth: Auth,
    db: Db,
    request: Request,
) -> dict[str, Any]:
    a = agreement(db, auth, agreement_id)
    if first > last or first < a.start_date or (a.end_date and last > a.end_date):
        raise problem("Period must fall inside the agreement.")
    data = snapshot(db, a.organization_id, first, last, a.currency)
    version = (
        db.scalar(
            select(func.max(Report.version)).where(
                Report.agreement_id == a.id, Report.period_start == first, Report.period_end == last
            )
        )
        or 0
    )
    fees = []
    calcs = []
    for r in db.scalars(
        select(Rule)
        .where(
            Rule.agreement_id == a.id,
            Rule.valid_from <= first,
            (Rule.valid_to.is_(None)) | (Rule.valid_to >= last),
        )
        .order_by(Rule.id)
    ):
        if not matches(r.period, first, last):
            continue
        basis = Decimal(1 if r.basis == "period" else data["total"][r.basis])
        amount = (
            basis * r.rate_or_amount / (100 if r.type == "percent_of_revenue" else 1)
        ).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        calcs.append(Calculation(rule_id=r.id, basis_value=basis, amount=amount))
        fees.append(
            dict(
                rule=str(r.id),
                basis=r.basis,
                definition=r.basis_definition,
                value=str(basis),
                rate=str(r.rate_or_amount),
                amount=str(amount),
            )
        )
    row = Report(
        agreement_id=a.id,
        period_start=first,
        period_end=last,
        version=version + 1,
        status="draft",
        generated_by=auth.user.id,
        snapshot=dict(
            metrics=data,
            fees=fees,
            currency=a.currency,
            terms="configured" if fees else "terms not configured for this period",
        ),
    )
    db.add(row)
    db.flush()
    for c in calcs:
        c.report_id = row.id
        db.add(c)
    record(db, auth, request, "report_generated", row.id, a)
    return view(row)


def load(db: Db, auth: Auth, key: UUID) -> tuple[Agreement, Report]:
    row = db.get(Report, key)
    if not row:
        raise missing()
    a = agreement(db, auth, row.agreement_id)
    db.refresh(row)
    return a, row


@router.post("/reports/{key}/finalize", dependencies=write)
@router.post("/reports/{key}/submit", dependencies=write)
def transition(key: UUID, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    a, row = load(db, auth, key)
    submit = request.url.path.endswith("/submit")
    if row.status != ("final" if submit else "draft"):
        raise problem("Invalid report transition.")
    row.status = "submitted" if submit else "final"
    if submit:
        row.submitted_at = datetime.now(UTC)
    record(db, auth, request, "report_submitted" if submit else "report_finalized", row.id, a)
    return view(row)


@router.post("/reports/{key}/create-fee-bill", dependencies=write)
def bill(key: UUID, auth: Auth, db: Db, request: Request) -> dict[str, UUID]:
    a, row = load(db, auth, key)
    if row.status == "draft":
        raise problem("Finalize the report first.")
    cs = list(db.scalars(select(Calculation).where(Calculation.report_id == key)))
    if not cs or not any(c.amount for c in cs):
        raise problem("No billable franchise fee.")
    if cs[0].financial_document_id:
        return {"document_id": cs[0].financial_document_id}
    duplicate = db.scalar(
        select(Calculation.id)
        .join(Report)
        .where(
            Report.agreement_id == a.id,
            Report.period_start <= row.period_end,
            Report.period_end >= row.period_start,
            Calculation.rule_id.in_([c.rule_id for c in cs]),
            Calculation.financial_document_id.is_not(None),
        )
    )
    if duplicate:
        raise problem("A bill already covers this rule and period.")
    category = db.scalars(
        select(Category).where(Category.name_en == "Franchise fees", Category.active)
    ).one()
    today = date.today()
    lines = [
        Line(
            description=f"Franchise {row.period_start} - {row.period_end}: "
            f"{db.get_one(Rule, c.rule_id).basis}",
            category_id=category.id,
            amount=c.amount,
        )
        for c in cs
        if c.amount > 0
    ]
    w = draft(
        db,
        Draft(
            supplier_party_id=a.franchisor_party_id, issue_date=today, due_date=today, lines=lines
        ),
        db.get_one(Party, a.franchisor_party_id),
        auth.user.id,
    )
    for c in cs:
        c.financial_document_id = w.document_id
    record(db, auth, request, "fee_bill_created", row.id, a)
    return {"document_id": w.document_id}


@router.get("/reports/{key}/export")
def export(
    key: UUID, format: Literal["csv", "xlsx", "pdf"], auth: Auth, db: Db, request: Request
) -> Response:
    from app.modules.franchise.exports import render

    a, row = load(db, auth, key)
    result = render(row, format)
    record(db, auth, request, "report_exported", row.id, a)
    return result
