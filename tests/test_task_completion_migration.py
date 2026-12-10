"""Проверка обновления схемы без потери существующих задач."""
from datetime import UTC, datetime


async def test_migration_preserves_existing_completed_tasks(postgres_engine, migrate):
    await migrate("upgrade", "0007")
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql(
            "INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')"
        )
        await conn.exec_driver_sql("INSERT INTO tasks (id, landlord_id, title, priority, status, updated_at) "
                     "VALUES (1, 1, 'Старая задача', 'medium', 'done', '2026-11-20 10:00:00')")
    await migrate("upgrade", "head")
    async with postgres_engine.begin() as conn:
        assert (await conn.exec_driver_sql("SELECT title, status, updated_at, completed_at FROM tasks")).fetchone() == (
            "Старая задача", "done", datetime(2026, 11, 20, 10, tzinfo=UTC), None)
    await migrate("downgrade", "0007")
    async with postgres_engine.begin() as conn:
        assert (await conn.exec_driver_sql("SELECT title, status FROM tasks")).fetchone() == ("Старая задача", "done")
