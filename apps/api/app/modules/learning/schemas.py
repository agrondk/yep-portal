from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Status = Literal["present", "absent", "late", "excused"]


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class SessionInput(Input):
    start_at: AwareDatetime
    end_at: AwareDatetime

    @model_validator(mode="after")
    def duration(self) -> "SessionInput":
        if self.end_at <= self.start_at:
            raise ValueError("End time must follow start time")
        return self


class SessionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    cohort_id: UUID
    session_date: date
    start_at: datetime
    end_at: datetime
    status: str


class Mark(Input):
    child_id: UUID
    status: Status


class Bulk(Input):
    marks: list[Mark] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def unique_children(self) -> "Bulk":
        if len({m.child_id for m in self.marks}) != len(self.marks):
            raise ValueError("A child may appear only once")
        return self


class RosterItem(BaseModel):
    child_id: UUID
    first_name: str
    last_name: str
    attendance_id: UUID | None
    status: str | None


class Correction(Input):
    attendance_id: UUID
    old_status: Status
    new_status: Status
    reason: str = Field(min_length=1, max_length=1000)


class CorrectionView(Correction):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    corrected_by: UUID
    corrected_at: datetime


class Delivery(Input):
    lesson_plan_id: UUID | None = None
    topic: str = Field(min_length=1, max_length=300)
    activities: str = Field(min_length=1, max_length=4000)
    extra_activity: str | None = Field(None, max_length=2000)
    observations: str | None = Field(None, max_length=2000)


class DeliveryView(Delivery):
    model_config = ConfigDict(from_attributes=True)
    session_id: UUID
    delivered_by: UUID
    delivered_at: datetime


class FamilySession(BaseModel):
    session_id: UUID
    cohort_id: UUID
    session_date: date
    status: str | None


class AttendanceSummary(BaseModel):
    attended: int
    denominator: int
    percentage: float | None
    excused_excluded: bool
    sessions: list[FamilySession]
