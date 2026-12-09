"""Выпуск и поиск личных ключей веб-кабинета."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
import re
from secrets import token_urlsafe

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import WebAccessKey

KEY_PREFIX = "dr_"
KEY_LIFETIME_MINUTES = 10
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
    expires_at = datetime.now(UTC) + timedelta(minutes=KEY_LIFETIME_MINUTES)
    statement = insert(WebAccessKey).values(employee_id=employee_id, key_digest=digest, expires_at=expires_at)
    await session.execute(statement.on_conflict_do_update(
        index_elements=[WebAccessKey.employee_id],
        set_={"key_digest": statement.excluded.key_digest, "expires_at": statement.excluded.expires_at, "chat_id": None,
              "command_message_id": None, "key_message_id": None},
    ))
    return key


async def key_owner(session: AsyncSession, digest: str) -> int | None:
    return await session.scalar(
        select(WebAccessKey.employee_id).where(WebAccessKey.key_digest == digest,
                                               WebAccessKey.expires_at > datetime.now(UTC))
    )


async def record_messages(session: AsyncSession, key: str, chat_id: int, command_id: int, message_id: int) -> None:
    await session.execute(update(WebAccessKey).where(WebAccessKey.key_digest == digest_key(key)).values(
        chat_id=chat_id, command_message_id=command_id, key_message_id=message_id,
    ))


async def consume_key(session: AsyncSession, employee_id: int, digest: str):
    """Atomically consume the key and return only the IDs for that issuance."""
    result = await session.execute(
        delete(WebAccessKey)
        .where(WebAccessKey.key_digest == digest, WebAccessKey.employee_id == employee_id,
               WebAccessKey.expires_at > datetime.now(UTC))
        .returning(WebAccessKey.chat_id, WebAccessKey.command_message_id, WebAccessKey.key_message_id)
    )
    return result.one_or_none()
