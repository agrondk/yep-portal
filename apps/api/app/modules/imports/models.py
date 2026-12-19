from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class ImportJob(Base):
    __tablename__ = "import_job"
    __table_args__ = (UniqueConstraint("organization_id", "profile_key", "digest", "options_key"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"), index=True)
    uploaded_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    profile_key: Mapped[str]
    filename: Mapped[str]
    digest: Mapped[str]
    options_key: Mapped[str]
    headers: Mapped[list[str]] = mapped_column(JSONB)
    mapping: Mapped[dict[str, str]] = mapped_column(JSONB)
    values: Mapped[dict[str, dict[str, str]]] = mapped_column(JSONB)
    status: Mapped[str]


class ImportRow(Base):
    __tablename__ = "import_row"
    __table_args__ = (UniqueConstraint("job_id", "row_no"),)
    id: Mapped[UUID] = uuid_pk()
    job_id: Mapped[UUID] = mapped_column(ForeignKey("import_job.id"), index=True)
    row_no: Mapped[int]
    raw: Mapped[dict[str, str]] = mapped_column(JSONB)
    normalized: Mapped[dict[str, str]] = mapped_column(JSONB)
    prior: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str]
    message: Mapped[str]
    reviewed: Mapped[bool]
    target_id: Mapped[UUID | None]


class LocationSource(Base):
    __tablename__ = "import_location_source"
    __table_args__ = (UniqueConstraint("organization_id", "source_key"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    source_key: Mapped[str]
    location_id: Mapped[UUID] = mapped_column(ForeignKey("location.id"), unique=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("import_job.id"))
