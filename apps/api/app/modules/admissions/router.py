from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core import audit, outbox
from app.core.authorization import PermissionContext, require_permission
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.core.security import generate_token, hash_token
from app.modules.admissions.models import Child, Guardian, Household, HouseholdInvitation
from app.modules.admissions.schemas import (
    CareNote,
    ChildDetails,
    ChildView,
    HouseholdCreate,
    HouseholdDetails,
    HouseholdView,
    InvitationAccept,
    InvitationCreate,
    InvitationView,
)
from app.modules.core.auth_dependencies import require_csrf
from app.modules.core.models import Role, ScopeType, User

router = APIRouter(tags=["families"])
Db = Annotated[Session, Depends(get_db)]
Family = Annotated[PermissionContext, Depends(require_permission("admissions.family.manage"))]
StaffInvite = Annotated[
    PermissionContext, Depends(require_permission("admissions.household.invite"))
]
StaffCare = Annotated[PermissionContext, Depends(require_permission("admissions.care.manage"))]
write = [Depends(require_csrf)]


def event(
    db: Session, request: Request, actor: UUID, action: str, entity: UUID, family: UUID
) -> None:
    audit.record(
        db,
        audit.AuditInput(
            action=action,
            actor_id=actor,
            entity_id=entity,
            entity_type=action.split(".")[0],
            scope_refs={"household": str(family)},
            correlation_id=UUID(request.state.request_id),
        ),
    )


def family_for(db: Session, user_id: UUID) -> Household:
    row = db.scalar(select(Household).join(Guardian).where(Guardian.user_id == user_id))
    if row is None:
        raise AppError("HOUSEHOLD_NOT_FOUND", "Household not found.", 404)
    return row


def scoped_child(db: Session, family: UUID, child_id: UUID) -> Child:
    row = db.scalar(
        select(Child).where(
            Child.id == child_id, Child.household_id == family, Child.archived_at.is_(None)
        )
    )
    if row is None:
        raise AppError("CHILD_NOT_FOUND", "Child not found.", 404)
    return row


def check_staff_scope(context: PermissionContext, household_id: UUID) -> None:
    for assignment in context.assignments:
        if assignment.role not in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}:
            continue
        if assignment.scope_type == ScopeType.ORGANIZATION and assignment.scope_id is None:
            return
        if assignment.scope_type == ScopeType.HOUSEHOLD and assignment.scope_id == household_id:
            return
    raise AppError("SCOPE_DENIED", "Household outside assigned scope.", 403)


def lock_membership(db: Session, user_id: UUID) -> None:
    db.execute(select(User.id).where(User.id == user_id).with_for_update()).one()
    if db.get(Guardian, user_id) is not None:
        raise AppError("HOUSEHOLD_ALREADY_LINKED", "This account already has a household.", 409)


@router.post("/me/household", response_model=HouseholdView, status_code=201, dependencies=write)
def create_household(body: HouseholdCreate, request: Request, context: Family, db: Db) -> Household:
    actor = context.auth.user.id
    lock_membership(db, actor)
    now = datetime.now(UTC)
    row = Household(
        **body.model_dump(exclude={"relationship"}), primary_contact_user_id=actor, created_at=now
    )
    db.add(row)
    db.flush()
    db.add(
        Guardian(
            user_id=actor,
            household_id=row.id,
            relationship=body.relationship,
            is_billing_contact=True,
            is_emergency_contact=True,
            created_at=now,
        )
    )
    event(db, request, actor, "household.created", row.id, row.id)
    db.commit()
    return row


@router.get("/me/household", response_model=HouseholdView)
def my_household(context: Family, db: Db) -> Household:
    return family_for(db, context.auth.user.id)


@router.put("/me/household", response_model=HouseholdView, dependencies=write)
def edit_household(body: HouseholdDetails, request: Request, context: Family, db: Db) -> Household:
    row = family_for(db, context.auth.user.id)
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    event(db, request, context.auth.user.id, "household.edited", row.id, row.id)
    db.commit()
    return row


@router.get("/me/children", response_model=list[ChildView])
def children(context: Family, db: Db) -> list[Child]:
    family = family_for(db, context.auth.user.id)
    return list(
        db.scalars(
            select(Child)
            .where(Child.household_id == family.id, Child.archived_at.is_(None))
            .order_by(Child.created_at, Child.id)
        )
    )


@router.post("/me/children", response_model=ChildView, status_code=201, dependencies=write)
def create_child(body: ChildDetails, request: Request, context: Family, db: Db) -> Child:
    family = family_for(db, context.auth.user.id)
    child = Child(**body.model_dump(), household_id=family.id, created_at=datetime.now(UTC))
    db.add(child)
    db.flush()
    event(db, request, context.auth.user.id, "child.created", child.id, family.id)
    db.commit()
    return child


@router.get("/me/children/{child_id}", response_model=ChildView)
def get_child(child_id: UUID, context: Family, db: Db) -> Child:
    return scoped_child(db, family_for(db, context.auth.user.id).id, child_id)


@router.put("/me/children/{child_id}", response_model=ChildView, dependencies=write)
def edit_child(
    child_id: UUID, body: ChildDetails, request: Request, context: Family, db: Db
) -> Child:
    child = get_child(child_id, context, db)
    for key, value in body.model_dump().items():
        setattr(child, key, value)
    assert child.household_id is not None  # get_child checked the authenticated household.
    event(db, request, context.auth.user.id, "child.edited", child.id, child.household_id)
    db.commit()
    return child


@router.delete("/me/children/{child_id}", status_code=204, dependencies=write)
def archive_child(child_id: UUID, request: Request, context: Family, db: Db) -> Response:
    child = get_child(child_id, context, db)
    child.archived_at = datetime.now(UTC)
    assert child.household_id is not None
    event(db, request, context.auth.user.id, "child.archived", child.id, child.household_id)
    db.commit()
    return Response(status_code=204)


def issue_invitation(
    body: InvitationCreate, request: Request, actor: User, family: Household, db: Session
) -> HouseholdInvitation:
    token = generate_token()
    now = datetime.now(UTC)
    row = HouseholdInvitation(
        household_id=family.id,
        email=body.email.casefold(),
        relationship=body.relationship,
        granted_by=actor.id,
        token_hash=hash_token(token),
        created_at=now,
        expires_at=now + timedelta(days=get_settings().invitation_ttl_days),
    )
    db.add(row)
    db.flush()
    outbox.enqueue(
        db,
        template_key="household.invitation",
        locale=actor.locale,
        recipient_email=row.email,
        payload={"invitation_code": token, "expires_at": row.expires_at.isoformat()},
        dedupe_key=f"household-invite:{row.id}",
    )
    event(db, request, actor.id, "household.invited", row.id, family.id)
    db.commit()
    return row


@router.post(
    "/me/household/invitations", response_model=InvitationView, status_code=201, dependencies=write
)
def invite(
    body: InvitationCreate, request: Request, context: Family, db: Db
) -> HouseholdInvitation:
    return issue_invitation(
        body, request, context.auth.user, family_for(db, context.auth.user.id), db
    )


@router.post(
    "/admissions/households/{family_id}/invitations",
    response_model=InvitationView,
    status_code=201,
    dependencies=write,
)
def invite_as_staff(
    family_id: UUID, body: InvitationCreate, request: Request, context: StaffInvite, db: Db
) -> HouseholdInvitation:
    check_staff_scope(context, family_id)
    family = db.get(Household, family_id)
    if family is None:
        raise AppError("HOUSEHOLD_NOT_FOUND", "Household not found.", 404)
    return issue_invitation(body, request, context.auth.user, family, db)


@router.post("/me/household/invitations/accept", response_model=HouseholdView, dependencies=write)
def accept(body: InvitationAccept, request: Request, context: Family, db: Db) -> Household:
    user = context.auth.user
    invitation = db.scalar(
        select(HouseholdInvitation)
        .where(
            HouseholdInvitation.token_hash == hash_token(body.token),
            HouseholdInvitation.email == user.email.casefold(),
        )
        .with_for_update()
    )
    now = datetime.now(UTC)
    if (
        not user.email_verified_at
        or invitation is None
        or invitation.accepted_at
        or invitation.expires_at <= now
    ):
        raise AppError("INVITATION_INVALID", "Invitation is invalid or expired.", 400)
    lock_membership(db, user.id)
    invitation.accepted_at = now
    db.add(
        Guardian(
            user_id=user.id,
            household_id=invitation.household_id,
            relationship=invitation.relationship,
            is_billing_contact=False,
            is_emergency_contact=False,
            created_at=now,
        )
    )
    event(
        db, request, user.id, "household.linked", invitation.household_id, invitation.household_id
    )
    db.commit()
    return family_for(db, user.id)


@router.get("/admissions/households/{family_id}/children/{child_id}/care", response_model=CareNote)
def get_care(family_id: UUID, child_id: UUID, context: StaffCare, db: Db) -> CareNote:
    check_staff_scope(context, family_id)
    return CareNote(support_needs_note=scoped_child(db, family_id, child_id).support_needs_note)


@router.delete("/me/household/guardians/{user_id}", status_code=204, dependencies=write)
def unlink(user_id: UUID, request: Request, context: Family, db: Db) -> Response:
    actor = context.auth.user.id
    family = family_for(db, actor)
    if user_id == family.primary_contact_user_id or (
        actor != user_id and actor != family.primary_contact_user_id
    ):
        raise AppError("UNLINK_DENIED", "Cannot remove this guardian.", 403)
    guardian = db.scalar(
        select(Guardian)
        .where(Guardian.user_id == user_id, Guardian.household_id == family.id)
        .with_for_update()
    )
    if guardian is None:
        raise AppError("GUARDIAN_NOT_FOUND", "Guardian not found.", 404)
    db.delete(guardian)
    db.execute(
        update(HouseholdInvitation)
        .where(
            HouseholdInvitation.household_id == family.id,
            HouseholdInvitation.accepted_at.is_(None),
            HouseholdInvitation.granted_by == user_id,
        )
        .values(expires_at=datetime.now(UTC))
    )
    event(db, request, actor, "household.unlinked", user_id, family.id)
    db.commit()
    return Response(status_code=204)


@router.put(
    "/admissions/households/{family_id}/children/{child_id}/care",
    response_model=CareNote,
    dependencies=write,
)
def edit_care(
    family_id: UUID, child_id: UUID, body: CareNote, request: Request, context: StaffCare, db: Db
) -> CareNote:
    check_staff_scope(context, family_id)
    child = scoped_child(db, family_id, child_id)
    child.support_needs_note = body.support_needs_note
    event(db, request, context.auth.user.id, "child.care_edited", child.id, family_id)
    db.commit()
    return body
