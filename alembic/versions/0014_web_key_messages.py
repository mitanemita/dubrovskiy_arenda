"""Идентификаторы сообщений выдачи ключа для очистки после входа."""

import sqlalchemy as sa
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

FIELDS = ("chat_id", "command_message_id", "key_message_id")


def upgrade() -> None:
    for name in FIELDS:
        op.add_column("web_access_keys", sa.Column(name, sa.BigInteger(), nullable=True))


def downgrade() -> None:
    for name in reversed(FIELDS):
        op.drop_column("web_access_keys", name)
