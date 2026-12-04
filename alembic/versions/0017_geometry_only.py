"""Remove outdated accounting fields from stored contour JSON."""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    spaces = sa.table("map_spaces", sa.column("landlord_id", sa.Integer),
                      sa.column("contour_id", sa.String), sa.column("drawing", sa.JSON))
    db = op.get_bind()
    geometry_fields = {"id", "plan", "number", "floor", "location", "shape"}
    for row in db.execute(sa.select(spaces)).all():
        drawing = {key: value for key, value in row.drawing.items() if key in geometry_fields}
        if drawing != row.drawing:
            db.execute(spaces.update().where(spaces.c.landlord_id == row.landlord_id,
                                            spaces.c.contour_id == row.contour_id).values(drawing=drawing))


def downgrade():
    pass  # The discarded fields were duplicates from the drawing, not accounting records.
