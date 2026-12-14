from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Category(Base):
    __tablename__ = "expense_category"
    __table_args__ = (UniqueConstraint("name_en"),)
    id: Mapped[UUID] = uuid_pk()
    name_en: Mapped[str]
    name_sq: Mapped[str]
    kind: Mapped[str]
    active: Mapped[bool] = mapped_column(default=True)
    parent_id: Mapped[UUID | None] = mapped_column(ForeignKey("expense_category.id"))


class Bill(Base):
    __tablename__ = "expense_workflow"
    __table_args__ = (UniqueConstraint("document_id"),)
    id: Mapped[UUID] = uuid_pk()
    document_id: Mapped[UUID] = mapped_column(ForeignKey("financial_document.id"))
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    status: Mapped[str]
    attachment_id: Mapped[UUID | None] = mapped_column(ForeignKey("file_object.id"))
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Policy(Base):
    __tablename__ = "approval_policy"
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    min_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    max_amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    approver_role: Mapped[str]
    allow_self_approval: Mapped[bool]
    delegate_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("user_account.id"))


class Decision(Base):
    __tablename__ = "approval_record"
    id: Mapped[UUID] = uuid_pk()
    document_id: Mapped[UUID] = mapped_column(ForeignKey("financial_document.id"))
    approver_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    decision: Mapped[str]
    reason: Mapped[str]
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Template(Base):
    __tablename__ = "recurring_bill_template"
    id: Mapped[UUID] = uuid_pk()
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    supplier_party_id: Mapped[UUID] = mapped_column(ForeignKey("party.id"))
    category_id: Mapped[UUID] = mapped_column(ForeignKey("expense_category.id"))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    frequency: Mapped[str]
    next_run_date: Mapped[date]
    day_of_month: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)


class Run(Base):
    __tablename__ = "recurring_bill_run"
    __table_args__ = (UniqueConstraint("template_id", "period"),)
    id: Mapped[UUID] = uuid_pk()
    template_id: Mapped[UUID] = mapped_column(ForeignKey("recurring_bill_template.id"))
    period: Mapped[date]
    document_id: Mapped[UUID] = mapped_column(ForeignKey("financial_document.id"))


class Budget(Base):
    __tablename__ = "budget"
    __table_args__ = (UniqueConstraint("organization_id", "dimension"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    dimension: Mapped[str]
    year: Mapped[int]
    month: Mapped[int | None]
    category_id: Mapped[UUID] = mapped_column(ForeignKey("expense_category.id"))
    location_id: Mapped[UUID | None] = mapped_column(ForeignKey("location.id"))
    program_id: Mapped[UUID | None] = mapped_column(ForeignKey("program.id"))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
