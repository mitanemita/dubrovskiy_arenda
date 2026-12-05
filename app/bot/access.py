"""Контроль доступа: бот отвечает только операторам.

Проверка стоит перед ВСЕМИ хендлерами (сообщения и нажатия кнопок), поэтому
посторонний не увидит данные ни через /start, ни через /menu, ни через кнопку
в пересланном сообщении.
"""
from __future__ import annotations

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select

from app.config import get_settings
from app.db.base import async_session_factory
from app.db.enums import UserRole
from app.db.models import User
from app.services.landlord_service import get_default_landlord_id

DENIED_TEXT = "⛔ Доступ запрещён. Обратитесь к администратору."


async def is_allowed(tg_id: int) -> bool:
    """Доступ разрешён администраторам из ADMIN_IDS или активным пользователям в БД."""
    if tg_id in get_settings().admin_ids:
        return True
    async with async_session_factory() as session:
        result = await session.execute(
            select(User.id).where(User.tg_id == tg_id, User.is_active.is_(True))
        )
        return result.scalar_one_or_none() is not None


async def landlord_id(session, tg_id: int) -> int | None:
    owner = await session.scalar(select(User.landlord_id).where(User.tg_id == tg_id))
    return owner if owner is not None else await get_default_landlord_id(session)


async def is_admin(session, tg_id: int) -> bool:
    if tg_id in get_settings().admin_ids:
        return True
    role = await session.scalar(select(User.role).where(User.tg_id == tg_id, User.is_active.is_(True)))
    return role in (UserRole.owner, UserRole.admin)


class AccessMiddleware(BaseMiddleware):
    """Не пропускает к хендлерам сообщения и нажатия от посторонних."""

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is not None and await is_allowed(user.id):
            return await handler(event, data)
        if isinstance(event, CallbackQuery):
            await event.answer("Доступ запрещён", show_alert=True)
        elif isinstance(event, Message):
            await event.answer(DENIED_TEXT)
        return None
