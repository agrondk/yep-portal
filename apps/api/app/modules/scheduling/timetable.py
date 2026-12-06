from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Request
from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session, aliased

from app.core import audit
from app.core.authorization import PermissionContext
from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.catalog.models import Offering, Room
from app.modules.core.models import Location, Role, ScopeType
from app.modules.scheduling.models import (
    ClassSession,
    Cohort,
    CohortInstructor,
    Holiday,
    RecurrenceRule,
)
from app.modules.scheduling.notifications import changed
from app.modules.scheduling.timetable_schemas import Generated

AUTO_CANCEL = "Removed by schedule regeneration"


def lock(db: Session) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(74103,1)"))


def conflict(message: str) -> AppError:
    return AppError("SCHEDULE_CONFLICT", message, 409)


def local_zone() -> ZoneInfo:
    return ZoneInfo(get_settings().organization_timezone)


def instant(day: date, clock: time, zone: ZoneInfo) -> datetime:
    wall = datetime.combine(day, clock)
    first = wall.replace(tzinfo=zone, fold=0)
    if first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != wall:
        raise conflict(f"Local time {wall} does not exist in {zone.key}.")
    # Take the first occurrence when daylight saving time ends.
    return first.astimezone(UTC)


def log(
    db: Session,
    ctx: PermissionContext,
    req: Request,
    action: str,
    entity: UUID,
    cohort: Cohort | None = None,
    reason: str | None = None,
) -> None:
    audit.record(
        db,
        audit.AuditInput(
            action=action,
            entity_type=action.split(".")[0],
            entity_id=entity,
            actor_id=ctx.auth.user.id,
            scope_refs={"cohort": str(cohort.id), "location": str(cohort.location_id)}
            if cohort
            else {},
            correlation_id=UUID(req.state.request_id),
            reason=reason,
        ),
    )


def owner(db: Session, ctx: PermissionContext, c: Cohort) -> bool:
    dims = {
        ScopeType.COHORT: c.id,
        ScopeType.LOCATION: c.location_id,
        ScopeType.PARTNER: c.partner_id,
        ScopeType.PROGRAM: db.get_one(Offering, c.offering_id).program_id,
        ScopeType.ORGANIZATION: db.get_one(Location, c.location_id).organization_id,
    }
    return any(
        a.role == Role.OWNER_ADMIN
        and (
            (a.scope_type == ScopeType.ORGANIZATION and a.scope_id is None)
            or (a.scope_id is not None and dims.get(a.scope_type) == a.scope_id)
        )
        for a in ctx.assignments
    )


def validate_slot(
    db: Session,
    ctx: PermissionContext,
    req: Request,
    c: Cohort,
    start: datetime,
    end: datetime,
    room_id: UUID | None,
    reason: str | None,
    ignore: UUID | None = None,
) -> date:
    day = start.astimezone(local_zone()).date()
    offering = db.get_one(Offering, c.offering_id)
    if (
        not offering.start_date <= day <= offering.end_date
        or end.astimezone(local_zone()).date() != day
        or end <= start
    ):
        raise conflict("Session must fit in one local day within the offering dates.")
    if room_id:
        room = db.get(Room, room_id)
        if not room or room.location_id != c.location_id or room.capacity < c.capacity:
            raise conflict("Room must be at the cohort location and fit its capacity.")
    unique = select(ClassSession.id).where(
        ClassSession.cohort_id == c.id, ClassSession.start_at == start
    )
    if ignore:
        unique = unique.where(ClassSession.id != ignore)
    if db.scalar(unique):
        raise conflict("A session already has this cohort and start time.")
    own = select(CohortInstructor.user_id).where(
        CohortInstructor.cohort_id == c.id,
        CohortInstructor.removed_at.is_(None),
        CohortInstructor.valid_from <= day,
        or_(CohortInstructor.valid_to.is_(None), CohortInstructor.valid_to >= day),
    )
    peer = aliased(CohortInstructor)
    shared = (
        select(peer.id)
        .where(
            peer.cohort_id == ClassSession.cohort_id,
            peer.user_id.in_(own),
            peer.removed_at.is_(None),
            peer.valid_from <= ClassSession.session_date,
            or_(peer.valid_to.is_(None), peer.valid_to >= ClassSession.session_date),
        )
        .exists()
    )
    overlapping = select(ClassSession.id).where(
        ClassSession.status.in_(["scheduled", "delivered"]),
        ClassSession.start_at < end,
        ClassSession.end_at > start,
    )
    if ignore:
        overlapping = overlapping.where(ClassSession.id != ignore)
    if db.scalar(overlapping.where(ClassSession.cohort_id == c.id).limit(1)):
        raise conflict("This cohort has an overlapping session.")
    collisions = []
    if room_id and db.scalar(overlapping.where(ClassSession.room_id == room_id).limit(1)):
        collisions.append("room")
    if db.scalar(overlapping.where(shared).limit(1)):
        collisions.append("instructor")
    if collisions:
        if not reason or not owner(db, ctx, c):
            raise conflict(
                "Overlapping "
                + " and ".join(collisions)
                + " booking. A scoped owner override requires a reason."
            )
        log(db, ctx, req, "conflict.overridden", c.id, c, reason)
    return day


def check_assignment(
    db: Session, cohort: Cohort, user_id: UUID, first: date, last: date | None
) -> None:
    other = aliased(ClassSession)
    overlap = (
        select(ClassSession.id)
        .select_from(ClassSession)
        .join(
            other,
            and_(
                other.cohort_id != cohort.id,
                other.status == "scheduled",
                other.start_at < ClassSession.end_at,
                other.end_at > ClassSession.start_at,
            ),
        )
        .join(CohortInstructor, CohortInstructor.cohort_id == other.cohort_id)
        .where(
            ClassSession.cohort_id == cohort.id,
            ClassSession.status == "scheduled",
            ClassSession.session_date >= first,
            CohortInstructor.user_id == user_id,
            CohortInstructor.removed_at.is_(None),
            CohortInstructor.valid_from <= other.session_date,
            or_(
                CohortInstructor.valid_to.is_(None), CohortInstructor.valid_to >= other.session_date
            ),
        )
    )
    if last:
        overlap = overlap.where(ClassSession.session_date <= last)
    if db.scalar(overlap.limit(1)):
        raise conflict("Assigning this instructor would double-book an existing class.")


def regenerate(
    db: Session,
    ctx: PermissionContext,
    req: Request,
    c: Cohort,
    rule: RecurrenceRule,
    first: date,
    last: date,
    reason: str | None,
    *,
    editing: bool = False,
) -> Generated:
    result = Generated()
    zone = ZoneInfo(rule.timezone)
    now = datetime.now(UTC)
    existing = {
        row.occurrence_date: row
        for row in db.scalars(
            select(ClassSession)
            .where(
                ClassSession.generated_from_rule_id == rule.id,
                ClassSession.occurrence_date >= first,
                ClassSession.occurrence_date <= last,
            )
            .order_by(ClassSession.start_at)
            .with_for_update()
        )
    }
    holidays = set(
        db.scalars(
            select(Holiday.day).where(
                Holiday.day >= first - timedelta(days=1),
                Holiday.day <= last + timedelta(days=1),
                or_(Holiday.location_id.is_(None), Holiday.location_id == c.location_id),
                or_(Holiday.partner_id.is_(None), Holiday.partner_id == c.partner_id),
            )
        )
    )
    day = max(first, rule.valid_from)
    day += timedelta(days=(rule.weekday - day.weekday()) % 7)
    wanted = {}
    while day <= min(last, rule.valid_to):
        start, end = instant(day, rule.start_time, zone), instant(day, rule.end_time, zone)
        if start.astimezone(local_zone()).date() in holidays:
            result.holidays_skipped += 1
        elif not editing or start > now:
            wanted[day] = (start, end)
        day += timedelta(days=7)
    for occurrence, prior in existing.items():
        if prior.status == "scheduled" and prior.start_at > now and occurrence not in wanted:
            prior.status = "cancelled"
            prior.cancel_reason = AUTO_CANCEL
            changed(db, c, prior, "cancelled", prior.start_at, {prior.session_date})
            result.changed += 1
    db.flush()
    for occurrence, (start, end) in wanted.items():
        row = existing.get(occurrence)
        if row:
            if (
                row.start_at <= now
                or row.status in {"delivered", "moved"}
                or (row.status == "cancelled" and row.cancel_reason != AUTO_CANCEL)
            ):
                continue
            if (row.start_at, row.end_at, row.room_id, row.status) == (
                start,
                end,
                c.room_id,
                "scheduled",
            ):
                continue
        day = validate_slot(db, ctx, req, c, start, end, c.room_id, reason, row.id if row else None)
        if row:
            old, old_day = row.start_at, row.session_date
            row.start_at, row.end_at, row.session_date, row.room_id = start, end, day, c.room_id
            row.status, row.cancel_reason = "scheduled", None
            changed(db, c, row, "rescheduled", old, {old_day, day})
            result.changed += 1
        else:
            new_row = ClassSession(
                cohort_id=c.id,
                session_date=day,
                start_at=start,
                end_at=end,
                room_id=c.room_id,
                status="scheduled",
                generated_from_rule_id=rule.id,
                occurrence_date=occurrence,
            )
            db.add(new_row)
            db.flush()
            changed(db, c, new_row, "scheduled", start, {day})
            result.created += 1
        db.flush()
    return result
