"""Браузерные сеансы и одноразовые подтверждения операций."""
from asyncio import Lock
from secrets import token_urlsafe
from time import monotonic

COOKIE = "arenda_session"
SESSION_TTL = 12 * 60 * 60
SUBMISSION_TTL = 300


class CapacityExceeded(Exception):
    pass


class Auth:
    def __init__(self):
        self.key_lock = Lock()
        self.sessions: dict[str, tuple[int, float]] = {}

    def ensure_capacity(self, employee_id: int) -> None:
        now = monotonic()
        active_others = sum(owner != employee_id and expires > now for owner, expires in self.sessions.values())
        if active_others >= 512:
            raise CapacityExceeded("Слишком много активных сеансов.")

    def open_session(self, employee_id: int) -> str:
        self.ensure_capacity(employee_id)
        now = monotonic()
        self.sessions = {key: value for key, value in self.sessions.items()
                         if value[1] > now and value[0] != employee_id}
        session = token_urlsafe(32)
        self.sessions[session] = (employee_id, now + SESSION_TTL)
        return session

    def close_session(self, token: str) -> None:
        self.sessions.pop(token, None)

    def revoke(self, employee_id: int) -> None:
        self.sessions = {key: value for key, value in self.sessions.items() if value[0] != employee_id}

    def user(self, token: str) -> int | None:
        session = self.sessions.get(token)
        return session[0] if session and session[1] > monotonic() else None


class Submissions:
    """Подтверждения форм, привязанные к сеансу и, при необходимости, к маршруту."""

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
