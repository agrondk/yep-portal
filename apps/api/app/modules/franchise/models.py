from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Agreement(Base):
    __tablename__ = "franchise_agreement"
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    franchisor_party_id: Mapped[UUID] = mapped_column(ForeignKey("party.id"))
    start_date: Mapped[date]
    end_date: Mapped[date | None]
    currency: Mapped[str]
    notes: Mapped[str]
    file_id: Mapped[UUID | None] = mapped_column(ForeignKey("file_object.id"))


class Rule(Base):
    __tablename__ = "franchise_fee_rule"
    id: Mapped[UUID] = uuid_pk()
    agreement_id: Mapped[UUID] = mapped_column(ForeignKey("franchise_agreement.id"), index=True)
    type: Mapped[str]
    basis_definition: Mapped[str]
    basis: Mapped[str]
    rate_or_amount: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    period: Mapped[str]
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]


class Report(Base):
    __tablename__ = "franchise_report"
    __table_args__ = (UniqueConstraint("agreement_id", "period_start", "period_end", "version"),)
    id: Mapped[UUID] = uuid_pk()
    agreement_id: Mapped[UUID] = mapped_column(ForeignKey("franchise_agreement.id"), index=True)
    period_start: Mapped[date]
    period_end: Mapped[date]
    version: Mapped[int]
    status: Mapped[str]
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    generated_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_id: Mapped[UUID | None] = mapped_column(ForeignKey("file_object.id"))


class Calculation(Base):
    __tablename__ = "franchise_fee_calculation"
    __table_args__ = (UniqueConstraint("report_id", "rule_id"),)
    id: Mapped[UUID] = uuid_pk()
    report_id: Mapped[UUID] = mapped_column(ForeignKey("franchise_report.id"), index=True)
    rule_id: Mapped[UUID] = mapped_column(ForeignKey("franchise_fee_rule.id"))
    basis_value: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    amount: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    financial_document_id: Mapped[UUID | None] = mapped_column(ForeignKey("financial_document.id"))
