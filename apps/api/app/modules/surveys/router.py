from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import AwareDatetime, Field
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.security import generate_token, hash_token
from app.modules.admissions.models import Child, Enrollment, Guardian
from app.modules.catalog.models import Offering
from app.modules.comms.service import notify
from app.modules.core.models import (
    Location,
    Organization,
    Role,
    RoleAssignment,
    ScopeType,
    User,
    UserStatus,
)
from app.modules.finance.router import Db, log, missing, problem, write
from app.modules.finance.schemas import Data, Name
from app.modules.inventory.router import OPS, Auth, scope, view
from app.modules.partners.models import Partner
from app.modules.surveys.models import Campaign, Invitation, Question, Template

router = APIRouter(prefix="/surveys", tags=["survey administration"])


@router.get("/starters")
def starter_designs(org: UUID, db: Db, auth: Auth) -> list[dict[str, Any]]:
    from app.modules.surveys.presets import starters

    scope(db, auth, org, OPS)
    return starters()


class Option(Data):
    key: Name
    sq: Name
    en: Name


class Item(Data):
    text_sq: Name
    text_en: Name
    type: Literal["rating_1_5", "nps_0_10", "single_choice", "multi_choice", "yes_no", "text"]
    metric_tag: Literal[
        "overall_satisfaction",
        "nps",
        "instructor",
        "content",
        "communication",
        "value_for_money",
        "facilities",
        "schedule",
        "other",
    ] = "other"
    required: bool = True
    options: Annotated[list[Option], Field(max_length=30)] = Field(default_factory=list)


class Design(Data):
    key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")]
    title_sq: Name
    title_en: Name
    audience: Literal["guardian", "school_coordinator"]
    anonymous: bool = True
    questions: Annotated[list[Item], Field(min_length=1, max_length=50)]


class Launch(Data):
    template_id: UUID
    target_id: UUID
    open_from: AwareDatetime
    open_until: AwareDatetime


def check_design(b: Design) -> None:
    tags = []
    for q in b.questions:
        if q.type in ("single_choice", "multi_choice"):
            if len(q.options) < 2 or len({o.key for o in q.options}) != len(q.options):
                raise problem("Supply at least two distinct bilingual choices.")
        elif q.options:
            raise problem("Only choice questions accept options.")
        if q.metric_tag in ("nps", "overall_satisfaction"):
            if (
                q.type != ("nps_0_10" if q.metric_tag == "nps" else "rating_1_5")
                or q.metric_tag in tags
            ):
                raise problem("Metric tag must be unique and match its scale.")
            tags.append(q.metric_tag)


def design(db: Db, t: Template) -> dict[str, Any]:
    return {
        **view(t),
        "questions": [
            view(q)
            for q in db.scalars(
                select(Question).where(Question.template_id == t.id).order_by(Question.position)
            )
        ],
    }


@router.get("/templates")
def templates(org: UUID, db: Db, auth: Auth) -> list[dict[str, Any]]:
    scope(db, auth, org, OPS)
    return [
        design(db, t)
        for t in db.scalars(
            select(Template)
            .where(Template.organization_id == org)
            .order_by(Template.key, Template.version.desc())
        )
    ]


@router.post("/templates", dependencies=write)
def save(org: UUID, b: Design, db: Db, auth: Auth, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, OPS)
    check_design(b)
    db.get_one(Organization, org, with_for_update=True)
    previous = db.scalar(
        select(func.max(Template.version)).where(
            Template.organization_id == org, Template.key == b.key
        )
    )
    t = Template(
        organization_id=org,
        created_by=auth.user.id,
        status="draft",
        version=(previous or 0) + 1,
        **b.model_dump(exclude={"questions"}),
    )
    db.add(t)
    db.flush()
    db.add_all(
        [
            Question(template_id=t.id, position=i, **q.model_dump())
            for i, q in enumerate(b.questions, 1)
        ]
    )
    log(db, ctx, request, "survey.template_changed", t.id, org)
    db.commit()
    return design(db, t)


@router.post("/templates/{tid}/activate", dependencies=write)
def activate(tid: UUID, db: Db, auth: Auth, request: Request) -> dict[str, Any]:
    t = db.get(Template, tid)
    if not t:
        raise missing()
    ctx = scope(db, auth, t.organization_id, OPS)
    db.get_one(Organization, t.organization_id, with_for_update=True)
    db.refresh(t)
    if t.status != "draft":
        raise problem("Only drafts can be activated.")
    for old in db.scalars(
        select(Template).where(
            Template.organization_id == t.organization_id,
            Template.key == t.key,
            Template.status == "active",
        )
    ):
        old.status = "retired"
    t.status = "active"
    log(db, ctx, request, "survey.template_changed", t.id, t.organization_id)
    db.commit()
    return design(db, t)


@router.get("/targets")
def targets(org: UUID, db: Db, auth: Auth) -> dict[str, Any]:
    scope(db, auth, org, OPS)
    return {
        "guardian": [
            {"id": o.id, "label": o.title_en or o.slug}
            for o in db.scalars(
                select(Offering)
                .join(Location, Location.id == Offering.location_id)
                .where(Location.organization_id == org)
                .order_by(Offering.slug)
            )
        ],
        "school_coordinator": [
            {"id": p.id, "label": p.name}
            for p in db.scalars(
                select(Partner)
                .where(Partner.organization_id == org, ~Partner.archived)
                .order_by(Partner.name)
            )
        ],
    }


def recipients(db: Db, t: Template, target: UUID) -> list[tuple[UUID, UUID | None, UUID | None]]:
    today = datetime.now(UTC).date()
    active = (
        RoleAssignment.revoked_at.is_(None),
        RoleAssignment.valid_from <= today,
        (RoleAssignment.valid_to.is_(None)) | (RoleAssignment.valid_to >= today),
    )
    if t.audience == "guardian":
        o = db.scalar(
            select(Offering)
            .join(Location, Location.id == Offering.location_id)
            .where(Offering.id == target, Location.organization_id == t.organization_id)
        )
        if not o:
            raise missing()
        ids = (
            select(Guardian.user_id, Child.id)
            .select_from(Enrollment)
            .join(Child, Child.id == Enrollment.child_id)
            .join(Guardian, Guardian.household_id == Child.household_id)
            .join(User, User.id == Guardian.user_id)
            .join(RoleAssignment, RoleAssignment.user_id == User.id)
            .where(
                Enrollment.offering_id == target,
                Enrollment.status.in_(("confirmed", "active", "completed")),
                Child.archived_at.is_(None),
                User.status == UserStatus.ACTIVE,
                RoleAssignment.role == Role.GUARDIAN,
                *active,
                (
                    (RoleAssignment.scope_type == ScopeType.ORGANIZATION)
                    & (
                        (RoleAssignment.scope_id.is_(None))
                        | (RoleAssignment.scope_id == t.organization_id)
                    )
                )
                | (
                    (RoleAssignment.scope_type == ScopeType.HOUSEHOLD)
                    & (RoleAssignment.scope_id == Child.household_id)
                ),
            )
            .distinct()
        )
        return [(uid, cid, o.partner_id) for uid, cid in db.execute(ids)]
    p = db.get(Partner, target)
    if not p or p.organization_id != t.organization_id or p.archived:
        raise missing()
    users = (
        select(User.id)
        .join(RoleAssignment, RoleAssignment.user_id == User.id)
        .where(
            User.status == UserStatus.ACTIVE,
            RoleAssignment.role == Role.SCHOOL_COORDINATOR,
            RoleAssignment.scope_type == ScopeType.PARTNER,
            RoleAssignment.scope_id == target,
            *active,
        )
        .distinct()
    )
    return [(uid, None, p.id) for uid in db.scalars(users)]


def summary(db: Db, c: Campaign) -> dict[str, Any]:
    return {
        **view(c),
        "invitation_count": db.scalar(
            select(func.count(Invitation.id)).where(Invitation.campaign_id == c.id)
        ),
    }


@router.get("/campaigns")
def campaigns(org: UUID, db: Db, auth: Auth) -> list[dict[str, Any]]:
    scope(db, auth, org, OPS)
    return [
        summary(db, c)
        for c in db.scalars(
            select(Campaign)
            .join(Template)
            .where(Template.organization_id == org)
            .order_by(Campaign.open_from.desc())
        )
    ]


@router.post("/campaigns", dependencies=write)
def create(org: UUID, b: Launch, db: Db, auth: Auth, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, OPS)
    t = db.get(Template, b.template_id, with_for_update=True)
    if not t or t.organization_id != org:
        raise missing()
    if t.status != "active" or b.open_until <= b.open_from or b.open_until <= datetime.now(UTC):
        raise problem("Choose an active template and a valid future closing time.")
    audience = recipients(db, t, b.target_id)
    c = Campaign(
        **b.model_dump(),
        trigger="manual",
        target_type="offering" if t.audience == "guardian" else "partner",
        created_by=auth.user.id,
        status="scheduled",
    )
    db.add(c)
    db.flush()
    db.add_all(
        [
            Invitation(
                campaign_id=c.id,
                recipient_user_id=u,
                subject_key=child or u,
                child_id=child,
                partner_id=p,
            )
            for u, child, p in audience
        ]
    )
    log(db, ctx, request, "survey.campaign_created", c.id, org)
    db.commit()
    return summary(db, c)


@router.post("/campaigns/{cid}/open", dependencies=write)
def open_campaign(cid: UUID, db: Db, auth: Auth, request: Request) -> dict[str, Any]:
    c = db.get(Campaign, cid, with_for_update=True)
    if not c:
        raise missing()
    t = db.get_one(Template, c.template_id)
    ctx = scope(db, auth, t.organization_id, OPS)
    now = datetime.now(UTC)
    if c.status == "open":
        return summary(db, c)
    if not c.open_from <= now < c.open_until:
        raise problem("Outside the campaign window.")
    origin = get_settings().survey_response_origin
    if not origin:
        raise problem("Response collection is not enabled. Invitations remain unsent.")
    eligible = set(recipients(db, t, c.target_id))
    for i in db.scalars(select(Invitation).where(Invitation.campaign_id == cid)):
        if (i.recipient_user_id, i.child_id, i.partner_id) not in eligible:
            continue
        user = db.get_one(User, i.recipient_user_id)
        token = generate_token()
        if notify(
            db,
            "survey_invitation",
            user,
            i.id,
            {"link": origin.rstrip("/") + "/" + user.locale + "/s/" + token},
        ):
            i.token_hash = hash_token(token)
            i.sent_at = now
    c.status = "open"
    log(db, ctx, request, "survey.campaign_opened", cid, t.organization_id)
    log(db, ctx, request, "survey.invitations_sent", cid, t.organization_id)
    db.commit()
    return summary(db, c)
