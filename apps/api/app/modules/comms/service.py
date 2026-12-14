"""Transactional notification rendering and bounded delivery; no network I/O on enqueue."""

import re
import smtplib
import ssl
from datetime import UTC, date, datetime
from email.message import EmailMessage
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.audit import AuditInput, record
from app.core.config import Settings
from app.modules.admissions.models import Guardian
from app.modules.comms.models import Attempt, Consent, Preference, Template
from app.modules.core.models import OutboxMessage, Role, RoleAssignment, ScopeType, User, UserStatus
from app.modules.finance.models import FinancialDocument, Party


def now() -> datetime:
    return datetime.now(UTC)


def event(db: Session, action: str, key: UUID | None, user: UUID | None = None) -> None:
    record(
        db,
        AuditInput(
            action=action,
            entity_type=action.split(".")[0],
            entity_id=key,
            actor_id=user,
            actor_type="user" if user else "system",
        ),
    )


def template(db: Session, key: str, channel: str) -> Template | None:
    return db.scalar(
        select(Template)
        .where(Template.key == key, Template.channel == channel)
        .order_by(Template.version.desc())
        .limit(1)
    )


def render(text: str, values: dict[str, Any]) -> str:
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(values.get(m[1], "")), text)


def consent(db: Session, user: UUID) -> bool:
    return bool(
        db.scalar(
            select(Consent.granted)
            .where(Consent.user_id == user)
            .order_by(Consent.at.desc(), Consent.id.desc())
            .limit(1)
        )
    )


def allowed(db: Session, user: UUID, cat: str, ch: str) -> bool:
    if cat == "marketing" and not consent(db, user):
        return False
    p = db.get(Preference, (user, cat, ch))
    return (cat == "essential" and ch == "email") or not p or p.enabled


def notify(
    db: Session, key: str, user: User, identity: UUID, values: dict[str, Any] | None = None
) -> int:
    if user.status != UserStatus.ACTIVE:
        return 0
    values = values or {}
    count = 0
    for ch in ("email", "in_app"):
        t = template(db, key, ch)
        if not t or not t.active or not allowed(db, user.id, t.category, ch):
            continue
        sq = user.locale == "sq"
        data = {
            **values,
            "subject": render(t.subject_sq if sq else t.subject_en, values),
            "message": render(t.body_sq if sq else t.body_en, values),
            "category": t.category,
            "version": t.version,
        }
        mid = db.scalar(
            insert(OutboxMessage)
            .values(
                channel=ch,
                template_key=key,
                locale=user.locale,
                recipient_user_id=user.id,
                recipient_email=user.email if ch == "email" else None,
                payload=data,
                dedupe_key=f"{key}:{identity}:{user.id}:{ch}",
                status="available" if ch == "in_app" else "queued",
                attempts=0,
                created_at=now(),
            )
            .on_conflict_do_nothing(index_elements=["dedupe_key"])
            .returning(OutboxMessage.id)
        )
        if mid:
            event(db, "notification.queued", mid)
            count += 1
    return count


def partners(db: Session, key: UUID, event_key: str, ref: UUID) -> None:
    today = date.today()
    for u in db.scalars(
        select(User)
        .join(RoleAssignment, RoleAssignment.user_id == User.id)
        .where(
            RoleAssignment.scope_type == ScopeType.PARTNER,
            RoleAssignment.scope_id == key,
            RoleAssignment.role == Role.SCHOOL_COORDINATOR,
            RoleAssignment.revoked_at.is_(None),
            RoleAssignment.valid_from <= today,
            or_(RoleAssignment.valid_to.is_(None), RoleAssignment.valid_to >= today),
        )
        .distinct()
    ):
        notify(db, event_key, u, ref)


def family(db: Session, hid: UUID | None, key: str, ref: UUID, billing: bool = False) -> None:
    if not hid:
        return
    q = select(User).join(Guardian, Guardian.user_id == User.id).where(Guardian.household_id == hid)
    if billing:
        q = q.where(Guardian.is_billing_contact)
    for u in db.scalars(q):
        notify(db, key, u, ref)


def invoice(db: Session, d: FinancialDocument, key: str) -> None:
    p = db.get_one(Party, d.party_id)
    if p.type == "household":
        family(db, p.ref_id, key, d.id, True)
    elif p.type == "partner" and p.ref_id:
        partners(db, p.ref_id, key, d.id)


def visitor(db: Session, email: str, key: str, ref: UUID, language: str) -> None:
    from app.core.outbox import enqueue

    user = db.scalar(select(User).where(User.email == email))
    if user:
        notify(db, key, user, ref)
        return
    t = template(db, key, "email")
    if t and t.active:
        sq = not language.lower().startswith("en")
        enqueue(
            db,
            template_key=key,
            locale="sq" if sq else "en",
            recipient_email=email,
            payload={
                "subject": t.subject_sq if sq else t.subject_en,
                "message": t.body_sq if sq else t.body_en,
            },
            dedupe_key=f"{key}:{ref}",
        )
        event(db, "notification.queued", ref)


class DeliveryAdapter(Protocol):
    def send(self, row: OutboxMessage) -> str: ...


class SMTPAdapter:
    def __init__(self, settings: Settings):
        self.s = settings

    def send(self, row: OutboxMessage) -> str:
        s = self.s
        if not row.recipient_email:
            raise ValueError("Missing email address")
        m = EmailMessage()
        m["From"] = s.smtp_from
        m["To"] = row.recipient_email
        m["Subject"] = " ".join(str(row.payload.get("subject", row.template_key)).splitlines())
        m["Message-ID"] = f"<{row.id}@{s.smtp_from.split('@')[-1]}>"
        m.set_content(str(row.payload.get("message", row.payload)))
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as conn:
            conn.starttls(context=ssl.create_default_context())
            conn.login(s.smtp_username, s.smtp_password.get_secret_value())
            conn.send_message(m)
        return str(m["Message-ID"])


def deliver(db: Session, row: OutboxMessage, adapter: DeliveryAdapter | None) -> None:
    row.attempts += 1
    provider = None
    row.last_error = None
    if row.recipient_user_id and not allowed(
        db, row.recipient_user_id, row.payload.get("category", "essential"), row.channel
    ):
        row.status = "suppressed"
    elif row.channel != "email":
        row.status = "failed"
        row.last_error = "Unsupported channel"
    elif adapter is None:
        row.status = "dev_captured"
    else:
        try:
            provider = adapter.send(row)
            row.status = "sent"
            row.sent_at = now()
        except (OSError, ValueError, smtplib.SMTPException) as exc:
            row.last_error = type(exc).__name__
            row.status = "failed" if row.attempts >= 3 else "queued"
    db.add(
        Attempt(
            outbox_id=row.id,
            attempt_no=row.attempts,
            at=now(),
            result=row.status,
            provider_message_id=provider,
        )
    )
    event(db, "notification." + ("failed" if row.last_error else row.status), row.id)
