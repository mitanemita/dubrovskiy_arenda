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
