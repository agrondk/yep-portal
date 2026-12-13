from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CohortDetails(Input):
    code: str = Field(min_length=1, max_length=80)
    capacity: int = Field(gt=0)
    room_id: UUID | None = None
    equipment_notes: str | None = Field(default=None, max_length=2000)


class CohortCreate(CohortDetails):
    offering_id: UUID


class CohortView(CohortCreate):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    location_id: UUID
    partner_id: UUID | None
    status: str
    allowed_actions: list[str] = []


class Transition(Input):
    action: Literal["start", "finish", "cancel"]


class InstructorInput(Input):
    user_id: UUID
    role: Literal["lead", "assistant"] = "lead"
    valid_from: date = Field(default_factory=date.today)
    valid_to: date | None = None

    @model_validator(mode="after")
    def dates(self) -> "InstructorInput":
        if self.valid_to and self.valid_to < self.valid_from:
            raise ValueError("End date precedes start date")
        return self


class InstructorView(InstructorInput):
    warnings: list[str] = Field(default_factory=list)
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    cohort_id: UUID
    removed_at: datetime | None


class LearnerInput(Input):
    enrollment_id: UUID
    joined_on: date = Field(default_factory=date.today)


class Transfer(Input):
    target_cohort_id: UUID


class LearnerView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    cohort_id: UUID
    enrollment_id: UUID
    joined_on: date
    left_on: date | None
    first_name: str
    last_name: str
