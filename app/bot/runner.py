"""Запуск Telegram-бота: polling + планировщик + фоновая доставка уведомлений из очереди."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urlsplit

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.filters.command import CommandObject
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import ErrorEvent
from sqlalchemy import select

from app.bot import karta_web, notifier
from app.bot.access import AccessMiddleware, is_allowed
from app.bot.handlers import router
from app.bot.handlers_admin import router as admin_router
from app.bot.handlers_admin import _is_admin, _landlord_id
from app.bot.handlers_directory import router as directory_router
from app.config import get_settings
from app.db.base import async_session_factory
from app.db.models import User
from app.scheduler.runner import build_scheduler
from app.utils.logger import logger
from app.version import version_line
from app.services.karta_link import base_url
from app.web.auth import Auth
from app.web.keys import issue_key
from app.web.server import mount

# Интервал проверки очереди TG-уведомлений, сек
DISPATCH_INTERVAL = 15


class FSMCleanupMiddleware(BaseMiddleware):
    """Удаляет сообщение пользователя, если оно было вводом внутри мастера (FSM).

    В связке с мастерами «в одном сообщении» (wiz_show) это убирает спам:
    и подсказки бота (правятся на месте), и введённые пользователем значения.
    """

    async def __call__(self, handler, event, data):
        state = data.get("state")
        active = bool(state and await state.get_state())
        result = await handler(event, data)
        if active:
            try:
                await event.delete()
            except Exception:
                pass
        return result


def build_bot() -> Bot:
    return Bot(
        token=get_settings().bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


async def _dispatch_loop(bot: Bot) -> None:
    """Периодически отправляет очередные TG-уведомления."""
    async def _send(chat_id: int, text: str) -> None:
        await bot.send_message(chat_id, text)

    while True:
        try:
            async with async_session_factory() as session:
                tg_stats = await notifier.dispatch_telegram(session, _send)
                await session.commit()
                if any(tg_stats.values()):
                    logger.info("TG-уведомления: %s", tg_stats)
        except Exception:
            logger.exception("Ошибка цикла доставки уведомлений")
        await asyncio.sleep(DISPATCH_INTERVAL)


async def run() -> None:
    """Точка входа бота (polling + планировщик + фоновая доставка)."""
    # Идемпотентная первичная инициализация: арендодатель + владельцы + настройки.
    # Гарантирует, что разделы бота не падают с «Нет арендодателя» на чистой БД.
    try:
        from app.scripts.bootstrap import bootstrap

        await bootstrap()
    except Exception:
        logger.exception("Не удалось выполнить первичную инициализацию (bootstrap)")

    bot = build_bot()
    dp = Dispatcher()
    # Доступ проверяется до фильтров и хендлеров — и для сообщений, и для кнопок.
    dp.message.outer_middleware(AccessMiddleware())
    dp.callback_query.outer_middleware(AccessMiddleware())
    dp.message.middleware(FSMCleanupMiddleware())
    web_app = None
    if get_settings().web_enabled:
        public_url = base_url()
        parts = urlsplit(public_url or "")
        local = parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}
        if not parts.hostname or parts.path or parts.query or parts.fragment or (parts.scheme != "https" and not local):
            logger.error("Для кабинета задайте PUBLIC_BASE_URL с HTTPS или HTTP на localhost")
        else:
            auth = Auth()
            web_app = karta_web.build_app()
            username = (await bot.get_me()).username

            async def operator_id(session, employee_id):
                return await session.scalar(select(User.id).where(User.tg_id == employee_id))

            def delivery_url(token: str) -> str:
                return f"https://t.me/{username}?start=web_{token}"

            mount(web_app, auth, public_url, is_allowed=is_allowed, landlord_id=_landlord_id,
                  operator_id=operator_id, is_admin=_is_admin,
                  delivery_url=delivery_url)
            web_router = Router()
            key_lock = asyncio.Lock()

            @web_router.message(Command("webkey"), F.chat.type == "private")
            async def create_web_key(message: Message) -> None:
                if message.from_user is None:
                    return
                employee_id = message.from_user.id
                async with key_lock:
                    async with async_session_factory() as session:
                        key = await issue_key(session, employee_id)
                        await message.answer(
                            f"Личный ключ для входа в кабинет: <code>{key}</code>\n"
                            "Скопируйте его в поле «Ключ доступа». Предыдущий ключ и сеансы будут отключены. "
                            "Храните ключ в секрете."
                        )
                        await session.commit()
                    auth.revoke(employee_id)

            @web_router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^web_[A-Za-z0-9_-]{32}$")), F.chat.type == "private")
            async def web_login(message: Message, command: CommandObject) -> None:
                token = re.fullmatch(r"web_([A-Za-z0-9_-]{32})", command.args or "")
                code = auth.issue_code(token[1], message.from_user.id) if token and message.from_user else None
                if code is None:
                    await message.answer("Запрос на вход недействителен. Начните вход в браузере.")
                    return
                await message.answer(f"Код для входа в кабинет: <code>{code}</code>\nВведите его на странице входа.")

            dp.include_router(web_router)

    dp.include_router(router)
    dp.include_router(admin_router)
    dp.include_router(directory_router)

    @dp.error()
    async def on_error(event: ErrorEvent) -> None:
        """Глобальный обработчик: логируем ошибку и не оставляем чат «немым».

        Сбрасываем зависшее FSM-состояние и сообщаем пользователю, чтобы бот
        всегда отвечал, даже если конкретный хендлер упал.
        """
        logger.exception("Необработанная ошибка в хендлере: %s", event.exception)
        upd = event.update
        msg = upd.message or (upd.callback_query.message if upd.callback_query else None)
        frm = upd.message.from_user if upd.message else (
            upd.callback_query.from_user if upd.callback_query else None
        )
        if msg is None or frm is None:
            return
        try:
            key = StorageKey(bot_id=bot.id, chat_id=msg.chat.id, user_id=frm.id)
            await FSMContext(storage=dp.storage, key=key).clear()
        except Exception:
            logger.exception("Не удалось сбросить состояние после ошибки")
        try:
            await msg.answer("⚠️ Произошла ошибка. Действие отменено, попробуйте снова: /start")
        except Exception:
            logger.exception("Не удалось уведомить пользователя об ошибке")

    # Планировщик: начисления 1-го числа, ежедневно — пеня и напоминания по задачам.
    scheduler = build_scheduler()
    scheduler.start()
    dispatch_task = asyncio.create_task(_dispatch_loop(bot))
    karta_runner = await karta_web.start(web_app)  # None, если PUBLIC_BASE_URL не задан
    logger.info("Бот и планировщик запущены (polling), версия: %s", version_line())
    try:
        # drop_pending_updates — чистим backlog (в т.ч. после сбоя/двойного запуска).
        await dp.start_polling(bot, drop_pending_updates=True)
    finally:
        scheduler.shutdown(wait=False)
        dispatch_task.cancel()
        if karta_runner is not None:
            await karta_runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(run())
