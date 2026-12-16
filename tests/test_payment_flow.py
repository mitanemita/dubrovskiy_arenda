"""Интеграционный тест финансового цикла на PostgreSQL: начисления → платежи → пеня."""
from datetime import date
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.db.enums import ChargeStatus, ChargeType, OrgType, PaymentStatus, TaxMode
from app.db.models import Charge, Landlord, Lease, Meter, MeterReading, Premises, Tenant
from app.services import billing_service, payment_service, settings_service


@pytest_asyncio.fixture
async def lease(session):
    """Готовый арендодатель + помещение + счётчик + арендатор + договор."""
    landlord = Landlord(name="ИП Иванов", type=OrgType.ip, inn="710000000000", tax_mode=TaxMode.ausn)
    session.add(landlord)
    await session.flush()
    await settings_service.ensure_defaults(session, landlord.id, effective=date(2026, 1, 1))
    # Фиксируем коэффициент = 1.0, чтобы суммы в тестах не зависели от значения по умолчанию
    await settings_service.set_setting(session, landlord.id, "electricity_coeff", "1.0", effective=date(2026, 1, 1))

    premises = Premises(landlord_id=landlord.id, label="Склад №3", address="г. Узловая, ул. Складская, 3")
    session.add(premises)
    await session.flush()

    meter = Meter(premises_id=premises.id, serial_no="М-1", label="Основной")
    session.add(meter)

    tenant = Tenant(landlord_id=landlord.id, name="ООО Ромашка", type=OrgType.ooo,
                    inn="7100000001", kpp="710001001", email="t@ex.ru")
    session.add(tenant)
    await session.flush()

    lease = Lease(
        tenant_id=tenant.id, premises_id=premises.id, contract_no="17/2024-АР",
        contract_date=date(2024, 3, 1), rent_amount=Decimal("50000.00"), payment_day=5,
        penalty_rate=Decimal("0.5"),
    )
    session.add(lease)
    await session.flush()
    # Показания за апрель 2026: 15230 -> 15350 = 120 кВт·ч
    session.add(MeterReading(
        meter_id=meter.id, period=date(2026, 4, 1),
        prev_value=Decimal("15230"), curr_value=Decimal("15350"), consumption=Decimal("120"),
    ))
    await session.flush()
    return lease


async def test_charges_created(session, lease):
    period = date(2026, 4, 1)
    rent = await billing_service.create_rent_charge(session, lease, period)
    elec = await billing_service.create_electricity_charge(session, lease, period)
    await session.flush()

    assert rent.amount == Decimal("50000.00")
    assert rent.due_date == date(2026, 4, 5)
    assert elec is not None
    # тариф 14 по умолчанию, без коэффициента у счётчика -> 120*14 = 1680.00
    assert elec.amount == Decimal("1680.00")


async def test_electricity_none_without_readings(session, lease):
    # период без показаний -> None (арендодателя надо уведомить)
    elec = await billing_service.create_electricity_charge(session, lease, date(2026, 5, 1))
    assert elec is None


async def test_partial_payment_then_full(session, lease):
    period = date(2026, 4, 1)
    rent = await billing_service.create_rent_charge(session, lease, period)
    elec = await billing_service.create_electricity_charge(session, lease, period)
    await session.flush()

    # Частичный платёж 50 000: закрывает аренду, электричество остаётся
    p1 = await payment_service.register_payment(session, lease.id, Decimal("50000.00"))
    await session.flush()
    summary1 = await payment_service.confirm_payment(session, p1, confirmed_by_id=None, today=date(2026, 4, 6))
    await session.flush()

    assert rent.status == ChargeStatus.paid
    assert elec.status == ChargeStatus.draft  # не оплачено и документ ещё не выставлялся
    assert summary1["fully_paid"] is False
    assert summary1["remaining_debt"] == Decimal("1680.00")
    assert p1.status == PaymentStatus.partial

    # Второй платёж на остаток 1 680 -> всё закрыто
    p2 = await payment_service.register_payment(session, lease.id, Decimal("1680.00"))
    await session.flush()
    summary2 = await payment_service.confirm_payment(session, p2, confirmed_by_id=None, today=date(2026, 4, 6))
    await session.flush()

    assert elec.status == ChargeStatus.paid
    assert summary2["fully_paid"] is True
    assert p2.status == PaymentStatus.confirmed


async def test_penalty_on_full_amount(session, lease):
    await settings_service.set_setting(session, (await billing_service._landlord_id_for_lease(session, lease)), "penalty_enabled", "1", effective=date(2026, 1, 1))
    period = date(2026, 4, 1)
    await billing_service.create_rent_charge(session, lease, period)
    await billing_service.create_electricity_charge(session, lease, period)
    await session.flush()

    # Просрочка 7 дней (срок 05.04, сегодня 12.04), пеня на всю сумму 51 680
    penalty = await billing_service.upsert_penalty_charge(session, lease, period, today=date(2026, 4, 12))
    await session.flush()
    assert penalty is not None
    assert penalty.type == ChargeType.penalty
    # 51680 * 0.5% * 7 = 1808.80
    assert penalty.amount == Decimal("1808.80")


async def test_overpayment_leftover(session, lease):
    period = date(2026, 4, 1)
    await billing_service.create_rent_charge(session, lease, period)
    await billing_service.create_electricity_charge(session, lease, period)
    await session.flush()

    p = await payment_service.register_payment(session, lease.id, Decimal("52000.00"))
    await session.flush()
    summary = await payment_service.confirm_payment(session, p, confirmed_by_id=None, today=date(2026, 4, 6))
    assert summary["leftover"] == Decimal("320.00")
    assert summary["fully_paid"] is True


async def test_penalty_uses_rate_from_settings(session, lease):
    """Ставка пени берётся из настроек («Ставка пени, %/день»), а не из договора."""
    period = date(2026, 4, 1)
    await billing_service.create_rent_charge(session, lease, period)
    await session.flush()
    landlord_id = (await session.get(Tenant, lease.tenant_id)).landlord_id
    await settings_service.set_setting(session, landlord_id, "penalty_rate", "0.1", effective=date(2026, 1, 1))
    await settings_service.set_setting(session, landlord_id, "penalty_enabled", "1", effective=date(2026, 1, 1))
    await session.flush()

    penalty = await billing_service.upsert_penalty_charge(session, lease, period, today=date(2026, 4, 15))
    # 50000 * 0.1% * 10 дней = 500.00
    assert penalty.amount == Decimal("500.00")


async def test_electricity_charge_follows_readings(session, lease):
    """Ввод/исправление показаний создаёт и пересчитывает начисление за любой месяц."""
    from app.services import reading_service

    meter = (await session.execute(select(Meter))).scalars().one()
    april, may = date(2026, 4, 1), date(2026, 5, 1)
    today = date(2026, 6, 20)  # оба месяца уже прошли

    # Начисление за прошедший апрель создаётся по уже введённым показаниям (120 кВт·ч)
    [apr] = await billing_service.sync_electricity_charges(session, lease.premises_id, april, today)
    assert apr.amount == Decimal("1680.00")

    # Показания за май: 15350 -> 15450 = 100 кВт·ч
    await reading_service.upsert_reading(session, meter, period=may, curr_value=Decimal("15450"))
    await session.flush()
    [may_charge] = await billing_service.sync_electricity_charges(session, lease.premises_id, may, today)
    assert may_charge.amount == Decimal("1400.00")

    # Исправили апрель (15340 вместо 15350): апрель 110 кВт·ч, май автоматически 110 кВт·ч
    await reading_service.upsert_reading(
        session, meter, period=april, curr_value=Decimal("15340"), prev_value=Decimal("15230")
    )
    await session.flush()
    assert await reading_service.next_reading_period(session, meter.id, april) == may
    await billing_service.sync_electricity_charges(session, lease.premises_id, april, today)
    await billing_service.sync_electricity_charges(session, lease.premises_id, may, today)
    assert apr.amount == Decimal("1540.00")
    assert may_charge.amount == Decimal("1540.00")
    # начисление не задвоилось
    count = (await session.execute(
        select(Charge).where(Charge.type == ChargeType.electricity)
    )).scalars().all()
    assert len(count) == 2


async def test_reading_above_next_month_rejected(session, lease):
    from app.services import reading_service

    meter = (await session.execute(select(Meter))).scalars().one()
    with pytest.raises(ValueError):
        await reading_service.upsert_reading(session, meter, period=date(2026, 3, 1), curr_value=Decimal("99999"))


async def test_first_reading_is_baseline(session, lease):
    """Самое раннее показание счётчика — начальное: расход 0, начисления нет."""
    from app.services import reading_service

    premises = await session.get(Premises, lease.premises_id)
    meter = Meter(premises_id=premises.id, serial_no="М-2")
    session.add(meter)
    await session.flush()

    first = await reading_service.upsert_reading(session, meter, period=date(2026, 7, 1), curr_value=Decimal("5000"))
    await session.flush()
    assert first.consumption == Decimal("0.00")
    assert await billing_service.sync_electricity_charges(session, premises.id, date(2026, 7, 1), date(2026, 7, 2)) == []

    second = await reading_service.upsert_reading(session, meter, period=date(2026, 8, 1), curr_value=Decimal("5100"))
    await session.flush()
    assert second.consumption == Decimal("100.00")
    [charge] = await billing_service.sync_electricity_charges(session, premises.id, date(2026, 8, 1), date(2026, 8, 2))
    assert charge.amount == Decimal("1400.00")


async def test_penalty_disabled_by_default_and_reenabled(session, lease):
    period = date(2026, 4, 1)
    await billing_service.create_rent_charge(session, lease, period)
    await session.flush()
    assert await billing_service.upsert_penalty_charge(session, lease, period, date(2026, 4, 12)) is None
    landlord_id = await billing_service._landlord_id_for_lease(session, lease)
    await settings_service.set_setting(session, landlord_id, "penalty_enabled", "1", effective=date(2026, 1, 1))
    await session.flush()
    penalty = await billing_service.upsert_penalty_charge(session, lease, period, date(2026, 4, 12))
    assert penalty.amount == Decimal("1750.00")
    await settings_service.set_setting(session, landlord_id, "penalty_enabled", "0", effective=date(2026, 1, 1))
    await session.flush()
    assert await billing_service.upsert_penalty_charge(session, lease, period, date(2026, 4, 15)) is None
    assert penalty.amount == Decimal("1750.00")


async def test_pay_selected_period_without_paying_older_debt(session, lease):
    april = await billing_service.create_rent_charge(session, lease, date(2026, 4, 1))
    may = await billing_service.create_rent_charge(session, lease, date(2026, 5, 1))
    await session.flush()
    paid = await payment_service.pay_period(session, lease.id, date(2026, 5, 1), confirmed_by_id=None, today=date(2026, 6, 1))
    await session.flush()
    assert paid == Decimal("50000.00")
    assert april.paid_amount == 0
    assert may.paid_amount == Decimal("50000.00")
    assert await payment_service.pay_period(session, lease.id, date(2026, 5, 1), confirmed_by_id=None, today=date(2026, 6, 1)) == 0


async def test_reset_one_month_preserves_other_months_and_shared_payment(session, lease):
    from sqlalchemy import select
    from app.db.models import Payment, PaymentAllocation
    from app.services import reset_service

    april = await billing_service.create_rent_charge(session, lease, date(2026, 4, 1))
    may = await billing_service.create_rent_charge(session, lease, date(2026, 5, 1))
    landlord_id = await billing_service._landlord_id_for_lease(session, lease)
    await settings_service.set_setting(session, landlord_id, "penalty_enabled", "1", effective=date(2026, 1, 1))
    await session.flush()
    penalty = await billing_service.upsert_penalty_charge(session, lease, date(2026, 4, 1), date(2026, 4, 12))
    await session.flush()
    payment = await payment_service.register_payment(session, lease.id, Decimal("80000"))
    await session.flush()
    await payment_service.confirm_payment(session, payment, None, date(2026, 5, 10))
    await session.flush()
    assert may.paid_amount > 0
    may_paid = may.paid_amount
    await reset_service.reset_finances(session, landlord_id, date(2026, 4, 20), date(2026, 5, 10))
    assert april.paid_amount == 0
    assert may.paid_amount == may_paid
    assert payment.amount == may_paid
    assert await session.get(type(penalty), penalty.id) is None
    allocations = (await session.execute(select(PaymentAllocation))).scalars().all()
    assert len(allocations) == 1 and allocations[0].charge_id == may.id
    assert (await session.execute(select(Payment))).scalars().all() == [payment]
    await reset_service.reset_finances(session, landlord_id, None, date(2026, 5, 10))
    assert may.paid_amount == 0
    assert not (await session.execute(select(Payment))).scalars().all()


async def test_reset_is_scoped_to_landlord(session, lease):
    from app.db.enums import OrgType, TaxMode
    from app.db.models import Landlord, Lease, Premises, Tenant
    from app.services import reset_service

    landlord_id = await billing_service._landlord_id_for_lease(session, lease)
    other = Landlord(name="Другой", type=OrgType.ip, inn="720000000000", tax_mode=TaxMode.ausn)
    session.add(other)
    await session.flush()
    premises = Premises(landlord_id=other.id, label="Другое помещение")
    tenant = Tenant(landlord_id=other.id, name="Другой арендатор", type=OrgType.ooo, inn="7200000001")
    session.add_all([premises, tenant])
    await session.flush()
    other_lease = Lease(tenant_id=tenant.id, premises_id=premises.id, contract_no="2", contract_date=date(2026, 1, 1), rent_amount=Decimal("3000"), payment_day=5)
    session.add(other_lease)
    await session.flush()
    other_charge = await billing_service.create_rent_charge(session, other_lease, date(2026, 4, 1))
    await session.flush()
    await payment_service.pay_period(session, other_lease.id, date(2026, 4, 1), confirmed_by_id=None, today=date(2026, 4, 5))
    await reset_service.reset_finances(session, landlord_id, None, date(2026, 4, 10))
    assert other_charge.paid_amount == Decimal("3000")


async def test_two_transactions_confirm_once(session, lease, postgres_engine):
    import asyncio
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.db.models import Payment, PaymentAllocation

    day = date(2026, 4, 1)
    charge = await billing_service.create_rent_charge(session, lease, day)
    payment = await payment_service.register_payment(session, lease.id, Decimal("10.005"))
    await session.commit()
    factory = async_sessionmaker(postgres_engine, autoflush=False)
    barrier = asyncio.Barrier(2)

    async def confirm():
        async with factory.begin() as db:
            row = await db.get(Payment, payment.id)
            await db.get(Charge, charge.id)
            await barrier.wait()
            try:
                return (await payment_service.confirm_payment(db, row, None, day))["allocated"]
            except ValueError as exc:
                assert "уже обработан" in str(exc)
                return None

    results = await asyncio.wait_for(asyncio.gather(confirm(), confirm()), 10)
    assert set(results) == {Decimal("10.01"), None}
    await session.refresh(charge)
    assert charge.paid_amount == Decimal("10.01")
    assert (await session.scalars(select(PaymentAllocation.amount))).all() == [charge.paid_amount]


async def test_concurrent_period_and_expenses(session, lease, postgres_engine):
    import asyncio
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.services import expense_service

    owner = await session.scalar(select(Tenant.landlord_id).where(Tenant.id == lease.tenant_id))
    await settings_service.set_setting(session, owner, "server_cost", "123.455", effective=date(2026, 1, 1))
    await session.commit()
    factory = async_sessionmaker(postgres_engine, autoflush=False)
    day = date(2026, 4, 1)

    async def create():
        async with factory.begin() as db:
            contract = await db.get(Lease, lease.id)
            first = await billing_service.create_rent_charge(db, contract, day)
            assert first is await billing_service.create_rent_charge(db, contract, day)
            return await expense_service.generate_fixed_expenses(db, owner, day)

    assert sum(await asyncio.wait_for(asyncio.gather(create(), create()), 10)) == 1
    assert len((await session.scalars(select(Charge))).all()) == 1
    assert (await expense_service.list_expenses(session, owner, day))[0].amount == Decimal("123.46")


async def test_rollback_allocation_and_retry(session, lease, postgres_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.db.models import Payment, PaymentAllocation

    day = date(2026, 4, 1)
    charge = await billing_service.create_rent_charge(session, lease, day)
    await session.commit()
    factory = async_sessionmaker(postgres_engine, autoflush=False)
    async with factory() as db:
        await payment_service.pay_period(db, lease.id, day, confirmed_by_id=None, today=day)
        await db.flush()
        # Closing without commit must roll back both the balance and the ledger.
    await session.refresh(charge)
    assert charge.paid_amount == 0
    assert await session.scalar(select(Payment.id)) is None
    assert await session.scalar(select(PaymentAllocation.id)) is None
    assert await payment_service.pay_period(session, lease.id, day, confirmed_by_id=None, today=day) == charge.amount


async def test_shared_meter_does_not_duplicate_consumption(session, lease):
    other = Lease(tenant_id=lease.tenant_id, premises_id=lease.premises_id, contract_no="shared",
                  contract_date=date(2026, 4, 1), rent_amount=Decimal("1000"))
    session.add(other)
    day = date(2026, 4, 15)
    assert await billing_service.sync_electricity_charges(session, lease.premises_id, day, day) == []
    assert await session.scalar(select(MeterReading.consumption)) == 120
    assert await session.scalar(select(Charge.id)) is None
    assert await billing_service.create_rent_charge(session, lease, day)
    assert await billing_service.create_rent_charge(session, other, day)


async def test_no_new_rent_outside_lease(session, lease):
    lease.start_date = date(2026, 6, 1)
    lease.end_date = date(2026, 6, 30)
    for day in (date(2026, 5, 1), date(2026, 7, 1)):
        with pytest.raises(ValueError):
            await billing_service.create_rent_charge(session, lease, day)
    assert await session.scalar(select(Charge.id)) is None


async def test_reconciliation_detects_inconsistent_balance_without_repair(session, lease):
    from app.scripts.check_finances import inspect_finances

    charge = await billing_service.create_rent_charge(session, lease, date(2026, 4, 1))
    await session.flush()
    assert not any((await inspect_finances(session)).values())
    charge.paid_amount = Decimal("123")
    await session.flush()
    assert (await inspect_finances(session))["charge_balance"] == 1
    await session.refresh(charge)
    assert charge.paid_amount == 123


async def test_tariff_versions_and_unverified_past(session, lease):
    from app.services import terms
    owner = await billing_service._landlord_id_for_lease(session, lease)
    april = date(2026, 4, 1)
    assert await billing_service.electricity_total(session, lease, april) == 1680
    await settings_service.set_setting(session, owner, "electricity_tariff", "20", effective=date(2026, 5, 1))
    assert await billing_service.electricity_total(session, lease, april) == 1680
    terms.record(session, owner, f"rent/{lease.id}", "60000", date(2026, 5, 1))
    with pytest.raises(terms.ReviewRequired):
        await billing_service.create_rent_charge(session, lease, april)
    assert (await billing_service.create_rent_charge(session, lease, date(2026, 5, 1))).amount == 60000


async def test_penalty_partial_and_rate_change_requires_review(session, lease):
    from app.db.models import Notification
    owner = await billing_service._landlord_id_for_lease(session, lease)
    april = date(2026, 4, 1)
    await settings_service.set_setting(session, owner, "penalty_enabled", "1", effective=april)
    rent = await billing_service.create_rent_charge(session, lease, april)
    await session.flush()
    await payment_service.pay_charge(session, rent, Decimal(10000), today=date(2026, 4, 7), confirmed_by_id=None)
    penalty = await billing_service.upsert_penalty_charge(session, lease, april, date(2026, 4, 10))
    assert penalty.amount == Decimal("1000")  # 40000 x 0.5% x 5
    await settings_service.set_setting(session, owner, "penalty_rate", "1", effective=date(2026, 5, 1))
    assert await billing_service.upsert_penalty_charge(session, lease, april, date(2026, 5, 10)) is None
    assert penalty.amount == 1000
    assert await session.scalar(select(Notification.id).where(Notification.type == "finance_review"))


async def test_correct_opening_interval(session, lease):
    from app.services.reading_service import upsert_reading
    meter = await session.scalar(select(Meter).where(Meter.premises_id == lease.premises_id))
    row = await upsert_reading(session, meter, period=date(2026, 4, 1), curr_value=Decimal("15340"))
    assert row.prev_value == 15230 and row.consumption == 110


async def test_orm_cannot_cascade_delete_lease(session, lease):
    from sqlalchemy.exc import IntegrityError

    await billing_service.create_rent_charge(session, lease, date(2026, 4, 1))
    await session.flush()
    with pytest.raises(IntegrityError):
        await session.delete(lease)
        await session.flush()
    await session.rollback()


async def test_historical_deadline_and_price(session, lease):
    from app.services import terms
    owner = (await session.get(Tenant, lease.tenant_id)).landlord_id
    april, may = date(2026, 4, 1), date(2026, 5, 1)
    for key, old, new in (("day", 4, 10), ("rent", 250, 300)):
        terms.record(session, owner, f"{key}/{lease.id}", old, april)
        terms.record(session, owner, f"{key}/{lease.id}", new, may)
    first = await billing_service.create_rent_charge(session, lease, april)
    second = await billing_service.create_rent_charge(session, lease, may)
    assert (first.amount, first.due_date.day) == (250, 4)
    assert (second.amount, second.due_date.day) == (300, 10)
