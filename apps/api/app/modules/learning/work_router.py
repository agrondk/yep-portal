from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, Request, UploadFile
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import audit
from app.core.authorization import PermissionContext, current_assignments, require_permission
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.files import presigned_url, upload
from app.modules.admissions.models import Child, Enrollment
from app.modules.admissions.router import Family, family_for, scoped_child
from app.modules.catalog.models import Offering, Program
from app.modules.core.models import FileObject, Role, ScopeType, User, UserStatus
from app.modules.core.operations_schemas import FileUrlResponse
from app.modules.learning import work_schemas as s
from app.modules.learning.models import (
    Feedback,
    FollowUp,
    LearningObjective,
    LessonPlan,
    PlanObjective,
    ProgressRecord,
    Project,
    StaffNote,
)
from app.modules.learning.router import missing, reject
from app.modules.scheduling.models import ClassSession, Cohort, CohortEnrollment
from app.modules.scheduling.router import Db, cohorts, get, write

router = APIRouter(tags=["learning"])
Work = Annotated[PermissionContext, Depends(require_permission("learning.work"))]
Curriculum = Annotated[PermissionContext, Depends(require_permission("learning.curriculum"))]


def log(
    db: Session, ctx: PermissionContext, req: Request, action: str, key: UUID, **refs: UUID
) -> None:
    audit.record(
        db,
        audit.AuditInput(
            action=action,
            entity_type=action.split(".")[0],
            entity_id=key,
            actor_id=ctx.auth.user.id,
            scope_refs={k: str(v) for k, v in refs.items()},
            correlation_id=UUID(req.state.request_id),
        ),
    )


def program_scope(db: Session, ctx: PermissionContext, key: UUID, *, edit: bool = False) -> None:
    # A location grant cannot change shared curriculum for the entire program.
    allowed = any(
        a.role in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}
        and (
            (a.scope_type == ScopeType.ORGANIZATION and a.scope_id is None)
            or (a.scope_type == ScopeType.PROGRAM and a.scope_id == key)
        )
        for a in ctx.assignments
    )
    if not allowed and not edit:
        allowed = (
            db.scalar(cohorts(ctx, False).where(Offering.program_id == key).limit(1)) is not None
        )
    if not allowed or not db.get(Program, key):
        raise missing()


@router.get("/objectives", response_model=list[s.ObjectiveView])
def objectives(program_id: UUID, context: Work, db: Db) -> list[LearningObjective]:
    program_scope(db, context, program_id)
    return list(
        db.scalars(
            select(LearningObjective)
            .where(LearningObjective.program_id == program_id)
            .order_by(LearningObjective.code)
        )
    )


def flush_unique(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise reject("That code or sequence is already in use.") from exc


@router.post("/objectives", dependencies=write, status_code=201, response_model=s.ObjectiveView)
def new_objective(
    body: s.ObjectiveInput, context: Curriculum, db: Db, request: Request
) -> LearningObjective:
    return save_objective(body, context, db, request, None)


@router.put("/objectives/{key}", dependencies=write, response_model=s.ObjectiveView)
def save_objective(
    body: s.ObjectiveInput, context: Curriculum, db: Db, request: Request, key: UUID | None = None
) -> LearningObjective:
    program_scope(db, context, body.program_id, edit=True)
    row = db.get(LearningObjective, key) if key else LearningObjective()
    if row is None or (key and row.program_id != body.program_id):
        raise missing()
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    db.add(row)
    flush_unique(db)
    log(db, context, request, "objective.saved", row.id, program=body.program_id)
    db.commit()
    return row


def plan_view(db: Session, row: LessonPlan) -> s.PlanView:
    return s.PlanView(
        id=row.id,
        program_id=row.program_id,
        sequence=row.sequence,
        title_sq=row.title_sq,
        title_en=row.title_en,
        model_name=row.model_name,
        principles=row.principles,
        objective_ids=list(
            db.scalars(
                select(PlanObjective.objective_id)
                .where(PlanObjective.plan_id == row.id)
                .order_by(PlanObjective.objective_id)
            )
        ),
    )


@router.get("/lesson-plans")
def plans(program_id: UUID, context: Work, db: Db) -> list[s.PlanView]:
    program_scope(db, context, program_id)
    return [
        plan_view(db, r)
        for r in db.scalars(
            select(LessonPlan)
            .where(LessonPlan.program_id == program_id)
            .order_by(LessonPlan.sequence)
        )
    ]


@router.post("/lesson-plans", dependencies=write, status_code=201)
def new_plan(body: s.PlanInput, context: Curriculum, db: Db, request: Request) -> s.PlanView:
    return save_plan(body, context, db, request, None)


@router.put("/lesson-plans/{key}", dependencies=write)
def save_plan(
    body: s.PlanInput, context: Curriculum, db: Db, request: Request, key: UUID | None = None
) -> s.PlanView:
    program_scope(db, context, body.program_id, edit=True)
    row = db.get(LessonPlan, key, with_for_update=True) if key else LessonPlan()
    if row is None or (key and row.program_id != body.program_id):
        raise missing()
    ids = set(body.objective_ids)
    if ids != set(
        db.scalars(
            select(LearningObjective.id).where(
                LearningObjective.id.in_(ids), LearningObjective.program_id == body.program_id
            )
        )
    ):
        raise missing()
    for k, v in body.model_dump(exclude={"objective_ids"}).items():
        setattr(row, k, v)
    db.add(row)
    flush_unique(db)
    db.execute(delete(PlanObjective).where(PlanObjective.plan_id == row.id))
    db.add_all([PlanObjective(plan_id=row.id, objective_id=i) for i in ids])
    log(db, context, request, "lesson_plan.saved", row.id, program=body.program_id)
    db.commit()
    return plan_view(db, row)


def learner(
    db: Session, ctx: PermissionContext, body: s.Learner, day: date | None = None
) -> Cohort:
    group = get(db, ctx, body.cohort_id)
    day = day or date.today()
    if not db.scalar(
        select(CohortEnrollment.id)
        .join(Enrollment)
        .join(Child)
        .where(
            CohortEnrollment.cohort_id == group.id,
            Child.id == body.child_id,
            Child.archived_at.is_(None),
            CohortEnrollment.joined_on <= day,
            or_(CohortEnrollment.left_on.is_(None), CohortEnrollment.left_on > day),
        )
        .limit(1)
    ):
        raise missing()
    return group


def values(body: s.Learner, ctx: PermissionContext) -> dict[str, object]:
    return {**body.model_dump(), "created_by": ctx.auth.user.id, "created_at": datetime.now(UTC)}


type Entry = ProgressRecord | StaffNote | Feedback | FollowUp | Project


def finish[T: Entry](db: Session, ctx: PermissionContext, req: Request, row: T, action: str) -> T:
    db.add(row)
    db.flush()
    log(db, ctx, req, action, row.id, cohort=row.cohort_id, child=row.child_id)
    db.commit()
    return row


def register[T: Entry](
    db: Session, ctx: PermissionContext, cls: type[T], cohort: UUID, child: UUID | None
) -> list[T]:
    get(db, ctx, cohort)
    q = select(cls).where(cls.cohort_id == cohort)
    if child:
        q = q.where(cls.child_id == child)
    return list(db.scalars(q.order_by(cls.created_at.desc(), cls.id)))


@router.post("/progress", dependencies=write, status_code=201, response_model=s.ProgressView)
def record_progress(
    body: s.ProgressInput, context: Work, db: Db, request: Request
) -> ProgressRecord:
    day = None
    if body.session_id:
        session = db.get(ClassSession, body.session_id)
        if (
            not session
            or session.cohort_id != body.cohort_id
            or session.status not in {"scheduled", "delivered"}
            or session.start_at > datetime.now(UTC)
        ):
            raise missing()
        day = session.session_date
    group = learner(db, context, body, day)
    obj = db.get(LearningObjective, body.objective_id)
    if not obj or obj.program_id != db.get_one(Offering, group.offering_id).program_id:
        raise missing()
    return finish(
        db, context, request, ProgressRecord(**values(body, context)), "progress.recorded"
    )


@router.get("/progress", response_model=list[s.ProgressView])
def progress(
    cohort_id: UUID, context: Work, db: Db, child_id: UUID | None = None
) -> list[ProgressRecord]:
    return register(db, context, ProgressRecord, cohort_id, child_id)


@router.post("/staff-notes", dependencies=write, status_code=201, response_model=s.NoteView)
def note(body: s.NoteInput, context: Work, db: Db, request: Request) -> StaffNote:
    learner(db, context, body)
    return finish(db, context, request, StaffNote(**values(body, context)), "staff_note.created")


@router.get("/staff-notes", response_model=list[s.NoteView])
def notes(cohort_id: UUID, context: Work, db: Db, child_id: UUID | None = None) -> list[StaffNote]:
    return register(db, context, StaffNote, cohort_id, child_id)


@router.post("/feedback", dependencies=write, status_code=201, response_model=s.FeedbackView)
def draft(body: s.FeedbackInput, context: Work, db: Db, request: Request) -> Feedback:
    learner(db, context, body)
    return finish(
        db, context, request, Feedback(**values(body, context), status="draft"), "feedback.drafted"
    )


@router.get("/feedback", response_model=list[s.FeedbackView])
def feedback(
    cohort_id: UUID, context: Work, db: Db, child_id: UUID | None = None
) -> list[Feedback]:
    return register(db, context, Feedback, cohort_id, child_id)


def entry[T: Entry](db: Session, ctx: PermissionContext, cls: type[T], key: UUID) -> T:
    ids = cohorts(ctx, False).with_only_columns(Cohort.id, maintain_column_froms=True)
    row = db.scalar(select(cls).where(cls.id == key, cls.cohort_id.in_(ids)).with_for_update())
    if not row:
        raise missing()
    return row


@router.post("/feedback/{key}/{transition}", dependencies=write, response_model=s.FeedbackView)
def transition_feedback(
    key: UUID, transition: Literal["publish", "withdraw"], context: Work, db: Db, request: Request
) -> Feedback:
    row = entry(db, context, Feedback, key)
    target = "published" if transition == "publish" else "withdrawn"
    if row.status == target:
        return row
    if (row.status, target) not in {("draft", "published"), ("published", "withdrawn")}:
        raise reject("Invalid feedback transition.")
    if target == "published":
        row.published_at = datetime.now(UTC)
        row.published_by = context.auth.user.id
        from app.modules.admissions.models import Child
        from app.modules.comms.service import family

        family(db, db.get_one(Child, row.child_id).household_id, "feedback.published", row.id)
    row.status = target
    return finish(db, context, request, row, "feedback." + target)


@router.put("/feedback/{key}", dependencies=write, response_model=s.FeedbackView)
def edit_draft(
    key: UUID, body: s.FeedbackInput, context: Work, db: Db, request: Request
) -> Feedback:
    row = entry(db, context, Feedback, key)
    if row.child_id != body.child_id or row.cohort_id != body.cohort_id:
        raise missing()
    if row.status != "draft":
        raise reject("Only draft feedback can be edited.")
    row.text_sq, row.text_en = body.text_sq, body.text_en
    return finish(db, context, request, row, "feedback.edited")


@router.get("/me/children/{key}/feedback", response_model=list[s.FamilyFeedback])
def guardian_feedback(key: UUID, context: Family, db: Db) -> list[Feedback]:
    scoped_child(db, family_for(db, context.auth.user.id).id, key)
    return list(
        db.scalars(
            select(Feedback)
            .where(Feedback.child_id == key, Feedback.status == "published")
            .order_by(Feedback.published_at.desc())
        )
    )


@router.post("/follow-ups", dependencies=write, status_code=201, response_model=s.FollowView)
def flag(body: s.FollowInput, context: Work, db: Db, request: Request) -> FollowUp:
    group = learner(db, context, body)
    who = body.assigned_to or context.auth.user.id
    if who != context.auth.user.id:
        user = db.get(User, who)
        if not user or user.status != UserStatus.ACTIVE:
            raise missing()
        from app.modules.core.auth_dependencies import AuthContext

        other = PermissionContext(
            AuthContext(user=user, session=context.auth.session), current_assignments(db, who)
        )
        get(db, other, group.id)
    data = values(body, context)
    data["assigned_to"] = who
    return finish(db, context, request, FollowUp(**data, status="open"), "followup.raised")


@router.post("/follow-ups/{key}/resolve", dependencies=write, response_model=s.FollowView)
def resolve(key: UUID, context: Work, db: Db, request: Request) -> FollowUp:
    row = entry(db, context, FollowUp, key)
    if row.status == "resolved":
        return row
    row.status = "resolved"
    return finish(db, context, request, row, "followup.resolved")


@router.get("/follow-ups", response_model=list[s.FollowView])
def flags(cohort_id: UUID, context: Work, db: Db, child_id: UUID | None = None) -> list[FollowUp]:
    return register(db, context, FollowUp, cohort_id, child_id)


def project_view(db: Session, row: Project) -> s.ProjectView:
    result = s.ProjectView.model_validate(row, from_attributes=True)
    result.files = [
        s.Attachment(id=i, filename=n)
        for i, n in db.execute(
            select(FileObject.id, FileObject.original_name)
            .where(
                FileObject.owner_entity_type == "learning_project",
                FileObject.owner_entity_id == row.id,
                FileObject.deleted_at.is_(None),
            )
            .order_by(FileObject.created_at)
        )
    ]
    return result


@router.post("/projects", dependencies=write, status_code=201)
def project(body: s.ProjectInput, context: Work, db: Db, request: Request) -> s.ProjectView:
    learner(db, context, body)
    return project_view(
        db, finish(db, context, request, Project(**values(body, context)), "project.created")
    )


@router.put("/projects/{key}/visibility", dependencies=write)
def visibility(
    key: UUID, body: s.VisibilityChange, context: Work, db: Db, request: Request
) -> s.ProjectView:
    row = entry(db, context, Project, key)
    row.visibility = body.visibility
    return project_view(db, finish(db, context, request, row, "project.visibility_changed"))


@router.get("/projects")
def projects(
    cohort_id: UUID, context: Work, db: Db, child_id: UUID | None = None
) -> list[s.ProjectView]:
    return [project_view(db, r) for r in register(db, context, Project, cohort_id, child_id)]


@router.get("/me/children/{key}/projects")
def guardian_projects(key: UUID, context: Family, db: Db) -> list[s.ProjectView]:
    scoped_child(db, family_for(db, context.auth.user.id).id, key)
    return [
        project_view(db, r)
        for r in db.scalars(
            select(Project)
            .where(Project.child_id == key, Project.visibility == "guardian")
            .order_by(Project.created_at.desc())
        )
    ]


@router.post("/projects/{key}/files", dependencies=write, status_code=201)
def attachment(
    key: UUID, file: UploadFile, context: Work, db: Db, request: Request
) -> s.Attachment:
    row = entry(db, context, Project, key)
    try:
        asset = upload(
            db,
            stream=file.file,
            filename=(file.filename or "file")[:255],
            mime=file.content_type or "",
            uploaded_by=context.auth.user.id,
            owner_entity_type="learning_project",
            owner_entity_id=row.id,
            scope_refs={"cohort": str(row.cohort_id)},
        )
    except (BotoCoreError, ClientError) as exc:
        raise AppError("STORAGE_UNAVAILABLE", "Private file storage is unavailable.", 503) from exc
    db.flush()
    log(db, context, request, "project.uploaded", row.id, file=asset.id, cohort=row.cohort_id)
    db.commit()
    return s.Attachment(id=asset.id, filename=asset.original_name)


def file_link(
    db: Session, ctx: PermissionContext, req: Request, project_id: UUID, file_id: UUID
) -> FileUrlResponse:
    asset = db.get(FileObject, file_id)
    if (
        not asset
        or asset.deleted_at
        or asset.owner_entity_type != "learning_project"
        or asset.owner_entity_id != project_id
    ):
        raise missing()
    url = presigned_url(asset)
    log(db, ctx, req, "project.downloaded", project_id, file=file_id)
    db.commit()
    return FileUrlResponse(url=url, expires_in=get_settings().file_url_ttl_seconds)


@router.get("/projects/{key}/files/{file_id}/url")
def work_file(key: UUID, file_id: UUID, context: Work, db: Db, request: Request) -> FileUrlResponse:
    entry(db, context, Project, key)
    return file_link(db, context, request, key, file_id)


@router.get("/me/children/{child}/projects/{key}/files/{file_id}/url")
def guardian_file(
    child: UUID, key: UUID, file_id: UUID, context: Family, db: Db, request: Request
) -> FileUrlResponse:
    scoped_child(db, family_for(db, context.auth.user.id).id, child)
    project = db.get(Project, key)
    if not project or project.child_id != child or project.visibility != "guardian":
        raise missing()
    return file_link(db, context, request, key, file_id)
