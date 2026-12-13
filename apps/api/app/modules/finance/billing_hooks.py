from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.admissions.models import Enrollment
from app.modules.finance.models import FinancialDocument, Installment
from app.modules.finance.transactions import FamilyCharge


def is_payment_requirement_satisfied(session: Session, enrollment_id: UUID) -> bool:
    from app.modules.finance.settlement import paid

    en = session.get(Enrollment, enrollment_id)
    if not en:
        return False
    if en.funding in ("free", "sponsored", "institution"):
        return True
    invoices = list(
        session.scalars(
            select(FinancialDocument)
            .join(FamilyCharge, FamilyCharge.document_id == FinancialDocument.id)
            .where(
                FamilyCharge.enrollment_id == enrollment_id,
                ~FinancialDocument.status.in_(["draft", "void"]),
            )
        )
    )
    if not invoices:
        return False
    for d in invoices:
        terms = list(
            session.scalars(
                select(Installment)
                .where(Installment.document_id == d.id)
                .order_by(Installment.sequence)
            )
        )
        if terms:
            if any(
                paid(session, d, t.id) < t.amount
                for t in terms
                if t.sequence == 1 or t.due_date <= date.today()
            ):
                return False
        elif paid(session, d) < d.total:
            return False
    return True
