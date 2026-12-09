import calendar
import secrets
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Select, and_, delete, false, or_, select
from sqlalchemy.orm import Session

from app.core.authorization import PermissionContext, require_permission
from app.core.config import get_settings
from app.modules.admissions.models import Child, Enrollment, Guardian
from app.modules.admissions.router import Family
from app.modules.catalog.models import Offering, Program
from app.modules.core.models import Location
from app.modules.learning.models import (
    Attendance,
    Certificate,
    CompletionRule,
    LearningObjective,
    LessonPlan,
    ProgressRecord,
    RequiredObjective,
    SessionDelivery,
)
from app.modules.learning.pdfs import certificate_pdf, report_pdf
from app.modules.learning.router import effective_status, missing, reject
from app.modules.learning.schemas import Input
from app.modules.learning.work_router import Work, log
from app.modules.scheduling.models import ClassSession, Cohort, CohortEnrollment
from app.modules.scheduling.router import Db, cohorts, get, staff_clause, write

router = APIRouter(tags=["learning"])
Staff = Annotated[PermissionContext, Depends(require_permission("learning.certify"))]
Locale = Literal["sq", "en"]


class RuleInput(Input):
    min_attendance_pct: int = Field(ge=0, le=100)
    required_objectives: list[UUID] = Field(default_factory=list, max_length=100)
    wording_sq: str = Field(min_length=1, max_length=550)
    wording_en: str = Field(min_length=1, max_length=550)


class CertIssue(Input):
    enrollment_id: UUID


class Reason(Input):
    reason: str = Field(min_length=1, max_length=500)


class CertView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    child_id: UUID
    certificate_no: str
    verification_code: str
    learner_name: str
    program_en: str
    program_sq: str
    issued_at: datetime
    revoked_at: datetime | None


class Verification(BaseModel):
    status: Literal["valid", "revoked"]
    initials: str
    program: str
    issue_date: date


def allowed(ctx: PermissionContext) -> Select[UUID]:
    return (
        select(Offering.id)
        .join(Location)
        .where(or_(false(), *(staff_clause(a, creating=True) for a in ctx.assignments)))
    )


def offering(db: Session, ctx: PermissionContext, key: UUID, lock: bool = False) -> Offering:
    q = select(Offering).where(Offering.id == key, Offering.id.in_(allowed(ctx)))
    row = db.scalar(q.with_for_update() if lock else q)
    if not row:
        raise missing()
    return row


def required(db: Session, key: UUID) -> list[UUID]:
    return list(
        db.scalars(
            select(RequiredObjective.objective_id)
            .where(RequiredObjective.offering_id == key)
            .order_by(RequiredObjective.objective_id)
        )
    )


@router.get("/completion-rules/{key}")
def get_rule(key: UUID, context: Staff, db: Db) -> RuleInput | None:
    offering(db, context, key)
    row = db.get(CompletionRule, key)
    return (
        RuleInput(
            min_attendance_pct=row.min_attendance_pct,
            wording_sq=row.wording_sq,
            wording_en=row.wording_en,
            required_objectives=required(db, key),
        )
        if row
        else None
    )


@router.put("/completion-rules/{key}", dependencies=write)
def save_rule(key: UUID, body: RuleInput, context: Staff, db: Db, request: Request) -> RuleInput:
    o = offering(db, context, key, True)
    ids = set(body.required_objectives)
    if ids != set(
        db.scalars(
            select(LearningObjective.id).where(
                LearningObjective.program_id == o.program_id, LearningObjective.id.in_(ids)
            )
        )
    ):
        raise missing()
    rule = db.get(CompletionRule, key) or CompletionRule(offering_id=key)
    rule.min_attendance_pct, rule.wording_sq, rule.wording_en = (
        body.min_attendance_pct,
        body.wording_sq,
        body.wording_en,
    )
    db.add(rule)
    db.flush()
    db.execute(delete(RequiredObjective).where(RequiredObjective.offering_id == key))
    db.add_all([RequiredObjective(offering_id=key, objective_id=i) for i in ids])
    log(db, context, request, "completion_rule.saved", key, offering=key)
    db.commit()
    return body


def attendance(
    db: Session,
    *,
    enrollment: UUID | None = None,
    cohort: UUID | None = None,
    first: date | None = None,
    last: date | None = None,
) -> tuple[int, int]:
    q = (
        select(ClassSession.id, Enrollment.child_id, effective_status())
        .select_from(ClassSession)
        .join(
            CohortEnrollment,
            and_(
                CohortEnrollment.cohort_id == ClassSession.cohort_id,
                CohortEnrollment.joined_on <= ClassSession.session_date,
                or_(
                    CohortEnrollment.left_on.is_(None),
                    CohortEnrollment.left_on > ClassSession.session_date,
                ),
            ),
        )
        .join(Enrollment, Enrollment.id == CohortEnrollment.enrollment_id)
        .outerjoin(
            Attendance,
            and_(
                Attendance.session_id == ClassSession.id, Attendance.child_id == Enrollment.child_id
            ),
        )
        .where(ClassSession.status == "delivered")
        .distinct()
    )
    if enrollment:
        q = q.where(Enrollment.id == enrollment)
    if cohort:
        q = q.where(
            ClassSession.cohort_id == cohort, ClassSession.session_date.between(first, last)
        )
    marks = [r[2] for r in db.execute(q)]
    return sum(m in {"present", "late"} for m in marks), sum(
        not get_settings().attendance_exclude_excused or m != "excused" for m in marks
    )


@router.post("/certificates", dependencies=write, status_code=201, response_model=CertView)
def issue(body: CertIssue, context: Staff, db: Db, request: Request) -> Certificate:
    en = db.scalar(
        select(Enrollment)
        .where(Enrollment.id == body.enrollment_id, Enrollment.offering_id.in_(allowed(context)))
        .with_for_update()
    )
    if not en:
        raise missing()
    o = offering(db, context, en.offering_id, True)
    existing = db.scalar(select(Certificate).where(Certificate.enrollment_id == en.id))
    if existing:
        return existing
    rule = db.get(CompletionRule, o.id)
    if en.status != "completed" or not rule:
        raise reject("Complete the enrollment and configure the offering's certificate rule first.")
    n, d = attendance(db, enrollment=en.id)
    if rule.min_attendance_pct and (not d or 100 * n < d * rule.min_attendance_pct):
        raise reject("Attendance is below the configured minimum.")
    needed = set(required(db, o.id))
    membership = (
        select(CohortEnrollment.id)
        .where(
            CohortEnrollment.enrollment_id == en.id,
            CohortEnrollment.cohort_id == ProgressRecord.cohort_id,
        )
        .exists()
    )
    latest: dict[UUID, str] = {}
    for obj, level in db.execute(
        select(ProgressRecord.objective_id, ProgressRecord.level)
        .where(
            ProgressRecord.child_id == en.child_id,
            ProgressRecord.objective_id.in_(needed),
            membership,
        )
        .order_by(ProgressRecord.created_at.desc(), ProgressRecord.id.desc())
    ):
        latest.setdefault(obj, level)
    if any(latest.get(i) not in {"achieved", "exceeded"} for i in needed):
        raise reject("Required learning objectives have not been achieved.")
    child = db.get_one(Child, en.child_id)
    program = db.get_one(Program, o.program_id)
    now = datetime.now(UTC)
    row = Certificate(
        enrollment_id=en.id,
        child_id=en.child_id,
        offering_id=o.id,
        learner_name=f"{child.first_name} {child.last_name}",
        initials=f"{child.first_name[:1]}.{child.last_name[:1]}.",
        certificate_no=f"YEP-{now.year}-{uuid4().hex[:12].upper()}",
        verification_code=secrets.token_urlsafe(24),
        program_sq=program.name_sq,
        program_en=program.name_en,
        issued_by=context.auth.user.id,
        issued_at=now,
        wording_sq=rule.wording_sq,
        wording_en=rule.wording_en,
    )
    db.add(row)
    db.flush()
    log(db, context, request, "certificate.issued", row.id, offering=o.id)
    db.commit()
    return row


@router.get("/certificates", response_model=list[CertView])
def register(context: Staff, db: Db) -> list[Certificate]:
    return list(
        db.scalars(
            select(Certificate)
            .where(Certificate.offering_id.in_(allowed(context)))
            .order_by(Certificate.issued_at.desc())
        )
    )


@router.post("/certificates/{key}/revoke", dependencies=write, response_model=CertView)
def revoke(key: UUID, body: Reason, context: Staff, db: Db, request: Request) -> Certificate:
    row = db.scalar(
        select(Certificate)
        .where(Certificate.id == key, Certificate.offering_id.in_(allowed(context)))
        .with_for_update()
    )
    if not row:
        raise missing()
    if not row.revoked_at:
        row.revoked_at, row.revoke_reason = datetime.now(UTC), body.reason
        log(db, context, request, "certificate.revoked", row.id, offering=row.offering_id)
        db.commit()
    return row


def household_certs(ctx: PermissionContext) -> Select[Certificate]:
    return (
        select(Certificate)
        .join(Child, Child.id == Certificate.child_id)
        .join(Guardian, Guardian.household_id == Child.household_id)
        .where(Guardian.user_id == ctx.auth.user.id)
    )


@router.get("/me/certificates", response_model=list[CertView])
def mine(context: Family, db: Db) -> list[Certificate]:
    return list(db.scalars(household_certs(context).order_by(Certificate.issued_at.desc())))


@router.get("/public/certificates/verify/{code}")
def verify(code: str, db: Db, response: Response, locale: Locale = "sq") -> Verification:
    row = db.scalar(select(Certificate).where(Certificate.verification_code == code))
    if not row:
        raise missing()
    response.headers["Cache-Control"] = "no-store"
    return Verification(
        status="revoked" if row.revoked_at else "valid",
        initials=row.initials,
        program=row.program_sq if locale == "sq" else row.program_en,
        issue_date=row.issued_at.date(),
    )


def pdf(data: bytes, filename: str) -> Response:
    return Response(
        data,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{filename}.pdf"',
        },
    )


def printable(row: Certificate | None, locale: Locale) -> Response:
    if not row:
        raise missing()
    if row.revoked_at:
        raise reject("This certificate has been revoked.")
    sq = locale == "sq"
    return pdf(
        certificate_pdf(
            row.learner_name,
            row.program_sq if sq else row.program_en,
            row.wording_sq if sq else row.wording_en,
            row.certificate_no,
            str(row.issued_at.date()),
            row.verification_code,
            sq,
        ),
        row.certificate_no,
    )


@router.get("/me/certificates/{key}/pdf", response_class=Response)
def family_pdf(key: UUID, context: Family, db: Db, locale: Locale = "sq") -> Response:
    return printable(db.scalar(household_certs(context).where(Certificate.id == key)), locale)


@router.get("/certificates/{key}/pdf", response_class=Response)
def staff_pdf(key: UUID, context: Staff, db: Db, locale: Locale = "sq") -> Response:
    return printable(
        db.scalar(
            select(Certificate).where(
                Certificate.id == key, Certificate.offering_id.in_(allowed(context))
            )
        ),
        locale,
    )


@router.get("/cohorts/{key}/monthly-report", response_class=Response)
def monthly(
    key: UUID,
    month: Annotated[str, Query(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")],
    context: Staff,
    db: Db,
    request: Request,
) -> Response:
    group = get(db, context, key, manage=True)
    first = date.fromisoformat(month + "-01")
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    names = [
        f"{first_name} {last_name}"
        for _, first_name, last_name in db.execute(
            select(Child.id, Child.first_name, Child.last_name)
            .select_from(CohortEnrollment)
            .join(Enrollment)
            .join(Child)
            .where(
                CohortEnrollment.cohort_id == key,
                CohortEnrollment.joined_on <= last,
                or_(CohortEnrollment.left_on.is_(None), CohortEnrollment.left_on > first),
            )
            .distinct()
            .order_by(Child.last_name, Child.first_name)
        )
    ]
    sessions = [
        (str(day), topic, model or "", principles or "", activities)
        for day, topic, model, principles, activities in db.execute(
            select(
                ClassSession.session_date,
                SessionDelivery.topic,
                LessonPlan.model_name,
                LessonPlan.principles,
                SessionDelivery.activities,
            )
            .join(SessionDelivery, SessionDelivery.session_id == ClassSession.id)
            .outerjoin(LessonPlan, LessonPlan.id == SessionDelivery.lesson_plan_id)
            .where(
                ClassSession.cohort_id == key,
                ClassSession.status == "delivered",
                ClassSession.session_date.between(first, last),
            )
            .order_by(ClassSession.start_at)
        )
    ]
    result = report_pdf(
        group.code, month, names, sessions, *attendance(db, cohort=key, first=first, last=last)
    )
    log(db, context, request, "report.generated", group.id, cohort=group.id)
    db.commit()
    return pdf(result, "YEP-" + month)


class GroupOption(BaseModel):
    id: UUID
    code: str
    offering_id: UUID
    program_id: UUID


@router.get("/learning/classes")
def groups(context: Work, db: Db) -> list[GroupOption]:
    return [
        GroupOption(id=i, code=code, offering_id=o, program_id=p)
        for i, code, o, p in db.execute(
            cohorts(context, False)
            .with_only_columns(Cohort.id, Cohort.code, Cohort.offering_id, Offering.program_id)
            .order_by(Cohort.code)
        )
    ]


class Candidate(BaseModel):
    id: UUID
    name: str


class RecordedMark(BaseModel):
    id: UUID
    name: str
    day: date
    status: str


@router.get("/cohorts/{key}/recorded-marks")
def recorded_marks(
    key: UUID,
    month: Annotated[str, Query(pattern=r"^[1-9][0-9]{3}-(0[1-9]|1[0-2])$")],
    context: Staff,
    db: Db,
) -> list[RecordedMark]:
    get(db, context, key, manage=True)
    first = date.fromisoformat(month + "-01")
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    return [
        RecordedMark(id=i, name=f"{f} {n}", day=d, status=s)
        for i, f, n, d, s in db.execute(
            select(
                Attendance.id,
                Child.first_name,
                Child.last_name,
                ClassSession.session_date,
                effective_status(),
            )
            .select_from(Attendance)
            .join(Child)
            .join(ClassSession, ClassSession.id == Attendance.session_id)
            .where(ClassSession.cohort_id == key, ClassSession.session_date.between(first, last))
            .order_by(ClassSession.start_at.desc(), Child.last_name)
        )
    ]


@router.get("/completion-rules/{key}/candidates")
def candidates(key: UUID, context: Staff, db: Db) -> list[Candidate]:
    offering(db, context, key)
    return [
        Candidate(id=i, name=f"{f} {surname}")
        for i, f, surname in db.execute(
            select(Enrollment.id, Child.first_name, Child.last_name)
            .join(Child)
            .where(Enrollment.offering_id == key, Enrollment.status == "completed")
            .order_by(Child.last_name, Child.first_name)
        )
    ]
