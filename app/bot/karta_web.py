"""Мини-веб-сервер внутри бота: страница карты базы по подписанной ссылке.

Запускается, только если задан PUBLIC_BASE_URL. Использует aiohttp, который уже
идёт вместе с aiogram (новых зависимостей нет). Карта собирается из БД при
каждом открытии — всегда актуальная.
"""
from __future__ import annotations

import asyncio
from collections import Counter
import json
from time import perf_counter
from uuid import uuid4

from aiohttp import web
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.db.base import async_session_factory
from app.services import karta_link, karta_service
from app.utils.logger import logger

_EXPIRED = (
    "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
    "<body style='font-family:system-ui;padding:24px'>"
    "<h3>Ссылка устарела</h3><p>Нажмите «🔄 Обновить» под картой в боте.</p></body>"
)


async def _karta(request: web.Request) -> web.Response:
    landlord_id = karta_link.verify_token(request.match_info["token"])
    if landlord_id is None:
        return web.Response(text=_EXPIRED, status=404, content_type="text/html")
    async with async_session_factory() as session:
        html, _ = await karta_service.render_html(session, landlord_id)
    return web.Response(
        body=html, content_type="text/html", charset="utf-8",
        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex"},
    )


async def _health(_: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def _ready(_: web.Request) -> web.Response:
    try:
        async with asyncio.timeout(4), async_session_factory() as session:
            await session.execute(text("SELECT 1 FROM web_sessions, scheduler_checkpoints LIMIT 0"))
    except (TimeoutError, OSError, SQLAlchemyError):
        return web.json_response({"status": "unavailable"}, status=503)
    return web.json_response({"status": "ready"})


def build_app() -> web.Application:
    counts = Counter()

    @web.middleware
    async def observe(request, handler):
        request_id = uuid4().hex
        started = perf_counter()
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            response = exc
        except Exception as exc:
            logger.error("request_id=%s exception=%s", request_id, type(exc).__name__)
            response = web.HTTPInternalServerError()
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.path.startswith("/karta/"):
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-store"
        counts[response.status // 100] += 1
        if request.path not in {"/health", "/ready"} or response.status >= 400:
            logger.info(json.dumps({
                "request_id": request_id, "method": request.method,
                "handler": getattr(request.match_info.handler, "__name__", "unknown"),
                "status": response.status, "elapsed_ms": round((perf_counter() - started) * 1000, 1),
                "responses_by_class": dict(counts),
            }))
        if isinstance(response, web.HTTPException):
            raise response
        return response

    app = web.Application(middlewares=[observe])
    app.router.add_get("/karta/{token}", _karta)
    app.router.add_get("/health", _health)
    app.router.add_get("/ready", _ready)
    return app


async def start(app: web.Application | None = None) -> web.AppRunner | None:
    """Запускает HTTP при настроенном PUBLIC_BASE_URL."""
    if karta_link.base_url() is None:
        return None
    runner = web.AppRunner(app if app is not None else build_app(), access_log=None)
    try:
        await runner.setup()
        port = get_settings().karta_port
        await web.TCPSite(runner, "0.0.0.0", port).start()
        logger.info("Карта базы по ссылке: порт %s", port)
        return runner
    except Exception:
        await runner.cleanup()
        logger.exception("Не удалось запустить веб-сервер")
        return None
