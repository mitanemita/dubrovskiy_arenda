"""Подпись ссылки на карту и рабочие HTTP-маршруты."""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest

from app.bot import karta_web
from app.config import get_settings
from app.db.enums import OrgType
from app.db.models import Landlord
from app.services import karta_link


@pytest.fixture(autouse=True)
def cfg(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "bot_token", "123:test")
    monkeypatch.setattr(s, "public_base_url", "")

    def _base(url: str):
        monkeypatch.setattr(s, "public_base_url", url)
    return _base


def test_token_roundtrip_and_tamper():
    t = karta_link.make_token(7, days=1, now=1000)
    assert karta_link.verify_token(t, now=1001) == 7
    assert karta_link.verify_token(t, now=1000 + 86401) is None          # истёк
    _, exp, sig = t.split(".")
    assert karta_link.verify_token(f"8.{exp}.{sig}", now=1001) is None   # подмена арендодателя
    assert karta_link.verify_token("garbage", now=1001) is None


async def test_web_page_renders_map(session, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer
    session.add(Landlord(name="Карта", type=OrgType.ip, inn="710000000000"))
    await session.commit()

    @asynccontextmanager
    async def factory():
        yield session

    monkeypatch.setattr(karta_web, "async_session_factory", factory)
    async with TestClient(TestServer(karta_web.build_app())) as client:
        r = await client.get(f"/karta/{karta_link.make_token(1)}")
        assert r.status == 200 and r.headers["Cache-Control"] == "no-store"
        assert "Интерактивная карта базы" in await r.text()
        assert (await client.get("/karta/1.9999999999.bad")).status == 404
        assert (await client.get("/health")).status == 200


async def test_web_not_started_without_base_url():
    assert await karta_web.start() is None


async def test_web_starts_on_port(cfg, monkeypatch):
    import aiohttp
    from aiohttp.test_utils import unused_port
    port = unused_port()
    cfg("http://1.2.3.4:%d" % port)
    monkeypatch.setattr(get_settings(), "karta_port", port)
    runner = await karta_web.start()
    try:
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/health") as r:
                assert r.status == 200
    finally:
        await runner.cleanup()
