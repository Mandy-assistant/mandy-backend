"""add job mail and push notifications

Revision ID: 9d4e2f6a1b30
Revises: 7c1e4b9a2d10
Create Date: 2026-12-10 12:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "9d4e2f6a1b30"
down_revision: str | Sequence[str] | None = "7c1e4b9a2d10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Additive only: new nullable/defaulted columns and three new tables."""
    op.add_column("gmail_connections", sa.Column("history_id", sa.String(length=32), nullable=True))
    op.add_column(
        "gmail_connections",
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
    )
    op.add_column("gmail_connections", sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("gmail_connections", sa.Column("last_error", sa.String(length=500), nullable=True))
    op.add_column("gmail_connections", sa.Column("sync_started_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "job_emails",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_email", sa.String(length=255), nullable=False),
        sa.Column("gmail_message_id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=64), nullable=False),
        sa.Column("from_name", sa.String(length=255), nullable=True),
        sa.Column("from_email", sa.String(length=255), nullable=False),
        sa.Column("subject", sa.String(length=500), nullable=False),
        sa.Column("snippet", sa.String(length=500), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("category_source", sa.String(length=16), nullable=False),
        sa.Column("company", sa.String(length=255), nullable=True),
        sa.Column("role", sa.String(length=255), nullable=True),
        sa.Column("summary", sa.String(length=300), nullable=True),
        sa.Column("action_needed", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_read", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_email", "gmail_message_id", name="uq_job_emails_user_message"),
    )
    op.create_index("ix_job_emails_user_received", "job_emails", ["user_email", "received_at"])
    op.create_index("ix_job_emails_user_category", "job_emails", ["user_email", "category"])

    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_email", sa.String(length=255), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("p256dh", sa.String(length=255), nullable=False),
        sa.Column("auth", sa.String(length=255), nullable=False),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("endpoint"),
    )
    op.create_index("ix_push_subscriptions_user_email", "push_subscriptions", ["user_email"])

    op.create_table(
        "notification_preferences",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_email", sa.String(length=255), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_email"),
    )


def downgrade() -> None:
    op.drop_table("notification_preferences")
    op.drop_index("ix_push_subscriptions_user_email", table_name="push_subscriptions")
    op.drop_table("push_subscriptions")
    op.drop_index("ix_job_emails_user_category", table_name="job_emails")
    op.drop_index("ix_job_emails_user_received", table_name="job_emails")
    op.drop_table("job_emails")
    for column in ("sync_started_at", "last_error", "last_synced_at", "status", "history_id"):
        op.drop_column("gmail_connections", column)
