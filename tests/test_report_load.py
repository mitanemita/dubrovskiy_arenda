"""Synthetic reporting benchmark. Set REPORT_ROWS for larger local measurements."""
from datetime import date
import os
from time import perf_counter

from sqlalchemy import event, text

from app.services.report_service import electricity_status, monthly_summary


async def test_report_query_budget(session, postgres_engine):
    size = int(os.getenv("REPORT_ROWS", "20"))
    assert 1 <= size <= 10000
    for sql in [
        "INSERT INTO landlords (name,type,inn,tax_mode) VALUES ('Bench','ip','000000000000','ausn')",
        "INSERT INTO tenants (landlord_id,name,type,inn) SELECT 1,'Tenant '||n,'ooo','0000000000' FROM generate_series(1,:n) n",
        "INSERT INTO premises (landlord_id,label,is_occupied) SELECT 1,'Room '||n,true FROM generate_series(1,:n) n",
        "INSERT INTO meters (premises_id) SELECT id FROM premises",
        "INSERT INTO leases (tenant_id,premises_id,contract_no,contract_date,rent_amount,payment_day,penalty_rate,penalty_base,status) "
        "SELECT id,id,id::text,'2026-01-01',10000,5,0.1,'full','active' FROM premises",
        "INSERT INTO charges (lease_id,type,period,amount,paid_amount,status) "
        "SELECT id,'electricity','2026-01-01',123,0,'issued' FROM leases",
    ]:
        await session.execute(text(sql), {"n": size})

    count = 0

    def record(*args):
        nonlocal count
        count += 1

    event.listen(postgres_engine.sync_engine, "before_cursor_execute", record)
    try:
        started = perf_counter()
        summary = await monthly_summary(session, 1, date(2026, 1, 1))
        rows = await electricity_status(session, 1, date(2026, 1, 1))
        print(f"rows={size} queries={count} elapsed_ms={(perf_counter()-started)*1000:.2f}")
        assert summary["total_debt"] == 123 * size
        assert len(rows) == size and all(row["debt"] == 123 for row in rows)
        assert count <= 10
    finally:
        event.remove(postgres_engine.sync_engine, "before_cursor_execute", record)
