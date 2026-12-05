from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class FamilyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HouseholdDetails(FamilyInput):
    name: str = Field(min_length=1, max_length=200)
    address: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=50)


class HouseholdCreate(HouseholdDetails):
    relationship: str = Field(default="guardian", min_length=1, max_length=80)


class HouseholdView(HouseholdDetails):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    primary_contact_user_id: UUID


class ChildDetails(FamilyInput):
    first_name: str = Field(min_length=1, max_length=120)
    last_name: str = Field(min_length=1, max_length=120)
    date_of_birth: date
    school_name: str | None = Field(default=None, max_length=200)
    grade: str | None = Field(default=None, max_length=50)
    emergency_contact: str | None = Field(default=None, max_length=200)

    @field_validator("date_of_birth")
    @classmethod
    def valid_birth_date(cls, value: date) -> date:
        if value > date.today():
            raise ValueError("Birth date cannot be in the future")
        return value


class ChildView(ChildDetails):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    household_id: UUID
    is_demo: bool
    photo_consent_status: str


class InvitationCreate(FamilyInput):
    email: EmailStr
    relationship: str = Field(default="guardian", min_length=1, max_length=80)


class InvitationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    expires_at: datetime


class InvitationAccept(FamilyInput):
    token: str = Field(min_length=20, max_length=250)


class CareNote(FamilyInput):
    support_needs_note: str | None = Field(max_length=2000)
