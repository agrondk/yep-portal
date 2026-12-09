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


class LearningObjective(Base):
    __tablename__ = "learning_objective"
    __table_args__ = (UniqueConstraint("program_id", "code"),)
    id: Mapped[UUID] = uuid_pk()
    program_id: Mapped[UUID] = mapped_column(ForeignKey("program.id"))
    code: Mapped[str]
    text_sq: Mapped[str]
    text_en: Mapped[str]


class PlanObjective(Base):
    __tablename__ = "lesson_plan_objective"
    plan_id: Mapped[UUID] = mapped_column(ForeignKey("lesson_plan.id"), primary_key=True)
    objective_id: Mapped[UUID] = mapped_column(
        ForeignKey("learning_objective.id"), primary_key=True
    )


class LearnerEntry:
    id: Mapped[UUID] = uuid_pk()
    child_id: Mapped[UUID] = mapped_column(ForeignKey("child.id"), index=True)
    cohort_id: Mapped[UUID] = mapped_column(ForeignKey("cohort.id"), index=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ProgressRecord(LearnerEntry, Base):
    __tablename__ = "progress_record"
    __table_args__ = (
        CheckConstraint(
            "level in ('not_started','developing','achieved','exceeded')", name="valid_level"
        ),
    )
    objective_id: Mapped[UUID] = mapped_column(ForeignKey("learning_objective.id"))
    session_id: Mapped[UUID | None] = mapped_column(ForeignKey("session.id"))
    level: Mapped[str]
    note: Mapped[str | None]


class StaffNote(LearnerEntry, Base):
    __tablename__ = "staff_note"
    text: Mapped[str]


class Feedback(LearnerEntry, Base):
    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint("status in ('draft','published','withdrawn')", name="valid_status"),
    )
    text_sq: Mapped[str]
    text_en: Mapped[str]
    status: Mapped[str]
    published_by: Mapped[UUID | None] = mapped_column(ForeignKey("user_account.id"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FollowUp(LearnerEntry, Base):
    __tablename__ = "follow_up_flag"
    __table_args__ = (CheckConstraint("status in ('open','resolved')", name="valid_status"),)
    reason: Mapped[str]
    assigned_to: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    status: Mapped[str]


class Project(LearnerEntry, Base):
    __tablename__ = "project"
    __table_args__ = (
        CheckConstraint("visibility in ('staff','guardian')", name="valid_visibility"),
    )
    title: Mapped[str]
    description: Mapped[str]
    visibility: Mapped[str]
    revoke_reason: Mapped[str | None]


class CompletionRule(Base):
    __tablename__ = "completion_rule"
    __table_args__ = (
        CheckConstraint("min_attendance_pct between 0 and 100", name="attendance_range"),
    )
    offering_id: Mapped[UUID] = mapped_column(ForeignKey("offering.id"), primary_key=True)
    min_attendance_pct: Mapped[int]
    wording_sq: Mapped[str]
    wording_en: Mapped[str]


class RequiredObjective(Base):
    __tablename__ = "completion_rule_objective"
    offering_id: Mapped[UUID] = mapped_column(
        ForeignKey("completion_rule.offering_id"), primary_key=True
    )
    objective_id: Mapped[UUID] = mapped_column(
        ForeignKey("learning_objective.id"), primary_key=True
    )


class Certificate(Base):
    __tablename__ = "certificate"
    id: Mapped[UUID] = uuid_pk()
    enrollment_id: Mapped[UUID] = mapped_column(ForeignKey("enrollment.id"), unique=True)
    child_id: Mapped[UUID] = mapped_column(ForeignKey("child.id"), index=True)
    offering_id: Mapped[UUID] = mapped_column(ForeignKey("offering.id"), index=True)
    certificate_no: Mapped[str] = mapped_column(unique=True)
    verification_code: Mapped[str] = mapped_column(unique=True)
    learner_name: Mapped[str]
    initials: Mapped[str]
    program_sq: Mapped[str]
    program_en: Mapped[str]
    wording_sq: Mapped[str]
    wording_en: Mapped[str]
    issued_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None]
