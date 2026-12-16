"""Сервис платежей: ручная отметка оплаты и разнос по начислениям."""
from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ChargeType, DataSource, PaymentStatus
from app.db.models import Charge, Payment, PaymentAllocation
from app.services.finance_lock import lock_lease
from app.domain.money import money
from app.domain.allocation import ChargeOutstanding, allocate_payment, charge_status

def payment_amount(amount: Decimal) -> Decimal:
    amount = money(amount)
    if not 0 < amount < Decimal("10000000000"):
        raise ValueError("Проверьте сумму платежа.")
    return amount


# Приоритет погашения начислений внутри периода
_TYPE_ORDER = {ChargeType.penalty: 0, ChargeType.rent: 1, ChargeType.electricity: 2, ChargeType.other: 3}


async def register_payment(
    session: AsyncSession,
    lease_id: int,
    amount: Decimal,
    *,
    payment_date: date | None = None,
) -> Payment:
    """Создаёт платёж, внесённый вручную (подтверждается через confirm_payment)."""
    amount = payment_amount(amount)
    payment = Payment(
        lease_id=lease_id,
        amount=amount,
        payment_date=payment_date,
        source=DataSource.manual,
        status=PaymentStatus.pending,
    )
    session.add(payment)
    return payment


async def _outstanding_charges(session: AsyncSession, lease_id: int) -> list[Charge]:
    """Начисления с остатком > 0, в порядке погашения: период ↑, тип по приоритету."""
    result = await session.execute(
        select(Charge).where(Charge.lease_id == lease_id, Charge.amount > Charge.paid_amount)
        .order_by(Charge.id).with_for_update().execution_options(populate_existing=True)
    )
    charges = [c for c in result.scalars().all() if (c.amount - c.paid_amount) > 0]
    charges.sort(key=lambda c: (c.period, _TYPE_ORDER.get(c.type, 9)))
    return charges


async def confirm_payment(
    session: AsyncSession, payment: Payment, confirmed_by_id: int | None, today: date
) -> dict:
    """Подтверждает платёж, разносит его по начислениям и обновляет их статусы.

    Возвращает сводку: разнесено, переплата, оставшаяся недоплата по начислениям.
    """
    await lock_lease(session, payment.lease_id)
    await session.refresh(payment, with_for_update=True)
    if payment.status != PaymentStatus.pending or payment.confirmed_at is not None:
        raise ValueError("Платёж уже обработан.")
    payment.amount = payment_amount(payment.amount)
    charges = await _outstanding_charges(session, payment.lease_id)
    outstanding = [
        ChargeOutstanding(charge_id=c.id, outstanding=(c.amount - c.paid_amount)) for c in charges
    ]
    result = allocate_payment(payment.amount, outstanding)

    by_id = {c.id: c for c in charges}
    for alloc in result.allocations:
        charge = by_id[alloc.charge_id]
        charge.paid_amount = charge.paid_amount + alloc.amount
        charge.status = charge_status(
            charge.amount, charge.paid_amount, charge.due_date, today, already_sent=True
        )
        session.add(PaymentAllocation(payment_id=payment.id, charge_id=charge.id, amount=alloc.amount))

    total_allocated = payment.amount - result.leftover
    # Частичный платёж, если он не закрыл все начисления полностью
    remaining_debt = sum((c.amount - c.paid_amount) for c in charges)
    payment.status = PaymentStatus.partial if remaining_debt > 0 else PaymentStatus.confirmed
    payment.confirmed_by_id = confirmed_by_id
    payment.confirmed_at = datetime.now(UTC)

    return {
        "allocated": total_allocated,
        "leftover": result.leftover,
        "remaining_debt": remaining_debt if remaining_debt > 0 else Decimal("0"),
        "fully_paid": remaining_debt <= 0,
    }


async def pay_charge(
    session: AsyncSession,
    charge: Charge,
    amount: Decimal,
    *,
    confirmed_by_id: int | None,
    today: date,
) -> dict:
    """Отмечает оплату КОНКРЕТНОГО начисления (напр. только электричество).

    Создаёт подтверждённый платёж и разносит его на это начисление (излишек
    сверх остатка начисления не разносится). Возвращает сводку.
    """
    amount = payment_amount(amount)
    await lock_lease(session, charge.lease_id)
    await session.refresh(charge, with_for_update=True)
    if charge.paid_amount >= charge.amount:
        raise ValueError("Начисление уже оплачено.")
    payment = Payment(
        lease_id=charge.lease_id,
        amount=amount,
        period=charge.period,
        payment_date=today,
        source=DataSource.manual,
        status=PaymentStatus.pending,
    )
    session.add(payment)
    await session.flush()

    outstanding = charge.amount - charge.paid_amount
    allocated = amount if amount < outstanding else outstanding
    if allocated > 0:
        session.add(PaymentAllocation(payment_id=payment.id, charge_id=charge.id, amount=allocated))
        charge.paid_amount = charge.paid_amount + allocated
        charge.status = charge_status(
            charge.amount, charge.paid_amount, charge.due_date, today, already_sent=True
        )

    remaining = charge.amount - charge.paid_amount
    payment.status = PaymentStatus.confirmed if remaining <= 0 else PaymentStatus.partial
    payment.confirmed_by_id = confirmed_by_id
    payment.confirmed_at = datetime.now(UTC)
    return {
        "allocated": allocated,
        "remaining": remaining if remaining > 0 else Decimal("0"),
        "fully_paid": remaining <= 0,
    }


async def pay_period(
    session: AsyncSession, lease_id: int, period: date, *, confirmed_by_id: int | None, today: date,
    charge_type: ChargeType | None = None,
) -> Decimal:
    """Закрывает только неоплаченные начисления выбранного месяца одним платежом."""
    await lock_lease(session, lease_id)
    period = period.replace(day=1)
    query = select(Charge).where(Charge.lease_id == lease_id, Charge.period == period,
                                 Charge.amount > Charge.paid_amount).with_for_update()
    if charge_type is not None:
        query = query.where(Charge.type == charge_type)
    charges = (await session.execute(query.order_by(Charge.id).execution_options(populate_existing=True))).scalars().all()
    total = sum((c.amount - c.paid_amount for c in charges), Decimal("0"))
    if total <= 0:
        return Decimal("0")
    total = payment_amount(total)
    payment = Payment(lease_id=lease_id, amount=total, period=period, payment_date=today,
                      source=DataSource.manual, status=PaymentStatus.confirmed,
                      confirmed_by_id=confirmed_by_id, confirmed_at=datetime.now(UTC))
    session.add(payment)
    await session.flush()
    for charge in charges:
        amount = charge.amount - charge.paid_amount
        session.add(PaymentAllocation(payment_id=payment.id, charge_id=charge.id, amount=amount))
        charge.paid_amount = charge.amount
        charge.status = charge_status(charge.amount, charge.paid_amount, charge.due_date, today, already_sent=True)
    return total


async def pay_electricity(
    session: AsyncSession, lease, period: date, amount: Decimal, *, confirmed_by_id: int | None, today: date
) -> dict:
    """Отмечает фактический платёж за электричество и сохраняет возможную переплату."""
    from app.db.enums import ChargeStatus
    from app.domain.billing import payment_due_date

    # Один договор сериализует создание отсутствующего начисления и оплаты.
    amount = payment_amount(amount)
    period = period.replace(day=1)
    lease = await lock_lease(session, lease.id)
    charges = (await session.execute(select(Charge).where(
        Charge.lease_id == lease.id, Charge.period == period, Charge.type == ChargeType.electricity
    ).order_by(Charge.id).with_for_update().execution_options(populate_existing=True))).scalars().all()
    if not charges:
        from app.services.billing_service import covers_month

        if not covers_month(lease, period) or (lease.start_date or lease.contract_date) > today:
            raise ValueError("Договор не действует в выбранном месяце.")
        charge = Charge(lease_id=lease.id, type=ChargeType.electricity, period=period,
                        amount=amount, paid_amount=Decimal("0"),
                        due_date=payment_due_date(period, lease.payment_day), status=ChargeStatus.issued,
                        description=f"Электроэнергия за {period:%m.%Y} (вручную)")
        session.add(charge)
        await session.flush()
        charges = [charge]
    debt = sum((max(c.amount - c.paid_amount, Decimal("0")) for c in charges), Decimal("0"))
    if debt <= 0:
        return {"already_paid": True, "allocated": Decimal("0"), "leftover": Decimal("0"), "remaining": Decimal("0")}
    payment = Payment(lease_id=lease.id, amount=amount, period=period, payment_date=today,
                      source=DataSource.manual, status=PaymentStatus.pending,
                      confirmed_by_id=confirmed_by_id, confirmed_at=datetime.now(UTC))
    session.add(payment)
    await session.flush()
    remaining = amount
    for charge in charges:
        allocated = min(remaining, max(charge.amount - charge.paid_amount, Decimal("0")))
        if allocated > 0:
            session.add(PaymentAllocation(payment_id=payment.id, charge_id=charge.id, amount=allocated))
            charge.paid_amount += allocated
            charge.status = charge_status(charge.amount, charge.paid_amount, charge.due_date, today, already_sent=True)
            remaining -= allocated
    outstanding = max(debt - amount, Decimal("0"))
    payment.status = PaymentStatus.partial if outstanding else PaymentStatus.confirmed
    return {"already_paid": False, "allocated": amount - remaining, "leftover": remaining, "remaining": outstanding}
