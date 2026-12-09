"""Record submitted manual finance forms in the same transaction as the entry."""

from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "finance_submissions",
        sa.Column("token", sa.String(32), primary_key=True),
        sa.Column("landlord_id", sa.Integer, sa.ForeignKey("landlords.id", ondelete="CASCADE"), nullable=False),
    )


def downgrade():
    op.drop_table("finance_submissions")
