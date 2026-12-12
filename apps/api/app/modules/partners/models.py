from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Partner(Base):
    __tablename__ = "partner"
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    name: Mapped[str]
    type: Mapped[str]
    relationship_status: Mapped[str]
    website: Mapped[str | None]
    address: Mapped[str | None]
    municipality: Mapped[str | None]
    notes: Mapped[str | None]
    effective_from: Mapped[date | None]
    effective_to: Mapped[date | None]
    can_be_cited: Mapped[bool]
    archived: Mapped[bool] = mapped_column(default=False)


class PartnerContact(Base):
    __tablename__ = "partner_contact"
    __table_args__ = (
        Index(
            "uq_partner_primary_contact",
            "partner_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
    )
    id: Mapped[UUID] = uuid_pk()
    partner_id: Mapped[UUID] = mapped_column(ForeignKey("partner.id"), index=True)
    name: Mapped[str]
    role: Mapped[str | None]
    email: Mapped[str | None]
    phone: Mapped[str | None]
    is_primary: Mapped[bool]


class PartnerActivity(Base):
    __tablename__ = "partner_activity"
    id: Mapped[UUID] = uuid_pk()
    partner_id: Mapped[UUID] = mapped_column(ForeignKey("partner.id"), index=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    type: Mapped[str]
    day: Mapped[date] = mapped_column("date")
    summary: Mapped[str]
    next_step: Mapped[str | None]
    next_step_date: Mapped[date | None]


class Proposal(Base):
    __tablename__ = "proposal"
    id: Mapped[UUID] = uuid_pk()
    partner_id: Mapped[UUID] = mapped_column(ForeignKey("partner.id"), index=True)
    number: Mapped[str] = mapped_column(unique=True)
    title: Mapped[str]
    language: Mapped[str]
    status: Mapped[str]
    valid_until: Mapped[date]
    prepared_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    version: Mapped[int]
    supersedes_id: Mapped[UUID | None] = mapped_column(ForeignKey("proposal.id"), unique=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProposalOption(Base):
    __tablename__ = "proposal_option"
    id: Mapped[UUID] = uuid_pk()
    proposal_id: Mapped[UUID] = mapped_column(
        ForeignKey("proposal.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int]
    label: Mapped[str]
    program_id: Mapped[UUID] = mapped_column(ForeignKey("program.id"))
    session_minutes: Mapped[int]
    sessions_per_week_per_group: Mapped[int]
    weeks_planned: Mapped[int]
    start_date: Mapped[date]
    regular_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    promo_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    promo_valid_until: Mapped[date | None]
    promo_sessions_limit: Mapped[int | None]
    price_basis: Mapped[str]
    vat_mode: Mapped[str]
    chosen: Mapped[bool] = mapped_column(default=False)


class ProposalGroup(Base):
    __tablename__ = "proposal_group"
    id: Mapped[UUID] = uuid_pk()
    option_id: Mapped[UUID] = mapped_column(
        ForeignKey("proposal_option.id", ondelete="CASCADE"), index=True
    )
    grade: Mapped[str]
    label: Mapped[str]
    expected_children: Mapped[int]


class ProposalSection(Base):
    __tablename__ = "proposal_section"
    id: Mapped[UUID] = uuid_pk()
    proposal_id: Mapped[UUID] = mapped_column(
        ForeignKey("proposal.id", ondelete="CASCADE"), index=True
    )
    key: Mapped[str]
    position: Mapped[int]
    body_sq: Mapped[str]
    body_en: Mapped[str]


class Agreement(Base):
    __tablename__ = "agreement"
    id: Mapped[UUID] = uuid_pk()
    partner_id: Mapped[UUID] = mapped_column(ForeignKey("partner.id"), index=True)
    proposal_id: Mapped[UUID | None] = mapped_column(ForeignKey("proposal.id"), unique=True)
    option_id: Mapped[UUID | None] = mapped_column(ForeignKey("proposal_option.id"))
    standalone: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    number: Mapped[str] = mapped_column(unique=True)
    start_date: Mapped[date]
    end_date: Mapped[date]
    payment_terms_days: Mapped[int]
    billing_cycle: Mapped[str] = mapped_column(default="monthly")
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_id: Mapped[UUID | None] = mapped_column(ForeignKey("file_object.id"))
    status: Mapped[str]
    offering_id: Mapped[UUID | None] = mapped_column(ForeignKey("offering.id"), unique=True)


class AgreementPrice(Base):
    __tablename__ = "agreement_price"
    agreement_id: Mapped[UUID] = mapped_column(ForeignKey("agreement.id"), primary_key=True)
    program_id: Mapped[UUID] = mapped_column(ForeignKey("program.id"))
    price_basis: Mapped[str]
    regular_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    promo_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    promo_valid_until: Mapped[date | None]
    promo_sessions_limit: Mapped[int | None]
    vat_mode: Mapped[str]


class RosterImport(Base):
    __tablename__ = "institution_roster_import"
    id: Mapped[UUID] = uuid_pk()
    cohort_id: Mapped[UUID] = mapped_column(ForeignKey("cohort.id"), index=True)
    partner_id: Mapped[UUID] = mapped_column(ForeignKey("partner.id"))
    prepared_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    rows: Mapped[list[dict[str, str]]] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    committed: Mapped[bool] = mapped_column(default=False)
    imported: Mapped[int] = mapped_column(default=0)


class SessionConfirmation(Base):
    __tablename__ = "session_confirmation"
    __table_args__ = (
        CheckConstraint("status in ('confirmed','disputed')", name="terminal_decision"),
    )
    session_id: Mapped[UUID] = mapped_column(ForeignKey("session.id"), primary_key=True)
    partner_id: Mapped[UUID] = mapped_column(ForeignKey("partner.id"), index=True)
    status: Mapped[str]
    confirmed_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None]


class InstitutionalIdentity(Base):
    __tablename__ = "institutional_identity"
    __table_args__ = (UniqueConstraint("partner_id", "external_id"),)
    child_id: Mapped[UUID] = mapped_column(ForeignKey("child.id"), primary_key=True)
    partner_id: Mapped[UUID] = mapped_column(ForeignKey("partner.id"))
    external_id: Mapped[str]


class ProposalBrand(Base):
    __tablename__ = "proposal_brand"
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), primary_key=True)
    logo: Mapped[bytes]
