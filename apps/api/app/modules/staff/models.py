from datetime import date, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class StaffProfile(Base):
    __tablename__ = "staff_profile"
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    employment_type: Mapped[str]
    start_date: Mapped[date]
    end_date: Mapped[date | None]
    phone: Mapped[str | None]
    iban_enc: Mapped[bytes | None]
    contract_file_id: Mapped[UUID | None] = mapped_column(ForeignKey("file_object.id"))


class Qualification(Base):
    __tablename__ = "staff_program_qualification"
    staff_id: Mapped[UUID] = mapped_column(ForeignKey("staff_profile.id"), primary_key=True)
    program_id: Mapped[UUID] = mapped_column(ForeignKey("program.id"), primary_key=True)
    level: Mapped[str]
    certified_at: Mapped[date]


class Availability(Base):
    __tablename__ = "availability"
    __table_args__ = (
        CheckConstraint(
            "weekday BETWEEN 0 AND 6 AND start_time < end_time AND valid_from <= valid_to",
            name="valid_window",
        ),
    )
    id: Mapped[UUID] = uuid_pk()
    staff_id: Mapped[UUID] = mapped_column(ForeignKey("staff_profile.id"), index=True)
    weekday: Mapped[int]
    start_time: Mapped[time]
    end_time: Mapped[time]
    valid_from: Mapped[date]
    valid_to: Mapped[date]


class Unavailability(Base):
    __tablename__ = "unavailability"
    id: Mapped[UUID] = uuid_pk()
    staff_id: Mapped[UUID] = mapped_column(ForeignKey("staff_profile.id"), index=True)
    valid_from: Mapped[date]
    valid_to: Mapped[date]
    reason: Mapped[str]


class PayRate(Base):
    __tablename__ = "pay_rate"
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    staff_id: Mapped[UUID | None] = mapped_column(ForeignKey("staff_profile.id"))
    program_id: Mapped[UUID | None] = mapped_column(ForeignKey("program.id"))
    basis: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str]
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]


class PayStatement(Base):
    __tablename__ = "pay_statement"
    __table_args__ = (UniqueConstraint("staff_id", "period_month"),)
    id: Mapped[UUID] = uuid_pk()
    staff_id: Mapped[UUID] = mapped_column(ForeignKey("staff_profile.id"))
    period_month: Mapped[date]
    status: Mapped[str]
    currency: Mapped[str]
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    financial_document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("financial_document.id"), unique=True
    )
    payment_id: Mapped[UUID | None] = mapped_column(ForeignKey("payment.id"), unique=True)


class TimesheetEntry(Base):
    __tablename__ = "timesheet_entry"
    __table_args__ = (CheckConstraint("minutes > 0", name="positive_minutes"),)
    id: Mapped[UUID] = uuid_pk()
    staff_id: Mapped[UUID] = mapped_column(ForeignKey("staff_profile.id"), index=True)
    day: Mapped[date]
    type: Mapped[str]
    session_id: Mapped[UUID | None] = mapped_column(ForeignKey("session.id"), unique=True)
    program_id: Mapped[UUID | None] = mapped_column(ForeignKey("program.id"))
    minutes: Mapped[int]
    note: Mapped[str | None]
    status: Mapped[str]
