from datetime import date
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import select

from app.db.enums import ChargeType, OrgType, TaxMode
from app.db.models import Charge, Landlord, Lease, Payment, Premises, StandaloneReceipt, Tenant
from app.services import billing_service, payment_service, report_service, reset_service


@pytest_asyncio.fixture
async def income_env(session):
    lord = Landlord(name="ИП", type=OrgType.ip, inn="123456789012", tax_mode=TaxMode.ausn)
    session.add(lord)
    await session.flush()
    tenant = Tenant(landlord_id=lord.id, name="Арендатор", type=OrgType.ooo, inn="1234567890")
    premises = Premises(landlord_id=lord.id, label="Склад")
    session.add_all([tenant, premises])
    await session.flush()
    lease = Lease(tenant_id=tenant.id, premises_id=premises.id, contract_no="1", contract_date=date(2026, 1, 1), rent_amount=Decimal("10000"), payment_day=5)
    session.add(lease)
    await session.flush()
    return lord, lease


async def test_standalone_receipt_in_summary_and_monthly_reset(session, income_env):
    lord, lease = income_env
    april, may = date(2026, 4, 1), date(2026, 5, 1)
    session.add_all([StandaloneReceipt(landlord_id=lord.id, period=april, amount=Decimal("450"), payment_date=april), StandaloneReceipt(landlord_id=lord.id, period=may, amount=Decimal("200"), payment_date=may)])
    await session.flush()
    summary = await report_service.monthly_summary(session, lord.id, april)
    assert summary["income"] == summary["standalone_income"] == Decimal("450")
    await reset_service.reset_finances(session, lord.id, april, may)
    receipts = (await session.execute(select(StandaloneReceipt))).scalars().all()
    assert len(receipts) == 1 and receipts[0].period == may
    assert (await report_service.monthly_summary(session, lord.id, april))["income"] == 0
    await reset_service.reset_finances(session, lord.id, None, may)
    assert not (await session.execute(select(StandaloneReceipt))).scalars().all()


async def test_manual_electricity_without_bill_then_partial_and_excess(session, income_env):
    lord, lease = income_env
    april, may = date(2026, 4, 1), date(2026, 5, 1)
    result = await payment_service.pay_electricity(session, lease, april, Decimal("300"), confirmed_by_id=None, today=april)
    await session.flush()
    assert result["allocated"] == Decimal("300") and result["remaining"] == 0
    charge = (await session.execute(select(Charge).where(Charge.type == ChargeType.electricity))).scalar_one()
    assert charge.amount == charge.paid_amount == Decimal("300")
    assert (await payment_service.pay_electricity(session, lease, april, Decimal("300"), confirmed_by_id=None, today=april))["already_paid"]
    session.add(Charge(lease_id=lease.id, type=ChargeType.electricity, period=may, amount=Decimal("500"), paid_amount=Decimal("0")))
    await session.flush()
    partial = await payment_service.pay_electricity(session, lease, may, Decimal("300"), confirmed_by_id=None, today=may)
    assert partial["remaining"] == Decimal("200")
    excess = await payment_service.pay_electricity(session, lease, may, Decimal("250"), confirmed_by_id=None, today=may)
    await session.flush()
    assert excess["leftover"] == Decimal("50")
    summary = await report_service.monthly_summary(session, lord.id, may)
    assert summary["income"] == Decimal("550") and summary["unallocated_income"] == Decimal("50")
    await reset_service.reset_finances(session, lord.id, may, may)
    assert (await report_service.monthly_summary(session, lord.id, may))["income"] == 0
    payments = (await session.execute(select(Payment))).scalars().all()
    assert len(payments) == 1 and payments[0].period == april


async def test_electricity_report_includes_manual_payment_without_meter(session, income_env):
    lord, lease = income_env
    period = date(2026, 4, 1)
    await payment_service.pay_electricity(session, lease, period, Decimal("300"), confirmed_by_id=None, today=period)
    await session.flush()
    rows = await report_service.electricity_status(session, lord.id, period)
    assert len(rows) == 1
    assert rows[0]["paid"] == Decimal("300") and rows[0]["is_paid"]
