"""Браузерные сеансы и одноразовые подтверждения операций."""
import hmac
from ipaddress import ip_address
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import deque
from datetime import timedelta
from hashlib import sha256
from secrets import token_bytes, token_urlsafe
from time import monotonic, time

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import WebSession

COOKIE = "arenda_session"
SESSION_TTL = 12 * 60 * 60
SUBMISSION_TTL = 300


def client_ip(request, trusted):
    peer = request.remote
    if peer and peer in trusted:
        try:
            return str(ip_address(request.headers.get("X-Real-IP", "")))
        except ValueError:
            pass
    return peer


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
    """Signed form nonce. The database consumes it with the financial entry."""

    def __init__(self, secret: str):
        self.key = sha256(b"arenda-form-v1:" + secret.encode()).digest() if secret else token_bytes(32)

    def _sign(self, session: str, purpose: str, payload: bytes) -> bytes:
        message = session.encode() + b"\0" + purpose.encode() + b"\0" + payload
        return hmac.digest(self.key, message, "sha256")[:12]

    def begin(self, session: str, purpose: str) -> str:
        # 24 bytes encode to exactly 32 URL-safe characters (finance_submissions.token).
        payload = int(time()).to_bytes(4, "big") + token_bytes(8)
        return urlsafe_b64encode(payload + self._sign(session, purpose, payload)).decode()

    def valid(self, session: str, key: str, purpose: str) -> bool:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{32}", key):
            return False
        raw = urlsafe_b64decode(key)
        age = int(time()) - int.from_bytes(raw[:4], "big")
        return 0 <= age < SUBMISSION_TTL and hmac.compare_digest(
            raw[12:], self._sign(session, purpose, raw[:12])
        )
