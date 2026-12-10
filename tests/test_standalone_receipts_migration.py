"""Новая таблица добавляется без изменения существующих данных."""


async def test_standalone_receipts_migration_preserves_existing_data(postgres_engine, migrate):
    await migrate("upgrade", "0010")
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        before = (await conn.exec_driver_sql("SELECT * FROM landlords")).fetchall()
    await migrate("upgrade", "head")
    async with postgres_engine.begin() as conn:
        assert (await conn.exec_driver_sql("SELECT * FROM landlords")).fetchall() == before
        await conn.exec_driver_sql("INSERT INTO standalone_receipts (landlord_id,period,amount,payment_date) VALUES (1,'2026-11-01',100,'2026-11-30')")
        assert (await conn.exec_driver_sql("SELECT amount FROM standalone_receipts")).fetchone()[0] == 100
    await migrate("downgrade", "0010")
    async with postgres_engine.begin() as conn:
        assert (await conn.exec_driver_sql("SELECT * FROM landlords")).fetchall() == before
