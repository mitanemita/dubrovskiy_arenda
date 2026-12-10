"""Миграция площадок не перераспределяет и не удаляет данные учёта."""


async def test_site_migration_preserves_existing_business_data(postgres_engine, migrate):
    await migrate("upgrade", "0008")
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        await conn.exec_driver_sql("INSERT INTO tenants (id,landlord_id,name,type,inn) VALUES (1,1,'Арендатор','ooo','1234567890')")
        await conn.exec_driver_sql("INSERT INTO premises (id,landlord_id,label,litera,is_occupied) VALUES (1,1,'Склад','Д',true)")
        await conn.exec_driver_sql("INSERT INTO leases (id,tenant_id,premises_id,contract_no,contract_date,rent_amount,"
                     "payment_day,penalty_rate,penalty_base,status) VALUES (1,1,1,'A','2026-01-01',10000,5,0.1,'full','active')")
        await conn.exec_driver_sql("INSERT INTO payments (id,lease_id,amount,source,status) VALUES (1,1,5000,'manual','confirmed')")
        before = [(await conn.exec_driver_sql(f"SELECT * FROM {t}")).fetchall() for t in ("landlords", "tenants", "leases", "payments")]
        premises = (await conn.exec_driver_sql("SELECT * FROM premises")).fetchall()
    await migrate("upgrade", "0009")
    async with postgres_engine.begin() as conn:
        after = [(await conn.exec_driver_sql(f"SELECT * FROM {t}")).fetchall() for t in ("landlords", "tenants", "leases", "payments")]
        assert after == before
        assert [row[:-1] for row in (await conn.exec_driver_sql("SELECT * FROM premises")).fetchall()] == premises
        assert (await conn.exec_driver_sql("SELECT site_id FROM premises")).fetchall() == [(None,)]
        assert (await conn.exec_driver_sql("SELECT * FROM property_sites")).fetchall() == []
