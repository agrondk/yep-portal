from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.modules.admissions.schemas import FamilyInput


class DraftFields(FamilyInput):
    preferred_schedule: str | None = Field(None, max_length=500)
    utm_source: str | None = Field(None, max_length=160)
    utm_medium: str | None = Field(None, max_length=160)
    utm_campaign: str | None = Field(None, max_length=160)
    utm_content: str | None = Field(None, max_length=160)
    promo_code: str | None = Field(None, max_length=80)


class Draft(DraftFields):
    child_id: UUID
    offering_id: UUID


class Review(FamilyInput):
    action: Literal["review", "request_info", "decline", "waitlist", "override", "note", "reorder"]
    message: str = Field("", max_length=2000)
    priority: int = Field(0, ge=0, le=1000)


class Message(FamilyInput):
    message: str = Field(min_length=1, max_length=2000)


class OfferInput(FamilyInput):
    application_id: UUID
    expires_at: AwareDatetime
    reserves_seat: bool = True


class FromDB(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Eligibility(BaseModel):
    age: int
    minimum: int
    maximum: int
    reference_date: str
    eligible: bool


class Activity(FromDB):
    action: str
    message: str | None
    created_at: datetime


class Question(FromDB):
    id: UUID
    message: str
    response: str | None


class ApplicationView(FromDB):
    id: UUID
    child_id: UUID
    offering_id: UUID
    status: str
    source: str
    preferred_schedule: str | None
    eligibility_result: Eligibility
    child_name: str = ""
    offering_name: str = ""
    history: list[Activity] = []
    questions: list[Question] = []


class OfferView(FromDB):
    id: UUID
    application_id: UUID
    status: str
    reserves_seat: bool
    expires_at: datetime


class WaitView(FromDB):
    application_id: UUID
    priority: int
    position_snapshot: int
    priority_rule: str
    status: str


class EnrollmentView(FromDB):
    id: UUID
    child_id: UUID
    offering_id: UUID
    status: str
    funding: str
    pending_reasons: list[str]


class RegisterAction(FamilyInput):
    action: Literal["activate", "cancel", "complete", "transfer", "document_received"]
    reason: str = Field("", max_length=500)
    target_enrollment_id: UUID | None = None


class Documents(FamilyInput):
    documents: list[str] = Field(max_length=25)


class ConsentInput(FamilyInput):
    key: Literal["participation_terms", "photo_video", "data_processing"]
    text_sq: str = Field(min_length=1, max_length=25000)
    text_en: str = Field(min_length=1, max_length=25000)
    required: bool
    effective_from: AwareDatetime


class ConsentView(ConsentInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    version: int


class Decision(FamilyInput):
    child_id: UUID
    consent_document_id: UUID
    accepted: bool


class DecisionView(Decision):
    model_config = ConfigDict(from_attributes=True)
    accepted_at: datetime


class Consents(BaseModel):
    documents: list[ConsentView]
    history: list[DecisionView]


class RenewalInput(FamilyInput):
    enrollment_id: UUID
    target_offering_id: UUID
    expires_at: AwareDatetime


class RenewalView(RenewalInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    status: str


class SavedFilter(FamilyInput):
    name: str = Field(min_length=1, max_length=80)
    q: str = Field("", max_length=120)
    status: str = Field("", max_length=30)
    offering_id: UUID | None = None
