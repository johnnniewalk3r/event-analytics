"""Create events and daily aggregates.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(16), nullable=False),
        sa.Column("value", sa.Numeric(24, 6), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("aggregated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.CheckConstraint("value >= 0 AND value < 'Infinity'::numeric", name="ck_events_value"),
        sa.CheckConstraint("event_type IN ('click', 'view', 'purchase')", name="ck_events_type"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_events_user_id", "events", ["user_id"])
    op.create_index("ix_events_event_type", "events", ["event_type"])
    op.create_index("ix_events_timestamp", "events", ["timestamp"])
    op.create_index("ix_events_user_timestamp", "events", ["user_id", "timestamp"])
    op.create_index(
        "ix_events_pending",
        "events",
        ["received_at", "id"],
        postgresql_where=sa.text("NOT aggregated"),
    )
    op.create_table(
        "user_daily_stats",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("total_value", sa.Numeric(), nullable=False),
        sa.Column("events_count", sa.BigInteger(), nullable=False),
        sa.Column("click_count", sa.BigInteger(), nullable=False),
        sa.Column("view_count", sa.BigInteger(), nullable=False),
        sa.Column("purchase_count", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "total_value >= 0 AND total_value < 'Infinity'::numeric", name="ck_daily_value"
        ),
        sa.CheckConstraint(
            "events_count >= 0 AND click_count >= 0 AND view_count >= 0 AND purchase_count >= 0",
            name="ck_daily_counts",
        ),
        sa.CheckConstraint(
            "events_count = click_count + view_count + purchase_count", name="ck_daily_breakdown"
        ),
        sa.PrimaryKeyConstraint("user_id", "date"),
    )
    op.create_index("ix_daily_date_user", "user_daily_stats", ["date", "user_id"])


def downgrade() -> None:
    op.drop_table("user_daily_stats")
    op.drop_table("events")
