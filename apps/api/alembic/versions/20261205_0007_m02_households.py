"""M02-A family records and explicit invitations."""

import sqlalchemy as sa

from alembic import op

revision = "20261205_0007"
down_revision = "20261101_0006"
branch_labels = None
depends_on = None


def primary_id() -> sa.Column:
    return sa.Column("id", sa.Uuid(), primary_key=True)


def created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)


def household_id() -> sa.Column:
    return sa.Column(
        "household_id", sa.Uuid(), sa.ForeignKey("household.id"), nullable=False, index=True
    )


def upgrade() -> None:
    op.create_table(
        "household",
        primary_id(),
        created_at(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column(
            "primary_contact_user_id", sa.Uuid(), sa.ForeignKey("user_account.id"), nullable=False
        ),
        sa.Column("address", sa.Text()),
        sa.Column("phone", sa.String(50)),
    )
    op.create_table(
        "guardian",
        household_id(),
        created_at(),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("user_account.id"), primary_key=True),
        sa.Column("relationship", sa.String(80), nullable=False),
        sa.Column("is_billing_contact", sa.Boolean(), nullable=False),
        sa.Column("is_emergency_contact", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "child",
        primary_id(),
        household_id(),
        created_at(),
        sa.Column("first_name", sa.String(120), nullable=False),
        sa.Column("last_name", sa.String(120), nullable=False),
        sa.Column("date_of_birth", sa.Date(), nullable=False),
        sa.Column("school_name", sa.String(200)),
        sa.Column("grade", sa.String(50)),
        sa.Column("emergency_contact", sa.String(200)),
        sa.Column("support_needs_note", sa.Text()),
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "household_invitation",
        primary_id(),
        household_id(),
        created_at(),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("relationship", sa.String(80), nullable=False),
        sa.Column("token_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True)),
        sa.Column("granted_by", sa.Uuid(), sa.ForeignKey("user_account.id"), nullable=False),
    )


def downgrade() -> None:
    for table in ("household_invitation", "child", "guardian", "household"):
        op.drop_table(table)
