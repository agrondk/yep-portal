from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.outbox import enqueue
from app.modules.admissions.models import Child, Enrollment, Guardian
from app.modules.core.models import Role, RoleAssignment, ScopeType, User, UserStatus
from app.modules.scheduling.models import ClassSession, Cohort, CohortEnrollment


def changed(
    db: Session, c: Cohort, row: ClassSession, action: str, old: datetime, days: set[date]
) -> None:
    now = datetime.now(UTC)
    if not any(
        now <= t <= now + timedelta(days=get_settings().schedule_notice_days)
        for t in (old, row.start_at)
    ):
        return
    recipients: set[UUID] = set()
    for day in days:
        recipients.update(
            db.scalars(
                select(Guardian.user_id)
                .join(Child, Child.household_id == Guardian.household_id)
                .join(Enrollment, Enrollment.child_id == Child.id)
                .join(CohortEnrollment, CohortEnrollment.enrollment_id == Enrollment.id)
                .where(
                    CohortEnrollment.cohort_id == c.id,
                    CohortEnrollment.joined_on <= day,
                    or_(CohortEnrollment.left_on.is_(None), CohortEnrollment.left_on > day),
                )
            )
        )
    if c.partner_id:
        recipients.update(
            db.scalars(
                select(RoleAssignment.user_id).where(
                    RoleAssignment.role == Role.SCHOOL_COORDINATOR,
                    RoleAssignment.scope_type == ScopeType.PARTNER,
                    RoleAssignment.scope_id == c.partner_id,
                    RoleAssignment.revoked_at.is_(None),
                    RoleAssignment.valid_from <= date.today(),
                    or_(RoleAssignment.valid_to.is_(None), RoleAssignment.valid_to >= date.today()),
                )
            )
        )
    event_id = uuid4()
    for user in db.scalars(
        select(User).where(User.id.in_(recipients), User.status == UserStatus.ACTIVE)
    ):
        sq = user.locale == "sq"
        subject = "Ndryshim në orar" if sq else "Class schedule change"
        label = (
            {
                "moved": "Zhvendosur",
                "cancelled": "Anuluar",
                "replaced": "Zëvendësuar",
                "rescheduled": "Riplanifikuar",
                "scheduled": "Planifikuar",
            }.get(action, action)
            if sq
            else action.capitalize()
        )
        zone = ZoneInfo(get_settings().organization_timezone)
        before = old.astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")
        after = row.start_at.astimezone(zone).strftime("%Y-%m-%d %H:%M %Z")
        message = f"{c.code}: {label}. {before}" + (f" → {after}" if before != after else "")
        enqueue(
            db,
            template_key="schedule." + action,
            locale=user.locale,
            recipient_email=user.email,
            recipient_user_id=user.id,
            dedupe_key=f"schedule:{event_id}:{user.id}",
            payload={
                "subject": subject,
                "message": message,
                "session_id": str(row.id),
                "class": c.code,
                "previous_start": old.isoformat(),
                "start": row.start_at.isoformat(),
                "end": row.end_at.isoformat(),
                "status": row.status,
            },
        )
