"""Allow a directly negotiated agreement without a proposal."""

import sqlalchemy as sa

from alembic import op

revision = "20261212_0018"
down_revision = "20261212_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("agreement", "proposal_id", nullable=True)
    op.alter_column("agreement", "option_id", nullable=True)
    op.add_column("agreement", sa.Column("standalone", sa.JSON(), nullable=True))


def downgrade() -> None:
    # NOT NULL intentionally refuses downgrade if direct agreements exist.
    op.alter_column("agreement", "proposal_id", nullable=False)
    op.alter_column("agreement", "option_id", nullable=False)
    op.drop_column("agreement", "standalone")
