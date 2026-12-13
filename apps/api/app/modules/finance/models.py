from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class CashAccount(Base):
    __tablename__ = "cash_account"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        CheckConstraint("type IN ('cash','bank')", name="valid_account_type"),
    )
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    name: Mapped[str] = mapped_column(String(150))
    type: Mapped[str]
    iban: Mapped[str | None] = mapped_column(String(34))
    currency: Mapped[str] = mapped_column(String(3), default="EUR")
    opening_balance: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    opening_date: Mapped[date]
    active: Mapped[bool] = mapped_column(default=True)


class Party(Base):
    __tablename__ = "party"
    __table_args__ = (UniqueConstraint("organization_id", "type", "ref_id"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    type: Mapped[str]
    ref_id: Mapped[UUID | None]
    display_name: Mapped[str] = mapped_column(String(180))
    billing_email: Mapped[str | None]
    tax_no: Mapped[str | None]


class FinancialDocument(Base):
    __tablename__ = "financial_document"
    __table_args__ = (
        UniqueConstraint("type", "year", "number"),
        CheckConstraint("total >= 0", name="nonnegative_total"),
        CheckConstraint("due_date >= issue_date", name="ordered_dates"),
        CheckConstraint(
            "(status = 'draft' AND number IS NULL) OR (status <> 'draft' AND number IS NOT NULL)",
            name="posted_number",
        ),
    )
    id: Mapped[UUID] = uuid_pk()
    party_id: Mapped[UUID] = mapped_column(ForeignKey("party.id"), index=True)
    type: Mapped[str]
    number: Mapped[str | None]
    year: Mapped[int]
    issue_date: Mapped[date]
    due_date: Mapped[date]
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str]
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    notes: Mapped[str | None]
    source_type: Mapped[str | None]
    source_id: Mapped[UUID | None]
    voided_by_document_id: Mapped[UUID | None] = mapped_column(ForeignKey("financial_document.id"))
    party_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    issued_by: Mapped[UUID | None] = mapped_column(ForeignKey("user_account.id"))


class DocumentLine(Base):
    __tablename__ = "document_line"
    __table_args__ = (
        UniqueConstraint("document_id", "position"),
        CheckConstraint(
            "quantity > 0 AND unit_price >= 0 AND discount_amount >= 0 "
            "AND tax_rate >= 0 AND tax_amount >= 0 AND line_total >= 0",
            name="valid_amounts",
        ),
    )
    id: Mapped[UUID] = uuid_pk()
    document_id: Mapped[UUID] = mapped_column(ForeignKey("financial_document.id"), index=True)
    position: Mapped[int]
    description: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    discount_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    tax_rate: Mapped[Decimal] = mapped_column(Numeric(6, 3))
    tax_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    account_category: Mapped[str]
    location_id: Mapped[UUID | None] = mapped_column(ForeignKey("location.id"))
    program_id: Mapped[UUID | None] = mapped_column(ForeignKey("program.id"))
    partner_id: Mapped[UUID | None] = mapped_column(ForeignKey("partner.id"))
    initiative_id: Mapped[UUID | None]
    cohort_id: Mapped[UUID | None] = mapped_column(ForeignKey("cohort.id"))
    enrollment_id: Mapped[UUID | None] = mapped_column(ForeignKey("enrollment.id"))
    session_ids: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID(as_uuid=True)), default=list)
    price_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Installment(Base):
    __tablename__ = "installment"
    __table_args__ = (
        UniqueConstraint("document_id", "sequence"),
        CheckConstraint("amount > 0", name="positive_amount"),
    )
    id: Mapped[UUID] = uuid_pk()
    document_id: Mapped[UUID] = mapped_column(ForeignKey("financial_document.id"), index=True)
    due_date: Mapped[date]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    sequence: Mapped[int]


class NumberingSequence(Base):
    __tablename__ = "numbering_sequence"
    doc_type: Mapped[str] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(primary_key=True)
    prefix: Mapped[str]
    next_value: Mapped[int]
