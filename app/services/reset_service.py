"""Сброс тестовых отметок оплаты и начислений пени."""
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ChargeType
from app.db.models import Charge, Lease, Payment, PaymentAllocation, StandaloneReceipt, Tenant
from app.domain.allocation import charge_status
from app.services.billing_service import period_start


async def reset_finances(session: AsyncSession, landlord_id: int, period: date | None, today: date) -> dict:
    """Удаляет пеню и оплаты за период; сохраняет основную сумму начислений.

    Части платежа за другие периоды сохраняются. Остаток удаляется, если
    сам платёж помечен сбрасываемым месяцем. Полный сброс удаляет все оплаты.
    """
    if period is not None:
        period = period_start(period)
    receipts = delete(StandaloneReceipt).where(StandaloneReceipt.landlord_id == landlord_id)
    if period is not None:
        receipts = receipts.where(StandaloneReceipt.period == period)
    await session.execute(receipts)
    lease_ids = select(Lease.id).join(Tenant, Tenant.id == Lease.tenant_id).where(Tenant.landlord_id == landlord_id)
    await session.execute(lease_ids.order_by(Lease.id).with_for_update(of=Lease))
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
    payments = (await session.execute(select(Payment).where(Payment.lease_id.in_(lease_ids)).with_for_update())).scalars().all()
    remaining = dict((await session.execute(
        select(PaymentAllocation.payment_id, func.sum(PaymentAllocation.amount))
        .join(Payment).where(Payment.lease_id.in_(lease_ids))
        .group_by(PaymentAllocation.payment_id)
    )).all())
    deleted_payments = 0
    for payment in payments:
        if period is None:
            amount = Decimal("0")
        elif payment.period == period:
            amount = remaining.get(payment.id, Decimal("0"))
        elif payment.id in removed_by_payment:
            amount = payment.amount - removed_by_payment[payment.id]
        else:
            continue
        if amount <= 0:
            await session.delete(payment)
            deleted_payments += 1
        else:
            payment.amount = amount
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
