from datetime import date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import false, or_, select, true
from sqlalchemy.sql.elements import ColumnElement

from app.core.authorization import PermissionContext, require_permission
from app.core.errors import AppError
from app.modules.admissions.models import Child, Enrollment, Guardian
from app.modules.catalog.models import Offering, Room
from app.modules.core.models import Location, Role, ScopeType
from app.modules.learning.models import Attendance
from app.modules.scheduling import timetable as t
from app.modules.scheduling import timetable_schemas as s
from app.modules.scheduling.models import (
    ClassSession,
    Cohort,
    CohortEnrollment,
    GenerationWindow,
    Holiday,
    RecurrenceRule,
)
from app.modules.scheduling.notifications import changed
from app.modules.scheduling.router import (
    Db,
    Manager,
    Reader,
    cohorts,
    editable,
    get,
    missing,
    staff_clause,
    write,
)

router = APIRouter(tags=["scheduling"])
Calendar = Annotated[PermissionContext, Depends(require_permission("scheduling.calendar.view"))]
From = Annotated[date, Query(alias="from")]
To = Annotated[date, Query(alias="to")]


class OfferingOption(s.Input):
    id: UUID
    slug: str
    location_id: UUID
    location_name: str


@router.get("/scheduling/offerings")
def offering_options(context: Manager, db: Db) -> list[OfferingOption]:
    query = (
        select(Offering, Location.name)
        .join(Location)
        .where(or_(false(), *(staff_clause(a, creating=True) for a in context.assignments)))
        .order_by(Offering.slug)
    )
    return [
        OfferingOption(id=o.id, slug=o.slug, location_id=o.location_id, location_name=name)
        for o, name in db.execute(query)
    ]


def window(start: date, end: date) -> None:
    if end < start or (end - start).days >= 366:
        raise AppError("INVALID_WINDOW", "Choose an inclusive window of up to 366 days.", 422)


def rule_bounds(db: Db, c: Cohort, body: s.RuleInput) -> None:
    offering = db.get_one(Offering, c.offering_id)
    if body.valid_from < offering.start_date or body.valid_to > offering.end_date:
        raise t.conflict("Rule dates must be within the offering.")


@router.get("/cohorts/{key}/rules", response_model=list[s.RuleView])
def rules(key: UUID, context: Reader, db: Db) -> list[RecurrenceRule]:
    get(db, context, key)
    return list(
        db.scalars(
            select(RecurrenceRule)
            .where(RecurrenceRule.cohort_id == key)
            .order_by(RecurrenceRule.weekday, RecurrenceRule.start_time)
        )
    )


@router.post("/cohorts/{key}/rules", dependencies=write, status_code=201, response_model=s.RuleView)
def add_rule(
    key: UUID, body: s.RuleInput, context: Manager, db: Db, request: Request
) -> RecurrenceRule:
    t.lock(db)
    c = get(db, context, key, manage=True)
    editable(c)
    rule_bounds(db, c, body)
    rule = RecurrenceRule(**body.model_dump(), cohort_id=key)
    db.add(rule)
    db.flush()
    t.log(db, context, request, "rule.created", rule.id, c)
    db.commit()
    return rule


@router.put("/cohorts/{key}/rules/{rule_id}", dependencies=write, response_model=s.RuleView)
def edit_rule(
    key: UUID, rule_id: UUID, body: s.RuleInput, context: Manager, db: Db, request: Request
) -> RecurrenceRule:
    t.lock(db)
    c = get(db, context, key, manage=True)
    editable(c)
    rule_bounds(db, c, body)
    rule = db.scalar(
        select(RecurrenceRule).where(RecurrenceRule.id == rule_id, RecurrenceRule.cohort_id == key)
    )
    if not rule:
        raise missing()
    for k, v in body.model_dump().items():
        setattr(rule, k, v)
    today = datetime.now(ZoneInfo(rule.timezone)).date()
    for coverage in db.scalars(
        select(GenerationWindow)
        .where(
            GenerationWindow.cohort_id == key, GenerationWindow.last >= today - timedelta(days=1)
        )
        .order_by(GenerationWindow.first)
    ):
        t.regenerate(
            db,
            context,
            request,
            c,
            rule,
            max(coverage.first, today - timedelta(days=1)),
            coverage.last,
            None,
            editing=True,
        )
    t.log(db, context, request, "rule.changed", rule.id, c)
    db.commit()
    return rule


@router.post("/cohorts/{key}/generate-sessions", dependencies=write)
def generate(
    key: UUID,
    start: From,
    end: To,
    context: Manager,
    db: Db,
    request: Request,
    body: s.Override | None = None,
) -> s.Generated:
    window(start, end)
    t.lock(db)
    c = get(db, context, key, manage=True)
    editable(c)
    result = s.Generated()
    for rule in db.scalars(
        select(RecurrenceRule).where(RecurrenceRule.cohort_id == key).order_by(RecurrenceRule.id)
    ):
        sub = t.regenerate(
            db, context, request, c, rule, start, end, body.override_reason if body else None
        )
        result.created += sub.created
        result.changed += sub.changed
        result.holidays_skipped += sub.holidays_skipped
    # Coalesce adjacent/overlapping requested windows under the scheduler lock.
    overlaps = list(
        db.scalars(
            select(GenerationWindow).where(
                GenerationWindow.cohort_id == key,
                GenerationWindow.first <= end + timedelta(days=1),
                GenerationWindow.last >= start - timedelta(days=1),
            )
        )
    )
    if overlaps:
        keep = overlaps[0]
        keep.first = min(start, *(w.first for w in overlaps))
        keep.last = max(end, *(w.last for w in overlaps))
        for redundant in overlaps[1:]:
            db.delete(redundant)
    else:
        db.add(GenerationWindow(cohort_id=key, first=start, last=end))
    t.log(db, context, request, "sessions.generated", key, c)
    db.commit()
    return result


@router.post(
    "/cohorts/{key}/sessions", dependencies=write, status_code=201, response_model=s.SessionView
)
def one_off(key: UUID, body: s.Booking, context: Manager, db: Db, request: Request) -> ClassSession:
    t.lock(db)
    c = get(db, context, key, manage=True)
    editable(c)
    room = body.room_id or c.room_id
    day = t.validate_slot(
        db, context, request, c, body.start_at, body.end_at, room, body.override_reason
    )
    row = ClassSession(
        cohort_id=key,
        start_at=body.start_at,
        end_at=body.end_at,
        session_date=day,
        status="scheduled",
        room_id=room,
    )
    db.add(row)
    db.flush()
    t.log(db, context, request, "session.created", row.id, c)
    changed(db, c, row, "scheduled", row.start_at, {day})
    db.commit()
    return row


def mutable(key: UUID, ctx: Manager, db: Db) -> tuple[ClassSession, Cohort]:
    t.lock(db)
    cid = db.scalar(select(ClassSession.cohort_id).where(ClassSession.id == key))
    if not cid:
        raise missing()
    c = get(db, ctx, cid, manage=True)
    editable(c)
    row = db.scalars(select(ClassSession).where(ClassSession.id == key).with_for_update()).one()
    if row.status == "delivered" or db.scalar(
        select(Attendance.id).where(Attendance.session_id == key).limit(1)
    ):
        raise t.conflict("A delivered session or a session with recorded attendance cannot change.")
    return row, c


@router.post("/sessions/{key}/cancel", dependencies=write, response_model=s.SessionView)
def cancel(key: UUID, body: s.Cancel, context: Manager, db: Db, request: Request) -> ClassSession:
    row, c = mutable(key, context, db)
    if row.status == "cancelled" and row.cancel_reason == body.reason:
        return row
    if row.status != "scheduled" or body.reason == t.AUTO_CANCEL:
        raise t.conflict("Only a scheduled session can be cancelled with an explicit reason.")
    row.status, row.cancel_reason = "cancelled", body.reason
    t.log(db, context, request, "session.cancelled", row.id, c, body.reason)
    changed(db, c, row, "cancelled", row.start_at, {row.session_date})
    db.commit()
    return row


def reschedule(
    key: UUID, body: s.Change, context: Manager, db: Db, request: Request, action: str
) -> ClassSession:
    row, c = mutable(key, context, db)
    room = body.room_id or row.room_id
    linked = db.scalar(select(ClassSession).where(ClassSession.replaces_session_id == row.id))
    expected = "moved" if action == "moved" else "cancelled"
    if linked:
        if (row.status, row.cancel_reason, linked.start_at, linked.end_at, linked.room_id) == (
            expected,
            body.reason,
            body.start_at,
            body.end_at,
            room,
        ):
            return linked
        raise t.conflict("Session already has a successor.")
    if (
        row.status not in ({"scheduled"} if action == "moved" else {"cancelled", "scheduled"})
        or body.start_at == row.start_at
        or body.reason == t.AUTO_CANCEL
    ):
        raise t.conflict("Choose a different start time for a scheduled or replaceable class.")
    day = t.validate_slot(
        db, context, request, c, body.start_at, body.end_at, room, body.override_reason, row.id
    )
    row.status, row.cancel_reason = expected, body.reason
    new = ClassSession(
        cohort_id=c.id,
        session_date=day,
        start_at=body.start_at,
        end_at=body.end_at,
        room_id=room,
        status="scheduled",
        replaces_session_id=row.id,
    )
    db.add(new)
    db.flush()
    t.log(db, context, request, "session." + action, new.id, c, body.reason)
    changed(db, c, new, action, row.start_at, {row.session_date, day})
    db.commit()
    return new


@router.post("/sessions/{key}/move", dependencies=write, response_model=s.SessionView)
def move(key: UUID, body: s.Change, context: Manager, db: Db, request: Request) -> ClassSession:
    return reschedule(key, body, context, db, request, "moved")


@router.post("/sessions/{key}/replace", dependencies=write, response_model=s.SessionView)
def replace(key: UUID, body: s.Change, context: Manager, db: Db, request: Request) -> ClassSession:
    return reschedule(key, body, context, db, request, "replaced")


def holiday_scope(ctx: PermissionContext, *, read: bool = False) -> ColumnElement[bool]:
    clauses: list[ColumnElement[bool]] = []
    if read:
        clauses.append((Holiday.location_id.is_(None)) & (Holiday.partner_id.is_(None)))
    for a in ctx.assignments:
        if a.role not in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}:
            continue
        if a.scope_type == ScopeType.ORGANIZATION:
            if not a.scope_id:
                return true()
            clauses.append(
                Holiday.location_id.in_(
                    select(Location.id).where(Location.organization_id == a.scope_id)
                )
            )
        if a.scope_id and a.scope_type == ScopeType.LOCATION:
            clauses.append(Holiday.location_id == a.scope_id)
        if a.scope_id and a.scope_type == ScopeType.PARTNER:
            clauses.append(Holiday.partner_id == a.scope_id)
    return or_(false(), *clauses)


def holiday_target(body: s.HolidayInput, ctx: PermissionContext, db: Db) -> None:
    loc = db.get(Location, body.location_id) if body.location_id else None
    if body.location_id and not loc:
        raise missing()
    if not any(
        a.role in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}
        and (
            (
                a.scope_type == ScopeType.ORGANIZATION
                and (a.scope_id is None or (loc and a.scope_id == loc.organization_id))
            )
            or (
                a.scope_id
                and (
                    (a.scope_type == ScopeType.LOCATION and a.scope_id == body.location_id)
                    or (a.scope_type == ScopeType.PARTNER and a.scope_id == body.partner_id)
                )
            )
        )
        for a in ctx.assignments
    ):
        raise missing()


@router.get("/holidays", response_model=list[s.HolidayView])
def holidays(context: Manager, db: Db, start: From, end: To) -> list[Holiday]:
    window(start, end)
    return list(
        db.scalars(
            select(Holiday)
            .where(holiday_scope(context, read=True), Holiday.day.between(start, end))
            .order_by(Holiday.day)
        )
    )


@router.post("/holidays", dependencies=write, status_code=201, response_model=s.HolidayView)
def holiday_new(body: s.HolidayInput, context: Manager, db: Db, request: Request) -> Holiday:
    t.lock(db)
    holiday_target(body, context, db)
    row = Holiday(**body.model_dump())
    db.add(row)
    db.flush()
    t.log(db, context, request, "holiday.changed", row.id)
    db.commit()
    return row


def holiday_get(key: UUID, ctx: Manager, db: Db) -> Holiday:
    t.lock(db)
    row = db.scalar(select(Holiday).where(Holiday.id == key, holiday_scope(ctx)))
    if not row:
        raise missing()
    return row


@router.put("/holidays/{key}", dependencies=write, response_model=s.HolidayView)
def holiday_edit(
    key: UUID, body: s.HolidayInput, context: Manager, db: Db, request: Request
) -> Holiday:
    row = holiday_get(key, context, db)
    holiday_target(body, context, db)
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    t.log(db, context, request, "holiday.changed", row.id)
    db.commit()
    return row


@router.delete("/holidays/{key}", status_code=204, dependencies=write)
def holiday_remove(key: UUID, context: Manager, db: Db, request: Request) -> Response:
    row = holiday_get(key, context, db)
    db.delete(row)
    t.log(db, context, request, "holiday.changed", key)
    db.commit()
    return Response(status_code=204)


@router.get("/sessions", response_model=list[s.SessionView])
def sessions(
    start: From,
    end: To,
    context: Reader,
    db: Db,
    cohort_id: UUID | None = None,
    location_id: UUID | None = None,
) -> list[ClassSession]:
    window(start, end)
    ids = cohorts(context, False).with_only_columns(Cohort.id, maintain_column_froms=True)
    if location_id:
        ids = ids.where(Cohort.location_id == location_id)
    q = select(ClassSession).where(
        ClassSession.cohort_id.in_(ids), ClassSession.session_date.between(start, end)
    )
    if cohort_id:
        q = q.where(ClassSession.cohort_id == cohort_id)
    return list(db.scalars(q.order_by(ClassSession.start_at)))


class CalendarItem(s.Input):
    id: UUID
    cohort_id: UUID
    code: str
    location: str
    room: str | None
    start_at: datetime
    end_at: datetime
    status: str


@router.get("/calendar")
def calendar(
    view: Literal["family", "instructor", "location", "school"],
    start: From,
    end: To,
    context: Calendar,
    db: Db,
    location_id: UUID | None = None,
) -> list[CalendarItem]:
    window(start, end)
    roles = {a.role for a in context.assignments}
    required = {
        "family": {Role.GUARDIAN},
        "instructor": {Role.INSTRUCTOR},
        "location": {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR},
        "school": {Role.SCHOOL_COORDINATOR},
    }[view]
    if not roles & required:
        raise AppError("CALENDAR_DENIED", "This calendar is not available to this role.", 403)
    q = (
        select(ClassSession, Cohort.code, Location.name, Room.name)
        .select_from(ClassSession)
        .join(Cohort)
        .join(Location)
        .outerjoin(Room, Room.id == ClassSession.room_id)
        .where(ClassSession.session_date.between(start, end), ClassSession.status != "moved")
    )
    if location_id:
        q = q.where(Cohort.location_id == location_id)
    if view == "family":
        q = q.where(
            select(CohortEnrollment.id)
            .join(Enrollment)
            .join(Child)
            .join(Guardian, Guardian.household_id == Child.household_id)
            .where(
                Guardian.user_id == context.auth.user.id,
                CohortEnrollment.cohort_id == Cohort.id,
                CohortEnrollment.joined_on <= ClassSession.session_date,
                or_(
                    CohortEnrollment.left_on.is_(None),
                    CohortEnrollment.left_on > ClassSession.session_date,
                ),
            )
            .exists()
        )
    elif view == "school":
        partners = [
            a.scope_id
            for a in context.assignments
            if a.role == Role.SCHOOL_COORDINATOR
            and a.scope_type == ScopeType.PARTNER
            and a.scope_id
        ]
        q = q.where(Cohort.partner_id.in_(partners))
    elif view == "instructor":
        from app.modules.learning.router import teaching

        q = q.where(ClassSession.id.in_(teaching(context).with_only_columns(ClassSession.id)))
    else:
        q = q.where(
            Cohort.id.in_(
                cohorts(context, True).with_only_columns(Cohort.id, maintain_column_froms=True)
            )
        )
    return [
        CalendarItem(
            id=row.id,
            cohort_id=row.cohort_id,
            code=code,
            location=loc,
            room=room,
            start_at=row.start_at,
            end_at=row.end_at,
            status=row.status,
        )
        for row, code, loc, room in db.execute(q.order_by(ClassSession.start_at, Cohort.code))
    ]
