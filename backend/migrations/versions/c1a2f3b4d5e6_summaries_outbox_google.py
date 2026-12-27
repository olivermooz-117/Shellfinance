"""Add Google sign-in id, account summaries and the event outbox."""
from alembic import op
import sqlalchemy as sa

revision = "c1a2f3b4d5e6"
down_revision = "b460179edc29"
branch_labels = None
depends_on = None


def money(name):
    return sa.Column(name, sa.Numeric(20, 4), nullable=False)


def stamp(name, nullable=False):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade():
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("google_sub", sa.String(255)))
        batch.create_unique_constraint("uq_users_google_sub", ["google_sub"])
    op.create_table(
        "account_summaries",
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id"), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        money("balance"), money("income"), money("expense"), stamp("updated_at"),
    )
    op.create_index("ix_account_summaries_user_id", "account_summaries", ["user_id"])
    op.create_table(
        "outbox_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("accounts.id"), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        stamp("available_at"), stamp("processed_at", nullable=True),
    )
    op.create_index("ix_outbox_events_processed_at", "outbox_events", ["processed_at"])
    # Backfill totals for ledger rows written before the worker existed.
    op.execute("""
        INSERT INTO account_summaries
        SELECT account_id, user_id, SUM(signed_amount),
               SUM(CASE WHEN entry_type = 'income' THEN signed_amount ELSE 0 END),
               SUM(CASE WHEN entry_type = 'expense' THEN -signed_amount ELSE 0 END),
               CURRENT_TIMESTAMP
        FROM ledger_entries GROUP BY account_id, user_id
    """)


def downgrade():
    op.drop_table("outbox_events")
    op.drop_table("account_summaries")
    with op.batch_alter_table("users") as batch:
        batch.drop_constraint("uq_users_google_sub", type_="unique")
        batch.drop_column("google_sub")
