"""Постановка Telegram-уведомлений арендодателю в очередь (таблица notifications).

Напоминания по задачам и договорам отображаются в разделе «Задачи» веб-кабинета.
"""
from __future__ import annotations

from sqlalchemy import and_, or_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import NotifChannel, NotifStatus
from app.db.models import Notification

TASK_NOTIF_TYPE = "task_reminder"
LEASE_NOTIF_TYPE = "lease_end_reminder"
CABINET_NOTICE_TYPES = {TASK_NOTIF_TYPE, LEASE_NOTIF_TYPE}


def cabinet_notice():
    return or_(Notification.type.in_([TASK_NOTIF_TYPE, "finance_review"]),
               and_(Notification.type == LEASE_NOTIF_TYPE, Notification.related_lease_id.is_not(None)))


async def close_lease_reminders(session: AsyncSession, lease_id: int) -> None:
    await session.execute(update(Notification).where(
        Notification.related_lease_id == lease_id, Notification.type == LEASE_NOTIF_TYPE,
        Notification.status == NotifStatus.queued,
    ).values(status=NotifStatus.sent))


async def enqueue(
    session: AsyncSession,
    *,
    landlord_id: int,
    channel: NotifChannel,
    type: str,
    subject: str | None = None,
    body: str | None = None,
    related_task_id: int | None = None,
    related_lease_id: int | None = None,
) -> Notification:
    """Ставит уведомление в очередь (status=queued)."""
    notif = Notification(
        landlord_id=landlord_id,
        channel=channel,
        type=type,
        subject=subject,
        body=body,
        related_task_id=related_task_id,
        related_lease_id=related_lease_id,
        status=NotifStatus.queued,
    )
    session.add(notif)
    return notif
