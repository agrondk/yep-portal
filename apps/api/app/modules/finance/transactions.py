"""Append-only money movements and their billing sources."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Payment(Base):
    __tablename__ = "payment"
    __table_args__ = (
        CheckConstraint("amount > 0 AND direction IN ('in','out')", name="valid_payment"),
    )
    id: Mapped[UUID] = uuid_pk()
    party_id: Mapped[UUID] = mapped_column(ForeignKey("party.id"), index=True)
    cash_account_id: Mapped[UUID] = mapped_column(ForeignKey("cash_account.id"))
    direction: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str]
    method: Mapped[str]
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reference: Mapped[str | None]
    recorded_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    provider_event_id: Mapped[str | None] = mapped_column(unique=True)
    reversed_by_payment_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("payment.id"), unique=True
    )
    original_payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment.id"))
    refund_document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("financial_document.id"), unique=True
    )


class PaymentAllocation(Base):
    __tablename__ = "payment_allocation"
    __table_args__ = (CheckConstraint("amount > 0", name="positive_allocation"),)
    id: Mapped[UUID] = uuid_pk()
    payment_id: Mapped[UUID] = mapped_column(ForeignKey("payment.id"), index=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("financial_document.id"), index=True)
    installment_id: Mapped[UUID | None] = mapped_column(ForeignKey("installment.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))


class LedgerRequest(Base):
    __tablename__ = "ledger_request"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"), primary_key=True)
    route: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    digest: Mapped[str]
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)


class BilledSession(Base):
    __tablename__ = "billed_session"
    session_id: Mapped[UUID] = mapped_column(ForeignKey("session.id"), primary_key=True)
    line_id: Mapped[UUID] = mapped_column(ForeignKey("document_line.id"))
    agreement_id: Mapped[UUID] = mapped_column(ForeignKey("agreement.id"), index=True)
    promotional: Mapped[bool]


class FeeSchedule(Base):
    __tablename__ = "fee_schedule"
    __table_args__ = (UniqueConstraint("offering_id", "valid_from"),)
    id: Mapped[UUID] = uuid_pk()
    offering_id: Mapped[UUID] = mapped_column(ForeignKey("offering.id"))
    fee_model: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    installments_plan: Mapped[list[dict[str, int]]] = mapped_column(JSONB)
    valid_from: Mapped[date]


class DiscountRule(Base):
    __tablename__ = "discount_rule"
    __table_args__ = (UniqueConstraint("organization_id", "code"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    code: Mapped[str]
    type: Mapped[str]
    value: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    applies_to: Mapped[UUID | None] = mapped_column(ForeignKey("offering.id"))
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]
    max_uses: Mapped[int | None]
    used: Mapped[int] = mapped_column(default=0)
    requires_approval: Mapped[bool]
    approved_by: Mapped[UUID | None] = mapped_column(ForeignKey("user_account.id"))


class TaxSetting(Base):
    __tablename__ = "tax_setting"
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    name: Mapped[str]
    rate: Mapped[Decimal] = mapped_column(Numeric(6, 3))
    active: Mapped[bool]
    confirmed_by_finance: Mapped[bool]


class FundingCommitment(Base):
    __tablename__ = "funding_commitment"
    id: Mapped[UUID] = uuid_pk()
    sponsor_party_id: Mapped[UUID] = mapped_column(ForeignKey("party.id"))
    initiative_id: Mapped[UUID | None]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    committed: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal(0))
    valid_from: Mapped[date]
    valid_to: Mapped[date]


class FundingReceipt(Base):
    __tablename__ = "funding_receipt"
    id: Mapped[UUID] = uuid_pk()
    commitment_id: Mapped[UUID] = mapped_column(ForeignKey("funding_commitment.id"))
    allocation_id: Mapped[UUID] = mapped_column(ForeignKey("payment_allocation.id"), unique=True)


class AccountTransfer(Base):
    __tablename__ = "account_transfer"
    id: Mapped[UUID] = uuid_pk()
    from_account_id: Mapped[UUID] = mapped_column(ForeignKey("cash_account.id"))
    to_account_id: Mapped[UUID] = mapped_column(ForeignKey("cash_account.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    day: Mapped[date]
    reference: Mapped[str]


class FamilyCharge(Base):
    __tablename__ = "family_charge"
    enrollment_id: Mapped[UUID] = mapped_column(ForeignKey("enrollment.id"), primary_key=True)
    period: Mapped[str] = mapped_column(primary_key=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("financial_document.id"), unique=True)
    commitment_id: Mapped[UUID | None] = mapped_column(ForeignKey("funding_commitment.id"))
