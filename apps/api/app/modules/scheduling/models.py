from datetime import date, datetime, time
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import TimestampMixin, uuid_pk


class Cohort(Base, TimestampMixin):
    __tablename__ = "cohort"
    __table_args__ = (
        UniqueConstraint("offering_id", "code"),
        CheckConstraint("capacity > 0", name="positive_capacity"),
        CheckConstraint(
            "status in ('planned','running','finished','cancelled')", name="valid_status"
        ),
    )
    id: Mapped[UUID] = uuid_pk()
    offering_id: Mapped[UUID] = mapped_column(ForeignKey("offering.id"), index=True)
    code: Mapped[str] = mapped_column(String(80))
    location_id: Mapped[UUID] = mapped_column(ForeignKey("location.id"), index=True)
    room_id: Mapped[UUID | None] = mapped_column(ForeignKey("room.id"))
    partner_id: Mapped[UUID | None]
    capacity: Mapped[int]
    equipment_notes: Mapped[str | None]
    status: Mapped[str]


class CohortInstructor(Base, TimestampMixin):
    __tablename__ = "cohort_instructor"
    __table_args__ = (
        CheckConstraint("role in ('lead','assistant')", name="valid_role"),
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="valid_period"),
    )
    id: Mapped[UUID] = uuid_pk()
    cohort_id: Mapped[UUID] = mapped_column(ForeignKey("cohort.id"), index=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"), index=True)
    role_assignment_id: Mapped[UUID] = mapped_column(ForeignKey("role_assignment.id"), unique=True)
    role: Mapped[str]
    valid_from: Mapped[date]
    valid_to: Mapped[date | None]
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CohortEnrollment(Base, TimestampMixin):
    __tablename__ = "cohort_enrollment"
    __table_args__ = (
        Index(
            "uq_cohort_enrollment_current",
            "enrollment_id",
            unique=True,
            postgresql_where=text("left_on IS NULL"),
        ),
        CheckConstraint("left_on IS NULL OR left_on >= joined_on", name="valid_period"),
    )
    id: Mapped[UUID] = uuid_pk()
    cohort_id: Mapped[UUID] = mapped_column(ForeignKey("cohort.id"), index=True)
    enrollment_id: Mapped[UUID] = mapped_column(ForeignKey("enrollment.id"), index=True)
    joined_on: Mapped[date]
    left_on: Mapped[date | None]


class ClassSession(Base):
    """Canonical scheduling record shared with attendance; not a learner attendance mark."""

    __tablename__ = "session"
    __table_args__ = (
        UniqueConstraint("cohort_id", "start_at"),
        UniqueConstraint("generated_from_rule_id", "occurrence_date"),
        CheckConstraint("end_at > start_at", name="positive_duration"),
        CheckConstraint(
            "status in ('scheduled','delivered','cancelled','moved')", name="valid_status"
        ),
    )
    id: Mapped[UUID] = uuid_pk()
    cohort_id: Mapped[UUID] = mapped_column(ForeignKey("cohort.id"), index=True)
    session_date: Mapped[date] = mapped_column("date", index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    room_id: Mapped[UUID | None] = mapped_column(ForeignKey("room.id"))
    status: Mapped[str]
    cancel_reason: Mapped[str | None]
    replaces_session_id: Mapped[UUID | None] = mapped_column(ForeignKey("session.id"), unique=True)
    generated_from_rule_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("recurrence_rule.id"), index=True
    )
    occurrence_date: Mapped[date | None]


class RecurrenceRule(Base):
    __tablename__ = "recurrence_rule"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday"),
        CheckConstraint("start_time < end_time AND valid_from <= valid_to", name="valid_period"),
    )
    id: Mapped[UUID] = uuid_pk()
    cohort_id: Mapped[UUID] = mapped_column(ForeignKey("cohort.id"), index=True)
    weekday: Mapped[int]
    start_time: Mapped[time]
    end_time: Mapped[time]
    timezone: Mapped[str]
    valid_from: Mapped[date]
    valid_to: Mapped[date]


class Holiday(Base):
    __tablename__ = "holiday"
    id: Mapped[UUID] = uuid_pk()
    day: Mapped[date] = mapped_column("date", index=True)
    name_sq: Mapped[str]
    name_en: Mapped[str]
    location_id: Mapped[UUID | None] = mapped_column(ForeignKey("location.id"))
    partner_id: Mapped[UUID | None]


class GenerationWindow(Base):
    """Materialized date ranges; editing a rule must not generate outside these ranges."""

    __tablename__ = "schedule_generation_window"
    id: Mapped[UUID] = uuid_pk()
    cohort_id: Mapped[UUID] = mapped_column(ForeignKey("cohort.id"), index=True)
    first: Mapped[date]
    last: Mapped[date]
