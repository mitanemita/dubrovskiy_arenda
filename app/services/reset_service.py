"""Сброс тестовых отметок оплаты и начислений пени."""
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.enums import ChargeType
from app.db.models import (
    Charge,
    Lease,
    Payment,
    PaymentAllocation,
    StandaloneReceipt,
    Tenant,
)
from app.domain.allocation import charge_status
from app.services.billing_service import period_start


async def reset_allowed(session: AsyncSession) -> bool:
    settings = get_settings()
    if settings.environment != "test" or not settings.allow_test_reset:
        return False
    database = await session.scalar(select(func.current_database()))
    return database.endswith("_test")


async def reset_finances(session: AsyncSession, landlord_id: int, period: date | None, today: date) -> dict:
    """Удаляет пеню и оплаты за период; сохраняет основную сумму начислений.

    Части платежа за другие периоды и нераспределённый остаток сохраняются.
    Для полного сброса удаляются также нераспределённые платежи.
    """
    if not await reset_allowed(session):
        raise PermissionError("Сброс разрешён только в тестовой базе.")
    if period is not None:
        period = period_start(period)
    receipts = delete(StandaloneReceipt).where(StandaloneReceipt.landlord_id == landlord_id)
    if period is not None:
        receipts = receipts.where(StandaloneReceipt.period == period)
    await session.execute(receipts)
    lease_ids = select(Lease.id).join(Tenant, Tenant.id == Lease.tenant_id).where(Tenant.landlord_id == landlord_id)
    await session.execute(select(Lease.id).where(Lease.id.in_(lease_ids)).order_by(Lease.id).with_for_update())
    query = select(Charge).where(Charge.lease_id.in_(lease_ids)).with_for_update()
    if period is not None:
        query = query.where(Charge.period == period)
    charges = (await session.execute(query)).scalars().all()
    ids = [c.id for c in charges]
    allocations = (await session.execute(
        select(PaymentAllocation).where(PaymentAllocation.charge_id.in_(ids))
    )).scalars().all() if ids else []
    removed_by_payment = {}
    for allocation in allocations:
        removed_by_payment[allocation.payment_id] = removed_by_payment.get(allocation.payment_id, Decimal("0")) + allocation.amount
        await session.delete(allocation)
    await session.flush()
    remaining_payment_ids = set((await session.execute(select(PaymentAllocation.payment_id))).scalars().all())
    payments = (await session.execute(select(Payment).where(Payment.lease_id.in_(lease_ids)).with_for_update())).scalars().all()
    deleted_payments = 0
    for payment in payments:
        removed = removed_by_payment.get(payment.id, Decimal("0"))
        if period is None or (payment.period == period and payment.id not in remaining_payment_ids):
            await session.delete(payment)
            deleted_payments += 1
        elif removed:
            payment.amount -= removed
            if payment.amount <= 0:
                await session.delete(payment)
                deleted_payments += 1
    penalties = 0
    for charge in charges:
        if charge.type == ChargeType.penalty:
            await session.delete(charge)
            penalties += 1
        else:
            charge.paid_amount = Decimal("0")
            charge.status = charge_status(charge.amount, charge.paid_amount, charge.due_date, today, already_sent=True)
    await session.flush()
    return {"penalties": penalties, "payments": deleted_payments, "charges": len(charges)}
