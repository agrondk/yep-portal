from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Select, and_, func, or_, select, text
from sqlalchemy.orm import Session, aliased
from sqlalchemy.sql.elements import ColumnElement

from app.core import audit
from app.core.authorization import PermissionContext, require_permission
from app.core.config import get_settings
from app.core.errors import AppError
from app.modules.admissions.models import Child, Enrollment
from app.modules.admissions.router import Family, family_for, scoped_child
from app.modules.catalog.models import Offering
from app.modules.core.models import Role, ScopeType
from app.modules.learning import schemas as s
from app.modules.learning.models import (
    Attendance,
    AttendanceCorrection,
    LessonPlan,
    SessionDelivery,
)
from app.modules.learning.permissions import CORRECT, RECORD
from app.modules.scheduling import router as scheduling
from app.modules.scheduling.models import ClassSession, Cohort, CohortEnrollment, CohortInstructor
from app.modules.scheduling.router import Db, Manager, write

router = APIRouter(tags=["learning"])
Instructor = Annotated[PermissionContext, Depends(require_permission(RECORD))]
Staff = Annotated[PermissionContext, Depends(require_permission(CORRECT))]


def missing() -> AppError:
    return AppError("LEARNING_NOT_FOUND", "Learning record not found.", 404)


def reject(message: str) -> AppError:
    return AppError("LEARNING_CONFLICT", message, 409)


def event(
    db: Session,
    ctx: PermissionContext,
    request: Request,
    row: ClassSession,
    action: str,
    entity: UUID,
    child_id: UUID | None = None,
) -> None:
    audit.record(
        db,
        audit.AuditInput(
            action=action,
            entity_type=action.split(".")[0],
            entity_id=entity,
            actor_id=ctx.auth.user.id,
            scope_refs={"cohort": str(row.cohort_id)},
            subject_refs={"session": str(row.id), **({"child": str(child_id)} if child_id else {})},
            correlation_id=UUID(request.state.request_id),
        ),
    )


def teaching(ctx: PermissionContext) -> Select[ClassSession]:
    ids = [
        a.id
        for a in ctx.assignments
        if a.role == Role.INSTRUCTOR and a.scope_type == ScopeType.COHORT
    ]
    today = datetime.now(ZoneInfo(get_settings().organization_timezone)).date()
    return select(ClassSession).where(
        select(CohortInstructor.id)
        .where(
            CohortInstructor.role_assignment_id.in_(ids),
            CohortInstructor.user_id == ctx.auth.user.id,
            CohortInstructor.cohort_id == ClassSession.cohort_id,
            CohortInstructor.removed_at.is_(None),
            CohortInstructor.valid_from <= today,
            CohortInstructor.valid_from <= ClassSession.session_date,
            or_(
                CohortInstructor.valid_to.is_(None),
                and_(
                    CohortInstructor.valid_to >= today,
                    CohortInstructor.valid_to >= ClassSession.session_date,
                ),
            ),
        )
        .exists()
    )


def assigned(
    db: Session, ctx: PermissionContext, key: UUID, write_access: bool = False
) -> ClassSession:
    query = teaching(ctx).where(ClassSession.id == key)
    if write_access:
        query = query.with_for_update()
    row = db.scalar(query)
    if not row:
        raise missing()
    if write_access and (
        row.status not in {"scheduled", "delivered"} or row.start_at > datetime.now(UTC)
    ):
        raise reject(
            "Recording is only available for a class that has started and was not cancelled or moved."
        )
    return row


@router.post(
    "/cohorts/{key}/sessions", dependencies=write, status_code=201, response_model=s.SessionView
)
def schedule_once(
    key: UUID, body: s.SessionInput, request: Request, context: Manager, db: Db
) -> ClassSession:
    # Serialize one-off inserts so simultaneous cross-cohort bookings cannot miss one another.
    db.execute(text("SELECT pg_advisory_xact_lock(74103, 1)"))
    cohort = scheduling.get(db, context, key, manage=True)
    scheduling.editable(cohort)
    local = ZoneInfo(get_settings().organization_timezone)
    day = body.start_at.astimezone(local).date()
    offering = db.get_one(Offering, cohort.offering_id)
    if (
        not offering.start_date <= day <= offering.end_date
        or body.end_at.astimezone(local).date() != day
    ):
        raise reject("Choose a single local day within the offering dates.")
    if db.scalar(
        select(ClassSession.id).where(
            ClassSession.cohort_id == key, ClassSession.start_at == body.start_at
        )
    ):
        raise reject("This cohort already has a session at this start time.")

    def instructors(cohort_id: UUID) -> Select[UUID]:
        return select(CohortInstructor.user_id).where(
            CohortInstructor.cohort_id == cohort_id,
            CohortInstructor.removed_at.is_(None),
            CohortInstructor.valid_from <= day,
            or_(CohortInstructor.valid_to.is_(None), CohortInstructor.valid_to >= day),
        )

    peer = aliased(CohortInstructor)
    shared = (
        select(peer.id)
        .where(
            peer.cohort_id == ClassSession.cohort_id,
            peer.removed_at.is_(None),
            peer.valid_from <= day,
            or_(peer.valid_to.is_(None), peer.valid_to >= day),
            peer.user_id.in_(instructors(key)),
        )
        .exists()
    )
    conflicts = [ClassSession.cohort_id == key, shared]
    if cohort.room_id:
        conflicts.append(ClassSession.room_id == cohort.room_id)
    if db.scalar(
        select(ClassSession.id)
        .where(
            ClassSession.status.in_(["scheduled", "delivered"]),
            ClassSession.start_at < body.end_at,
            ClassSession.end_at > body.start_at,
            or_(*conflicts),
        )
        .limit(1)
    ):
        raise reject("The cohort, room or an assigned instructor is already booked.")
    row = ClassSession(
        cohort_id=key,
        session_date=day,
        start_at=body.start_at,
        end_at=body.end_at,
        room_id=cohort.room_id,
        status="scheduled",
    )
    db.add(row)
    db.flush()
    event(db, context, request, row, "session.created", row.id)
    db.commit()
    return row


@router.get("/my/sessions/today", response_model=list[s.SessionView])
def today(context: Instructor, db: Db) -> list[ClassSession]:
    day = datetime.now(ZoneInfo(get_settings().organization_timezone)).date()
    return list(
        db.scalars(
            teaching(context)
            .where(
                ClassSession.session_date == day,
                ClassSession.status.in_(["scheduled", "delivered"]),
            )
            .order_by(ClassSession.start_at)
        )
    )


def effective_status() -> ColumnElement[str]:
    latest = (
        select(AttendanceCorrection.new_status)
        .where(AttendanceCorrection.attendance_id == Attendance.id)
        .order_by(AttendanceCorrection.corrected_at.desc(), AttendanceCorrection.id.desc())
        .limit(1)
        .correlate(Attendance)
        .scalar_subquery()
    )
    return func.coalesce(latest, Attendance.status)


def roster_rows(db: Session, row: ClassSession) -> list[s.RosterItem]:
    query = (
        select(Child.id, Child.first_name, Child.last_name, Attendance.id, effective_status())
        .select_from(CohortEnrollment)
        .join(Enrollment)
        .join(Child)
        .outerjoin(
            Attendance, and_(Attendance.session_id == row.id, Attendance.child_id == Child.id)
        )
        .where(
            CohortEnrollment.cohort_id == row.cohort_id,
            CohortEnrollment.joined_on <= row.session_date,
            or_(CohortEnrollment.left_on.is_(None), CohortEnrollment.left_on > row.session_date),
        )
        .distinct()
        .order_by(Child.last_name, Child.first_name, Child.id)
    )
    return [
        s.RosterItem(
            child_id=child, first_name=first, last_name=last, attendance_id=mark, status=status
        )
        for child, first, last, mark, status in db.execute(query)
    ]


@router.get("/sessions/{key}/roster")
def roster(key: UUID, context: Instructor, db: Db) -> list[s.RosterItem]:
    return roster_rows(db, assigned(db, context, key))


def revise(
    db: Session,
    ctx: PermissionContext,
    request: Request,
    row: ClassSession,
    mark: Attendance,
    old: str,
    status: str,
    reason: str,
) -> AttendanceCorrection:
    change = AttendanceCorrection(
        attendance_id=mark.id,
        old_status=old,
        new_status=status,
        corrected_by=ctx.auth.user.id,
        corrected_at=datetime.now(UTC),
        reason=reason,
    )
    db.add(change)
    db.flush()
    event(db, ctx, request, row, "attendance.corrected", change.id, mark.child_id)
    return change


@router.put("/sessions/{key}/attendance", dependencies=write)
def record(
    key: UUID, body: s.Bulk, request: Request, context: Instructor, db: Db
) -> list[s.RosterItem]:
    row = assigned(db, context, key, True)
    children = {r.child_id for r in roster_rows(db, row)}
    if any(m.child_id not in children for m in body.marks):
        raise missing()
    now = datetime.now(UTC)
    locked = now >= row.end_at + timedelta(hours=get_settings().attendance_lock_hours)
    current = {
        m.child_id: (m, status)
        for m, status in db.execute(
            select(Attendance, effective_status()).where(Attendance.session_id == key)
        )
    }
    # Validate the entire batch before writing; exact retries are safe after lock.
    if locked and any(
        m.child_id in current and current[m.child_id][1] != m.status for m in body.marks
    ):
        raise reject("Attendance is locked. Ask scoped staff to record a correction.")
    for item in body.marks:
        previous = current.get(item.child_id)
        if previous is None:
            mark = Attendance(
                session_id=key,
                child_id=item.child_id,
                status=item.status,
                recorded_by=context.auth.user.id,
                recorded_at=now,
            )
            db.add(mark)
            db.flush()
            event(db, context, request, row, "attendance.recorded", mark.id, item.child_id)
        elif previous[1] != item.status:
            revise(
                db,
                context,
                request,
                row,
                previous[0],
                previous[1],
                item.status,
                "Instructor revision during open recording period",
            )
    db.commit()
    return roster_rows(db, row)


def staff_sessions(ctx: PermissionContext) -> Select[ClassSession]:
    return select(ClassSession).where(
        ClassSession.cohort_id.in_(
            scheduling.cohorts(ctx, True).with_only_columns(Cohort.id, maintain_column_froms=True)
        )
    )


@router.post(
    "/attendance/corrections", dependencies=write, response_model=s.CorrectionView, status_code=201
)
def correct(body: s.Correction, request: Request, context: Staff, db: Db) -> AttendanceCorrection:
    session_id = (
        select(Attendance.session_id).where(Attendance.id == body.attendance_id).scalar_subquery()
    )
    row = db.scalar(staff_sessions(context).where(ClassSession.id == session_id).with_for_update())
    if not row:
        raise missing()
    mark = db.get_one(Attendance, body.attendance_id)
    old = db.scalar(
        select(effective_status()).select_from(Attendance).where(Attendance.id == mark.id)
    )
    if (
        row.status not in {"scheduled", "delivered"}
        or old != body.old_status
        or body.new_status == old
    ):
        raise reject("Invalid correction or the mark has changed. Refresh before retrying.")
    change = revise(db, context, request, row, mark, body.old_status, body.new_status, body.reason)
    db.commit()
    return change


@router.get("/attendance/corrections", response_model=list[s.CorrectionView])
def corrections(
    context: Staff, db: Db, session_id: UUID | None = None
) -> list[AttendanceCorrection]:
    query = (
        select(AttendanceCorrection)
        .join(Attendance)
        .where(
            Attendance.session_id.in_(staff_sessions(context).with_only_columns(ClassSession.id))
        )
    )
    if session_id:
        query = query.where(Attendance.session_id == session_id)
    return list(
        db.scalars(
            query.order_by(AttendanceCorrection.corrected_at.desc(), AttendanceCorrection.id)
        )
    )


@router.put("/sessions/{key}/delivery", dependencies=write, response_model=s.DeliveryView)
def deliver(
    key: UUID, body: s.Delivery, request: Request, context: Instructor, db: Db
) -> SessionDelivery:
    row = assigned(db, context, key, True)
    existing = db.scalar(select(SessionDelivery).where(SessionDelivery.session_id == key))
    if existing:
        if all(getattr(existing, k) == v for k, v in body.model_dump().items()):
            return existing
        raise reject("This session already has a final delivery record.")
    if body.lesson_plan_id:
        plan = db.get(LessonPlan, body.lesson_plan_id)
        course = db.get_one(Offering, db.get_one(Cohort, row.cohort_id).offering_id)
        if not plan or plan.program_id != course.program_id:
            raise missing()
    record = SessionDelivery(
        **body.model_dump(),
        session_id=key,
        delivered_by=context.auth.user.id,
        delivered_at=datetime.now(UTC),
    )
    db.add(record)
    row.status = "delivered"
    db.flush()
    event(db, context, request, row, "delivery.recorded", record.id)
    db.commit()
    return record


@router.get("/me/children/{key}/attendance")
def family_attendance(key: UUID, context: Family, db: Db) -> s.AttendanceSummary:
    scoped_child(db, family_for(db, context.auth.user.id).id, key)
    membership = (
        select(CohortEnrollment.id)
        .join(Enrollment)
        .where(
            Enrollment.child_id == key,
            CohortEnrollment.cohort_id == ClassSession.cohort_id,
            CohortEnrollment.joined_on <= ClassSession.session_date,
            or_(
                CohortEnrollment.left_on.is_(None),
                CohortEnrollment.left_on > ClassSession.session_date,
            ),
        )
        .exists()
    )
    entries = [
        s.FamilySession(
            session_id=row.id, cohort_id=row.cohort_id, session_date=row.session_date, status=status
        )
        for row, status in db.execute(
            select(ClassSession, effective_status())
            .outerjoin(
                Attendance,
                and_(Attendance.child_id == key, Attendance.session_id == ClassSession.id),
            )
            .where(ClassSession.status == "delivered", membership)
            .order_by(ClassSession.start_at.desc())
        )
    ]
    exclude = get_settings().attendance_exclude_excused
    denom = sum(not exclude or e.status != "excused" for e in entries)
    attended = sum(e.status in {"present", "late"} for e in entries)
    return s.AttendanceSummary(
        attended=attended,
        denominator=denom,
        percentage=round(100 * attended / denom, 2) if denom else None,
        excused_excluded=exclude,
        sessions=entries,
    )
