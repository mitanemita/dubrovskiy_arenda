"""Monthly financial terms. Never project a later observation backwards."""

from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.config import get_settings
from app.db.enums import NotifChannel
from app.db.models import FinancialTerm, Notification
from app.services.notification_service import enqueue


class ReviewRequired(ValueError):
    pass


def month():
    return datetime.now(ZoneInfo(get_settings().timezone)).date().replace(day=1)


def record(db, owner, key, value, effective=None):
    db.add(
        FinancialTerm(
            landlord_id=owner,
            key=key,
            value=str(value),
            effective=(effective or month()).replace(day=1),
        )
    )


async def lookup(db, owner, key, period, *, original=None):
    await db.flush()
    query = select(FinancialTerm.value).where(
        FinancialTerm.landlord_id == owner, FinancialTerm.key == key
    )
    value = await db.scalar(
        query.where(FinancialTerm.effective <= period.replace(day=1))
        .order_by(FinancialTerm.effective.desc(), FinancialTerm.id.desc())
        .limit(1)
    )
    if value is None:
        # A newly inserted object without any edits still carries its original terms.
        # Imported objects already have a migration snapshot, even if it is later.
        if original is not None and await db.scalar(query.limit(1)) is None:
            return original
        raise ReviewRequired(
            f"Не подтверждены условия за {period:%m.%Y}. Нужна сверка."
        )
    return value


async def rent(db, owner, lease, period):
    return Decimal(
        await lookup(db, owner, f"rent/{lease.id}", period, original=lease.rent_amount)
    )


async def notify(db, owner, period, reason, lease=None):
    subject = f"Финансовая сверка · {period:%m.%Y}"
    body = (f"Договор №{lease.contract_no}. " if lease else "") + reason
    lease_id = lease.id if lease else None
    await db.flush()
    if (
        await db.scalar(
            select(Notification.id)
            .where(
                Notification.landlord_id == owner,
                Notification.type == "finance_review",
                Notification.subject == subject,
                Notification.related_lease_id == lease_id,
                Notification.body == body,
            )
            .limit(1)
        )
        is None
    ):
        await enqueue(
            db,
            landlord_id=owner,
            type="finance_review",
            channel=NotifChannel.telegram,
            subject=subject,
            body=body,
            related_lease_id=lease_id,
        )


async def rate_changed(db, owner, period, today, rate):
    rows = await db.execute(
        select(FinancialTerm.effective, FinancialTerm.value)
        .where(
            FinancialTerm.landlord_id == owner,
            FinancialTerm.key == "penalty_rate",
            FinancialTerm.effective > period,
            FinancialTerm.effective <= today,
        )
        .order_by(FinancialTerm.id)
    )
    return any(Decimal(value) != rate for value in dict(rows.all()).values())


async def payment_day(db, lease, period):
    from app.db.models import Tenant

    owner = await db.scalar(select(Tenant.landlord_id).where(Tenant.id == lease.tenant_id))
    return int(await lookup(db, owner, f"day/{lease.id}", period, original=lease.payment_day))
