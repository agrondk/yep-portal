from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Loan(Base):
    __tablename__ = "loan"
    __table_args__ = (
        UniqueConstraint("lender_party_id", "reference"),
        CheckConstraint("principal>0", name="positive_principal"),
    )
    id: Mapped[UUID] = uuid_pk()
    lender_party_id: Mapped[UUID] = mapped_column(ForeignKey("party.id"), index=True)
    reference: Mapped[str]
    principal: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str]
    disbursement_date: Mapped[date]
    interest_terms: Mapped[str]
    fees_terms: Mapped[str]
    frequency: Mapped[str]
    maturity_date: Mapped[date]


class Version(Base):
    __tablename__ = "loan_schedule_version"
    __table_args__ = (UniqueConstraint("loan_id", "version"),)
    id: Mapped[UUID] = uuid_pk()
    loan_id: Mapped[UUID] = mapped_column(ForeignKey("loan.id"), index=True)
    version: Mapped[int]
    effective_from: Mapped[date]
    source: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))


class Installment(Base):
    __tablename__ = "loan_installment"
    __table_args__ = (UniqueConstraint("version_id", "due_date"),)
    id: Mapped[UUID] = uuid_pk()
    version_id: Mapped[UUID] = mapped_column(ForeignKey("loan_schedule_version.id"), index=True)
    due_date: Mapped[date]
    principal_due: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    interest_due: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    fees_due: Mapped[Decimal] = mapped_column(Numeric(12, 2))


class Entry(Base):
    __tablename__ = "loan_transaction"
    __table_args__ = (CheckConstraint("amount>0", name="positive_amount"),)
    id: Mapped[UUID] = uuid_pk()
    loan_id: Mapped[UUID] = mapped_column(ForeignKey("loan.id"), index=True)
    type: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    date: Mapped[date]
    payment_id: Mapped[UUID] = mapped_column(ForeignKey("payment.id"), index=True)
    reverses_id: Mapped[UUID | None] = mapped_column(ForeignKey("loan_transaction.id"), unique=True)
