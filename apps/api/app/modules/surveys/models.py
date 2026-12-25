from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Template(Base):
    __tablename__ = "survey_template"
    __table_args__ = (UniqueConstraint("organization_id", "key", "version"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    key: Mapped[str]
    version: Mapped[int]
    title_sq: Mapped[str]
    title_en: Mapped[str]
    audience: Mapped[str]
    anonymous: Mapped[bool]
    status: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))


class Question(Base):
    __tablename__ = "survey_question"
    __table_args__ = (UniqueConstraint("template_id", "position"),)
    id: Mapped[UUID] = uuid_pk()
    template_id: Mapped[UUID] = mapped_column(ForeignKey("survey_template.id"), index=True)
    position: Mapped[int]
    type: Mapped[str]
    text_sq: Mapped[str]
    text_en: Mapped[str]
    options: Mapped[list[dict[str, str]]] = mapped_column(JSONB)
    required: Mapped[bool]
    metric_tag: Mapped[str]


class Campaign(Base):
    __tablename__ = "survey_campaign"
    id: Mapped[UUID] = uuid_pk()
    template_id: Mapped[UUID] = mapped_column(ForeignKey("survey_template.id"), index=True)
    trigger: Mapped[str]
    target_type: Mapped[str]
    target_id: Mapped[UUID]
    open_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    open_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str]
    created_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))


class Invitation(Base):
    __tablename__ = "survey_invitation"
    __table_args__ = (UniqueConstraint("campaign_id", "recipient_user_id", "subject_key"),)
    id: Mapped[UUID] = uuid_pk()
    campaign_id: Mapped[UUID] = mapped_column(ForeignKey("survey_campaign.id"), index=True)
    recipient_user_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    subject_key: Mapped[UUID]
    child_id: Mapped[UUID | None] = mapped_column(ForeignKey("child.id"))
    partner_id: Mapped[UUID | None] = mapped_column(ForeignKey("partner.id"))
    token_hash: Mapped[str | None] = mapped_column(unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
