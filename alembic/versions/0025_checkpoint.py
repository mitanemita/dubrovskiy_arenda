"""Transactional scheduler progress."""
from alembic import op
import sqlalchemy as sa

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "scheduler_checkpoints",
        sa.Column("job", sa.String(32), primary_key=True),
        sa.Column("completed", sa.Date(), nullable=False),
    )


def downgrade():
    op.drop_table("scheduler_checkpoints")
