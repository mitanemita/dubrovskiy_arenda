"""Отчёты для бота: платежи по помещениям, электричество."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ChargeType, LeaseStatus, PaymentStatus
from app.db.models import Charge, Lease, Meter, MeterReading, Payment, PaymentAllocation, Premises, StandaloneReceipt, Tenant
from app.services.billing_service import period_start


_CHARGE_TYPE_RU = {
    ChargeType.rent: "аренда",
    ChargeType.electricity: "электричество",
    ChargeType.penalty: "пеня",
    ChargeType.other: "прочее",
}


async def tenant_payment_status(session: AsyncSession, landlord_id: int, period: date) -> dict:
    """По каждому активному договору за период: начислено / оплачено / долг по типам / телефон.

    Возвращает {'rows': [...], 'paid': N, 'unpaid': M, 'total': K, 'total_debt': Decimal}.
    """
    period = period_start(period)
    leases = (await session.execute(
        select(Lease.id, Tenant.name, Tenant.phone, Premises.label)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .join(Premises, Premises.id == Lease.premises_id)
        .where(Tenant.landlord_id == landlord_id, or_(
            Lease.status == LeaseStatus.active,
            select(Charge.id).where(Charge.lease_id == Lease.id, Charge.period == period).exists(),
        ))
        .order_by(Tenant.name)
    )).all()

    rows: list[dict] = []
    paid_count = 0
    total_debt = Decimal("0")
    by_lease = defaultdict(list)
    details = await session.execute(
        select(Charge.lease_id, Charge.type, Charge.amount, Charge.paid_amount)
        .join(Lease).join(Tenant)
        .where(Tenant.landlord_id == landlord_id, Charge.period == period)
        .order_by(Charge.id)
    )
    for lease_id, kind, amount, paid_amount in details:
        by_lease[lease_id].append((kind, amount, paid_amount))
    for lease_id, tenant_name, tenant_phone, premises_label in leases:
        charges = by_lease[lease_id]
        charged = sum((a for _, a, _ in charges), Decimal("0"))
        paid = sum((p for _, _, p in charges), Decimal("0"))
        debt = sum((max(a - p, Decimal(0)) for _, a, p in charges), Decimal(0))
        # Что именно не оплачено — по типам начислений
        unpaid_parts = []
        for ctype, amount, paid_amount in charges:
            rem = amount - paid_amount
            if rem > 0:
                unpaid_parts.append(f"{_CHARGE_TYPE_RU.get(ctype, ctype.value)} {rem} ₽")
        is_paid = charged > 0 and debt <= 0
        if is_paid:
            paid_count += 1
        if debt > 0:
            total_debt += debt
        rows.append({
            "tenant": tenant_name, "phone": tenant_phone, "premises": premises_label,
            "charged": charged, "paid": paid, "debt": debt if debt > 0 else Decimal("0"),
            "is_paid": is_paid, "has_charges": charged > 0,
            "unpaid_detail": ", ".join(unpaid_parts),
        })
    return {
        "rows": rows,
        "paid": paid_count,
        "unpaid": len(rows) - paid_count,
        "total": len(rows),
        "total_debt": total_debt,
    }


async def monthly_summary(session: AsyncSession, landlord_id: int, period: date, *, status=None) -> dict:
    """Сводка за месяц: доход, расход, электричество, число должников."""
    from app.db.models import Expense

    period = period_start(period)
    # Доход = оплачено по начислениям за период
    income = (await session.execute(
        select(func.coalesce(func.sum(Charge.paid_amount), 0))
        .join(Lease, Lease.id == Charge.lease_id)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Tenant.landlord_id == landlord_id, Charge.period == period)
    )).scalar_one()
    standalone = (await session.execute(
        select(func.coalesce(func.sum(StandaloneReceipt.amount), 0)).where(
            StandaloneReceipt.landlord_id == landlord_id, StandaloneReceipt.period == period)
    )).scalar_one()
    allocated = (select(PaymentAllocation.payment_id, func.sum(PaymentAllocation.amount).label("total"))
                 .join(Payment).join(Lease).join(Tenant)
                 .where(Payment.period == period, Tenant.landlord_id == landlord_id)
                 .group_by(PaymentAllocation.payment_id).subquery())
    unallocated = (await session.execute(
        select(func.coalesce(func.sum(Payment.amount - func.coalesce(allocated.c.total, 0)), 0))
        .join(Lease, Lease.id == Payment.lease_id)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .outerjoin(allocated, allocated.c.payment_id == Payment.id)
        .where(Tenant.landlord_id == landlord_id, Payment.period == period,
               Payment.status.in_([PaymentStatus.confirmed, PaymentStatus.partial]))
    )).scalar_one()
    # Электричество (начислено) за период
    elec = (await session.execute(
        select(func.coalesce(func.sum(Charge.amount), 0))
        .join(Lease, Lease.id == Charge.lease_id)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Tenant.landlord_id == landlord_id, Charge.period == period,
               Charge.type == ChargeType.electricity)
    )).scalar_one()
    # Расходы за период
    expense = (await session.execute(
        select(func.coalesce(func.sum(Expense.amount), 0))
        .where(Expense.landlord_id == landlord_id, Expense.period == period)
    )).scalar_one()
    if status is None:
        status = await tenant_payment_status(session, landlord_id, period)
    return {
        "income": Decimal(str(income)) + Decimal(str(standalone)) + Decimal(str(unallocated)),
        "unallocated_income": Decimal(str(unallocated)),
        "standalone_income": Decimal(str(standalone)),
        "expense": Decimal(str(expense)),
        "electricity": Decimal(str(elec)),
        "debtors": sum(row["debt"] > 0 for row in status["rows"]),
        "total_debt": status["total_debt"],
        "leases": status["total"],
    }


async def payments_by_premises(session: AsyncSession, landlord_id: int, period: date) -> list[dict]:
    """Оплачено по начислениям периода в разрезе помещений (как «Доход» в сводке)."""
    result = await session.execute(
        select(Premises.label, func.sum(Charge.paid_amount))
        .join(Lease, Lease.premises_id == Premises.id)
        .join(Charge, Charge.lease_id == Lease.id)
        .where(Premises.landlord_id == landlord_id, Charge.period == period_start(period))
        .group_by(Premises.label)
        .order_by(Premises.label)
    )
    return [
        {"premises": label, "confirmed_total": Decimal(str(total))}
        for label, total in result.all() if total and total > 0
    ]


async def electricity_status(session: AsyncSession, landlord_id: int, period: date) -> list[dict]:
    """По каждому помещению со счётчиком: получен ли замер, расход, начислено,
    оплачено/долг по электричеству за период.

    Строки: {premises, has_reading, consumption, charged, paid, debt, is_paid}.
    """
    period = period_start(period)
    # Aggregate independently so multiple meters cannot multiply lease amounts.
    readings = (
        select(Meter.premises_id, func.count(MeterReading.id).label("n"),
               func.sum(MeterReading.consumption).label("consumption"))
        .join(Premises, Premises.id == Meter.premises_id)
        .outerjoin(MeterReading, (MeterReading.meter_id == Meter.id) & (MeterReading.period == period))
        .where(Premises.landlord_id == landlord_id)
        .group_by(Meter.premises_id).subquery()
    )
    totals = (
        select(Lease.premises_id, func.sum(Charge.amount).label("charged"),
               func.sum(Charge.paid_amount).label("paid"),
               func.sum(func.greatest(Charge.amount - Charge.paid_amount, 0)).label("debt"))
        .join(Charge, Charge.lease_id == Lease.id).join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Tenant.landlord_id == landlord_id, Charge.type == ChargeType.electricity, Charge.period == period)
        .group_by(Lease.premises_id).subquery()
    )
    result = await session.execute(
        select(Premises.label, func.coalesce(readings.c.n, 0), func.coalesce(readings.c.consumption, 0),
               func.coalesce(totals.c.charged, 0), func.coalesce(totals.c.paid, 0), func.coalesce(totals.c.debt, 0))
        .outerjoin(readings, readings.c.premises_id == Premises.id)
        .outerjoin(totals, totals.c.premises_id == Premises.id)
        .where(Premises.landlord_id == landlord_id,
               or_(readings.c.premises_id.is_not(None), totals.c.premises_id.is_not(None)))
        .order_by(Premises.label)
    )
    rows = []
    for label, n_readings, cons, charged, paid, debt in result:
        rows.append({
            "premises": label,
            "has_reading": n_readings > 0,
            "consumption": Decimal(str(cons)),
            "charged": charged,
            "paid": paid,
            "debt": debt if debt > 0 else Decimal("0"),
            "is_paid": charged > 0 and debt <= 0,
        })
    return rows
