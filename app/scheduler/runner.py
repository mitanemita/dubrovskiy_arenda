"""Retry missed calendar jobs with PostgreSQL transaction-scoped coordination."""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import func, select

from app.config import get_settings
from app.db.base import async_session_factory
from app.db.models import Landlord
from app.services import terms
from app.db.models import SchedulerCheckpoint
from app.scheduler import jobs
from app.services.retention import cleanup
from app.utils.logger import logger


async def catch_up(session, today, *, daily=True, one_month=False):
    # The checkpoint and every change that it represents commit together.
    if not await session.scalar(select(func.pg_try_advisory_xact_lock(72401, 1))):
        return {"busy": True}
    await session.flush()
    monthly = await session.get(SchedulerCheckpoint, "monthly", populate_existing=True)
    if monthly is None:
        # Never invent charges for periods before the first installation.
        first = today.replace(day=1)
        monthly = SchedulerCheckpoint(job="monthly", completed=first - timedelta(days=1))
        session.add(monthly)
    stats = {}
    while monthly.completed.replace(day=1) < today.replace(day=1):
        previous = monthly.completed
        start = previous.replace(day=calendar.monthrange(previous.year, previous.month)[1]) + timedelta(days=1)
        cutoff = min(today, start.replace(day=calendar.monthrange(start.year, start.month)[1]))
        stats[str(start)] = await jobs.generate_period_charges(session, cutoff)
        stats[str(start)].update(await jobs.generate_fixed_expenses(session, start))
        if one_month and start < today.replace(day=1):
            for owner in await session.scalars(select(Landlord.id)):
                await terms.notify(session, owner, start, "Восстановлен пропущенный месяц. Сверьте начисления и расходы.")
        monthly.completed = start
        if one_month and start < today.replace(day=1):
            stats["more"] = True
            return stats

    if daily:
        marker = await session.get(SchedulerCheckpoint, "daily", populate_existing=True)
        if marker is None or marker.completed < today:
            # Include contracts that start after the first day of this month.
            if str(today.replace(day=1)) not in stats:
                stats["new_leases"] = await jobs.generate_period_charges(session, today, new_only=True)
            stats["daily"] = await jobs.run_daily(session, today)
            if marker is None:
                marker = SchedulerCheckpoint(job="daily")
                session.add(marker)
            marker.completed = today
    return stats


async def run_due():
    now = datetime.now(ZoneInfo(get_settings().timezone))
    async with async_session_factory.begin() as session:
        removed = await cleanup(session)
    if any(removed.values()):
        logger.info("retention removed=%s", removed)
    if now.day == 1 and now.hour < 6:
        return
    for _ in range(3):
        async with async_session_factory.begin() as session:
            stats = await catch_up(session, now.date(), daily=now.hour >= 8, one_month=True)
        if stats:
            logger.info("scheduler day=%s result=%s", now.date(), stats)
        if not stats.get("more"):
            break


def build_scheduler() -> AsyncIOScheduler:
    tz = get_settings().timezone
    scheduler = AsyncIOScheduler(timezone=tz)
    scheduler.add_job(run_due, CronTrigger(minute="0,30", timezone=tz),
                      id="calendar", max_instances=1, coalesce=True,
                      next_run_time=datetime.now(ZoneInfo(tz)), misfire_grace_time=None)
    return scheduler
