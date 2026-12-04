"""Связь помещений с контурами и справочные данные чертежа."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("premises") as batch:
        batch.add_column(sa.Column("map_contour_id", sa.String(64), nullable=True))
        batch.add_column(sa.Column("map_details", sa.JSON(), nullable=True))
        batch.create_unique_constraint("uq_premises_landlord_map_contour", ["landlord_id", "map_contour_id"])


def downgrade() -> None:
    with op.batch_alter_table("premises") as batch:
        batch.drop_constraint("uq_premises_landlord_map_contour", type_="unique")
        batch.drop_column("map_details")
        batch.drop_column("map_contour_id")
