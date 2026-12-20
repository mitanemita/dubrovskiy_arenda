"""Populate only the empty, ephemeral PostgreSQL cluster in compose.yaml."""
import asyncio
import os
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo


def guard(env, args):
    required = {
        "APP_ENV": "test", "ALLOW_TEST_RESET": "false", "WEB_ENABLED": "false",
        "DB_HOST": "showcase-db", "DB_PORT": "5432", "DB_NAME": "showcase_test",
        "DB_USER": "showcase", "TZ": "Europe/Moscow",
    }
    if (args != ["--empty-showcase-only"] or Path(".env").exists()
            or any(env.get(k) != v for k, v in required.items())
            or any(k.upper() in {"DATABASE_URL", "TEST_DATABASE_URL", "BOT_TOKEN", "ADMIN_IDS"}
                   for k in env)
            or not env.get("DB_PASSWORD")):
        raise SystemExit("Use only the dedicated demo seed service.")
    value = env.get("DEMO_OPERATOR_ID", "")
    if value and not (value.isascii() and value.isdigit() and 0 < int(value) < 2**63):
        raise SystemExit("Invalid demo operator ID.")
    return int(value) if value else None


async def populate(db, operator):
    from sqlalchemy import text
    from app.db.enums import ExpenseCategory, OrgType, UserRole
    from app.db.models import Landlord, User
    from app.scheduler.jobs import generate_period_charges, generate_task_reminders
    from app.scripts.check_finances import inspect_finances
    from app.services import directory_service as directory
    from app.services import billing_service, expense_service, payment_service
    from app.services import reading_service, report_service, settings_service, task_service

    target = (await db.execute(text(
        "SELECT current_database(), current_user, current_setting('cluster_name'), "
        "current_setting('server_version_num')::int / 10000"
    ))).one()
    if tuple(target) != ("showcase_test", "showcase", "arenda_showcase", 16):
        raise SystemExit("Wrong cluster. No data written.")
    await db.execute(text("LOCK TABLE landlords IN ACCESS EXCLUSIVE MODE"))
    if await db.scalar(text(
        "SELECT EXISTS(SELECT FROM landlords) OR EXISTS(SELECT FROM web_sessions) "
        "OR EXISTS(SELECT FROM web_access_keys) OR EXISTS(SELECT FROM scheduler_checkpoints)"
    )):
        raise SystemExit("Refusing to overwrite an existing installation.")

    today = datetime.now(ZoneInfo("Europe/Moscow")).date()
    month = today.replace(day=1)
    previous = directory.shift_months(month, -1)
    owner = Landlord(name="Демо-парк", type=OrgType.ooo, inn="0" * 10)
    db.add(owner)
    await db.flush()
    if operator:
        db.add(User(landlord_id=owner.id, tg_id=operator, name="Оператор демо",
                    role=UserRole.accountant, is_active=True))
    await settings_service.ensure_defaults(db, owner.id)
    await db.flush()

    rooms, leases = {}, {}
    for number, rent in [(6, 18000), (7, 24000), (8, 30000), (9, 50000),
                         (11, 26000), (13, 0), (20, 20000), (21, 10000), (30, 12000)]:
        code = f"D-{number:02d}"
        room = rooms[number] = await directory.create_premises(
            db, landlord_id=owner.id, label=f"Блок {code}", litera=code, area=Decimal(40 + number)
        )
        if not rent:
            continue
        tenant = await directory.create_tenant(
            db, landlord_id=owner.id, name=f"Демо {code}", type=OrgType.ooo, inn=f"{number:010d}"
        )
        await db.flush()
        leases[number] = await directory.create_lease(
            db, tenant_id=tenant.id, premises_id=room.id, contract_no=code,
            contract_date=previous if number == 30 else month, rent_amount=Decimal(rent),
            end_date=(month - timedelta(days=1) if number == 30 else
                      today + timedelta(days=7) if number == 6 else directory.shift_months(month, 11)),
        )
    await directory.end_expired_leases(db, [leases[30]], today)
    await db.flush()
    for number in (8, 11, 13):
        meter = await directory.create_meter(
            db, premises_id=rooms[number].id, label=f"M-{number:02d}", coefficient=Decimal("1")
        )
        await reading_service.upsert_reading(db, meter, period=previous, curr_value=Decimal(1000))
        if number == 8:
            await reading_service.upsert_reading(db, meter, period=month, curr_value=Decimal(1100))
    await db.flush()
    await generate_period_charges(db, today)
    await db.flush()
    for number, paid in [(20, 8000), (21, 10000)]:
        charge = await billing_service.create_rent_charge(db, leases[number], month)
        await payment_service.pay_charge(db, charge, Decimal(paid), confirmed_by_id=None, today=today)
    await expense_service.add_expense(
        db, landlord_id=owner.id, category=ExpenseCategory.repair, amount=Decimal(1200),
        period=month, description="Демо · замена ламп"
    )
    for title in ("Осмотр блока D-06", "Проверка счётчика M-11"):
        await task_service.create_task(db, landlord_id=owner.id, title=title, due_date=today, today=today)
    await db.flush()
    await generate_task_reminders(db, today)
    await db.flush()
    summary = await report_service.monthly_summary(db, owner.id, month)
    # Seven rents (178,000) + electricity (1,400) - two payments (18,000).
    expected = {"income": 18000, "expense": 1200, "electricity": 1400, "total_debt": 161400}
    if any(summary[key] != value for key, value in expected.items()):
        raise RuntimeError("Demo balances differ from the recording script. Rolling back.")
    if any((await inspect_finances(db)).values()):
        raise RuntimeError("Demo reconciliation failed. Rolling back.")


async def main():
    operator = guard(os.environ, sys.argv[1:])
    from app.db.base import async_session_factory, engine

    try:
        async with async_session_factory.begin() as db:
            await populate(db, operator)
        print("Demo data committed. Reconciliation passed.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
