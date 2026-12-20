"""Срез условий, начислений и оплат договора за расчётный месяц."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.db.enums import ChargeType, PaymentStatus
from app.db.models import Charge, FinancialTerm, Lease, Payment, PaymentAllocation, Tenant
from app.domain.billing import payment_due_date


def overlaps(lease: Lease, period: date) -> bool:
    """Завершённый сегодня договор мог действовать в выбранном месяце."""
    start = lease.start_date or lease.contract_date
    return start.replace(day=1) <= period and (lease.end_date is None or lease.end_date >= period)


@dataclass
class LeaseMonth:
    charges: list[Charge] = field(default_factory=list)
    payments: dict[int, list[tuple[date | None, Decimal]]] = field(default_factory=lambda: defaultdict(list))
    due: date | None = None
    rent: Decimal | None = None


async def for_month(db, landlord_id, leases, period):
    """Загружает данные для списка или одной карточки без запроса на каждый договор."""
    result = {lease.id: LeaseMonth() for lease in leases}
    if not result:
        return result
    charges = await db.scalars(
        select(Charge).join(Lease, Lease.id == Charge.lease_id).join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Tenant.landlord_id == landlord_id, Charge.lease_id.in_(list(result)), Charge.period == period)
        .order_by(Charge.type, Charge.id)
    )
    charge_ids = []
    for charge in charges:
        result[charge.lease_id].charges.append(charge)
        charge_ids.append(charge.id)
    if charge_ids:
        # Дата фактического поступления может быть позже месяца начисления.
        rows = await db.execute(
            select(Charge.lease_id, Charge.id, Payment.payment_date, PaymentAllocation.amount)
            .select_from(Charge)
            .join(PaymentAllocation, PaymentAllocation.charge_id == Charge.id)
            .join(Payment, Payment.id == PaymentAllocation.payment_id)
            .where(Charge.id.in_(charge_ids), Payment.lease_id == Charge.lease_id,
                   Payment.status.in_([PaymentStatus.confirmed, PaymentStatus.partial]))
            .order_by(Payment.payment_date, Payment.id)
        )
        for lease_id, charge_id, paid_on, amount in rows:
            result[lease_id].payments[charge_id].append((paid_on, amount))

    # Как в terms.lookup: не подставляем поздние условия в неизвестный прошлый период.
    keys = [f"{prefix}/{lease_id}" for lease_id in result for prefix in ("rent", "day")]
    history = await db.execute(
        select(FinancialTerm.key, FinancialTerm.effective, FinancialTerm.value)
        .where(FinancialTerm.landlord_id == landlord_id, FinancialTerm.key.in_(keys))
        .order_by(FinancialTerm.effective, FinancialTerm.id)
    )
    values = {}
    for key, effective, value in history:
        values.setdefault(key, None)
        if effective <= period:
            values[key] = value
    for lease in leases:
        info = result[lease.id]
        rent = values.get(f"rent/{lease.id}", lease.rent_amount)
        info.rent = Decimal(rent) if rent is not None else None
        info.due = next((c.due_date for c in info.charges if c.type == ChargeType.rent and c.due_date), None)
        day = values.get(f"day/{lease.id}", lease.payment_day)
        if not info.due and day is not None and overlaps(lease, period):
            info.due = payment_due_date(period, int(day))
    return result
