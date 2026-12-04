"""Запуск кабинета, планировщика и бота для входа."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import urlsplit

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.filters.command import CommandObject
from aiogram.types import BotCommand, ErrorEvent, Message
from sqlalchemy import select

from app.bot import karta_web
from app.bot.access import AccessMiddleware, is_admin, is_allowed, landlord_id
from app.config import get_settings
from app.db.base import async_session_factory
from app.db.models import User
from app.scheduler.runner import build_scheduler
from app.services.karta_link import base_url
from app.utils.logger import logger
from app.version import version_line
from app.web.auth import Auth
from app.web.keys import issue_key
from app.web.server import mount

_WEB_LOGIN = re.compile(r"web_([A-Za-z0-9_-]{32})")


def build_bot() -> Bot:
    return Bot(
        token=get_settings().bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def build_dispatcher(auth: Auth | None) -> Dispatcher:
    dp = Dispatcher(disable_fsm=True)
    router = Router()
    router.message.filter(F.chat.type == "private")
    router.message.middleware(AccessMiddleware())
    key_lock = asyncio.Lock()

    @router.message(Command("webkey"))
    async def create_web_key(message: Message) -> None:
        if auth is None:
            await message.answer("Кабинет сейчас недоступен.")
            return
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

    @router.message(CommandStart(deep_link=True, magic=F.args.regexp(_WEB_LOGIN.pattern)))
    async def web_login(message: Message, command: CommandObject) -> None:
        token = _WEB_LOGIN.fullmatch(command.args or "")
        code = auth.issue_code(token[1], message.from_user.id) if auth and token and message.from_user else None
        if code is None:
            await message.answer("Запрос на вход недействителен. Начните вход в браузере.")
            return
        await message.answer(f"Код для входа в кабинет: <code>{code}</code>\nВведите его на странице входа.")

    @router.message(CommandStart())
    async def start_help(message: Message) -> None:
        await message.answer("Чтобы получить личный ключ для веб-кабинета, отправьте /webkey.")

    @router.error()
    async def on_error(event: ErrorEvent) -> None:
        logger.error("Ошибка обработки команды входа", exc_info=event.exception)
        if event.update.message is not None:
            await event.update.message.answer("Не удалось выполнить команду. Попробуйте ещё раз.")

    dp.include_router(router)
    return dp


async def run() -> None:
    try:
        from app.scripts.bootstrap import bootstrap

        await bootstrap()
    except Exception:
        logger.exception("Не удалось выполнить первичную инициализацию (bootstrap)")

    auth = None
    scheduler = build_scheduler()
    web_runner = None
    async with build_bot().context() as bot:
        try:
            public_url = base_url()
            if get_settings().web_enabled:
                parts = urlsplit(public_url or "")
                local = parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1"}
                valid_origin = parts.hostname and not (parts.path or parts.query or parts.fragment)
                if valid_origin and (parts.scheme == "https" or local):
                    auth = Auth()
                    web_app = karta_web.build_app()
                    username = (await bot.get_me()).username

                    async def operator_id(session, employee_id):
                        return await session.scalar(select(User.id).where(User.tg_id == employee_id))

                    def delivery_url(token: str) -> str:
                        return f"https://t.me/{username}?start=web_{token}"

                    mount(web_app, auth, public_url, is_allowed=is_allowed, landlord_id=landlord_id,
                          operator_id=operator_id, is_admin=is_admin, delivery_url=delivery_url)
                    web_runner = await karta_web.start(web_app)
                    if web_runner is None:
                        auth = None
                else:
                    logger.error("Для кабинета задайте PUBLIC_BASE_URL с HTTPS или HTTP на localhost")

            try:
                await bot.set_my_commands([BotCommand(command="webkey", description="Получить ключ доступа")])
            except Exception:
                logger.warning("Не удалось обновить список команд бота", exc_info=True)
            scheduler.start()
            logger.info("Веб-кабинет, планировщик и бот входа, версия: %s", version_line())
            dp = build_dispatcher(auth)
            await dp.start_polling(bot, allowed_updates=["message"], drop_pending_updates=True,
                                   close_bot_session=False)
        finally:
            if scheduler.running:
                scheduler.shutdown(wait=False)
            if web_runner is not None:
                await web_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(run())
