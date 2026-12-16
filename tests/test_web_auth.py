from datetime import UTC, datetime

from app.db.models import WebSession
from app.web.auth import Auth, LoginLimit, Submissions


async def test_expired_session_is_rejected(session):
    auth = Auth()
    token = await auth.open_session(session, 123)
    row = await session.get(WebSession, 123)
    assert row.digest != token
    row.expires_at = datetime(2000, 1, 1, tzinfo=UTC)
    await session.flush()
    assert await auth.user(session, token) is None


async def test_rotation_revokes_only_the_account_sessions(session):
    auth = Auth()
    token = await auth.open_session(session, 123)
    other = await auth.open_session(session, 456)
    await session.commit()
    assert await Auth().user(session, token) == 123
    await auth.revoke(session, 123)
    assert await auth.user(session, token) is None
    assert await auth.user(session, other) == 456


async def test_logout_revokes_the_current_session(session):
    auth = Auth()
    token = await auth.open_session(session, 123)
    await auth.close_session(session, token)
    assert await auth.user(session, token) is None


def test_only_same_session_can_consume_confirmation_once():
    submissions = Submissions()
    key = submissions.begin("owner")
    assert not submissions.take("other", key)
    assert submissions.take("owner", key)
    assert not submissions.take("owner", key)


def test_login_window(monkeypatch):
    limit = LoginLimit()
    monkeypatch.setattr("app.web.auth.monotonic", lambda: 10)
    assert all(limit.allow("a") for _ in range(30))
    assert not limit.allow("a")
    assert limit.allow("b")
    monkeypatch.setattr("app.web.auth.monotonic", lambda: 70)
    assert limit.allow("a")
