"""Preserve append-only consent decisions, including withdrawals."""

from alembic import op

revision = "20261205_0009"
down_revision = "20261205_0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION reject_consent_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'Consent decisions are append-only'; END; $$;
    """)
    op.execute("""
        CREATE TRIGGER immutable_consent BEFORE UPDATE OR DELETE ON consent_acceptance
        FOR EACH ROW EXECUTE FUNCTION reject_consent_mutation()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER immutable_consent ON consent_acceptance")
    op.execute("DROP FUNCTION reject_consent_mutation()")
