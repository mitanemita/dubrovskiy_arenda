"""Подписанная ссылка и зарегистрированный HTTP-маршрут карты."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal

import pytest

from app.bot import karta_web
from app.config import get_settings
from app.db.enums import OrgType
from app.db.models import Landlord
from app.services import karta_link, karta_service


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


def test_map_url_needs_base(cfg):
    assert karta_link.map_url(1) is None
    cfg("https://karta.example.ru/")
    assert karta_link.map_url(1).startswith("https://karta.example.ru/karta/1.")


async def test_web_page_renders_map(session, monkeypatch):
    from aiohttp.test_utils import TestClient, TestServer

    landlord = Landlord(name="Синтетическая база", type=OrgType.ooo, inn="7100000000")
    session.add(landlord)
    await session.flush()

    @asynccontextmanager
    async def factory():
        yield session

    monkeypatch.setattr(karta_web, "async_session_factory", factory)
    async with TestClient(TestServer(karta_web.build_app())) as client:
        path = f"/karta/{karta_link.make_token(landlord.id)}"
        result = await client.get(path)
        assert result.status == 200 and result.headers["Cache-Control"] == "no-store"
        assert "Интерактивная карта базы" in await result.text()
        expired = karta_link.make_token(landlord.id, now=1)
        expired_page = await client.get(f"/karta/{expired}")
        assert expired_page.status == 404
        assert "Откройте карту в веб-кабинете" in await expired_page.text()
        assert (await client.get(f"{path}bad")).status == 404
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


def test_caption_link_hint():
    s = {"counts": {"busy": 1, "free": 0, "notready": 0}, "rent_total": Decimal(1), "no_rent": 0,
         "not_on_plan": [], "now": datetime(2026, 1, 1), "issues": []}
    assert "Открыть карту" in karta_service.caption(s, link=True)
    assert "Откройте файл" in karta_service.caption(s)
