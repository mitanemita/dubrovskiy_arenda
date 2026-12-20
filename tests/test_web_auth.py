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


async def test_only_same_session_can_consume_confirmation_once(session, monkeypatch):
    import pytest
    from app.db.models import Landlord
    from app.db.enums import OrgType
    from app.web import context as ctx
    from app.web.finance import claim_submission

    owner = Landlord(name="Test", type=OrgType.ooo, inn="0000000000")
    session.add(owner)
    await session.flush()
    monkeypatch.setattr("app.web.auth.time", lambda: 100)
    key = Submissions("test").begin("owner", "/pay")
    restarted = Submissions("test")
    assert not restarted.valid("other", key, "/pay")
    assert not restarted.valid("owner", key, "/expense")
    request = {ctx.db: session, ctx.landlord: owner.id,
               ctx.valid_submission: lambda token: restarted.valid("owner", token, "/pay")}
    await claim_submission(request, {"submission": key})
    await session.commit()
    with pytest.raises(ValueError, match="уже отправлена"):
        await claim_submission(request, {"submission": key})
    monkeypatch.setattr("app.web.auth.time", lambda: 400)
    assert not restarted.valid("owner", key, "/pay")


def test_login_window(monkeypatch):
    limit = LoginLimit()
    monkeypatch.setattr("app.web.auth.monotonic", lambda: 10)
    assert all(limit.allow("a") for _ in range(30))
    assert not limit.allow("a")
    assert limit.allow("b")
    monkeypatch.setattr("app.web.auth.monotonic", lambda: 70)
    assert limit.allow("a")


async def test_concurrent_rotation_and_emergency_revocation(session, postgres_engine):
    import asyncio
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.scripts.revoke_access import revoke_all
    from app.web.keys import issue_key, key_owner, digest_key

    factory = async_sessionmaker(postgres_engine)
    async def issue():
        async with factory.begin() as db:
            return await Auth().open_session(db, 111)

    tokens = await asyncio.gather(issue(), issue())
    assert [await Auth().user(session, token) for token in tokens].count(111) == 1
    key = await issue_key(session, 111)
    await revoke_all(session)
    await session.commit()
    assert await key_owner(session, digest_key(key)) is None
    assert all(value is None for value in [await Auth().user(session, token) for token in tokens])


def test_forwarding_trust():
    from types import SimpleNamespace
    from app.web.auth import client_ip

    request = SimpleNamespace(remote="192.0.2.1", headers={"X-Real-IP":"192.0.2.2", "X-Forwarded-For":"192.0.2.3"})
    assert client_ip(request, set()) == "192.0.2.1"
    trusted = {request.remote}
    limit = LoginLimit()
    for _ in range(30):
        assert limit.allow(client_ip(request, trusted))
    assert not limit.allow(client_ip(request, trusted))
    request.headers["X-Real-IP"] = "192.0.2.4"
    assert limit.allow(client_ip(request, trusted))


async def test_retention_keeps_bank_references_and_rejects_old_forms(session, monkeypatch):
    from datetime import timedelta
    from app.db.enums import OrgType
    from app.db.models import FinanceSubmission, Landlord, WebAccessKey
    from app.services.retention import cleanup
    from app.web.keys import issue_key

    owner = Landlord(name="test", type=OrgType.ooo, inn="0000000000")
    session.add(owner)
    await session.flush()
    old = datetime.now(UTC) - timedelta(days=100)
    monkeypatch.setattr("app.web.auth.time", lambda: old.timestamp())
    forms = Submissions("test")
    token = forms.begin("s", "/receipt")
    session.add_all([FinanceSubmission(token=token, landlord_id=owner.id, created_at=old),
                     FinanceSubmission(token="bank", landlord_id=owner.id, created_at=old, external_digest="a"*64)])
    await issue_key(session, 1)
    (await session.get(WebAccessKey, 1)).expires_at = old
    await Auth().open_session(session, 1)
    (await session.get(WebSession, 1)).expires_at = old
    await session.flush()
    assert await cleanup(session) == {"finance_submissions": 1, "web_sessions": 1, "web_access_keys": 1}
    assert await session.get(FinanceSubmission, "bank")
    monkeypatch.setattr("app.web.auth.time", lambda: datetime.now(UTC).timestamp())
    assert not forms.valid("s", token, "/receipt")


async def test_disabled_account_loses_access(session, postgres_engine, monkeypatch):
    from app.bot import access
    from app.db.models import Landlord, User
    from app.db.enums import OrgType, UserRole
    from sqlalchemy.ext.asyncio import async_sessionmaker
    owner = Landlord(name="test", type=OrgType.ooo, inn="0000000000")
    session.add(owner)
    await session.flush()
    person = User(tg_id=935013, landlord_id=owner.id, role=UserRole.accountant)
    session.add(person)
    await session.commit()
    monkeypatch.setattr(access, "async_session_factory", async_sessionmaker(postgres_engine))
    assert await access.is_allowed(935013)
    assert not await access.is_admin(session, 935013)
    person.is_active = False
    await session.commit()
    assert not await access.is_allowed(935013)
    assert await access.landlord_id(session, 935013) is None
