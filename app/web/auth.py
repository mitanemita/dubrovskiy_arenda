"""Одноразовое подтверждение входа по коду и браузерные сессии."""
from dataclasses import dataclass
from secrets import compare_digest, randbelow, token_urlsafe
from time import monotonic

COOKIE = "arenda_session"
LOGIN_COOKIE = "arenda_login"
LOGIN_TTL = 300
SESSION_TTL = 12 * 60 * 60


@dataclass
class Login:
    employee_id: int
    expires: float
    delivery_token: str
    key_digest: str | None = None
    code: str | None = None
    attempts: int = 0


class CapacityExceeded(Exception):
    pass


class Auth:
    def __init__(self):
        self.logins: dict[str, Login] = {}
        self.sessions: dict[str, tuple[int, float]] = {}

    def begin(self, employee_id: int, key_digest: str | None = None) -> str:
        now = monotonic()
        self.logins = {key: value for key, value in self.logins.items() if value.expires > now}
        if len(self.logins) >= 512:
            raise CapacityExceeded("Слишком много попыток. Попробуйте через несколько минут.")
        token = token_urlsafe(24)
        self.logins[token] = Login(employee_id, now + LOGIN_TTL, token_urlsafe(24), key_digest)
        return token

    def pending(self, token: str) -> Login | None:
        login = self.logins.get(token)
        return login if login and login.expires > monotonic() else None

    def issue_code(self, token: str, employee_id: int) -> str | None:
        login = next((value for value in self.logins.values() if value.delivery_token == token), None)
        if login is None or login.expires <= monotonic() or login.employee_id != employee_id or login.attempts >= 5:
            return None
        if login.code is None:
            login.code = f"{randbelow(1_000_000):06d}"
        return login.code

    def finish(self, token: str, code: str) -> str | None:
        login = self.pending(token)
        if login is None or login.code is None or login.attempts >= 5:
            return None
        login.attempts += 1
        if not compare_digest(login.code, code):
            return None
        now = monotonic()
        self.sessions = {key: value for key, value in self.sessions.items() if value[1] > now}
        if len(self.sessions) >= 512:
            raise CapacityExceeded("Слишком много активных сеансов.")
        del self.logins[token]
        session = token_urlsafe(32)
        self.sessions[session] = (login.employee_id, now + SESSION_TTL)
        return session

    def revoke(self, employee_id: int) -> None:
        self.logins = {key: value for key, value in self.logins.items() if value.employee_id != employee_id}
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
        self.items[key] = (session, now + LOGIN_TTL)
        return key

    def take(self, session: str, key: str) -> bool:
        stored = self.items.get(key)
        if stored is None or stored[0] != session or stored[1] <= monotonic():
            return False
        del self.items[key]
        return True
