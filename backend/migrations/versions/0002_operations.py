"""Shared fixed windows and simulator heartbeat."""

import sqlalchemy as sa
from alembic import op

revision = "0002_operations"
down_revision = "1ecb5d792f56"


def upgrade():
    op.create_table(
        "operations",
        sa.Column("name", sa.Text(), primary_key=True),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_operations_expires_at", "operations", ["expires_at"])


def downgrade():
    op.drop_table("operations")
