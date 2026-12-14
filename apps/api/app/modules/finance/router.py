from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import Select, delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core import audit
from app.core.authorization import PermissionContext, require_permission
from app.core.database import get_db
from app.core.errors import AppError
from app.modules.admissions.models import Child, Enrollment, Household
from app.modules.catalog.models import Offering
from app.modules.core.auth_dependencies import require_csrf
from app.modules.core.models import Location, Organization, ScopeType
from app.modules.finance import schemas as s
from app.modules.finance.models import (
    CashAccount,
    DocumentLine,
    FinancialDocument,
    Installment,
    NumberingSequence,
    Party,
)
from app.modules.finance.permissions import FINANCE_PERMISSIONS
from app.modules.partners.models import Partner

router = APIRouter(prefix="/finance", tags=["financial ledger"])
Db = Annotated[Session, Depends(get_db)]
Staff = Annotated[PermissionContext, Depends(require_permission("finance.ledger.manage"))]
write = [Depends(require_csrf)]
CENT = Decimal("0.01")


def problem(message: str) -> AppError:
    return AppError("LEDGER_CONFLICT", message, 409)


def missing() -> AppError:
    return AppError("LEDGER_NOT_FOUND", "Record not found.", 404)


def grants(ctx: PermissionContext) -> set[UUID | None]:
    return {
        a.scope_id
        for a in ctx.assignments
        if a.role in FINANCE_PERMISSIONS and a.scope_type == ScopeType.ORGANIZATION
    }


def organizations(ctx: PermissionContext) -> Select[UUID]:
    ids = grants(ctx)
    stmt = select(Organization.id)
    return stmt if None in ids else stmt.where(Organization.id.in_([k for k in ids if k]))


def log(db: Session, ctx: PermissionContext, req: Request, name: str, key: UUID, org: UUID) -> None:
    audit.record(
        db,
        audit.AuditInput(
            action=name,
            actor_id=ctx.auth.user.id,
            correlation_id=UUID(req.state.request_id),
            entity_type=name.split(".")[0],
            entity_id=key,
            scope_refs={"organization": str(org)},
        ),
    )


def check_org(db: Session, ctx: PermissionContext, key: UUID) -> None:
    if not db.scalar(organizations(ctx).where(Organization.id == key)):
        raise missing()


@router.get("/accounts", response_model=list[s.AccountView])
def accounts(db: Db, ctx: Staff) -> list[CashAccount]:
    return list(
        db.scalars(
            select(CashAccount)
            .where(CashAccount.organization_id.in_(organizations(ctx)))
            .order_by(CashAccount.name)
        )
    )


@router.post("/accounts", dependencies=write, status_code=201, response_model=s.AccountView)
def add_account(body: s.NewAccount, db: Db, ctx: Staff, request: Request) -> CashAccount:
    check_org(db, ctx, body.organization_id)
    row = db.scalar(
        insert(CashAccount)
        .values(**body.model_dump())
        .on_conflict_do_nothing()
        .returning(CashAccount)
    )
    if not row:
        raise problem("Account name already exists in this organization.")
    log(db, ctx, request, "account.created", row.id, row.organization_id)
    db.commit()
    return row


def parties_query(ctx: PermissionContext) -> Select[Party]:
    return select(Party).where(Party.organization_id.in_(organizations(ctx)))


@router.get("/parties", response_model=list[s.PartyView])
def parties(db: Db, ctx: Staff) -> list[Party]:
    return list(db.scalars(parties_query(ctx).order_by(Party.display_name)))


@router.post("/parties", dependencies=write, status_code=201, response_model=s.PartyView)
def add_party(body: s.NewParty, db: Db, ctx: Staff, request: Request) -> Party:
    check_org(db, ctx, body.organization_id)
    if body.type == "partner":
        if not db.scalar(
            select(Partner.id).where(
                Partner.id == body.ref_id,
                Partner.organization_id == body.organization_id,
                ~Partner.archived,
            )
        ):
            raise missing()
    elif body.type == "household":
        query = select(Household.id).where(Household.id == body.ref_id)
        if None not in grants(ctx):
            query = query.where(
                Household.id.in_(
                    select(Child.household_id)
                    .join(Enrollment, Enrollment.child_id == Child.id)
                    .join(Offering, Offering.id == Enrollment.offering_id)
                    .join(Location, Location.id == Offering.location_id)
                    .where(Location.organization_id == body.organization_id)
                )
            )
        if not db.scalar(query):
            raise missing()
    elif body.ref_id is not None:
        raise problem("Use an unlinked party until the counterparty module is enabled.")
    row = db.scalar(
        insert(Party).values(**body.model_dump()).on_conflict_do_nothing().returning(Party)
    )
    if not row:
        raise problem("This counterparty is already registered.")
    log(db, ctx, request, "party.created", row.id, row.organization_id)
    db.commit()
    return row


def docs(ctx: PermissionContext) -> Select[FinancialDocument]:
    return select(FinancialDocument).where(
        FinancialDocument.party_id.in_(parties_query(ctx).with_only_columns(Party.id))
    )


def document(
    db: Session, ctx: PermissionContext, key: UUID, lock: bool = False
) -> FinancialDocument:
    q = docs(ctx).where(FinancialDocument.id == key)
    row = db.scalar(q.with_for_update() if lock else q)
    if not row:
        raise missing()
    return row


def view(db: Session, row: FinancialDocument) -> s.DocumentView:
    return s.DocumentView(
        **s.DocumentSummary.model_validate(row).model_dump(),
        lines=[
            s.LineView.model_validate(x)
            for x in db.scalars(
                select(DocumentLine)
                .where(DocumentLine.document_id == row.id)
                .order_by(DocumentLine.position)
            )
        ],
        installments=[
            s.PaymentTerm.model_validate(x)
            for x in db.scalars(
                select(Installment)
                .where(Installment.document_id == row.id)
                .order_by(Installment.sequence)
            )
        ],
    )


@router.get("/documents", response_model=list[s.DocumentSummary])
def documents(
    db: Db,
    ctx: Staff,
    party_id: UUID | None = None,
    status: str | None = None,
    doc_type: Annotated[str | None, Query(alias="type")] = None,
    start: date | None = None,
    end: date | None = None,
) -> list[FinancialDocument]:
    q = docs(ctx)
    if party_id:
        q = q.where(FinancialDocument.party_id == party_id)
    if status:
        q = q.where(FinancialDocument.status == status)
    if doc_type:
        q = q.where(FinancialDocument.type == doc_type)
    if start:
        q = q.where(FinancialDocument.issue_date >= start)
    if end:
        q = q.where(FinancialDocument.issue_date <= end)
    return list(db.scalars(q.order_by(FinancialDocument.issue_date.desc(), FinancialDocument.id)))


@router.get("/documents/{key}", response_model=s.DocumentView)
def get_doc(key: UUID, db: Db, ctx: Staff) -> s.DocumentView:
    return view(db, document(db, ctx, key))


def save_draft(
    body: s.InvoiceDraft,
    db: Session,
    ctx: PermissionContext,
    request: Request,
    row: FinancialDocument | None = None,
    *,
    commit: bool = True,
) -> s.DocumentView:
    p = db.scalar(parties_query(ctx).where(Party.id == body.party_id))
    if not p:
        raise missing()
    creating = row is None
    if row is None:
        row = FinancialDocument(type="customer_invoice", status="draft", party_id=p.id)
    elif row.status != "draft" or row.party_id != p.id or row.source_type is not None:
        raise problem("Only drafts may be edited and the counterparty cannot change.")
    amounts = [
        (ln.quantity * ln.unit_price).quantize(CENT, rounding=ROUND_HALF_UP) - ln.discount_amount
        for ln in body.lines
    ]
    # Source-specific billing snapshots its own contract/sponsor tax treatment.
    # Manual invoices use the organization's explicitly confirmed rate.
    from app.modules.finance.billing import rate_for

    rate = rate_for(db, p.organization_id) if commit else Decimal(0)
    taxes = [(amount * rate / 100).quantize(CENT, rounding=ROUND_HALF_UP) for amount in amounts]
    total = sum(amounts, Decimal("0.00")) + sum(taxes)
    if min(amounts) < 0 or total > Decimal("9999999999.99"):
        raise problem("A line discount exceeds its price or the invoice exceeds the ledger limit.")
    if body.installments and sum(i.amount for i in body.installments) != total:
        raise problem("Installments must equal the invoice total.")
    row.year = body.issue_date.year
    row.issue_date, row.due_date, row.currency, row.notes = (
        body.issue_date,
        body.due_date,
        body.currency,
        body.notes,
    )
    row.total = total
    db.add(row)
    row.party_snapshot = {
        "name": p.display_name,
        "billing_email": p.billing_email,
        "tax_no": p.tax_no,
    }
    db.flush()
    if not creating:
        for model in (DocumentLine, Installment):
            db.execute(delete(model).where(model.document_id == row.id))
    for pos, (line, amount, tax) in enumerate(zip(body.lines, amounts, taxes, strict=True), 1):
        db.add(
            DocumentLine(
                document_id=row.id,
                position=pos,
                **line.model_dump(),
                tax_rate=rate,
                tax_amount=tax,
                line_total=amount + tax,
                price_snapshot=line.model_dump(mode="json"),
            )
        )
    for pos, term in enumerate(body.installments, 1):
        db.add(Installment(document_id=row.id, sequence=pos, **term.model_dump()))
    log(
        db,
        ctx,
        request,
        "document.created" if creating else "document.edited",
        row.id,
        p.organization_id,
    )
    if commit:
        db.commit()
    else:
        db.flush()
    return view(db, row)


@router.post("/documents", dependencies=write, status_code=201, response_model=s.DocumentView)
def create_doc(body: s.InvoiceDraft, db: Db, ctx: Staff, request: Request) -> s.DocumentView:
    return save_draft(body, db, ctx, request)


@router.put("/documents/{key}", dependencies=write, response_model=s.DocumentView)
def edit_doc(
    key: UUID, body: s.InvoiceDraft, db: Db, ctx: Staff, request: Request
) -> s.DocumentView:
    return save_draft(body, db, ctx, request, document(db, ctx, key, True))


def reserve_number(db: Session, doc_type: str, year: int, prefix: str) -> str:
    """Same transaction as issuance, including first-use creation of the counter."""
    db.execute(
        insert(NumberingSequence)
        .values(doc_type=doc_type, year=year, prefix=prefix, next_value=1)
        .on_conflict_do_nothing()
    )
    seq = db.get_one(
        NumberingSequence, (doc_type, year), with_for_update=True, populate_existing=True
    )
    number = f"{seq.prefix}-{year}-{seq.next_value:06d}"
    seq.next_value += 1
    return number


@router.post("/documents/{key}/issue", dependencies=write, response_model=s.DocumentView)
def issue(key: UUID, db: Db, ctx: Staff, request: Request) -> s.DocumentView:
    row = document(db, ctx, key, True)
    if row.status != "draft" and row.number:
        return view(db, row)
    if row.type != "customer_invoice":
        raise problem("Use the approval workflow for this document type.")
    post_document(db, ctx, request, row, "INV")
    db.commit()
    return view(db, row)


def post_document(
    db: Session, ctx: Staff, request: Request, row: FinancialDocument, prefix: str
) -> None:
    if row.status != "draft":
        raise problem("Only drafts may be posted.")
    row.number = reserve_number(db, row.type, row.year, prefix)
    row.status = "issued"
    row.issued_at = datetime.now(UTC)
    row.issued_by = ctx.auth.user.id
    org = db.get_one(Party, row.party_id).organization_id
    log(db, ctx, request, "numbering.reserved", row.id, org)
    log(db, ctx, request, "document.issued", row.id, org)
    db.flush()
    if row.type == "customer_invoice":
        from app.modules.comms.service import invoice

        invoice(db, row, "invoice.issued")
        from app.modules.finance.settlement import refresh

        refresh(db, row)
