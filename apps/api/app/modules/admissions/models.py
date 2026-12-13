import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, object_session

from app.core.database import Base
from app.modules.core.models import TimestampMixin, uuid_pk


class Household(Base, TimestampMixin):
    __tablename__ = "household"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200))
    primary_contact_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(50))


class Guardian(Base, TimestampMixin):
    __tablename__ = "guardian"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"), primary_key=True)
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("household.id"), index=True)
    relationship: Mapped[str] = mapped_column(String(80))
    is_billing_contact: Mapped[bool]
    is_emergency_contact: Mapped[bool]


class Child(Base, TimestampMixin):
    __tablename__ = "child"
    id: Mapped[uuid.UUID] = uuid_pk()
    household_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("household.id"), index=True)
    first_name: Mapped[str] = mapped_column(String(120))
    last_name: Mapped[str] = mapped_column(String(120))
    date_of_birth: Mapped[date]
    school_name: Mapped[str | None] = mapped_column(String(200))
    grade: Mapped[str | None] = mapped_column(String(50))
    emergency_contact: Mapped[str | None] = mapped_column(String(200))
    support_needs_note: Mapped[str | None] = mapped_column(Text)
    is_demo: Mapped[bool] = mapped_column(default=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    @property
    def photo_consent_status(self) -> str:
        from sqlalchemy import select

        from app.modules.admissions.workflow import current_documents

        db = object_session(self)
        if db:
            doc = next((d for d in current_documents(db) if d.key == "photo_video"), None)
            if doc:
                value = db.scalar(
                    select(ConsentAcceptance.accepted)
                    .where(
                        ConsentAcceptance.child_id == self.id,
                        ConsentAcceptance.consent_document_id == doc.id,
                    )
                    .order_by(ConsentAcceptance.accepted_at.desc(), ConsentAcceptance.id.desc())
                    .limit(1)
                )
                if value is not None:
                    return "granted" if value else "withdrawn"
        return "not_recorded"


class HouseholdInvitation(Base, TimestampMixin):
    __tablename__ = "household_invitation"
    id: Mapped[uuid.UUID] = uuid_pk()
    household_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("household.id"), index=True)
    email: Mapped[str] = mapped_column(String(320))
    relationship: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    granted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))


class Application(Base, TimestampMixin):
    __tablename__ = "application"
    __table_args__ = (
        Index(
            "uq_active_application",
            "child_id",
            "offering_id",
            unique=True,
            postgresql_where=text("status NOT IN ('withdrawn','declined','closed')"),
        ),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    child_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("child.id"), index=True)
    offering_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offering.id"), index=True)
    preferred_schedule: Mapped[str | None]
    source: Mapped[str]
    utm_source: Mapped[str | None]
    utm_medium: Mapped[str | None]
    utm_campaign: Mapped[str | None]
    utm_content: Mapped[str | None]
    promo_code: Mapped[str | None]
    submitted_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    status: Mapped[str]
    eligibility_result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    override_reason: Mapped[str | None]


class ApplicationInfoRequest(Base, TimestampMixin):
    __tablename__ = "application_info_request"
    id: Mapped[uuid.UUID] = uuid_pk()
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("application.id"), index=True)
    message: Mapped[str]
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    response: Mapped[str | None]


class ApplicationActivity(Base, TimestampMixin):
    __tablename__ = "application_activity"
    id: Mapped[uuid.UUID] = uuid_pk()
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("application.id"), index=True)
    action: Mapped[str]
    message: Mapped[str | None]
    internal: Mapped[bool]


class AdmissionsView(Base):
    __tablename__ = "admissions_view"
    __table_args__ = (UniqueConstraint("user_id", "name"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    name: Mapped[str]
    filters: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Offer(Base, TimestampMixin):
    __tablename__ = "offer"
    __table_args__ = (
        Index(
            "uq_application_open_offer",
            "application_id",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )
    id: Mapped[uuid.UUID] = uuid_pk()
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("application.id"), index=True)
    offered_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("user_account.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    reserves_seat: Mapped[bool]
    status: Mapped[str]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WaitlistEntry(Base, TimestampMixin):
    __tablename__ = "waitlist_entry"
    id: Mapped[uuid.UUID] = uuid_pk()
    offering_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offering.id"), index=True)
    application_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("application.id"), unique=True)
    priority: Mapped[int]
    priority_rule: Mapped[str]
    position_snapshot: Mapped[int]
    status: Mapped[str]


class Enrollment(Base, TimestampMixin):
    __tablename__ = "enrollment"
    id: Mapped[uuid.UUID] = uuid_pk()
    child_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("child.id"), index=True)
    offering_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offering.id"), index=True)
    offer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("offer.id"), unique=True)
    status: Mapped[str]
    pending_reasons: Mapped[list[str]] = mapped_column(ARRAY(String()))
    documents_received: Mapped[list[str]] = mapped_column(ARRAY(String()))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_reason: Mapped[str | None]
    transferred_to_enrollment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("enrollment.id")
    )
    funding: Mapped[str]
    sponsor_initiative_id: Mapped[uuid.UUID | None]


class OfferingRequirements(Base):
    __tablename__ = "offering_requirements"
    offering_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offering.id"), primary_key=True)
    documents: Mapped[list[str]] = mapped_column(ARRAY(String()))


class ConsentDocument(Base):
    __tablename__ = "consent_document"
    __table_args__ = (UniqueConstraint("key", "version"),)
    id: Mapped[uuid.UUID] = uuid_pk()
    key: Mapped[str]
    version: Mapped[int]
    text_sq: Mapped[str]
    text_en: Mapped[str]
    required: Mapped[bool]
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConsentAcceptance(Base):
    __tablename__ = "consent_acceptance"
    id: Mapped[uuid.UUID] = uuid_pk()
    consent_document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("consent_document.id"))
    child_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("child.id"), index=True)
    guardian_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("user_account.id"))
    accepted: Mapped[bool]
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None]


class RenewalInvitation(Base):
    __tablename__ = "renewal_invitation"
    id: Mapped[uuid.UUID] = uuid_pk()
    enrollment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrollment.id"))
    target_offering_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("offering.id"))
    status: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
