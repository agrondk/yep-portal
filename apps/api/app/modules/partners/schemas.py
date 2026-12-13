from datetime import date as Day
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, HttpUrl, model_validator

Stage = Literal[
    "lead", "contacted", "proposal_sent", "negotiating", "active", "paused", "ended", "lost"
]
Kind = Literal[
    "public_school", "private_school", "kindergarten", "ngo", "company", "sponsor", "other"
]
Short = Annotated[str, Field(min_length=1, max_length=180)]
Money = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True, str_strip_whitespace=True)


class PartnerFields(Input):
    name: Short
    type: Kind
    relationship_status: Stage = "lead"
    website: HttpUrl | None = None
    address: Short | None = None
    municipality: Short | None = None
    notes: Annotated[str, Field(max_length=4000)] | None = None
    effective_from: Day | None = None
    effective_to: Day | None = None
    can_be_cited: bool = False

    @model_validator(mode="after")
    def dates(self) -> "PartnerFields":
        if self.effective_from and self.effective_to and self.effective_from > self.effective_to:
            raise ValueError("End date precedes start date.")
        return self


class NewPartner(PartnerFields):
    organization_id: UUID


class PartnerView(NewPartner):
    id: UUID


class Contact(Input):
    name: Short
    role: Short | None = None
    email: EmailStr | None = None
    phone: Short | None = None
    is_primary: bool = False


class Activity(Input):
    type: Literal["call", "meeting", "email", "visit", "note"]
    day: Day
    summary: Annotated[str, Field(min_length=1, max_length=4000)]
    next_step: Short | None = None
    next_step_date: Day | None = None


class Group(Input):
    grade: Short
    label: Annotated[str, Field(min_length=1, max_length=80)]
    expected_children: int = Field(ge=1, le=1000)


class Option(Input):
    label: Short
    program_id: UUID
    session_minutes: int = Field(ge=1, le=1440)
    sessions_per_week_per_group: int = Field(ge=1, le=14)
    weeks_planned: int = Field(ge=1, le=104)
    start_date: Day
    regular_price: Money
    promo_price: Money | None = None
    promo_valid_until: Day | None = None
    promo_sessions_limit: int | None = Field(default=None, ge=1)
    price_basis: Literal["per_group_session", "per_child_month", "lump_sum"] = "per_group_session"
    vat_mode: Literal["included", "excluded", "not_applicable"] = "not_applicable"
    groups: list[Group] = Field(min_length=1, max_length=120)

    @model_validator(mode="after")
    def valid(self) -> "Option":
        if len({g.label.casefold() for g in self.groups}) != len(self.groups):
            raise ValueError("Group labels must be unique.")
        if self.promo_price is not None:
            if self.promo_price > self.regular_price or not (
                self.promo_valid_until or self.promo_sessions_limit
            ):
                raise ValueError(
                    "A promotion needs a limit or end date and cannot exceed the regular price."
                )
        elif self.promo_valid_until or self.promo_sessions_limit:
            raise ValueError("Set a promotional price.")
        if self.promo_sessions_limit and self.price_basis != "per_group_session":
            raise ValueError("Session limits apply only to per-group/session pricing.")
        return self


class Section(Input):
    key: Literal[
        "intro",
        "about_us",
        "program",
        "session_flow",
        "schedule",
        "responsibilities",
        "investment",
        "terms",
        "next_steps",
    ]
    body_sq: Annotated[str, Field(max_length=5000)] = ""
    body_en: Annotated[str, Field(max_length=5000)] = ""


class Quote(Input):
    partner_id: UUID
    title: Short
    language: Literal["sq", "en"] = "sq"
    valid_until: Day
    options: list[Option] = Field(min_length=1, max_length=10)
    sections: list[Section] = Field(default_factory=list, max_length=9)

    @model_validator(mode="after")
    def unique(self) -> "Quote":
        if len({s.key for s in self.sections}) != len(self.sections):
            raise ValueError("Duplicate proposal section.")
        return self


class Accept(Input):
    option_id: UUID


class DirectAgreement(Input):
    partner_id: UUID
    title: Short
    language: Literal["sq", "en"] = "sq"
    option: Option


class AgreementEdit(Input):
    start_date: Day
    end_date: Day
    payment_terms_days: int = Field(ge=0, le=365)
    file_id: UUID | None = None


class Activate(Input):
    location_id: UUID
    age_min: int = Field(ge=0, le=100)
    age_max: int = Field(ge=0, le=100)


class Decision(Input):
    action: Literal["confirm", "dispute"]
    reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None
