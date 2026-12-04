"""Выпуск и поиск личных ключей веб-кабинета."""

from hashlib import sha256
import re
from secrets import token_urlsafe

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WebAccessKey

KEY_PREFIX = "dr_"
_KEY_FORMAT = re.compile(r"dr_[A-Za-z0-9_-]{43}")


def digest_key(value: str) -> str | None:
    if not _KEY_FORMAT.fullmatch(value):
        return None
    return sha256(value.encode("ascii")).hexdigest()


async def issue_key(session: AsyncSession, employee_id: int) -> str:
    """Заменяет личный ключ и возвращает его открытое значение для выдачи."""
    key = KEY_PREFIX + token_urlsafe(32)
    digest = sha256(key.encode("ascii")).hexdigest()
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    statement = insert(WebAccessKey).values(employee_id=employee_id, key_digest=digest)
    await session.execute(statement.on_conflict_do_update(
        index_elements=[WebAccessKey.employee_id], set_={"key_digest": statement.excluded.key_digest},
    ))
    return key


async def key_owner(session: AsyncSession, digest: str) -> int | None:
    return await session.scalar(
        select(WebAccessKey.employee_id).where(WebAccessKey.key_digest == digest)
    )
