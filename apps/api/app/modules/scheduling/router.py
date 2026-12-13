from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import Select, false, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core import audit
from app.core.authorization import PermissionContext, require_permission
from app.core.database import get_db
from app.core.errors import AppError
from app.modules.admissions.models import Child, Enrollment
from app.modules.catalog.models import Offering, Room
from app.modules.core.auth_dependencies import require_csrf
from app.modules.core.models import Location, Role, RoleAssignment, ScopeType, User, UserStatus
from app.modules.scheduling import schemas as s
from app.modules.scheduling.models import Cohort, CohortEnrollment, CohortInstructor
from app.modules.scheduling.permissions import MANAGE, VIEW
from app.modules.scheduling.state_machines import TRANSITIONS, transition

router = APIRouter(prefix="/cohorts", tags=["scheduling"])
Db = Annotated[Session, Depends(get_db)]
Reader = Annotated[PermissionContext, Depends(require_permission(VIEW))]
Manager = Annotated[PermissionContext, Depends(require_permission(MANAGE))]
write = [Depends(require_csrf)]


def conflict(message: str) -> AppError:
    return AppError("COHORT_CONFLICT", message, 409)


def missing() -> AppError:
    return AppError("SCHEDULING_NOT_FOUND", "Scheduling record not found.", 404)


def staff_clause(a: RoleAssignment, *, creating: bool = False) -> ColumnElement[bool]:
    if a.role not in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}:
        return false()
    if a.scope_type == ScopeType.ORGANIZATION:
        return true() if a.scope_id is None else Location.organization_id == a.scope_id
    if a.scope_id is None:
        return false()
    if a.scope_type == ScopeType.LOCATION:
        return Location.id == a.scope_id
    if a.scope_type == ScopeType.PROGRAM:
        return Offering.program_id == a.scope_id
    if a.scope_type == ScopeType.PARTNER:
        return Offering.partner_id == a.scope_id
    if not creating and a.scope_type == ScopeType.COHORT:
        return Cohort.id == a.scope_id
    return false()


def scope(ctx: PermissionContext, *, manage: bool) -> ColumnElement[bool]:
    clauses = [staff_clause(a) for a in ctx.assignments]
    if not manage:
        ids = [
            a.id
            for a in ctx.assignments
            if a.role == Role.INSTRUCTOR and a.scope_type == ScopeType.COHORT
        ]
        clauses.append(
            Cohort.id.in_(
                select(CohortInstructor.cohort_id).where(
                    CohortInstructor.user_id == ctx.auth.user.id,
                    CohortInstructor.role_assignment_id.in_(ids),
                    CohortInstructor.removed_at.is_(None),
                    CohortInstructor.valid_from <= date.today(),
                    or_(
                        CohortInstructor.valid_to.is_(None),
                        CohortInstructor.valid_to >= date.today(),
                    ),
                )
            )
        )
    return or_(false(), *clauses)


def cohorts(ctx: PermissionContext, manage: bool) -> Select[Cohort]:
    return (
        select(Cohort)
        .join(Offering)
        .join(Location, Location.id == Cohort.location_id)
        .where(scope(ctx, manage=manage))
    )


def get(db: Session, ctx: PermissionContext, key: UUID, *, manage: bool = False) -> Cohort:
    query = cohorts(ctx, manage).where(Cohort.id == key)
    if manage:
        query = query.with_for_update(of=Cohort).execution_options(populate_existing=True)
    row = db.scalar(query)
    if not row:
        raise missing()
    return row


def view(row: Cohort, manager: bool) -> s.CohortView:
    result = s.CohortView.model_validate(row)
    result.allowed_actions = list(TRANSITIONS[row.status]) if manager else []
    return result


def log(
    db: Session, ctx: PermissionContext, request: Request, row: Cohort, action: str, **refs: UUID
) -> None:
    audit.record(
        db,
        audit.AuditInput(
            actor_id=ctx.auth.user.id,
            action=action,
            entity_type="cohort",
            entity_id=row.id,
            scope_refs={"cohort": str(row.id), "location": str(row.location_id)},
            subject_refs={k: str(v) for k, v in refs.items()},
            correlation_id=UUID(request.state.request_id),
        ),
    )


def count(db: Session, row: Cohort) -> int:
    return (
        db.scalar(
            select(func.count())
            .select_from(CohortEnrollment)
            .where(CohortEnrollment.cohort_id == row.id, CohortEnrollment.left_on.is_(None))
        )
        or 0
    )


def editable(row: Cohort) -> None:
    if row.status not in {"planned", "running"}:
        raise conflict("This cohort is closed.")


def check_details(db: Session, body: s.CohortDetails, offering: Offering, location: UUID) -> None:
    if body.capacity > offering.capacity:
        raise conflict("Cohort capacity exceeds offering capacity.")
    if body.room_id:
        room = db.get(Room, body.room_id)
        if not room or room.location_id != location:
            raise missing()
        if body.capacity > room.capacity:
            raise conflict("Cohort capacity exceeds room capacity.")


def flush_code(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        if (
            getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            == "uq_cohort_offering_id"
        ):
            raise conflict("This offering already has a cohort with that code.") from exc
        raise


@router.get("")
def register(context: Reader, db: Db, offering_id: UUID | None = None) -> list[s.CohortView]:
    query = (
        select(Cohort, scope(context, manage=True))
        .select_from(Cohort)
        .join(Offering, Offering.id == Cohort.offering_id)
        .join(Location, Location.id == Cohort.location_id)
        .where(scope(context, manage=False))
    )
    if offering_id:
        query = query.where(Cohort.offering_id == offering_id)
    return [
        view(row, bool(manager))
        for row, manager in db.execute(query.order_by(Cohort.code, Cohort.id))
    ]


@router.get("/{key}")
def detail(key: UUID, context: Reader, db: Db) -> s.CohortView:
    row = get(db, context, key)
    manager = db.scalar(cohorts(context, True).where(Cohort.id == key)) is not None
    return view(row, manager)


@router.post("", status_code=201, dependencies=write)
def create(body: s.CohortCreate, request: Request, context: Manager, db: Db) -> s.CohortView:
    offering = db.scalar(
        select(Offering)
        .join(Location)
        .where(
            Offering.id == body.offering_id,
            or_(false(), *(staff_clause(a, creating=True) for a in context.assignments)),
        )
    )
    if not offering:
        raise missing()
    check_details(db, body, offering, offering.location_id)
    row = Cohort(
        **body.model_dump(),
        location_id=offering.location_id,
        partner_id=offering.partner_id,
        status="planned",
        created_at=datetime.now(UTC),
    )
    db.add(row)
    flush_code(db)
    log(db, context, request, row, "cohort.created")
    db.commit()
    return view(row, True)


@router.put("/{key}", dependencies=write)
def edit(
    key: UUID, body: s.CohortDetails, request: Request, context: Manager, db: Db
) -> s.CohortView:
    row = get(db, context, key, manage=True)
    editable(row)
    check_details(db, body, db.get_one(Offering, row.offering_id), row.location_id)
    if body.capacity < count(db, row):
        raise conflict("Capacity cannot be lower than the current roster.")
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    flush_code(db)
    log(db, context, request, row, "cohort.edited")
    db.commit()
    return view(row, True)


def set_state(
    db: Session, ctx: PermissionContext, request: Request, key: UUID, action: str
) -> s.CohortView:
    row = get(db, ctx, key, manage=True)
    row.status = transition(row.status, action)
    if row.status in {"finished", "cancelled"}:
        now = datetime.now(UTC)
        db.execute(
            update(CohortEnrollment)
            .where(CohortEnrollment.cohort_id == key, CohortEnrollment.left_on.is_(None))
            .values(left_on=date.today())
        )
        links = select(CohortInstructor.role_assignment_id).where(CohortInstructor.cohort_id == key)
        db.execute(
            update(RoleAssignment)
            .where(RoleAssignment.id.in_(links), RoleAssignment.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        db.execute(
            update(CohortInstructor)
            .where(CohortInstructor.cohort_id == key, CohortInstructor.removed_at.is_(None))
            .values(removed_at=now)
        )
    log(
        db,
        ctx,
        request,
        row,
        "cohort." + {"start": "started", "finish": "finished", "cancel": "cancelled"}[action],
    )
    db.commit()
    return view(row, True)


@router.post("/{key}/transitions", dependencies=write)
def change(
    key: UUID, body: s.Transition, request: Request, context: Manager, db: Db
) -> s.CohortView:
    return set_state(db, context, request, key, body.action)


@router.delete("/{key}", dependencies=write, status_code=204)
def cancel(key: UUID, request: Request, context: Manager, db: Db) -> Response:
    set_state(db, context, request, key, "cancel")
    return Response(status_code=204)


@router.get("/{key}/instructors", response_model=list[s.InstructorView])
def instructors(key: UUID, context: Reader, db: Db) -> list[CohortInstructor]:
    get(db, context, key)
    return list(
        db.scalars(
            select(CohortInstructor)
            .where(CohortInstructor.cohort_id == key)
            .order_by(CohortInstructor.valid_from, CohortInstructor.id)
        )
    )


@router.post(
    "/{key}/instructors", dependencies=write, response_model=s.InstructorView, status_code=201
)
def assign_instructor(
    key: UUID, body: s.InstructorInput, request: Request, context: Manager, db: Db
) -> s.InstructorView:
    from app.modules.scheduling.timetable import check_assignment, lock

    lock(db)
    row = get(db, context, key, manage=True)
    editable(row)
    # Do not turn arbitrary guardians into instructors via a roster write.
    offering = db.get_one(Offering, row.offering_id)
    org = db.get_one(Location, row.location_id).organization_id
    dimensions = {
        ScopeType.ORGANIZATION: org,
        ScopeType.PROGRAM: offering.program_id,
        ScopeType.LOCATION: row.location_id,
        ScopeType.PARTNER: row.partner_id,
        ScopeType.COHORT: row.id,
    }
    base = db.scalars(
        select(RoleAssignment)
        .join(User, User.id == RoleAssignment.user_id)
        .where(
            User.id == body.user_id,
            User.status == UserStatus.ACTIVE,
            RoleAssignment.role == Role.INSTRUCTOR,
            RoleAssignment.revoked_at.is_(None),
            RoleAssignment.valid_from <= body.valid_from,
        )
    )
    if not any(
        (
            (a.scope_type == ScopeType.ORGANIZATION and a.scope_id is None)
            or (a.scope_id is not None and dimensions.get(a.scope_type) == a.scope_id)
        )
        and (a.valid_to is None or (body.valid_to is not None and a.valid_to >= body.valid_to))
        for a in base
    ):
        raise missing()
    overlapping = select(CohortInstructor.id).where(
        CohortInstructor.cohort_id == key,
        CohortInstructor.user_id == body.user_id,
        CohortInstructor.removed_at.is_(None),
        or_(CohortInstructor.valid_to.is_(None), CohortInstructor.valid_to >= body.valid_from),
    )
    if body.valid_to:
        overlapping = overlapping.where(CohortInstructor.valid_from <= body.valid_to)
    if db.scalar(overlapping.limit(1)):
        raise conflict("Instructor already assigned in this period.")
    check_assignment(db, row, body.user_id, body.valid_from, body.valid_to)
    now = datetime.now(UTC)
    grant = RoleAssignment(
        user_id=body.user_id,
        role=Role.INSTRUCTOR,
        scope_type=ScopeType.COHORT,
        scope_id=key,
        valid_from=body.valid_from,
        valid_to=body.valid_to,
        granted_by=context.auth.user.id,
        created_at=now,
    )
    db.add(grant)
    db.flush()
    link = CohortInstructor(
        **body.model_dump(), cohort_id=key, role_assignment_id=grant.id, created_at=now
    )
    db.add(link)
    log(db, context, request, row, "cohort.instructor_assigned", instructor=body.user_id)
    from app.modules.staff.router import advisories

    warnings = advisories(
        db, org, body.user_id, offering.program_id, key, body.valid_from, body.valid_to
    )
    db.commit()
    return s.InstructorView.model_validate(link).model_copy(update={"warnings": warnings})


@router.delete("/{key}/instructors/{link_id}", dependencies=write, status_code=204)
def remove_instructor(
    key: UUID, link_id: UUID, request: Request, context: Manager, db: Db
) -> Response:
    row = get(db, context, key, manage=True)
    link = db.scalar(
        select(CohortInstructor).where(
            CohortInstructor.id == link_id,
            CohortInstructor.cohort_id == key,
            CohortInstructor.removed_at.is_(None),
        )
    )
    if not link:
        raise missing()
    now = datetime.now(UTC)
    link.removed_at = now
    db.get_one(RoleAssignment, link.role_assignment_id).revoked_at = now
    log(db, context, request, row, "cohort.instructor_removed", instructor=link.user_id)
    db.commit()
    return Response(status_code=204)


def learner_view(link: CohortEnrollment, child: Child) -> s.LearnerView:
    return s.LearnerView(
        id=link.id,
        cohort_id=link.cohort_id,
        enrollment_id=link.enrollment_id,
        joined_on=link.joined_on,
        left_on=link.left_on,
        first_name=child.first_name,
        last_name=child.last_name,
    )


@router.get("/{key}/learners")
def learners(key: UUID, context: Reader, db: Db) -> list[s.LearnerView]:
    get(db, context, key)
    query = (
        select(CohortEnrollment, Child)
        .select_from(CohortEnrollment)
        .join(Enrollment)
        .join(Child)
        .where(
            CohortEnrollment.cohort_id == key,
            CohortEnrollment.left_on.is_(None),
            Enrollment.status.in_(["confirmed", "active"]),
        )
        .order_by(Child.last_name, Child.first_name, Child.id)
    )
    return [learner_view(link, child) for link, child in db.execute(query)]


def locked_enrollment(db: Session, row: Cohort, enrollment_id: UUID) -> Enrollment:
    en = db.scalar(
        select(Enrollment)
        .where(Enrollment.id == enrollment_id, Enrollment.offering_id == row.offering_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not en:
        raise missing()
    return en


def join(db: Session, row: Cohort, en: Enrollment, joined_on: date) -> CohortEnrollment:
    editable(row)
    if en.status not in {"active", "confirmed"}:
        raise conflict("Only confirmed or active enrollments can join.")
    if en.offering_id != row.offering_id:
        raise conflict("Cohort and enrollment must belong to the same offering.")
    if joined_on > date.today():
        raise conflict("Joining date cannot be in the future.")
    if count(db, row) >= row.capacity:
        raise conflict("This cohort is full.")
    previous = db.scalar(
        select(CohortEnrollment.id)
        .where(
            CohortEnrollment.enrollment_id == en.id,
            or_(CohortEnrollment.left_on.is_(None), CohortEnrollment.left_on > joined_on),
        )
        .limit(1)
    )
    if previous:
        raise conflict("Enrollment already has a cohort in this period.")
    link = CohortEnrollment(
        cohort_id=row.id, enrollment_id=en.id, joined_on=joined_on, created_at=datetime.now(UTC)
    )
    db.add(link)
    db.flush()
    return link


@router.post("/{key}/learners", dependencies=write, status_code=201)
def assign_learner(
    key: UUID, body: s.LearnerInput, request: Request, context: Manager, db: Db
) -> s.LearnerView:
    row = get(db, context, key, manage=True)
    en = locked_enrollment(db, row, body.enrollment_id)
    link = join(db, row, en, body.joined_on)
    log(db, context, request, row, "learner.assigned", enrollment=en.id)
    db.commit()
    return learner_view(link, db.get_one(Child, en.child_id))


def membership(db: Session, key: UUID, enrollment_id: UUID) -> CohortEnrollment:
    link = db.scalar(
        select(CohortEnrollment).where(
            CohortEnrollment.cohort_id == key,
            CohortEnrollment.enrollment_id == enrollment_id,
            CohortEnrollment.left_on.is_(None),
        )
    )
    if not link:
        raise missing()
    return link


@router.post("/{key}/learners/{enrollment_id}/transfer", dependencies=write)
def transfer(
    key: UUID, enrollment_id: UUID, body: s.Transfer, request: Request, context: Manager, db: Db
) -> s.LearnerView:
    if key == body.target_cohort_id:
        raise conflict("Select a different destination cohort.")
    # Stable lock order for simultaneous transfers in opposite directions.
    rows = {k: get(db, context, k, manage=True) for k in sorted([key, body.target_cohort_id])}
    source, dest = rows[key], rows[body.target_cohort_id]
    en = locked_enrollment(db, source, enrollment_id)
    old = membership(db, key, enrollment_id)
    # Check all destination guards before changing the original roster.
    editable(dest)
    if dest.offering_id != en.offering_id or count(db, dest) >= dest.capacity:
        raise conflict("Destination must be in the same offering and have an available seat.")
    old.left_on = date.today()
    link = join(db, dest, en, date.today())
    log(
        db, context, request, dest, "learner.transferred", source_cohort=source.id, enrollment=en.id
    )
    db.commit()
    return learner_view(link, db.get_one(Child, en.child_id))


@router.delete("/{key}/learners/{enrollment_id}", dependencies=write, status_code=204)
def leave(key: UUID, enrollment_id: UUID, request: Request, context: Manager, db: Db) -> Response:
    row = get(db, context, key, manage=True)
    locked_enrollment(db, row, enrollment_id)
    membership(db, key, enrollment_id).left_on = date.today()
    log(db, context, request, row, "learner.left", enrollment=enrollment_id)
    db.commit()
    return Response(status_code=204)
