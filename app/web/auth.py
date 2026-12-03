"""Одноразовое подтверждение входа с аккаунта Telegram и браузерные сессии."""
from dataclasses import dataclass
from secrets import compare_digest, randbelow, token_urlsafe
from time import monotonic

COOKIE = "arenda_session"
LOGIN_COOKIE = "arenda_login"
LOGIN_TTL = 300
SESSION_TTL = 12 * 60 * 60


@dataclass
class Login:
    tg_id: int
    expires: float
    telegram_token: str
    code: str | None = None
    attempts: int = 0


class CapacityExceeded(Exception):
    pass


class Auth:
    def __init__(self):
        self.logins: dict[str, Login] = {}
        self.sessions: dict[str, tuple[int, float]] = {}

    def begin(self, tg_id: int) -> str:
        now = monotonic()
        self.logins = {key: value for key, value in self.logins.items() if value.expires > now}
        if len(self.logins) >= 512:
            raise CapacityExceeded("Слишком много попыток. Попробуйте через несколько минут.")
        token = token_urlsafe(24)
        self.logins[token] = Login(tg_id, now + LOGIN_TTL, token_urlsafe(24))
        return token

    def pending(self, token: str) -> Login | None:
        login = self.logins.get(token)
        return login if login and login.expires > monotonic() else None

    def issue_code(self, token: str, tg_id: int) -> str | None:
        login = next((value for value in self.logins.values() if value.telegram_token == token), None)
        if login is None or login.expires <= monotonic() or login.tg_id != tg_id or login.attempts >= 5:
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
        self.sessions[session] = (login.tg_id, now + SESSION_TTL)
        return session

    def user(self, token: str) -> int | None:
        session = self.sessions.get(token)
        return session[0] if session and session[1] > monotonic() else None
