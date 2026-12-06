from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk

STATUSES = "('present','absent','late','excused')"


class LessonPlan(Base):
    __tablename__ = "lesson_plan"
    __table_args__ = (UniqueConstraint("program_id", "sequence"),)
    id: Mapped[UUID] = uuid_pk()
    program_id: Mapped[UUID] = mapped_column(ForeignKey("program.id"))
    sequence: Mapped[int]
    title_sq: Mapped[str]
    title_en: Mapped[str]
    model_name: Mapped[str | None]
    principles: Mapped[str | None]


class SessionDelivery(Base):
    __tablename__ = "session_delivery"
    id: Mapped[UUID] = uuid_pk()
    session_id: Mapped[UUID] = mapped_column(ForeignKey("session.id"), unique=True)
    delivered_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    lesson_plan_id: Mapped[UUID | None] = mapped_column(ForeignKey("lesson_plan.id"))
    topic: Mapped[str]
    activities: Mapped[str]
    extra_activity: Mapped[str | None]
    observations: Mapped[str | None]
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Attendance(Base):
    __tablename__ = "attendance"
    __table_args__ = (
        UniqueConstraint("session_id", "child_id"),
        CheckConstraint(f"status in {STATUSES}", name="valid_status"),
    )
    id: Mapped[UUID] = uuid_pk()
    session_id: Mapped[UUID] = mapped_column(ForeignKey("session.id"))
    child_id: Mapped[UUID] = mapped_column(ForeignKey("child.id"), index=True)
    status: Mapped[str]
    recorded_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AttendanceCorrection(Base):
    __tablename__ = "attendance_correction"
    __table_args__ = (
        CheckConstraint(
            f"old_status in {STATUSES} AND new_status in {STATUSES}", name="valid_status"
        ),
        CheckConstraint("length(trim(reason)) > 0", name="reason_required"),
    )
    id: Mapped[UUID] = uuid_pk()
    attendance_id: Mapped[UUID] = mapped_column(ForeignKey("attendance.id"), index=True)
    old_status: Mapped[str]
    new_status: Mapped[str]
    reason: Mapped[str]
    corrected_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    corrected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
