from datetime import date, datetime, time
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)


class RuleInput(Input):
    weekday: int = Field(ge=0, le=6, description="Monday=0, Sunday=6")
    start_time: time
    end_time: time
    timezone: str = Field(default="Europe/Belgrade", max_length=100)
    valid_from: date
    valid_to: date

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("Unknown IANA time zone") from exc
        return value

    @model_validator(mode="after")
    def valid_period(self) -> "RuleInput":
        if (
            self.start_time.tzinfo
            or self.end_time.tzinfo
            or self.start_time >= self.end_time
            or self.valid_from > self.valid_to
        ):
            raise ValueError("Use ordered local times and an inclusive date range")
        return self


class RuleView(RuleInput):
    id: UUID
    cohort_id: UUID


class HolidayInput(Input):
    day: date
    name_sq: str = Field(min_length=1, max_length=200)
    name_en: str = Field(min_length=1, max_length=200)
    location_id: UUID | None = None
    partner_id: UUID | None = None


class HolidayView(HolidayInput):
    id: UUID


class Override(Input):
    override_reason: str | None = Field(None, min_length=1, max_length=500)


class Booking(Override):
    start_at: AwareDatetime
    end_at: AwareDatetime
    room_id: UUID | None = None

    @model_validator(mode="after")
    def valid_interval(self) -> "Booking":
        if self.start_at >= self.end_at:
            raise ValueError("End time must follow start time")
        return self


class Change(Booking):
    reason: str = Field(min_length=1, max_length=500)


class Cancel(Input):
    reason: str = Field(min_length=1, max_length=500)


class SessionView(Input):
    id: UUID
    cohort_id: UUID
    session_date: date
    start_at: datetime
    end_at: datetime
    room_id: UUID | None
    status: str
    cancel_reason: str | None
    generated_from_rule_id: UUID | None
    replaces_session_id: UUID | None


class Generated(BaseModel):
    created: int = 0
    changed: int = 0
    holidays_skipped: int = 0
