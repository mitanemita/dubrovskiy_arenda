"""Задачи планировщика (чистые async-функции над сессией — тестируются напрямую).

Обвязка расписания — в app/scheduler/runner.py. Здесь только бизнес-логика,
чтобы её можно было прогнать в тестах с фиксированной датой `today`.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import ChargeStatus, ChargeType, LeaseStatus, NotifChannel
from app.db.models import Charge, Landlord, Lease, Notification, Tenant
from app.domain import billing
from app.domain.allocation import charge_status
from app.services import (
    billing_service,
    directory_service,
    expense_service,
    notification_service,
    task_service,
    terms,
)
from app.services.task_service import due_color_icon


async def generate_fixed_expenses(session: AsyncSession, today: date) -> dict:
    """Авто-фиксированные расходы (серверная, зарплаты) для всех арендодателей."""
    landlord_ids = (await session.execute(select(Landlord.id))).scalars().all()
    created = 0
    for landlord_id in landlord_ids:
        created += await expense_service.generate_fixed_expenses(session, landlord_id, today)
    return {"fixed_expenses": created}


async def _active_leases(session: AsyncSession, today: date, *, monthly=False, new_only=False) -> list[tuple[Lease, int]]:
    """Активные договоры вместе с landlord_id (через арендатора)."""
    start = func.coalesce(Lease.start_date, Lease.contract_date)
    cutoff = today.replace(day=1) if monthly else today
    query = (
        select(Lease, Tenant.landlord_id)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Lease.status == LeaseStatus.active, start <= today,
               or_(Lease.end_date.is_(None), Lease.end_date >= cutoff))
        .order_by(Lease.id).with_for_update(of=Lease, key_share=True)
        .execution_options(populate_existing=True)
    )
    if new_only:
        query = query.where(~select(Charge.id).where(
            Charge.lease_id == Lease.id, Charge.period == cutoff, Charge.type == ChargeType.rent
        ).exists())
    await session.flush()
    return list((await session.execute(query)).tuples())


async def generate_period_charges(session: AsyncSession, today: date, *, new_only=False) -> dict:
    """Начало периода: создать начисления по активным договорам.

    Аренда создаётся всегда; электричество — если есть показания, иначе арендодателю
    уходит Telegram-уведомление о нехватке данных.
    """
    period = billing_service.period_start(today)
    stats = {"rent": 0, "electricity": 0, "missing_readings": 0}

    await session.execute(select(func.pg_advisory_xact_lock(72401, 1)))
    for lease, landlord_id in await _active_leases(session, today, monthly=True, new_only=new_only):
        try:
            rent = await billing_service.create_rent_charge(session, lease, period)
        except terms.ReviewRequired as exc:
            await terms.notify(session, landlord_id, period, "Аренда. " + str(exc), lease)
            continue
        if rent.status == ChargeStatus.draft:
            rent.status = ChargeStatus.issued
        stats["rent"] += 1

        try:
            elec = await billing_service.create_electricity_charge(session, lease, period)
        except terms.ReviewRequired as exc:
            await terms.notify(session, landlord_id, period, "Электричество. " + str(exc), lease)
            continue
        if elec is not None:
            if elec.status == ChargeStatus.draft:
                elec.status = ChargeStatus.issued
            stats["electricity"] += 1
        elif await billing_service.readings_missing(session, lease, period):
            if await session.scalar(select(Notification.id).where(
                Notification.related_lease_id == lease.id, Notification.type == "missing_readings",
                Notification.body.contains(f"за {period:%m.%Y} ")
            )):
                continue
            stats["missing_readings"] += 1
            await notification_service.enqueue(
                session,
                landlord_id=landlord_id,
                channel=NotifChannel.telegram,
                type="missing_readings", related_lease_id=lease.id,
                subject="Нет показаний счётчика",
                body=(
                    f"По договору №{lease.contract_no} за {period.strftime('%m.%Y')} "
                    f"нет показаний электросчётчика — электричество не начислено. "
                    f"Внесите показания в кабинете: начисление появится сразу."
                ),
            )

    return stats


async def _unpaid_periods(session: AsyncSession, lease_id: int) -> list[date]:
    """Периоды, где по аренде/электричеству есть неоплаченный остаток."""
    result = await session.execute(
        select(Charge.period)
        .where(
            Charge.lease_id == lease_id,
            Charge.type.in_([ChargeType.rent, ChargeType.electricity]),
            Charge.amount > Charge.paid_amount,
        )
        .distinct()
    )
    return sorted(result.scalars().all())


async def _mark_overdue(session: AsyncSession, lease_id: int, period: date, today: date) -> None:
    """Проставляет статус overdue неоплаченным начислениям периода."""
    result = await session.execute(
        select(Charge).where(
            Charge.lease_id == lease_id,
            Charge.period == period,
            Charge.type.in_([ChargeType.rent, ChargeType.electricity]),
        )
    )
    for ch in result.scalars().all():
        if ch.amount > ch.paid_amount:
            ch.status = charge_status(ch.amount, ch.paid_amount, ch.due_date, today, already_sent=True)


async def generate_task_reminders(session: AsyncSession, today: date) -> int:
    """Напоминания по задачам: предварительное (за N дней) и в день срока."""
    count = 0
    for task in await task_service.open_with_due(session):
        due = task.due_date
        lead = task_service.LEAD_DAYS.get(task.priority, 1)
        pre_day = due - timedelta(days=lead)
        due_str = due.strftime("%d.%m.%Y")
        # Цвет — по остатку дней до срока (а не по категории задачи).
        icon = due_color_icon(due, today)

        # Предварительное напоминание (за N дней)
        if not task.remind_pre_sent and pre_day <= today < due:
            await notification_service.enqueue(
                session, landlord_id=task.landlord_id, channel=NotifChannel.telegram,
                type="task_reminder",
                subject=f"Скоро срок задачи {icon}",
                body=f"{icon} {task.title}\nСрок: {due_str}" + (f"\n{task.description}" if task.description else ""),
                related_task_id=task.id,
            )
            task.remind_pre_sent = True
            count += 1

        # Напоминание в день срока (и позже, если пропущено)
        if not task.remind_due_sent and today >= due:
            await notification_service.enqueue(
                session, landlord_id=task.landlord_id, channel=NotifChannel.telegram,
                type="task_reminder",
                subject=f"Сегодня срок задачи {icon}",
                body=f"{icon} {task.title}\nСрок: {due_str}" + (f"\n{task.description}" if task.description else ""),
                related_task_id=task.id,
            )
            task.remind_due_sent = True
            count += 1
    return count


async def process_lease_ends(session: AsyncSession, today: date) -> dict:
    """Remind once per end date and move expired leases to history."""
    rows = (await session.execute(
        select(Lease, Tenant.landlord_id, Tenant.name)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Lease.status == LeaseStatus.active, Lease.end_date <= today + timedelta(days=30),
               or_(Lease.end_date < today, Lease.end_reminded_for.is_(None),
                   Lease.end_reminded_for != Lease.end_date))
        .order_by(Lease.id).with_for_update(of=Lease)
    )).all()
    stats = {"lease_reminders": 0, "leases_ended": 0}
    for lease, landlord_id, tenant in rows:
        end = lease.end_date
        if end < today or lease.end_reminded_for == end:
            continue
        days = (end - today).days
        await notification_service.enqueue(
            session, landlord_id=landlord_id, channel=NotifChannel.telegram,
            type=notification_service.LEASE_NOTIF_TYPE,
            subject=f"Окончание договора №{lease.contract_no}",
            body=f"{tenant} · Дата окончания: {end:%d.%m.%Y} · Осталось дней: {days}",
            related_lease_id=lease.id,
        )
        lease.end_reminded_for = end
        stats["lease_reminders"] += 1
    stats["leases_ended"] = await directory_service.end_expired_leases(session, [row[0] for row in rows], today)
    return stats


async def run_daily(session: AsyncSession, today: date) -> dict:
    """Ежедневно: напоминания по задачам и просрочка (пересчёт пени + статус overdue)."""
    await session.execute(select(func.pg_advisory_xact_lock(72401, 1)))
    stats = {"overdue": 0, "task_reminders": 0}
    await session.flush()
    stats["task_reminders"] = await generate_task_reminders(session, today)

    for lease, _landlord_id in await _active_leases(session, today):
        for period in await _unpaid_periods(session, lease.id):
            outstanding = await billing_service.outstanding_principal(session, lease.id, period)
            if outstanding <= 0:
                continue
            due = await session.scalar(select(func.min(Charge.due_date)).where(
                Charge.lease_id == lease.id, Charge.period == period, Charge.amount > Charge.paid_amount,
                Charge.type.in_([ChargeType.rent, ChargeType.electricity])))
            if today > (due or billing.payment_due_date(period, lease.payment_day)):
                await billing_service.upsert_penalty_charge(session, lease, period, today)
                await _mark_overdue(session, lease.id, period, today)
                stats["overdue"] += 1

    stats.update(await process_lease_ends(session, today))
    return stats
