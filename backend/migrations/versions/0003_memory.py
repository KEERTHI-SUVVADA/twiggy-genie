"""Optional owner-scoped preferences."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_memory"
down_revision = "0002_operations"


def upgrade():
    op.create_table(
        "genie_memory",
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("profiles.user_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("preferences", JSONB(), nullable=False),
    )


def downgrade():
    op.drop_table("genie_memory")
