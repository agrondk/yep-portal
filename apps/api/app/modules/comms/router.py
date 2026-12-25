from datetime import date
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import AwareDatetime, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.authorization import current_assignments
from app.modules.admissions.models import Child, Enrollment, Guardian
from app.modules.catalog.models import Offering, Program
from app.modules.comms.models import (
    Announcement,
    Attempt,
    Consent,
    Conversation,
    Message,
    Participant,
    Preference,
    Template,
)
from app.modules.comms.service import allowed, consent, event, notify, now, render, template
from app.modules.core.models import (
    FileObject,
    Location,
    OutboxMessage,
    Role,
    ScopeType,
    User,
    UserStatus,
)
from app.modules.finance.router import Db, missing, problem, write
from app.modules.finance.schemas import Data, Name
from app.modules.inventory.router import Auth, view
from app.modules.partners.models import Partner
from app.modules.scheduling.models import Cohort, CohortEnrollment

router = APIRouter(tags=["communications"])
Channel = Literal["email", "in_app"]
Category = Literal["essential", "marketing"]
Audience = Literal["cohort", "partner", "offering", "program", "all_guardians"]
Text = Annotated[str, Field(min_length=1, max_length=12000)]


class Copy(Data):
    subject_en: Name
    subject_sq: Name
    body_en: Text
    body_sq: Text


class TemplateIn(Copy):
    key: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.]{1,80}$")]
    channel: Channel
    category: Category
    active: bool = True


class Preview(Copy):
    sample: dict[str, str] = Field(default_factory=dict)


class Pref(Data):
    category: Category
    channel: Channel
    enabled: bool


class Opt(Data):
    granted: bool


class Target(Data):
    audience_type: Audience
    audience_id: UUID | None = None
    category: Category = "essential"


class News(Target):
    title_sq: Name
    title_en: Name
    body_sq: Text
    body_en: Text
    scheduled_for: AwareDatetime | None = None


class Chat(Data):
    subject: Name
    recipient_id: UUID
    household_id: UUID | None = None
    partner_id: UUID | None = None


class Note(Data):
    body: Text
    file_ids: Annotated[list[UUID], Field(max_length=10)] = Field(default_factory=list)


def admin(db: Session, auth: Auth) -> None:
    if not any(
        a.role == Role.OWNER_ADMIN and a.scope_type == ScopeType.ORGANIZATION and a.scope_id is None
        for a in current_assignments(db, auth.user.id)
    ):
        raise missing()


def copies(b: Copy, values: dict[str, str]) -> dict[str, str]:
    return {
        k: render(getattr(b, k), values) for k in ("subject_en", "subject_sq", "body_en", "body_sq")
    }


@router.get("/comms/templates")
def templates(auth: Auth, db: Db) -> list[dict[str, Any]]:
    admin(db, auth)
    return [
        view(t)
        for t in db.scalars(
            select(Template)
            .distinct(Template.key, Template.channel)
            .order_by(Template.key, Template.channel, Template.version.desc())
        )
    ]


@router.post("/comms/templates/preview", dependencies=write)
def preview(b: Preview, auth: Auth, db: Db) -> dict[str, str]:
    admin(db, auth)
    return copies(b, b.sample)


@router.put("/comms/templates", dependencies=write)
def save_template(b: TemplateIn, auth: Auth, db: Db) -> dict[str, Any]:
    admin(db, auth)
    # Serialize first-version creation as well as edits.
    from sqlalchemy import text

    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": "template:" + b.key + ":" + b.channel},
    )
    old = template(db, b.key, b.channel)
    if b.key == "household.invitation" or b.key.startswith(("auth.", "password.", "verification.")):
        raise problem("Authentication templates are managed separately.")
    if old and old.category != b.category:
        raise problem("Cannot change an event's consent category.")
    if old and old.category == "essential" and b.channel == "email" and not b.active:
        raise problem("Essential emails must remain active.")
    t = Template(**b.model_dump(), version=old.version + 1 if old else 1)
    db.add(t)
    event(db, "template.changed", None, auth.user.id)
    db.commit()
    return view(t)


@router.delete("/comms/templates/{key}/{channel}", dependencies=write)
def archive(key: str, channel: Channel, auth: Auth, db: Db) -> dict[str, Any]:
    admin(db, auth)
    old = template(db, key, channel)
    if not old:
        raise missing()
    data = view(old, "version")
    data["active"] = False
    return save_template(TemplateIn.model_validate(data), auth, db)


@router.get("/me/preferences")
def prefs(auth: Auth, db: Db) -> dict[str, Any]:
    return {
        "marketing_consent": consent(db, auth.user.id),
        "channels": [
            {
                "category": cat,
                "channel": ch,
                "enabled": p.enabled
                if (p := db.get(Preference, (auth.user.id, cat, ch)))
                else True,
            }
            for cat in ("essential", "marketing")
            for ch in ("email", "in_app")
        ],
    }


@router.put("/me/preferences", dependencies=write)
def preference(b: Pref, auth: Auth, db: Db) -> dict[str, Any]:
    if b.category == "essential" and b.channel == "email" and not b.enabled:
        raise problem("Essential email cannot be disabled.")
    db.merge(Preference(user_id=auth.user.id, **b.model_dump()))
    event(db, "preference.changed", auth.user.id, auth.user.id)
    db.commit()
    return prefs(auth, db)


@router.post("/me/marketing-consent", dependencies=write)
def opt(b: Opt, auth: Auth, db: Db) -> dict[str, Any]:
    db.get_one(User, auth.user.id, with_for_update=True)
    db.add(Consent(user_id=auth.user.id, source="portal", at=now(), granted=b.granted))
    event(db, "marketing_consent.changed", auth.user.id, auth.user.id)
    db.commit()
    return prefs(auth, db)


@router.get("/me/notifications")
def inbox(auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [
        {
            "id": r.id,
            "subject": r.payload.get("subject"),
            "body": r.payload.get("message"),
            "at": r.created_at,
        }
        for r in db.scalars(
            select(OutboxMessage)
            .where(
                OutboxMessage.recipient_user_id == auth.user.id,
                OutboxMessage.channel == "in_app",
                OutboxMessage.status == "available",
            )
            .order_by(OutboxMessage.created_at.desc())
            .limit(200)
        )
    ]


@router.get("/comms/deliveries")
def deliveries(auth: Auth, db: Db) -> list[dict[str, Any]]:
    admin(db, auth)
    out = []
    for r in db.scalars(select(OutboxMessage).order_by(OutboxMessage.created_at.desc()).limit(250)):
        info = view(r, "payload")
        info["history"] = [
            view(a)
            for a in db.scalars(
                select(Attempt).where(Attempt.outbox_id == r.id).order_by(Attempt.attempt_no)
            )
        ]
        # Never expose invitation codes, reset tokens or raw payloads through a log.
        if (
            r.status == "dev_captured"
            and "version" in r.payload
            and r.template_key != "survey_invitation"
        ):
            info.update(subject=r.payload["subject"], body=r.payload["message"])
        out.append(info)
    return out


@router.post("/comms/deliveries/{key}/retry", dependencies=write)
def retry(key: UUID, auth: Auth, db: Db) -> dict[str, str]:
    admin(db, auth)
    r = db.get(OutboxMessage, key, with_for_update=True)
    if not r or r.status != "failed":
        raise problem("Only failed deliveries can be retried.")
    r.status = "queued"
    event(db, "notification.retry_requested", r.id, auth.user.id)
    db.commit()
    return {"status": r.status}


def audience(db: Session, kind: str, key: UUID | None) -> list[User]:
    q = (
        select(User)
        .join(Guardian, Guardian.user_id == User.id)
        .where(User.status == UserStatus.ACTIVE)
    )
    if kind == "all_guardians":
        if key:
            raise problem("All guardians takes no target ID.")
    else:
        if not key:
            raise problem("Choose a target.")
        q = (
            q.join(Child, Child.household_id == Guardian.household_id)
            .join(Enrollment, Enrollment.child_id == Child.id)
            .join(Offering, Offering.id == Enrollment.offering_id)
            .where(Enrollment.status == "confirmed")
        )
        if kind in ("cohort", "partner"):
            q = (
                q.join(CohortEnrollment, CohortEnrollment.enrollment_id == Enrollment.id)
                .join(Cohort, Cohort.id == CohortEnrollment.cohort_id)
                .where(
                    CohortEnrollment.joined_on <= date.today(),
                    or_(
                        CohortEnrollment.left_on.is_(None), CohortEnrollment.left_on > date.today()
                    ),
                    Cohort.id == key if kind == "cohort" else Cohort.partner_id == key,
                )
            )
        else:
            q = q.where(Offering.id == key if kind == "offering" else Offering.program_id == key)
    return list(db.scalars(q.distinct().order_by(User.id)))


@router.get("/comms/audiences")
def targets(auth: Auth, db: Db) -> dict[str, Any]:
    admin(db, auth)
    return {
        "cohort": [[c.id, c.code] for c in db.scalars(select(Cohort))],
        "partner": [[p.id, p.name] for p in db.scalars(select(Partner).where(~Partner.archived))],
        "program": [[p.id, p.name_en] for p in db.scalars(select(Program))],
        "offering": [
            [o.id, f"{p.name_en} / {o.start_date}"]
            for o, p in db.execute(select(Offering, Program).join(Program))
        ],
    }


@router.post("/comms/announcements/preview", dependencies=write)
def estimate(b: Target, auth: Auth, db: Db) -> dict[str, int]:
    admin(db, auth)
    return {
        "recipients": sum(
            any(allowed(db, u.id, b.category, ch) for ch in ("email", "in_app"))
            for u in audience(db, b.audience_type, b.audience_id)
        )
    }


@router.get("/comms/announcements")
def news(auth: Auth, db: Db) -> list[dict[str, Any]]:
    admin(db, auth)
    return [
        view(a)
        for a in db.scalars(select(Announcement).order_by(Announcement.scheduled_for.desc()))
    ]


@router.post("/comms/announcements", dependencies=write)
def compose(b: News, auth: Auth, db: Db) -> dict[str, Any]:
    estimate(Target(**b.model_dump(include={"audience_type", "audience_id", "category"})), auth, db)
    if b.scheduled_for and b.scheduled_for <= now():
        raise problem("Schedule a future time.")
    a = Announcement(
        **b.model_dump(),
        created_by=auth.user.id,
        status="scheduled" if b.scheduled_for else "draft",
    )
    db.add(a)
    db.flush()
    event(db, "announcement.created", a.id, auth.user.id)
    if b.scheduled_for:
        event(db, "announcement.scheduled", a.id, auth.user.id)
    db.commit()
    return view(a)


def dispatch(db: Session, a: Announcement) -> None:
    if a.sent_at:
        return
    for u in audience(db, a.audience_type, a.audience_id):
        sq = u.locale == "sq"
        notify(
            db,
            "announcement." + a.category,
            u,
            a.id,
            {"title": a.title_sq if sq else a.title_en, "body": a.body_sq if sq else a.body_en},
        )
    a.status = "sent"
    a.sent_at = now()
    event(db, "announcement.sent", a.id, a.created_by)


@router.post("/comms/announcements/{key}/send", dependencies=write)
def send(key: UUID, auth: Auth, db: Db) -> dict[str, Any]:
    admin(db, auth)
    a = db.get(Announcement, key, with_for_update=True)
    if not a:
        raise missing()
    dispatch(db, a)
    db.commit()
    return view(a)


def scheduled(db: Session) -> int:
    rows = list(
        db.scalars(
            select(Announcement)
            .where(Announcement.status == "scheduled", Announcement.scheduled_for <= now())
            .order_by(Announcement.scheduled_for)
            .with_for_update(skip_locked=True)
            .limit(50)
        )
    )
    for a in rows:
        dispatch(db, a)
    return len(rows)


# Resolve both sides at access time, including after a role or enrollment changes.
def sides(db: Session, u: User, hid: UUID | None, pid: UUID | None) -> set[str]:
    if u.status != UserStatus.ACTIVE or bool(hid) == bool(pid):
        return set()
    grants = current_assignments(db, u.id)
    roles = {a.role for a in grants}
    if Role.STUDENT in roles:
        return set()
    if Role.GUARDIAN in roles:
        g = db.get(Guardian, u.id)
        return {"external"} if hid and g and g.household_id == hid else set()
    if Role.SCHOOL_COORDINATOR in roles:
        return (
            {"external"}
            if pid
            and any(
                a.role == Role.SCHOOL_COORDINATOR
                and a.scope_type == ScopeType.PARTNER
                and a.scope_id == pid
                for a in grants
            )
            else set()
        )
    orgs = set()
    groups: set[UUID] = set()
    if pid:
        p = db.get(Partner, pid)
        if not p or p.archived:
            return set()
        orgs.add(p.organization_id)
        groups.update(db.scalars(select(Cohort.id).where(Cohort.partner_id == pid)))
    if hid:
        from app.modules.admissions.models import Household

        if not db.get(Household, hid):
            return set()
        enroll = (
            select(Enrollment.id)
            .join(Child)
            .where(Child.household_id == hid, Enrollment.status == "confirmed")
        )
        orgs.update(
            db.scalars(
                select(Location.organization_id)
                .join(Offering, Offering.location_id == Location.id)
                .join(Enrollment, Enrollment.offering_id == Offering.id)
                .where(Enrollment.id.in_(enroll))
            )
        )
        groups.update(
            db.scalars(
                select(CohortEnrollment.cohort_id).where(
                    CohortEnrollment.enrollment_id.in_(enroll),
                    CohortEnrollment.joined_on <= date.today(),
                    or_(
                        CohortEnrollment.left_on.is_(None), CohortEnrollment.left_on > date.today()
                    ),
                )
            )
        )
    for a in grants:
        if (
            a.role in (Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR)
            and a.scope_type == ScopeType.ORGANIZATION
            and (a.scope_id is None or a.scope_id in orgs)
        ):
            return {"staff"}
        if a.role == Role.INSTRUCTOR and a.scope_type == ScopeType.COHORT and a.scope_id in groups:
            return {"staff"}
    return set()


def access(db: Session, key: UUID, uid: UUID, lock: bool = False) -> Conversation:
    c = db.get(Conversation, key, with_for_update=lock)
    if not c:
        raise missing()
    parts = list(db.scalars(select(Participant).where(Participant.conversation_id == key)))
    if uid not in [x.user_id for x in parts] or any(
        p.side not in sides(db, db.get_one(User, p.user_id), c.household_id, c.partner_id)
        for p in parts
    ):
        raise missing()
    return c


@router.get("/conversations/contacts")
def contacts(
    auth: Auth, db: Db, household_id: UUID | None = None, partner_id: UUID | None = None
) -> dict[str, Any]:
    g = db.get(Guardian, auth.user.id)
    hid = household_id or (g.household_id if g else None)
    partners = [
        a.scope_id
        for a in current_assignments(db, auth.user.id)
        if a.role == Role.SCHOOL_COORDINATOR and a.scope_type == ScopeType.PARTNER and a.scope_id
    ]
    pid = partner_id or (partners[0] if partners and not hid else None)
    side = sides(db, auth.user, hid, pid)
    peers = (
        [
            {"id": u.id, "label": u.email}
            for u in db.scalars(select(User).where(User.status == UserStatus.ACTIVE))
            if u.id != auth.user.id
            and ({"staff"} if side == {"external"} else {"external"}) == sides(db, u, hid, pid)
        ]
        if side
        else []
    )
    return {"household_id": hid, "partner_id": pid, "partners": partners, "contacts": peers}


@router.post("/conversations", dependencies=write)
def create_chat(b: Chat, auth: Auth, db: Db) -> dict[str, Any]:
    u = db.get(User, b.recipient_id)
    one = sides(db, auth.user, b.household_id, b.partner_id)
    two = sides(db, u, b.household_id, b.partner_id) if u else set()
    if auth.user.id == b.recipient_id or one | two != {"staff", "external"}:
        raise missing()
    c = Conversation(
        **b.model_dump(exclude={"recipient_id"}), created_by=auth.user.id, status="open"
    )
    db.add(c)
    db.flush()
    for uid, side in ((auth.user.id, one), (b.recipient_id, two)):
        db.add(Participant(conversation_id=c.id, user_id=uid, side=next(iter(side))))
    event(db, "conversation.created", c.id, auth.user.id)
    db.commit()
    return view(c)


@router.get("/conversations")
def chats(auth: Auth, db: Db) -> list[dict[str, Any]]:
    from app.core.errors import AppError

    out = []
    for c in db.scalars(
        select(Conversation).join(Participant).where(Participant.user_id == auth.user.id)
    ):
        try:
            access(db, c.id, auth.user.id)
        except AppError:
            continue
        out.append(view(c))
    return out


@router.get("/conversations/{key}/messages")
def messages(key: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    access(db, key, auth.user.id)
    return [
        view(m)
        for m in db.scalars(
            select(Message)
            .where(Message.conversation_id == key)
            .order_by(Message.created_at, Message.id)
        )
    ]


@router.post("/conversations/{key}/read", dependencies=write)
def read(key: UUID, auth: Auth, db: Db) -> dict[str, bool]:
    access(db, key, auth.user.id, True)
    for m in db.scalars(select(Message).where(Message.conversation_id == key)):
        if str(auth.user.id) not in m.read_by:
            m.read_by = {**m.read_by, str(auth.user.id): now().isoformat()}
    db.commit()
    return {"read": True}


@router.post("/conversations/{key}/messages", dependencies=write)
def reply(key: UUID, b: Note, auth: Auth, db: Db) -> dict[str, Any]:
    c = access(db, key, auth.user.id, True)
    if c.status != "open":
        raise problem("Conversation closed.")
    for fid in b.file_ids:
        f = db.get(FileObject, fid)
        if (
            not f
            or f.deleted_at
            or f.owner_entity_type != "conversation"
            or f.owner_entity_id != key
            or f.uploaded_by != auth.user.id
        ):
            raise missing()
    m = Message(
        conversation_id=key,
        sender_id=auth.user.id,
        body=b.body,
        file_ids=list(map(str, b.file_ids)),
        created_at=now(),
        read_by={str(auth.user.id): now().isoformat()},
    )
    db.add(m)
    db.flush()
    for pid in db.scalars(
        select(Participant.user_id).where(
            Participant.conversation_id == key, Participant.user_id != auth.user.id
        )
    ):
        notify(db, "conversation.message", db.get_one(User, pid), m.id)
    db.commit()
    return view(m)


@router.post("/conversations/{key}/close", dependencies=write)
def close(key: UUID, auth: Auth, db: Db) -> dict[str, Any]:
    c = access(db, key, auth.user.id, True)
    c.status = "closed"
    event(db, "conversation.closed", key, auth.user.id)
    db.commit()
    return view(c)
