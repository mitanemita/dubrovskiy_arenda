"""Add expiration dates to one-time cabinet access keys."""

from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keys issued before this migration have no expiry and must be reissued.
    op.add_column("web_access_keys", sa.Column("expires_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM web_access_keys"))
    op.drop_column("web_access_keys", "expires_at")
