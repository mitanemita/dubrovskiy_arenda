"""Сервис начислений: создание charges по аренде, электричеству и пене."""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ChargeStatus, ChargeType, LeaseStatus
from app.db.models import Charge, FinancialTerm, Lease, Meter, MeterReading, Premises, Tenant
from app.domain import billing
from app.domain.allocation import charge_status
from app.services import settings_service, terms
from app.domain.money import stored_amount
from app.services.finance_lock import lock_lease
from app.utils.logger import logger


async def _landlord_id_for_lease(session: AsyncSession, lease: Lease) -> int:
    """landlord_id по договору без ленивой подгрузки связей (безопасно для async)."""
    result = await session.execute(select(Tenant.landlord_id).where(Tenant.id == lease.tenant_id))
    return result.scalar_one()


def period_start(day: date) -> date:
    """Нормализует дату к первому числу месяца (период = месяц)."""
    return date(day.year, day.month, 1)


def covers_month(lease: Lease, period: date) -> bool:
    start = lease.start_date or lease.contract_date
    return (lease.status == LeaseStatus.active and period_start(start) <= period_start(period)
            and (lease.end_date is None or lease.end_date >= period_start(period)))


async def _existing_charge(
    session: AsyncSession, lease_id: int, charge_type: ChargeType, period: date
) -> Charge | None:
    result = await session.execute(
        select(Charge).where(
            Charge.lease_id == lease_id,
            Charge.type == charge_type,
            Charge.period == period,
        ).with_for_update().execution_options(populate_existing=True)
    )
    return result.scalars().first()


async def create_rent_charge(session: AsyncSession, lease: Lease, period: date) -> Charge:
    """Начисление аренды за период (идемпотентно по lease+type+period)."""
    period = period_start(period)
    lease = await lock_lease(session, lease.id)
    existing = await _existing_charge(session, lease.id, ChargeType.rent, period)
    if existing:
        return existing

    if not covers_month(lease, period):
        raise ValueError("Договор не действует в выбранном месяце.")
    due = billing.payment_due_date(period, await terms.payment_day(session, lease, period))
    charge = Charge(
        lease_id=lease.id,
        type=ChargeType.rent,
        period=period,
        amount=await terms.rent(session, await _landlord_id_for_lease(session, lease), lease, period),
        due_date=due,
        status=ChargeStatus.draft,
        description=f"Аренда за {period.strftime('%m.%Y')}",
    )
    session.add(charge)
    return charge


async def electricity_total(session: AsyncSession, lease: Lease, period: date) -> Decimal | None:
    """Стоимость электроэнергии по показаниям всех счётчиков помещения за период.

    None — если за период нет ни одного показания.
    """
    landlord_id = await _landlord_id_for_lease(session, lease)

    rows = (
        await session.execute(
            select(Meter.id, Meter.coefficient, MeterReading.consumption)
            .join(MeterReading, MeterReading.meter_id == Meter.id)
            .where(Meter.premises_id == lease.premises_id, MeterReading.period == period)
        )
    ).all()
    if not rows:
        return None
    # A premises-level reading cannot be attributed in full to two contracts.
    # Preserve the measurements and any existing bills for manual reconciliation.
    if await session.scalar(select(FinancialTerm.id).where(
        FinancialTerm.landlord_id == landlord_id, FinancialTerm.key == f"move/{lease.premises_id}",
        FinancialTerm.effective >= period_start(period)).limit(1)):
        raise terms.ReviewRequired("Менялась привязка договора к помещению. Сверьте показания вручную.")
    last_day = period.replace(day=monthrange(period.year, period.month)[1])
    other = await session.scalar(select(Lease.id).where(
        Lease.premises_id == lease.premises_id, Lease.id != lease.id,
        or_(Lease.status == LeaseStatus.active, Lease.end_date.is_not(None)),
        func.coalesce(Lease.start_date, Lease.contract_date) <= last_day,
        or_(Lease.end_date.is_(None), Lease.end_date >= period_start(period)),
    ).limit(1))
    if other is not None:
        logger.warning("electricity_review premises_id=%s period=%s", lease.premises_id, period)
        raise terms.ReviewRequired("Общий счётчик или смена арендатора. Сверьте показания и доли договоров вручную.")
    tariff = Decimal(await terms.lookup(session, landlord_id, "electricity_tariff", period))
    total = Decimal("0")
    for meter_id, coefficient, consumption in rows:
        value = await terms.lookup(session, landlord_id, f"meter/{meter_id}", period,
                                   original=coefficient if coefficient is not None else "default")
        if value == "default":
            value = await terms.lookup(session, landlord_id, "electricity_coeff", period)
        total += billing.electricity_amount(consumption, tariff, Decimal(value))
    try:
        return stored_amount(total)
    except ValueError as exc:
        raise terms.ReviewRequired("Сумма за электричество вне диапазона. Проверьте тариф и показания.") from exc


async def readings_missing(session: AsyncSession, lease: Lease, period: date) -> bool:
    """Есть ли у помещения договора счётчик без показаний за период."""
    period = period_start(period)
    meter_ids = (
        await session.execute(select(Meter.id).where(Meter.premises_id == lease.premises_id))
    ).scalars().all()
    if not meter_ids:
        return False
    with_reading = (
        await session.execute(
            select(MeterReading.meter_id).where(
                MeterReading.meter_id.in_(meter_ids), MeterReading.period == period
            )
        )
    ).scalars().all()
    return len(set(with_reading)) < len(meter_ids)


async def create_electricity_charge(session: AsyncSession, lease: Lease, period: date) -> Charge | None:
    """Начисление за электроэнергию за период (идемпотентно: существующее не меняется).

    Возвращает None, если за период нет ни одного показания или расход нулевой
    (например, введено только начальное показание счётчика).
    """
    period = period_start(period)
    lease = await lock_lease(session, lease.id)
    existing = await _existing_charge(session, lease.id, ChargeType.electricity, period)
    if existing:
        return existing

    if not covers_month(lease, period):
        return None
    total = await electricity_total(session, lease, period)
    if total is None or total <= 0:
        return None

    charge = Charge(
        lease_id=lease.id,
        type=ChargeType.electricity,
        period=period,
        amount=total,
        due_date=billing.payment_due_date(period, await terms.payment_day(session, lease, period)),
        status=ChargeStatus.draft,
        description=f"Электроэнергия за {period.strftime('%m.%Y')}",
    )
    session.add(charge)
    return charge


async def sync_electricity_charges(
    session: AsyncSession, premises_id: int, period: date, today: date
) -> list[Charge]:
    """После ввода/исправления показаний: создаёт или пересчитывает начисление
    электричества за период по активным договорам помещения (за любой месяц)."""
    period = period_start(period)
    await session.flush()
    leases = (
        await session.execute(
            select(Lease).where(Lease.premises_id == premises_id, Lease.status == LeaseStatus.active,
                                func.coalesce(Lease.start_date, Lease.contract_date) <= today,
                                func.date_trunc("month", func.coalesce(Lease.start_date, Lease.contract_date)) <= period,
                                or_(Lease.end_date.is_(None), Lease.end_date >= period))
            .order_by(Lease.id).with_for_update(key_share=True).execution_options(populate_existing=True)
        )
    ).scalars().all()
    if not leases:
        premises = await session.get(Premises, premises_id)
        if premises:
            await terms.notify(session, premises.landlord_id, period,
                               f"Помещение №{premises.id}. Нет действующего договора для показаний.")
    charges: list[Charge] = []
    for lease in leases:
        charge = await _existing_charge(session, lease.id, ChargeType.electricity, period)
        total = None
        try:
            if charge is None:
                charge = await create_electricity_charge(session, lease, period)
            else:
                total = await electricity_total(session, lease, period)
        except terms.ReviewRequired as exc:
            await terms.notify(session, await _landlord_id_for_lease(session, lease), period, str(exc), lease)
            continue
        if charge is not None and total is not None and total != charge.amount:
            charge.amount = total
            charge.status = charge_status(
                charge.amount, charge.paid_amount, charge.due_date, today, already_sent=True
            )
        if charge is not None:
            charges.append(charge)
    return charges


async def outstanding_principal(session: AsyncSession, lease_id: int, period: date) -> Decimal:
    """Неоплаченная сумма основного долга (аренда+электричество, без пени) за период."""
    period = period_start(period)
    await session.flush()
    result = await session.execute(
        select(Charge).execution_options(populate_existing=True).where(
            Charge.lease_id == lease_id,
            Charge.period == period,
            Charge.type.in_([ChargeType.rent, ChargeType.electricity]),
        )
    )
    total = Decimal("0")
    for ch in result.scalars().all():
        total += max(ch.amount - ch.paid_amount, Decimal("0"))
    return total if total > 0 else Decimal("0")


async def upsert_penalty_charge(
    session: AsyncSession, lease: Lease, period: date, today: date
) -> Charge | None:
    """Создаёт/пересчитывает пеню за период на всю неоплаченную сумму.

    Вызывается ежедневно при просрочке. Пеня пересчитывается на текущую дату
    по ставке из настроек (penalty_rate, %/день).
    """
    landlord_id = await _landlord_id_for_lease(session, lease)
    if await settings_service.get_setting(session, landlord_id, "penalty_enabled") != "1":
        return None
    period = period_start(period)
    lease = await lock_lease(session, lease.id)
    if not covers_month(lease, period):
        return None
    base = await outstanding_principal(session, lease.id, period)
    if base <= 0:
        return None

    dates = (await session.scalars(select(Charge.due_date).distinct().where(
        Charge.lease_id == lease.id, Charge.period == period, Charge.amount > Charge.paid_amount,
        Charge.type.in_([ChargeType.rent, ChargeType.electricity])))).all()
    if len(dates) != 1 or dates[0] is None:
        await terms.notify(session, landlord_id, period, "Проверьте сроки оплаты перед расчётом пени.", lease)
        return None
    due = dates[0]
    days = billing.days_overdue(due, today)
    if days <= 0:
        return None

    try:
        rate = Decimal(await terms.lookup(session, landlord_id, "penalty_rate", period))
        if await terms.rate_changed(session, landlord_id, period, today, rate):
            raise terms.ReviewRequired("Ставка пени изменилась за время просрочки. Сверьте расчёт вручную.")
        amount = stored_amount(billing.penalty_amount(base, rate, days))
    except ValueError as exc:
        await terms.notify(session, landlord_id, period, str(exc), lease)
        return None

    charge = await _existing_charge(session, lease.id, ChargeType.penalty, period)
    if charge is None:
        if amount <= 0:  # ставка пени 0 — пеню не начисляем
            return None
        charge = Charge(
            lease_id=lease.id,
            type=ChargeType.penalty,
            period=period,
            amount=amount,
            due_date=today,
            status=ChargeStatus.issued,
            description=f"Пеня за просрочку ({days} дн.) за {period.strftime('%m.%Y')}",
        )
        session.add(charge)
    else:
        # Пересчёт: пеня не может стать меньше уже оплаченной части
        charge.amount = max(amount, charge.paid_amount)
        charge.status = charge_status(
            charge.amount, charge.paid_amount, charge.due_date, today, already_sent=True
        )
        charge.description = f"Пеня за просрочку ({days} дн.) за {period.strftime('%m.%Y')}"
    return charge
