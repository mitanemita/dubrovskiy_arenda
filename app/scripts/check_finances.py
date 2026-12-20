"""Read-only preflight for databases at revision 0022 or later. No names or amounts in output."""
import asyncio
import json

from sqlalchemy import text

from app.db.base import async_session_factory, engine

CHECKS = {
    "duplicate_charges": """
        SELECT lease_id FROM charges WHERE type IN ('rent','electricity','penalty')
        GROUP BY lease_id, type, period HAVING count(*) > 1""",
    "duplicate_expenses": """
        SELECT landlord_id FROM expenses WHERE mode='auto'
        GROUP BY landlord_id, category, period HAVING count(*) > 1""",
    "charge_balance": """
        SELECT c.id FROM charges c LEFT JOIN payment_allocations a ON a.charge_id=c.id
        GROUP BY c.id HAVING c.paid_amount <> coalesce(sum(a.amount),0)""",
    "payment_balance": """
        SELECT p.id FROM payments p LEFT JOIN payment_allocations a ON a.payment_id=p.id
        GROUP BY p.id HAVING coalesce(sum(a.amount),0)>p.amount
            OR (p.status IN ('pending','rejected') AND count(a.id)>0)""",
    "cross_lease": """
        SELECT a.id FROM payment_allocations a JOIN charges c ON c.id=a.charge_id
        JOIN payments p ON p.id=a.payment_id WHERE c.lease_id<>p.lease_id""",
    "cross_owner": """
        SELECT l.id FROM leases l JOIN premises r ON r.id=l.premises_id
        JOIN tenants t ON t.id=l.tenant_id WHERE r.landlord_id<>t.landlord_id""",
    "invalid_money": """
        SELECT id FROM charges WHERE amount<0 OR paid_amount<0 OR amount='NaN' OR paid_amount='NaN'
        UNION ALL SELECT id FROM payments WHERE amount<=0 OR amount='NaN'
        UNION ALL SELECT id FROM expenses WHERE amount<0 OR amount='NaN'
        UNION ALL SELECT id FROM standalone_receipts WHERE amount<=0 OR amount='NaN'
        UNION ALL SELECT id FROM leases WHERE rent_amount<=0 OR rent_amount='NaN'
        UNION ALL SELECT id FROM payment_allocations WHERE amount<=0 OR amount='NaN' """,
    "non_monthly_period": """
        SELECT id FROM charges WHERE extract(day FROM period)<>1
        UNION ALL SELECT id FROM expenses WHERE mode='auto' AND extract(day FROM period)<>1""",
    "invalid_reading": """
        SELECT id FROM meter_readings WHERE curr_value < prev_value OR prev_value < 0
        OR curr_value='NaN' OR consumption <> curr_value-prev_value""",
    "adjustment_scope": """
        SELECT a.id FROM adjustments a LEFT JOIN expenses e ON a.entity_type='expense' AND a.entity_id=e.id
        LEFT JOIN charges c ON a.entity_type='charge' AND a.entity_id=c.id
        LEFT JOIN leases l ON l.id=c.lease_id LEFT JOIN tenants t ON t.id=l.tenant_id
        WHERE (a.entity_type='expense' AND e.landlord_id IS DISTINCT FROM a.landlord_id)
        OR (a.entity_type='charge' AND t.landlord_id IS DISTINCT FROM a.landlord_id)""",
    "shared_meter_periods": """
        SELECT DISTINCT m.premises_id, r.period
        FROM meters m JOIN meter_readings r ON r.meter_id=m.id
        JOIN leases l ON l.premises_id=m.premises_id AND (l.status='active' OR l.end_date IS NOT NULL)
          AND coalesce(l.start_date,l.contract_date)<r.period+interval '1 month'
          AND (l.end_date IS NULL OR l.end_date>=r.period)
        GROUP BY m.premises_id,r.period HAVING count(DISTINCT l.id)>1""",
}


async def inspect_finances(session):
    return {key: await session.scalar(text(f"SELECT count(*) FROM ({sql}) AS problems"))
            for key, sql in CHECKS.items()}


async def run():
    try:
        async with async_session_factory.begin() as session:
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            findings = await inspect_finances(session)
            print(json.dumps(findings, sort_keys=True))
            return int(any(findings.values()))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
