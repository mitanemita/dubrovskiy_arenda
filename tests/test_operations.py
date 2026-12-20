from contextlib import asynccontextmanager

from aiohttp.test_utils import TestClient, TestServer

from app.bot import karta_web


async def test_probes(session, monkeypatch):
    @asynccontextmanager
    async def healthy():
        yield session

    @asynccontextmanager
    async def offline():
        raise OSError("private diagnostic")
        yield

    async with TestClient(TestServer(karta_web.build_app())) as client:
        monkeypatch.setattr(karta_web, "async_session_factory", healthy)
        ready = await client.get("/ready")
        assert ready.status == 200 and len(ready.headers["X-Request-ID"]) == 32
        monkeypatch.setattr(karta_web, "async_session_factory", offline)
        failed = await client.get("/ready")
        assert failed.status == 503 and "private" not in await failed.text()
        live = await client.get("/health")
        assert live.status == 200 and live.headers["X-Request-ID"] != ready.headers["X-Request-ID"]


async def test_bot_http_scheduler_lifecycle(session, monkeypatch, unused_tcp_port):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aiogram import Bot, Dispatcher
    from aiohttp import ClientSession
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from app.bot import runner
    from app.config import get_settings
    from app.scheduler import runner as calendar
    from app.scripts import bootstrap

    settings = get_settings()
    monkeypatch.setattr(settings, "web_enabled", True)
    monkeypatch.setattr(settings, "public_base_url", "http://localhost")
    monkeypatch.setattr(settings, "karta_port", unused_tcp_port)
    monkeypatch.setattr(settings, "bot_token", "123:test-only")
    monkeypatch.setattr(settings, "admin_ids_raw", "")
    factory = async_sessionmaker(session.bind, expire_on_commit=False, autoflush=False)
    for module in (karta_web, bootstrap, calendar):
        monkeypatch.setattr(module, "async_session_factory", factory)
    monkeypatch.setattr(Bot, "get_me", AsyncMock(return_value=SimpleNamespace(username="test_bot")))
    monkeypatch.setattr(Bot, "set_my_commands", AsyncMock(return_value=True))
    scheduler = calendar.build_scheduler()
    monkeypatch.setattr(runner, "build_scheduler", lambda: scheduler)
    finished = asyncio.Event()
    events = []
    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED

    def observe(event):
        events.append(event)
        finished.set()

    scheduler.add_listener(observe, EVENT_JOB_ERROR | EVENT_JOB_EXECUTED)

    async def polling(self, bot, **kwargs):
        assert scheduler.running and kwargs["allowed_updates"] == ["message"]
        async with ClientSession(f"http://127.0.0.1:{unused_tcp_port}") as client:
            for path in ("/health", "/ready", "/app/login"):
                async with client.get(path) as response:
                    assert response.status == 200
        await asyncio.wait_for(finished.wait(), 10)
        assert events[0].exception is None

    monkeypatch.setattr(Dispatcher, "start_polling", polling)
    await runner.run()
    await asyncio.sleep(0)
    assert not scheduler.running
