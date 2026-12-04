"""Браузерные сеансы и одноразовые подтверждения операций."""
from secrets import token_urlsafe
from time import monotonic

COOKIE = "arenda_session"
SESSION_TTL = 12 * 60 * 60
SUBMISSION_TTL = 300


class CapacityExceeded(Exception):
    pass


class Auth:
    def __init__(self):
        self.sessions: dict[str, tuple[int, float]] = {}

    def open_session(self, employee_id: int) -> str:
        now = monotonic()
        self.sessions = {key: value for key, value in self.sessions.items() if value[1] > now}
        if len(self.sessions) >= 512:
            raise CapacityExceeded("Слишком много активных сеансов.")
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
    """Однократные подтверждения оплаты, привязанные к сеансу."""

    def __init__(self):
        self.items: dict[str, tuple[str, float]] = {}

    def begin(self, session: str) -> str:
        now = monotonic()
        self.items = {key: value for key, value in self.items.items() if value[1] > now}
        if len(self.items) >= 4096:
            raise CapacityExceeded("Обновите страницу через несколько минут.")
        key = token_urlsafe(24)
        self.items[key] = (session, now + SUBMISSION_TTL)
        return key

    def take(self, session: str, key: str) -> bool:
        stored = self.items.get(key)
        if stored is None or stored[0] != session or stored[1] <= monotonic():
            return False
        del self.items[key]
        return True
