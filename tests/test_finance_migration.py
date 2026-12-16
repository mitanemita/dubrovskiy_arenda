import pytest
from sqlalchemy.exc import IntegrityError


@pytest.mark.parametrize("duplicate", [True, False])
async def test_preserve_finances(postgres_engine, migrate, duplicate):
    await migrate("upgrade", "0022")
    async with postgres_engine.begin() as conn:
        sql = conn.exec_driver_sql
        await sql(
            "INSERT INTO landlords (name,type,inn,tax_mode) VALUES ('Test','ip','000000000000','ausn')"
        )
        await sql(
            "INSERT INTO tenants (landlord_id,name,type,inn) VALUES (1,'Test','ooo','0000000000')"
        )
        await sql(
            "INSERT INTO premises (landlord_id,label,is_occupied) VALUES (1,'Test',true)"
        )
        await sql(
            "INSERT INTO leases (tenant_id,premises_id,contract_no,contract_date,rent_amount,"
            "payment_day,penalty_rate,penalty_base,status) VALUES (1,1,'A','2026-01-01',10000,5,0.1,'full','active')"
        )
        insert = (
            "INSERT INTO charges (lease_id,type,period,amount,paid_amount,status) "
            "VALUES (1,'rent','2026-01-01',10000,0,'issued')"
        )
        await sql(insert)
        if duplicate:
            await sql(insert)
        before = (await sql("SELECT * FROM charges ORDER BY id")).all()
    if duplicate:
        with pytest.raises(RuntimeError, match="Duplicate charges"):
            await migrate("upgrade", "head")
    else:
        await migrate("upgrade", "head")
        with pytest.raises(IntegrityError):
            async with postgres_engine.begin() as conn:
                await conn.exec_driver_sql(insert)
    async with postgres_engine.begin() as conn:
        assert (
            await conn.exec_driver_sql("SELECT * FROM charges ORDER BY id")
        ).all() == before
        if duplicate:
            assert (
                await conn.exec_driver_sql("SELECT version_num FROM alembic_version")
            ).scalar() == "0022"


async def test_direct_cascade_cannot_destroy_finances(postgres_engine, migrate):
    await migrate("upgrade", "0025")
    async with postgres_engine.begin() as conn:
        sql = conn.exec_driver_sql
        await sql("INSERT INTO landlords (name,type,inn,tax_mode) VALUES ('Test','ip','000000000000','ausn')")
        await sql("INSERT INTO standalone_receipts (landlord_id, period, amount, payment_date) VALUES (1,'2026-01-01',100,'2026-01-03')")
    await migrate("upgrade", "head")
    with pytest.raises(IntegrityError):
        async with postgres_engine.begin() as conn:
            await conn.exec_driver_sql("DELETE FROM landlords WHERE id=1")
    async with postgres_engine.begin() as conn:
        assert (await conn.exec_driver_sql("SELECT amount FROM standalone_receipts")).scalar_one() == 100
