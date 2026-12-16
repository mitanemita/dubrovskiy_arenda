"""Браузерные сеансы и одноразовые подтверждения операций."""
from collections import deque
from datetime import timedelta
from hashlib import sha256
from secrets import token_urlsafe
from time import monotonic

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import WebSession

COOKIE = "arenda_session"
SESSION_TTL = 12 * 60 * 60
SUBMISSION_TTL = 300


class CapacityExceeded(Exception):
    pass


class LoginLimit:
    """Bounded sliding window. Never trust client-supplied forwarding headers."""

    def __init__(self):
        self.attempts = deque()

    def allow(self, peer):
        now = monotonic()
        while self.attempts and self.attempts[0][0] <= now - 60:
            self.attempts.popleft()
        if len(self.attempts) >= 300 or sum(ip == peer for _, ip in self.attempts) >= 30:
            return False
        self.attempts.append((now, peer))
        return True


def _digest(token: str) -> str:
    return sha256(token.encode()).hexdigest()


class Auth:
    async def open_session(self, db, employee_id: int) -> str:
        token = token_urlsafe(32)
        stmt = insert(WebSession).values(
            employee_id=employee_id, digest=_digest(token),
            expires_at=func.now() + timedelta(seconds=SESSION_TTL),
        )
        await db.execute(stmt.on_conflict_do_update(
            index_elements=[WebSession.employee_id],
            set_={"digest": stmt.excluded.digest, "expires_at": stmt.excluded.expires_at},
        ))
        return token

    async def close_session(self, db, token: str) -> None:
        await db.execute(delete(WebSession).where(WebSession.digest == _digest(token)))

    async def revoke(self, db, employee_id: int) -> None:
        await db.execute(delete(WebSession).where(WebSession.employee_id == employee_id))

    async def user(self, db, token: str) -> int | None:
        if len(token) != 43:
            return None
        return await db.scalar(select(WebSession.employee_id).where(
            WebSession.digest == _digest(token), WebSession.expires_at > func.now()
        ))


class Submissions:
    """Подтверждения форм, привязанные к сеансу и при необходимости к маршруту."""

    def __init__(self):
        self.items: dict[str, tuple[str, float, str]] = {}

    def begin(self, session: str, purpose: str = "") -> str:
        now = monotonic()
        self.items = {key: value for key, value in self.items.items() if value[1] > now}
        if len(self.items) >= 4096:
            raise CapacityExceeded("Обновите страницу через несколько минут.")
        key = token_urlsafe(24)
        self.items[key] = (session, now + SUBMISSION_TTL, purpose)
        return key

    def valid(self, session: str, key: str, purpose: str = "") -> bool:
        stored = self.items.get(key)
        return bool(stored and stored[0] == session and stored[1] > monotonic() and stored[2] == purpose)

    def take(self, session: str, key: str) -> bool:
        if not self.valid(session, key):
            return False
        del self.items[key]
        return True
