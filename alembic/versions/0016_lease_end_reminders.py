"""Напоминания об окончании договора."""

import sqlalchemy as sa
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("leases", sa.Column("end_reminded_for", sa.Date(), nullable=True))
    with op.batch_alter_table("notifications") as batch:
        batch.add_column(sa.Column("related_lease_id", sa.Integer(), nullable=True))
        batch.create_foreign_key("fk_notifications_related_lease", "leases", ["related_lease_id"], ["id"],
                                 ondelete="SET NULL")


def downgrade():
    with op.batch_alter_table("notifications") as batch:
        batch.drop_constraint("fk_notifications_related_lease", type_="foreignkey")
        batch.drop_column("related_lease_id")
    op.drop_column("leases", "end_reminded_for")
