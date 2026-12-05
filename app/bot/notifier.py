"""Доставка Telegram-уведомлений из очереди (таблица notifications)."""
from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import NotifChannel
from app.services import notification_dispatch
from app.services.notification_service import CABINET_NOTICE_TYPES
from app.utils.logger import logger


class Sender(Protocol):
    """Минимальный интерфейс отправки (реализуется aiogram Bot.send_message)."""

    async def __call__(self, chat_id: int, text: str) -> None: ...


async def dispatch_telegram(session: AsyncSession, send: Sender) -> dict:
    """Отправляет все очередные TG-уведомления. Возвращает статистику."""
    stats = {"sent": 0, "failed": 0}
    # Напоминания по задачам и договорам видны во входящих кабинета.
    pending = await notification_dispatch.get_pending(
        session, NotifChannel.telegram, exclude_types=CABINET_NOTICE_TYPES
    )

    for notif in pending:
        recipients = await notification_dispatch.landlord_tg_ids(session, notif.landlord_id)
        if not recipients:
            notification_dispatch.mark_failed(notif)
            stats["failed"] += 1
            continue

        text = f"<b>{notif.subject or 'Уведомление'}</b>\n{notif.body or ''}".strip()

        ok = True
        for chat_id in recipients:
            try:
                await send(chat_id=chat_id, text=text)
            except Exception:
                ok = False
                logger.exception("Не удалось отправить TG-уведомление %s в чат %s", notif.id, chat_id)

        if ok:
            notification_dispatch.mark_sent(notif)
            stats["sent"] += 1
        else:
            notification_dispatch.mark_failed(notif)
            stats["failed"] += 1

    return stats
