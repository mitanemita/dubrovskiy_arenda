"""Личные ключи доступа к веб-кабинету."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "web_access_keys",
        sa.Column("employee_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("key_digest", sa.String(64), nullable=False),
        sa.UniqueConstraint("key_digest", name="uq_web_access_keys_digest"),
    )


def downgrade() -> None:
    op.drop_table("web_access_keys")
