from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Template(Base):
    __tablename__ = "message_template"
    key: Mapped[str] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    subject_sq: Mapped[str]
    subject_en: Mapped[str]
    body_sq: Mapped[str]
    body_en: Mapped[str]
    category: Mapped[str]
    active: Mapped[bool]


class Preference(Base):
    __tablename__ = "notification_preference"
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"), primary_key=True)
    category: Mapped[str] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(primary_key=True)
    enabled: Mapped[bool]


class Consent(Base):
    __tablename__ = "marketing_consent"
    id: Mapped[UUID] = uuid_pk()
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"), index=True)
    granted: Mapped[bool]
    source: Mapped[str]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Announcement(Base):
    __tablename__ = "announcement"
    id: Mapped[UUID] = uuid_pk()
    title_sq: Mapped[str]
    title_en: Mapped[str]
    body_sq: Mapped[str]
    body_en: Mapped[str]
    category: Mapped[str]
    audience_type: Mapped[str]
    audience_id: Mapped[UUID | None]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str]


class Conversation(Base):
    __tablename__ = "conversation"
    id: Mapped[UUID] = uuid_pk()
    household_id: Mapped[UUID | None] = mapped_column(ForeignKey("household.id"))
    partner_id: Mapped[UUID | None] = mapped_column(ForeignKey("partner.id"))
    subject: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    status: Mapped[str]


class Participant(Base):
    __tablename__ = "conversation_participant"
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversation.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"), primary_key=True)
    side: Mapped[str]


class Message(Base):
    __tablename__ = "conversation_message"
    id: Mapped[UUID] = uuid_pk()
    conversation_id: Mapped[UUID] = mapped_column(ForeignKey("conversation.id"), index=True)
    sender_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    body: Mapped[str]
    file_ids: Mapped[list[str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    read_by: Mapped[dict[str, str]] = mapped_column(JSONB)


class Attempt(Base):
    __tablename__ = "delivery_attempt"
    __table_args__ = (UniqueConstraint("outbox_id", "attempt_no"),)
    id: Mapped[UUID] = uuid_pk()
    outbox_id: Mapped[UUID] = mapped_column(ForeignKey("outbox_message.id"), index=True)
    attempt_no: Mapped[int]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    result: Mapped[str]
    provider_message_id: Mapped[str | None]
