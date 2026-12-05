"""M00-A foundation tables.

Revision ID: 20261025_0001
Revises: None
"""

from collections.abc import Sequence

from sqlalchemy import MetaData

from alembic import op
from app.core.database import Base
from app.modules.core import models  # noqa: F401

revision: str = "20261025_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Later revisions own catalog and admissions tables, even when Alembic has
# imported their models into the same metadata for autogeneration.
FOUNDATION_TABLES = (
    "organization",
    "location",
    "user_account",
    "user_session",
    "role_assignment",
    "invitation",
    "verification_token",
    "audit_event",
    "idempotency_key",
    "file_object",
    "outbox_message",
    "job_run",
    "setting",
)


def foundation_metadata() -> MetaData:
    metadata = MetaData(naming_convention=Base.metadata.naming_convention)
    for name in FOUNDATION_TABLES:
        Base.metadata.tables[name].to_metadata(metadata)
    return metadata


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    bind = op.get_bind()
    foundation_metadata().create_all(bind=bind)
    op.execute("COMMENT ON TABLE audit_event IS 'Append-only application audit history'")


def downgrade() -> None:
    bind = op.get_bind()
    foundation_metadata().drop_all(bind=bind)
