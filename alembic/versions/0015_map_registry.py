"""Реестр геометрии помещений и параметров литер."""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def owner_column():
    return sa.Column("landlord_id", sa.Integer, sa.ForeignKey("landlords.id", ondelete="CASCADE"), primary_key=True)


def timestamps():
    return [sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())
            for name in ("created_at", "updated_at")]


def upgrade():
    op.create_table(
        "map_literas", owner_column(), sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("name", sa.String(32), nullable=False), sa.Column("parameters", sa.JSON, nullable=False),
        *timestamps(),
    )
    op.create_table(
        "map_spaces", owner_column(), sa.Column("contour_id", sa.String(64), primary_key=True),
        sa.Column("litera_key", sa.String(128)), sa.Column("drawing", sa.JSON, nullable=False),
        sa.ForeignKeyConstraint(["landlord_id", "litera_key"], ["map_literas.landlord_id", "map_literas.key"],
                                name="fk_map_space_litera"),
        *timestamps(),
    )


def downgrade():
    op.drop_table("map_spaces")
    op.drop_table("map_literas")
