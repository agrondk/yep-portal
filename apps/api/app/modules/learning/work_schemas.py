from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.learning.schemas import Input

Text = Annotated[str, Field(min_length=1, max_length=4000)]
Short = Annotated[str, Field(min_length=1, max_length=200)]
Level = Literal["not_started", "developing", "achieved", "exceeded"]
Visibility = Literal["staff", "guardian"]


class ObjectiveInput(Input):
    program_id: UUID
    code: Short
    text_sq: Text
    text_en: Text


class ObjectiveView(ObjectiveInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID


class PlanInput(Input):
    program_id: UUID
    sequence: int = Field(gt=0)
    title_sq: Short
    title_en: Short
    model_name: Short | None = None
    principles: Text | None = None
    objective_ids: list[UUID] = Field(default_factory=list, max_length=100)


class PlanView(PlanInput):
    id: UUID


class Learner(Input):
    child_id: UUID
    cohort_id: UUID


class ProgressInput(Learner):
    objective_id: UUID
    session_id: UUID | None = None
    level: Level
    note: Text | None = None


class NoteInput(Learner):
    text: Text


class FeedbackInput(Learner):
    text_sq: Text
    text_en: Text


class FollowInput(Learner):
    assigned_to: UUID | None = None
    reason: Text


class ProjectInput(Learner):
    title: Short
    description: Text
    visibility: Visibility = "staff"


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime


class ProgressView(Output, ProgressInput):
    pass


class NoteView(Output, NoteInput):
    pass


class FeedbackView(Output, FeedbackInput):
    status: str
    published_at: datetime | None


class FamilyFeedback(BaseModel):
    id: UUID
    cohort_id: UUID
    text_sq: str
    text_en: str
    published_at: datetime


class FollowView(Output, FollowInput):
    status: str


class Attachment(BaseModel):
    id: UUID
    filename: str


class ProjectView(Output, ProjectInput):
    files: list[Attachment] = Field(default_factory=list)


class VisibilityChange(Input):
    visibility: Visibility
