"""Тесты задач планировщика: начисления, напоминания, просрочка."""
from datetime import date
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import select

from app.db.enums import ChargeStatus, ChargeType, LeaseStatus, OrgType, TaxMode
from app.db.models import Charge, Landlord, Lease, Meter, MeterReading, Notification, Premises, Tenant
from app.scheduler import jobs
from app.services import settings_service


@pytest_asyncio.fixture
async def env(session):
    landlord = Landlord(name="ИП Иванов", type=OrgType.ip, inn="710000000000", tax_mode=TaxMode.ausn)
    session.add(landlord)
    await session.flush()
    await settings_service.ensure_defaults(session, landlord.id, effective=date(2026, 1, 1))
    await settings_service.set_setting(session, landlord.id, "electricity_coeff", "1.0", effective=date(2026, 1, 1))

    premises = Premises(landlord_id=landlord.id, label="Склад №3")
    session.add(premises)
    await session.flush()
    meter = Meter(premises_id=premises.id, serial_no="М-100")
    session.add(meter)
    tenant = Tenant(landlord_id=landlord.id, name="ООО Ромашка", type=OrgType.ooo, inn="7100000001", email="t@ex.ru")
    session.add(tenant)
    await session.flush()
    lease = Lease(
        tenant_id=tenant.id, premises_id=premises.id, contract_no="17/2024-АР",
        contract_date=date(2024, 3, 1), rent_amount=Decimal("50000.00"), payment_day=5,
        penalty_rate=Decimal("0.5"), status=LeaseStatus.active,
    )
    session.add(lease)
    await session.flush()
    return {"landlord": landlord, "meter": meter, "tenant": tenant, "lease": lease}


async def _notif_types(session):
    rows = (await session.execute(select(Notification.type))).scalars().all()
    return rows


async def test_generate_period_charges_with_readings(session, env):
    session.add(MeterReading(meter_id=env["meter"].id, period=date(2026, 4, 1),
                             prev_value=Decimal("15230"), curr_value=Decimal("15350"), consumption=Decimal("120")))
    await session.flush()

    stats = await jobs.generate_period_charges(session, date(2026, 4, 1))
    await session.flush()

    assert stats == {"rent": 1, "electricity": 1, "missing_readings": 0}
    charges = (await session.execute(select(Charge))).scalars().all()
    kinds = {c.type: c for c in charges}
    assert kinds[ChargeType.rent].status == ChargeStatus.issued
    assert kinds[ChargeType.electricity].amount == Decimal("1680.00")
    # писем арендаторам нет
    assert await _notif_types(session) == []


async def test_generate_period_charges_missing_readings(session, env):
    stats = await jobs.generate_period_charges(session, date(2026, 4, 1))
    await session.flush()
    assert stats["missing_readings"] == 1
    # электричество не создано, но аренда и уведомление арендодателю — есть
    assert await _notif_types(session) == ["missing_readings"]


async def test_overdue_creates_penalty(session, env):
    await settings_service.set_setting(session, env["landlord"].id, "penalty_enabled", "1", effective=date(2026, 1, 1))
    session.add(MeterReading(meter_id=env["meter"].id, period=date(2026, 4, 1),
                             prev_value=Decimal("15230"), curr_value=Decimal("15350"), consumption=Decimal("120")))
    await session.flush()
    await jobs.generate_period_charges(session, date(2026, 4, 1))
    await session.flush()

    # срок 05.04, сегодня 12.04 -> 7 дней просрочки
    stats = await jobs.run_daily(session, date(2026, 4, 12))
    await session.flush()
    assert stats["overdue"] == 1

    penalty = (await session.execute(
        select(Charge).where(Charge.type == ChargeType.penalty)
    )).scalars().first()
    assert penalty is not None
    # база 51 680 (аренда+электричество) × 0.5% × 7 = 1808.80
    assert penalty.amount == Decimal("1808.80")

    # начисления помечены overdue
    rent = (await session.execute(select(Charge).where(Charge.type == ChargeType.rent))).scalars().first()
    assert rent.status == ChargeStatus.overdue


async def test_penalty_recalculated_daily(session, env):
    await settings_service.set_setting(session, env["landlord"].id, "penalty_enabled", "1", effective=date(2026, 1, 1))
    await jobs.generate_period_charges(session, date(2026, 4, 1))
    await session.flush()

    await jobs.run_daily(session, date(2026, 4, 10))  # 5 дней
    await session.flush()
    p1 = (await session.execute(select(Charge).where(Charge.type == ChargeType.penalty))).scalars().first()
    amount_day5 = p1.amount

    await jobs.run_daily(session, date(2026, 4, 12))  # 7 дней
    await session.flush()
    p2 = (await session.execute(select(Charge).where(Charge.type == ChargeType.penalty))).scalars().all()
    # пеня одна на период, пересчитана вверх
    assert len(p2) == 1
    assert p2[0].amount > amount_day5


async def test_lease_end_reminder_and_history_boundary(session, env):
    from app.db.enums import LeaseStatus
    from app.db.models import Lease, Notification, Premises
    from app.services import directory_service, notification_service

    lease = await session.scalar(select(Lease))
    lease.end_date = date(2026, 5, 1)
    await session.flush()

    assert (await jobs.process_lease_ends(session, date(2026, 3, 31)))["lease_reminders"] == 0
    assert (await jobs.process_lease_ends(session, date(2026, 4, 1)))["lease_reminders"] == 1
    await session.flush()
    assert (await jobs.process_lease_ends(session, date(2026, 4, 1)))["lease_reminders"] == 0
    before = await session.scalar(select(Notification).where(Notification.type == notification_service.LEASE_NOTIF_TYPE))
    assert before.related_lease_id == lease.id

    await directory_service.set_lease_end(session, lease, date(2026, 5, 6), today=date(2026, 4, 1))
    await session.flush()
    assert (await jobs.process_lease_ends(session, date(2026, 4, 6)))["lease_reminders"] == 1
    await session.flush()
    assert (await jobs.process_lease_ends(session, date(2026, 5, 6)))["leases_ended"] == 0
    assert (await jobs.process_lease_ends(session, date(2026, 5, 7)))["leases_ended"] == 1
    assert lease.status == LeaseStatus.ended
    assert not (await session.get(Premises, lease.premises_id)).is_occupied
    assert (await jobs.generate_period_charges(session, date(2026, 6, 1)))["rent"] == 0


async def test_resume_across_leap_month_and_skip_future(session, env):
    from app.scheduler.runner import catch_up

    env["lease"].start_date = date(2028, 2, 29)
    env["lease"].payment_day = 31
    await catch_up(session, date(2028, 1, 16))
    assert await session.scalar(select(Charge.id)) is None
    await session.commit()
    await catch_up(session, date(2028, 3, 5))
    await session.commit()
    assert await catch_up(session, date(2028, 3, 5)) == {}
    assert list(await session.scalars(select(Charge.due_date).order_by(Charge.period))) == [
        date(2028, 2, 29), date(2028, 3, 31)
    ]
    assert len(await _notif_types(session)) == 2


async def test_parallel_recovery_and_rollback(session, env, postgres_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.scheduler.runner import catch_up

    await session.commit()
    day = date(2026, 3, 15)
    await catch_up(session, day)
    async with async_sessionmaker(postgres_engine)() as other:
        assert await catch_up(other, day) == {"busy": True}
    await session.rollback()
    assert "daily" in await catch_up(session, day)
    assert len((await session.scalars(select(Charge))).all()) == 1


async def test_resume_month_by_month_after_disconnect(session, env, postgres_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from app.db.models import SchedulerCheckpoint
    from app.scheduler.runner import catch_up

    await catch_up(session, date(2026, 1, 2))
    await session.commit()
    factory = async_sessionmaker(postgres_engine, autoflush=False)
    today = date(2026, 5, 2)
    async with factory() as db:
        assert (await catch_up(db, today, one_month=True))["more"]
        await db.flush()
        await db.invalidate()  # drop the live connection before commit
    for month in range(2, 6):
        async with factory.begin() as db:
            await catch_up(db, today, one_month=True)
        async with factory() as check:
            assert (await check.get(SchedulerCheckpoint, "monthly")).completed == date(2026, month, 1)
    async with factory.begin() as db:
        assert await catch_up(db, today, one_month=True) == {}
        assert len((await db.scalars(select(Charge))).all()) == 5
