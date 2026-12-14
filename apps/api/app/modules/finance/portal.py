from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from reportlab.platypus import Flowable
from sqlalchemy import Select, false, select
from sqlalchemy.orm import Session

from app.core.authorization import current_assignments
from app.modules.admissions.models import Guardian
from app.modules.core.auth_dependencies import AuthContext, current_auth
from app.modules.core.models import Role
from app.modules.finance.models import DocumentLine, FinancialDocument, Installment, Party
from app.modules.finance.router import Db, Staff, document, missing
from app.modules.finance.settlement import get_payment, payment_view, remaining
from app.modules.finance.transactions import Payment
from app.modules.learning.pdfs import document as render
from app.modules.learning.pdfs import paragraph
from app.modules.partners.common import School
from app.modules.partners.school import school_ids

router = APIRouter(tags=["billing portal"])
Auth = Annotated[AuthContext, Depends(current_auth)]
Lang = Literal["en", "sq"]


def households(db: Session, auth: Auth) -> Select[UUID]:
    g = select(Guardian.household_id).where(Guardian.user_id == auth.user.id)
    assignments = [a for a in current_assignments(db, auth.user.id) if a.role == Role.GUARDIAN]
    if not assignments:
        return select(Party.id).where(false())
    return select(Party.id).where(Party.type == "household", Party.ref_id.in_(g))


def school_parties(ctx: School) -> Select[UUID]:
    return select(Party.id).where(Party.type == "partner", Party.ref_id.in_(school_ids(ctx)))


def invoices_for(ids: Select[UUID]) -> Select[FinancialDocument]:
    return (
        select(FinancialDocument)
        .where(FinancialDocument.party_id.in_(ids), FinancialDocument.status != "draft")
        .order_by(FinancialDocument.issue_date.desc())
    )


def entry(db: Session, d: FinancialDocument) -> dict[str, Any]:
    return {
        "id": d.id,
        "number": d.number,
        "type": d.type,
        "status": d.status,
        "issue_date": d.issue_date,
        "due_date": d.due_date,
        "currency": d.currency,
        "total": str(d.total),
        "balance": str(remaining(db, d) if d.type == "customer_invoice" else Decimal("0.00")),
    }


@router.get("/me/invoices")
def mine(auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [entry(db, d) for d in db.scalars(invoices_for(households(db, auth)))]


@router.get("/me/payments")
def history(auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [
        {k: v for k, v in payment_view(db, p).items() if k not in ("reference", "cash_account_id")}
        for p in db.scalars(
            select(Payment)
            .where(Payment.party_id.in_(households(db, auth)))
            .order_by(Payment.paid_at.desc())
        )
    ]


@router.get("/school/me/invoices")
def school(ctx: School, db: Db) -> dict[str, Any]:
    return {
        "available": True,
        "items": [entry(db, d) for d in db.scalars(invoices_for(school_parties(ctx)))],
    }


def pdf_bytes(title: str, details: list[str], rows: list[tuple[str, str]], total: str) -> bytes:
    story: list[Flowable] = [paragraph(title, 24, bold=True)]
    story.extend(paragraph(d) for d in details)
    for label, value in rows:
        story.extend([paragraph(label, 12, bold=True), paragraph(value)])
    story.append(paragraph(total, 15, bold=True))
    return render(title, story)


def pdf_response(data: bytes) -> Response:
    return Response(
        data, media_type="application/pdf", headers={"Cache-Control": "private, no-store"}
    )


def printable(db: Session, d: FinancialDocument, lang: Lang) -> Response:
    sq = lang == "sq"
    title = {
        "customer_invoice": "Faturë" if sq else "Invoice",
        "refund": "Rimbursim" if sq else "Refund",
        "supplier_bill": "Faturë furnitori" if sq else "Supplier bill",
        "supplier_credit": "Kreditim furnitori" if sq else "Supplier credit",
        "pay_statement": "Pasqyra e pagesës" if sq else "Staff pay statement",
        "credit_note": "Notë krediti" if sq else "Credit note",
    }[d.type]
    rows = []
    for line in db.scalars(
        select(DocumentLine).where(DocumentLine.document_id == d.id).order_by(DocumentLine.position)
    ):
        rows.append(
            (
                line.description,
                f"{line.quantity} x {line.unit_price} {d.currency} | "
                f"{'Zbritje' if sq else 'Discount'}: {line.discount_amount} | "
                f"{'TVSH' if sq else 'VAT'}: {line.tax_amount} | {line.line_total} {d.currency}",
            )
        )
    for t in db.scalars(
        select(Installment).where(Installment.document_id == d.id).order_by(Installment.sequence)
    ):
        rows.append(
            (
                f"{'Kësti' if sq else 'Installment'} {t.sequence}",
                f"{t.due_date} | {t.amount} {d.currency}",
            )
        )
    return pdf_response(
        pdf_bytes(
            title,
            [
                d.number or ("Draft" if not sq else "Projekt"),
                str(d.party_snapshot["name"]),
                f"{'Lëshuar' if sq else 'Issued'}: {d.issue_date}   |   "
                f"{'Afati' if sq else 'Due'}: {d.due_date}",
                (
                    {
                        "draft": "Projekt",
                        "issued": "Lëshuar",
                        "partially_paid": "Paguar pjesërisht",
                        "paid": "Paguar",
                        "overdue": "Me vonesë",
                        "void": "Anuluar",
                    }.get(d.status, d.status)
                    if sq
                    else d.status.replace("_", " ").capitalize()
                ),
            ],
            rows,
            f"Total: {d.total} {d.currency}",
        )
    )


def receipt(db: Session, p: Payment, lang: Lang) -> Response:
    sq = lang == "sq"
    name = db.get_one(Party, p.party_id).display_name
    return pdf_response(
        pdf_bytes(
            "Dëftesë pagese" if sq else "Payment receipt",
            [str(p.id), name, p.paid_at.date().isoformat()],
            [
                (
                    "Mënyra" if sq else "Method",
                    ("Para në dorë" if sq else "Cash")
                    if p.method == "cash"
                    else ("Transfer bankar" if sq else "Bank transfer"),
                ),
                (
                    "Lëvizja" if sq else "Direction",
                    ("Hyrje" if sq else "Incoming")
                    if p.direction == "in"
                    else ("Dalje" if sq else "Outgoing"),
                ),
                (
                    "Gjendja" if sq else "Status",
                    ("Anuluar" if sq else "Reversed")
                    if p.reversed_by_payment_id
                    else ("Regjistruar" if sq else "Recorded"),
                ),
            ],
            f"Total: {p.amount} {p.currency}",
        )
    )


@router.get("/finance/documents/{key}/pdf")
def staff_pdf(key: UUID, db: Db, ctx: Staff, lang: Lang = "sq") -> Response:
    return printable(db, document(db, ctx, key), lang)


@router.get("/finance/payments/{key}/pdf")
def staff_receipt(key: UUID, db: Db, ctx: Staff, lang: Lang = "sq") -> Response:
    p, _ = get_payment(db, ctx, key)
    return receipt(db, p, lang)


@router.get("/me/invoices/{key}/pdf")
def guardian_pdf(key: UUID, db: Db, auth: Auth, lang: Lang = "sq") -> Response:
    row = db.scalar(invoices_for(households(db, auth)).where(FinancialDocument.id == key))
    if not row:
        raise missing()
    return printable(db, row, lang)


@router.get("/school/me/invoices/{key}/pdf")
def school_pdf(key: UUID, db: Db, ctx: School, lang: Lang = "sq") -> Response:
    row = db.scalar(invoices_for(school_parties(ctx)).where(FinancialDocument.id == key))
    if not row:
        raise missing()
    return printable(db, row, lang)


@router.get("/me/payments/{key}/pdf")
def guardian_receipt(key: UUID, db: Db, auth: Auth, lang: Lang = "sq") -> Response:
    row = db.scalar(
        select(Payment).where(Payment.id == key, Payment.party_id.in_(households(db, auth)))
    )
    if not row:
        raise missing()
    return receipt(db, row, lang)
