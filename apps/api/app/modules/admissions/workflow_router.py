import csv
import io
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import Select, false, func, or_, select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.authorization import PermissionContext, require_permission
from app.core.errors import AppError
from app.modules.admissions import workflow as w
from app.modules.admissions import workflow_schemas as s
from app.modules.admissions.models import (
    AdmissionsView,
    Application,
    ApplicationActivity,
    ApplicationInfoRequest,
    Child,
    ConsentAcceptance,
    ConsentDocument,
    Enrollment,
    Offer,
    OfferingRequirements,
    RenewalInvitation,
    WaitlistEntry,
)
from app.modules.admissions.router import Db, Family, family_for, scoped_child, write
from app.modules.catalog.models import Offering
from app.modules.catalog.service import public_offerings_statement
from app.modules.core.models import Role, ScopeType
from app.modules.scheduling.roster import close_enrollment_membership

router = APIRouter(tags=["admissions"])
Staff = Annotated[PermissionContext, Depends(require_permission("admissions.review"))]
Exporter = Annotated[PermissionContext, Depends(require_permission("admissions.export"))]
Policy = Annotated[PermissionContext, Depends(require_permission("admissions.policy"))]


def missing() -> AppError:
    return AppError("NOT_FOUND", "Record not found.", 404)


def staff_scope(ctx: PermissionContext, query: Select[Any], *, child: bool = True) -> Select[Any]:
    clauses = []
    for a in ctx.assignments:
        if a.role not in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}:
            continue
        if a.scope_type == ScopeType.ORGANIZATION and a.scope_id is None:
            return query
        columns = {
            ScopeType.LOCATION: Offering.location_id,
            ScopeType.PROGRAM: Offering.program_id,
            ScopeType.PARTNER: Offering.partner_id,
        }
        if child:
            columns[ScopeType.HOUSEHOLD] = Child.household_id
        if a.scope_type in columns and a.scope_id:
            clauses.append(columns[a.scope_type] == a.scope_id)
    return query.where(or_(*clauses) if clauses else false())


def apps(db: Session, ctx: PermissionContext, staff: bool) -> Select[Any]:
    query = select(Application).join(Child).join(Offering, Offering.id == Application.offering_id)
    return (
        staff_scope(ctx, query)
        if staff
        else query.where(Child.household_id == family_for(db, ctx.auth.user.id).id)
    )


def scoped_app(
    db: Session, ctx: PermissionContext, key: UUID, staff: bool
) -> tuple[Application, Offering]:
    query = apps(db, ctx, staff).where(Application.id == key)
    row = db.scalar(query)
    if not isinstance(row, Application):
        raise missing()
    offering = w.lock_offering(db, row.offering_id)
    db.refresh(row)
    return row, offering


def view(db: Session, row: Application, staff: bool, locale: str) -> s.ApplicationView:
    result = s.ApplicationView.model_validate(row)
    child = db.get_one(Child, row.child_id)
    offering = db.get_one(Offering, row.offering_id)
    result.child_name = f"{child.first_name} {child.last_name}"
    result.offering_name = (
        offering.title_sq if locale == "sq" else offering.title_en
    ) or offering.slug
    query = select(ApplicationActivity).where(ApplicationActivity.application_id == row.id)
    if not staff:
        query = query.where(ApplicationActivity.internal.is_(False))
    result.history = [
        s.Activity.model_validate(x)
        for x in db.scalars(query.order_by(ApplicationActivity.created_at))
    ]
    result.questions = [
        s.Question.model_validate(x)
        for x in db.scalars(
            select(ApplicationInfoRequest)
            .where(ApplicationInfoRequest.application_id == row.id)
            .order_by(ApplicationInfoRequest.created_at)
        )
    ]
    return result


def open_offering(db: Session, key: UUID) -> Offering:
    if not db.scalar(public_offerings_statement().where(Offering.id == key)):
        raise missing()
    return db.get_one(Offering, key)


def create_app(db: Session, ctx: PermissionContext, body: s.Draft, staff: bool) -> Application:
    offering = w.lock_offering(db, body.offering_id)
    open_offering(db, offering.id)
    if staff:
        child = db.scalar(
            staff_scope(
                ctx,
                select(Child)
                .join(Offering, Offering.id == offering.id)
                .where(Child.id == body.child_id, Child.archived_at.is_(None)),
            )
        )
        if not isinstance(child, Child):
            raise missing()
        # Selecting an offering alone must never grant access to an unrelated family.
        if not directory_allowed(ctx, child, db):
            raise missing()
    else:
        child = scoped_child(db, family_for(db, ctx.auth.user.id).id, body.child_id)
    w.require(
        not db.scalar(
            select(Application.id).where(
                Application.child_id == child.id,
                Application.offering_id == offering.id,
                Application.status.not_in(["withdrawn", "declined", "closed"]),
            )
        ),
        "An active application already exists.",
    )
    row = Application(
        **body.model_dump(),
        submitted_by=ctx.auth.user.id,
        source="staff_assisted" if staff else "guardian",
        status="submitted" if staff else "draft",
        eligibility_result=w.eligibility(child, offering),
        created_at=w.now(),
    )
    db.add(row)
    db.flush()
    w.activity(db, row, ctx.auth.user.id, "application." + row.status)
    return row


def directory_allowed(ctx: PermissionContext, child: Child, db: Session) -> bool:
    if any(
        a.role in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}
        and (
            (a.scope_type == ScopeType.ORGANIZATION and a.scope_id is None)
            or (
                a.scope_type == ScopeType.HOUSEHOLD
                and a.scope_id is not None
                and a.scope_id == child.household_id
            )
        )
        for a in ctx.assignments
    ):
        return True
    return (
        db.scalar(apps(db, ctx, True).where(Application.child_id == child.id).limit(1)) is not None
    )


@router.get("/admissions/children")
def directory(context: Staff, db: Db, q: str) -> list[dict[str, str]]:
    if not q.strip():
        return []
    allowed = select(Child.id).where(
        Child.id.in_(apps(db, context, True).with_only_columns(Application.child_id))
    )
    households = [
        a.scope_id
        for a in context.assignments
        if a.role in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}
        and a.scope_type == ScopeType.HOUSEHOLD
    ]
    query = select(Child).where(
        Child.archived_at.is_(None),
        func.concat(Child.first_name, " ", Child.last_name).icontains(q, autoescape=True),
    )
    if not any(
        a.role in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}
        and a.scope_type == ScopeType.ORGANIZATION
        and a.scope_id is None
        for a in context.assignments
    ):
        query = query.where(or_(Child.id.in_(allowed), Child.household_id.in_(households)))
    return [
        {"id": str(c.id), "name": f"{c.first_name} {c.last_name}"}
        for c in db.scalars(query.limit(50))
    ]


@router.post("/me/applications", dependencies=write, status_code=201)
def draft(body: s.Draft, context: Family, db: Db) -> s.ApplicationView:
    row = create_app(db, context, body, False)
    db.commit()
    return view(db, row, False, context.auth.user.locale)


@router.post("/admissions/assisted-applications", dependencies=write, status_code=201)
def assist(body: s.Draft, context: Staff, db: Db) -> s.ApplicationView:
    row = create_app(db, context, body, True)
    db.commit()
    return view(db, row, True, context.auth.user.locale)


@router.post("/admissions/offers", dependencies=write, response_model=s.OfferView, status_code=201)
def offer_place(body: s.OfferInput, context: Staff, db: Db) -> Offer:
    app, offering = scoped_app(db, context, body.application_id, True)
    row = w.make_offer(db, app, offering, context.auth.user.id, body.expires_at, body.reserves_seat)
    db.commit()
    return row


def app_ids(db: Session, ctx: PermissionContext, staff: bool) -> Select[Any]:
    return apps(db, ctx, staff).with_only_columns(Application.id, maintain_column_froms=True)


def offer_list(db: Session, ctx: PermissionContext, staff: bool) -> list[Offer]:
    return list(
        db.scalars(
            select(Offer)
            .where(Offer.application_id.in_(app_ids(db, ctx, staff)))
            .order_by(Offer.created_at.desc())
        )
    )


@router.get("/admissions/offers", response_model=list[s.OfferView])
def staff_offers(context: Staff, db: Db) -> list[Offer]:
    return offer_list(db, context, True)


@router.get("/me/offers", response_model=list[s.OfferView])
def my_offers(context: Family, db: Db) -> list[Offer]:
    return offer_list(db, context, False)


def offer_records(
    db: Session, ctx: PermissionContext, key: UUID, staff: bool
) -> tuple[Offer, Application, Offering]:
    key_app = db.scalar(
        select(Offer.application_id).where(
            Offer.id == key, Offer.application_id.in_(app_ids(db, ctx, staff))
        )
    )
    if key_app is None:
        raise missing()
    app, offering = scoped_app(db, ctx, key_app, staff)
    row = db.get_one(Offer, key, populate_existing=True)
    return row, app, offering


@router.post("/me/offers/{key}/accept", dependencies=write, response_model=s.EnrollmentView)
def accept_offer(key: UUID, context: Family, db: Db) -> Enrollment:
    row, app, offering = offer_records(db, context, key, False)
    enrollment = w.accept(db, row, app, offering, context.auth.user.id)
    db.commit()
    return enrollment


def reject(db: Session, ctx: PermissionContext, key: UUID, staff: bool) -> Offer:
    row, _, offering = offer_records(db, ctx, key, staff)
    w.require(row.status == "open" and row.expires_at > w.now(), "Offer is no longer open.")
    w.close_offer(db, row, ctx.auth.user.id, "withdrawn" if staff else "declined")
    w.promote(db, offering)
    db.commit()
    return row


@router.post("/me/offers/{key}/decline", dependencies=write, response_model=s.OfferView)
def decline_offer(key: UUID, context: Family, db: Db) -> Offer:
    return reject(db, context, key, False)


@router.post("/admissions/offers/{key}/withdraw", dependencies=write, response_model=s.OfferView)
def withdraw_offer(key: UUID, context: Staff, db: Db) -> Offer:
    return reject(db, context, key, True)


@router.get("/admissions/waitlists/{offering_id}", response_model=list[s.WaitView])
def waitlist(offering_id: UUID, context: Staff, db: Db) -> list[WaitlistEntry]:
    return list(
        db.scalars(
            select(WaitlistEntry)
            .where(
                WaitlistEntry.offering_id == offering_id,
                WaitlistEntry.application_id.in_(app_ids(db, context, True)),
                WaitlistEntry.status == "waiting",
            )
            .order_by(WaitlistEntry.priority.desc(), WaitlistEntry.created_at, WaitlistEntry.id)
        )
    )


def enrollment_query(db: Session, ctx: PermissionContext, staff: bool) -> Select[Enrollment]:
    return select(Enrollment).join(Offer).where(Offer.application_id.in_(app_ids(db, ctx, staff)))


def enrollments(db: Session, ctx: PermissionContext, staff: bool) -> list[Enrollment]:
    return list(db.scalars(enrollment_query(db, ctx, staff).order_by(Enrollment.created_at.desc())))


@router.get("/me/enrollments", response_model=list[s.EnrollmentView])
def my_enrollments(context: Family, db: Db) -> list[Enrollment]:
    return enrollments(db, context, False)


@router.get("/admissions/enrollments", response_model=list[s.EnrollmentView])
def register(context: Staff, db: Db) -> list[Enrollment]:
    return enrollments(db, context, True)


def policy_scope(ctx: PermissionContext) -> None:
    w.require(
        any(
            a.role == Role.OWNER_ADMIN
            and a.scope_type == ScopeType.ORGANIZATION
            and a.scope_id is None
            for a in ctx.assignments
        ),
        "Organization administrator required.",
        403,
    )


@router.put("/admissions/requirements/{key}", dependencies=write)
def configure(key: UUID, body: s.Documents, context: Policy, db: Db) -> s.Documents:
    policy_scope(context)
    w.lock_offering(db, key)
    w.require(
        all(d.strip() and len(d) <= 100 for d in body.documents), "Invalid document name.", 422
    )
    db.merge(OfferingRequirements(offering_id=key, documents=list(dict.fromkeys(body.documents))))
    for row in db.scalars(
        select(Enrollment)
        .where(Enrollment.offering_id == key)
        .order_by(Enrollment.id)
        .with_for_update()
    ):
        w.refresh_requirements(db, row, context.auth.user.id)
    db.commit()
    return body


@router.post("/admissions/enrollments/{key}", dependencies=write, response_model=s.EnrollmentView)
def enrollment_action(key: UUID, body: s.RegisterAction, context: Staff, db: Db) -> Enrollment:
    query = enrollment_query(db, context, True).where(Enrollment.id == key)
    row = db.scalar(query)
    if not row:
        raise missing()
    offering = w.lock_offering(db, row.offering_id)
    db.refresh(row, with_for_update=True)
    app = db.get_one(Application, db.get_one(Offer, row.offer_id).application_id)
    actor = context.auth.user.id
    w.refresh_requirements(db, row, actor)
    if body.action == "document_received":
        req = db.get(OfferingRequirements, offering.id)
        w.require(
            req and body.reason in req.documents and row.status == "pending_requirements",
            "Unknown or inactive requirement.",
        )
        row.documents_received = list(set(row.documents_received) | {body.reason})
        w.activity(db, app, actor, "enrollment.document_received", entity=key)
        w.refresh_requirements(db, row, actor)
    else:
        if body.action == "activate":
            w.require(row.status == "confirmed", "Requirements must be complete.")
            row.status = "active"
        elif body.action == "complete":
            w.require(row.status == "active", "Enrollment must be active.")
            row.status = "completed"
            row.completed_at = w.now()
        else:
            w.require(
                row.status in {"pending_requirements", "confirmed", "active"} and body.reason,
                "A current enrollment and reason are required.",
            )
            if body.action == "transfer":
                other = db.scalar(
                    enrollment_query(db, context, True)
                    .where(
                        Enrollment.id == body.target_enrollment_id,
                        Enrollment.child_id == row.child_id,
                        Enrollment.offering_id != row.offering_id,
                        Enrollment.status.in_(["confirmed", "active"]),
                    )
                    .with_for_update(of=Enrollment)
                )
                w.require(
                    other, "A confirmed destination enrollment for the same child is required."
                )
                row.transferred_to_enrollment_id = body.target_enrollment_id
            row.cancelled_reason = body.reason
            row.status = "cancelled" if body.action == "cancel" else "transferred"
        w.activity(db, app, actor, "enrollment." + row.status, entity=key)
        if row.status in {"completed", "cancelled", "transferred"}:
            close_enrollment_membership(db, key, actor)
            app.status = "closed"
            w.promote(db, offering)
    db.commit()
    return row


@router.get("/admissions/consent-documents", response_model=list[s.ConsentView])
def documents(context: Policy, db: Db) -> list[ConsentDocument]:
    policy_scope(context)
    return list(
        db.scalars(
            select(ConsentDocument).order_by(ConsentDocument.key, ConsentDocument.version.desc())
        )
    )


@router.post(
    "/admissions/consent-documents",
    dependencies=write,
    response_model=s.ConsentView,
    status_code=201,
)
def publish(body: s.ConsentInput, context: Policy, db: Db) -> ConsentDocument:
    policy_scope(context)
    w.require(
        body.key != "photo_video" or not body.required, "Photo/video consent must be optional.", 422
    )
    # Serialize version numbers even when concurrent admins publish a revision.
    db.scalars(
        select(ConsentDocument)
        .where(ConsentDocument.key == body.key)
        .order_by(ConsentDocument.version)
        .with_for_update()
    ).all()
    version = (
        db.scalar(select(func.max(ConsentDocument.version)).where(ConsentDocument.key == body.key))
        or 0
    )
    row = ConsentDocument(**body.model_dump(), version=version + 1)
    db.add(row)
    db.flush()
    audit.record(
        db,
        audit.AuditInput(
            action="consent.published",
            actor_id=context.auth.user.id,
            entity_type="consent_document",
            entity_id=row.id,
        ),
    )
    if row.effective_from <= w.now():
        w.recompute_current(db, context.auth.user.id)
    db.commit()
    return row


@router.get("/me/consents")
def consents(context: Family, db: Db) -> s.Consents:
    family = family_for(db, context.auth.user.id)
    decisions = db.scalars(
        select(ConsentAcceptance)
        .join(Child)
        .where(Child.household_id == family.id)
        .order_by(ConsentAcceptance.accepted_at.desc())
    )
    return s.Consents(
        documents=[s.ConsentView.model_validate(d) for d in w.current_documents(db)],
        history=[s.DecisionView.model_validate(d) for d in decisions],
    )


@router.post("/me/consents", dependencies=write, response_model=s.DecisionView, status_code=201)
def consent(body: s.Decision, context: Family, db: Db, request: Request) -> ConsentAcceptance:
    family = family_for(db, context.auth.user.id)
    child = scoped_child(db, family.id, body.child_id)
    db.refresh(child, with_for_update=True)
    w.require(
        body.consent_document_id in {d.id for d in w.current_documents(db)},
        "Use the current consent version.",
    )
    actor = context.auth.user.id
    row = ConsentAcceptance(
        **body.model_dump(),
        guardian_user_id=actor,
        accepted_at=w.now(),
        ip=request.client.host if request.client else None,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        audit.AuditInput(
            action="consent.accepted" if row.accepted else "consent.withdrawn",
            actor_id=actor,
            entity_type="consent_acceptance",
            entity_id=row.id,
            scope_refs={"household": str(family.id)},
        ),
    )
    for en in db.scalars(
        select(Enrollment)
        .where(Enrollment.child_id == child.id)
        .order_by(Enrollment.id)
        .with_for_update()
    ):
        w.refresh_requirements(db, en, actor)
    db.commit()
    return row


@router.post(
    "/admissions/renewals", dependencies=write, response_model=s.RenewalView, status_code=201
)
def invite_renewal(body: s.RenewalInput, context: Staff, db: Db) -> RenewalInvitation:
    en = db.scalar(enrollment_query(db, context, True).where(Enrollment.id == body.enrollment_id))
    if not en:
        raise missing()
    w.require(
        body.expires_at > w.now() and en.offering_id != body.target_offering_id,
        "Select a different offering and a future expiry.",
        422,
    )
    open_offering(db, body.target_offering_id)
    if not db.scalar(
        staff_scope(
            context,
            select(Offering.id)
            .join(Child, Child.id == en.child_id)
            .where(Offering.id == body.target_offering_id),
        )
    ):
        raise missing()
    app = db.get_one(Application, db.get_one(Offer, en.offer_id).application_id)
    row = RenewalInvitation(**body.model_dump(), status="open")
    db.add(row)
    db.flush()
    w.activity(db, app, context.auth.user.id, "renewal.invited", entity=row.id)
    w.notify(db, app, "renewal.invited", row.id)
    db.commit()
    return row


@router.get("/me/renewals", response_model=list[s.RenewalView])
def renewals(context: Family, db: Db) -> list[RenewalInvitation]:
    return list(
        db.scalars(
            select(RenewalInvitation).where(
                RenewalInvitation.enrollment_id.in_(
                    enrollment_query(db, context, False).with_only_columns(Enrollment.id)
                ),
                RenewalInvitation.status == "open",
                RenewalInvitation.expires_at > w.now(),
            )
        )
    )


@router.post("/me/renewals/{key}/accept", dependencies=write)
def renew(key: UUID, context: Family, db: Db) -> s.ApplicationView:
    row = db.scalar(
        select(RenewalInvitation)
        .where(
            RenewalInvitation.id == key,
            RenewalInvitation.enrollment_id.in_(
                enrollment_query(db, context, False).with_only_columns(Enrollment.id)
            ),
        )
        .with_for_update()
    )
    if not row:
        raise missing()
    w.require(row.status == "open" and row.expires_at > w.now(), "Invitation is no longer open.")
    en = db.get_one(Enrollment, row.enrollment_id)
    app = create_app(
        db, context, s.Draft(child_id=en.child_id, offering_id=row.target_offering_id), False
    )
    row.status = "accepted"
    w.activity(db, app, context.auth.user.id, "renewal.accepted", entity=row.id)
    db.commit()
    return view(db, app, False, context.auth.user.locale)


@router.get("/me/applications")
def my_apps(context: Family, db: Db) -> list[s.ApplicationView]:
    return [
        view(db, x, False, context.auth.user.locale)
        for x in db.scalars(apps(db, context, False).order_by(Application.created_at.desc()))
    ]


def filtered(
    db: Session, ctx: PermissionContext, q: str, status: str, offering_id: UUID | None
) -> Select[Any]:
    query = apps(db, ctx, True)
    if status:
        query = query.where(Application.status == status)
    if q:
        query = query.where(
            func.concat(Child.first_name, " ", Child.last_name, " ", Offering.slug).icontains(
                q, autoescape=True
            )
        )
    if offering_id:
        query = query.where(Application.offering_id == offering_id)
    return query.order_by(Application.created_at.desc())


@router.get("/admissions/applications")
def staff_apps(
    context: Staff, db: Db, q: str = "", status: str = "", offering_id: UUID | None = None
) -> list[s.ApplicationView]:
    return [
        view(db, x, True, context.auth.user.locale)
        for x in db.scalars(filtered(db, context, q, status, offering_id))
    ]


@router.get("/admissions/applications/export")
def export(
    context: Exporter, db: Db, q: str = "", status: str = "", offering_id: UUID | None = None
) -> Response:
    stream = io.StringIO()
    context = PermissionContext(
        context.auth, [a for a in context.assignments if a.role == Role.OWNER_ADMIN]
    )
    writer = csv.writer(stream)
    writer.writerow(["application_id", "child_id", "offering_id", "status", "source"])
    for row in db.scalars(filtered(db, context, q, status, offering_id)):
        writer.writerow([row.id, row.child_id, row.offering_id, row.status, row.source])
    return Response(
        stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=applications.csv"},
    )


@router.get("/admissions/views")
def views(context: Staff, db: Db) -> list[s.SavedFilter]:
    return [
        s.SavedFilter(name=row.name, **row.filters)
        for row in db.scalars(
            select(AdmissionsView)
            .where(AdmissionsView.user_id == context.auth.user.id)
            .order_by(AdmissionsView.name)
        )
    ]


@router.post("/admissions/views", dependencies=write)
def save_view(body: s.SavedFilter, context: Staff, db: Db) -> s.SavedFilter:
    row = db.scalar(
        select(AdmissionsView).where(
            AdmissionsView.user_id == context.auth.user.id, AdmissionsView.name == body.name
        )
    )
    if not row:
        row = AdmissionsView(user_id=context.auth.user.id, name=body.name)
        db.add(row)
    row.filters = body.model_dump(mode="json", exclude={"name"})
    db.commit()
    return body


@router.put("/me/applications/{key}", dependencies=write)
def save_draft(key: UUID, body: s.DraftFields, context: Family, db: Db) -> s.ApplicationView:
    row, _ = scoped_app(db, context, key, False)
    w.require(row.status == "draft", "Only drafts can be edited.")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    db.commit()
    return view(db, row, False, context.auth.user.locale)


@router.post("/me/applications/{key}/submit", dependencies=write)
def submit(key: UUID, context: Family, db: Db) -> s.ApplicationView:
    row, offering = scoped_app(db, context, key, False)
    w.require(row.status == "draft", "Only drafts can be submitted.")
    open_offering(db, offering.id)
    child = scoped_child(db, family_for(db, context.auth.user.id).id, row.child_id)
    row.eligibility_result = w.eligibility(child, offering)
    row.status = "submitted"
    w.activity(db, row, context.auth.user.id, "application.submitted")
    w.notify(db, row, "application.submitted", row.id)
    db.commit()
    return view(db, row, False, context.auth.user.locale)


@router.post("/me/applications/{key}/respond", dependencies=write)
def respond(key: UUID, body: s.Message, context: Family, db: Db) -> s.ApplicationView:
    row, _ = scoped_app(db, context, key, False)
    question = db.scalar(
        select(ApplicationInfoRequest).where(
            ApplicationInfoRequest.application_id == key,
            ApplicationInfoRequest.responded_at.is_(None),
        )
    )
    w.require(row.status == "info_requested" and question, "No open information request.")
    assert question
    question.response = body.message
    question.responded_at = w.now()
    row.status = "under_review"
    w.activity(db, row, context.auth.user.id, "application.responded")
    db.commit()
    return view(db, row, False, context.auth.user.locale)


@router.post("/me/applications/{key}/withdraw", dependencies=write)
def withdraw(key: UUID, context: Family, db: Db) -> s.ApplicationView:
    row, offering = scoped_app(db, context, key, False)
    w.require(
        row.status not in {"enrolled", "closed", "declined", "withdrawn"}, "Application is final."
    )
    offer = db.scalar(select(Offer).where(Offer.application_id == key, Offer.status == "open"))
    if offer:
        w.close_offer(db, offer, context.auth.user.id, "withdrawn")
    entry = db.scalar(
        select(WaitlistEntry).where(
            WaitlistEntry.application_id == key, WaitlistEntry.status == "waiting"
        )
    )
    if entry:
        entry.status = "withdrawn"
        w.positions(db, offering)
    row.status = "withdrawn"
    w.activity(db, row, context.auth.user.id, "application.withdrawn")
    if offer:
        w.promote(db, offering)
    db.commit()
    return view(db, row, False, context.auth.user.locale)


@router.post("/admissions/applications/{key}/review", dependencies=write)
def review(key: UUID, body: s.Review, context: Staff, db: Db) -> s.ApplicationView:
    row, offering = scoped_app(db, context, key, True)
    actor = context.auth.user.id
    action = body.action
    if action in {"request_info", "override", "note"}:
        w.require(body.message, "A message or reason is required.", 422)
    if action == "note":
        w.activity(db, row, actor, "application.note", body.message, True)
    elif action == "override":
        w.require(row.status == "under_review", "Review this application first.")
        row.override_reason = body.message
        w.activity(db, row, actor, "eligibility.overridden", body.message, True)
    elif action in {"waitlist", "reorder"}:
        w.require(
            offering.waitlist_enabled
            and row.status == ("under_review" if action == "waitlist" else "waitlisted"),
            "Cannot change waitlist.",
        )
        entry = db.scalar(select(WaitlistEntry).where(WaitlistEntry.application_id == key))
        if not entry:
            entry = WaitlistEntry(
                application_id=key, offering_id=offering.id, created_at=w.now(), position_snapshot=0
            )
            db.add(entry)
        entry.priority = body.priority
        entry.priority_rule = "priority_desc_then_fifo"
        entry.status = "waiting"
        row.status = "waitlisted"
        w.positions(db, offering)
        w.activity(
            db,
            row,
            actor,
            "waitlist.added" if action == "waitlist" else "waitlist.reordered",
            entity=entry.id,
        )
    else:
        w.require(
            row.status == ("submitted" if action == "review" else "under_review"),
            "Invalid review transition.",
        )
        row.status = {
            "review": "under_review",
            "request_info": "info_requested",
            "decline": "declined",
        }[action]
        if action == "request_info":
            question = ApplicationInfoRequest(
                application_id=key, message=body.message, requested_by=actor, created_at=w.now()
            )
            db.add(question)
            db.flush()
            w.notify(db, row, "application.info_requested", question.id)
        w.activity(db, row, actor, "application." + row.status)
    db.commit()
    return view(db, row, True, context.auth.user.locale)
