"""Страницы выбора счётчика и договора в разделе учёта."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.bot import handlers_admin as ha
from app.db.base import Base
from app.db.enums import ChargeType, OrgType, TaxMode
from app.db.models import Charge, Landlord, Lease, Meter, Premises, Tenant


@pytest_asyncio.fixture
async def picker_env(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", poolclass=StaticPool,
                                 connect_args={"check_same_thread": False})
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(ha, "async_session_factory", factory)
    monkeypatch.setattr(ha, "_tasks_notif_count", AsyncMock(return_value=0))
    screens = []

    async def show(message, text, reply_markup=None):
        screens.append((text, reply_markup))

    monkeypatch.setattr(ha, "edit_or_send", show)
    async with factory() as session:
        session.add(Landlord(name="ИП", type=OrgType.ip, inn="710000000000", tax_mode=TaxMode.ausn))
        await session.commit()
    yield factory, screens
    await engine.dispose()


def _cb(data):
    return SimpleNamespace(data=data, from_user=SimpleNamespace(id=1), message=SimpleNamespace(), answer=AsyncMock())


def _state():
    return FSMContext(storage=MemoryStorage(), key=StorageKey(bot_id=1, chat_id=1, user_id=1))


def _buttons(screen):
    return [button for row in screen[1].inline_keyboard for button in row]


async def _populate(factory, count):
    async with factory() as session:
        p = Premises(landlord_id=1, label="Склад")
        t = Tenant(landlord_id=1, name="Арендатор", type=OrgType.ooo, inn="7100000001")
        session.add_all([p, t])
        await session.flush()
        session.add_all([Meter(premises_id=p.id, serial_no=f"M{i}") for i in range(count)])
        session.add_all([Lease(tenant_id=t.id, premises_id=p.id, contract_no=str(i),
                               contract_date=date(2026, 1, 1), rent_amount=Decimal("1000"))
                         for i in range(count)])
        await session.commit()


@pytest.mark.parametrize("menu,expected", [
    (ha.readings_menu, "Счётчиков пока нет."),
])
async def test_empty_pickers(picker_env, menu, expected):
    _, screens = picker_env
    await menu(_cb("menu"), _state())
    assert expected in screens[-1][0]
    assert any(b.callback_data == "menu:finance" for b in _buttons(screens[-1]))


async def test_meter_pages_preserve_state_and_select_correct_item(picker_env):
    factory, screens = picker_env
    await _populate(factory, 21)
    state = _state()
    await ha.readings_menu(_cb("menu:readings"), state)
    buttons = _buttons(screens[-1])
    assert len([b for b in buttons if b.callback_data.startswith("mr:")]) == 10
    assert any(b.callback_data == "mrpg:10" for b in buttons)
    await state.update_data(marker="preserved")
    await ha.readings_picker_page(_cb("mrpg:10"), state)
    assert (await state.get_data())["marker"] == "preserved"
    buttons = _buttons(screens[-1])
    assert any(b.callback_data == "mrpg:0" for b in buttons)
    assert any(b.callback_data == "mrpg:20" for b in buttons)
    await ha.readings_picker_page(_cb("mrpg:999"), state)
    buttons = _buttons(screens[-1])
    assert [b.callback_data for b in buttons if b.callback_data.startswith("mr:")] == ["mr:21"]
    await ha.reading_pick(_cb("mr:21"), state)
    assert (await state.get_data())["meter_id"] == 21
    assert await state.get_state() == ha.ReadingFSM.value.state


async def test_payment_pages_and_selection(picker_env, monkeypatch):
    factory, screens = picker_env
    await _populate(factory, 11)
    state = _state()
    await ha._show_payment_picker(_cb("menu:pay"), 0)
    assert any(b.callback_data == "pmpg:10" for b in _buttons(screens[-1]))
    await state.update_data(marker="preserved")
    await ha.payment_picker_page(_cb("pmpg:10"), state)
    assert (await state.get_data())["marker"] == "preserved"
    buttons = _buttons(screens[-1])
    assert [b.callback_data for b in buttons if b.callback_data.startswith("pm:")] == ["pm:11"]
    assert any(b.callback_data == "pmpg:0" for b in buttons)
    monkeypatch.setattr(ha.billing_service, "create_rent_charge", AsyncMock())
    monkeypatch.setattr(ha.billing_service, "create_electricity_charge", AsyncMock())
    await ha.payment_manual_pick(_cb("pm:11"), state)
    assert (await state.get_data())["lease_id"] == 11
    assert any(b.callback_data == "paylump:11" for b in _buttons(screens[-1]))


async def test_charge_pages_filter_paid_and_preserve_selection(picker_env, monkeypatch):
    factory, screens = picker_env
    await _populate(factory, 1)
    async with factory() as session:
        session.add_all([Charge(lease_id=1, type=ChargeType.other, period=date(2026, 1, 1),
                                amount=Decimal("100"), paid_amount=Decimal("0")) for _ in range(21)])
        session.add(Charge(lease_id=1, type=ChargeType.other, period=date(2026, 1, 1),
                           amount=Decimal("100"), paid_amount=Decimal("100")))
        await session.commit()
    monkeypatch.setattr(ha.billing_service, "create_rent_charge", AsyncMock())
    monkeypatch.setattr(ha.billing_service, "create_electricity_charge", AsyncMock())
    state = _state()
    await ha.payment_manual_pick(_cb("pm:1"), state)
    buttons = _buttons(screens[-1])
    assert len([b for b in buttons if b.callback_data.startswith("payc:")]) == 10
    assert any(b.callback_data == "pcpg:1:10" for b in buttons)
    assert "Стр. 1/3" in screens[-1][0]
    await state.update_data(marker="preserved")
    await ha.payment_charge_page(_cb("pcpg:1:20"), state)
    assert (await state.get_data())["marker"] == "preserved"
    buttons = _buttons(screens[-1])
    assert [b.callback_data for b in buttons if b.callback_data.startswith("payc:")] == ["payc:21"]
    assert any(b.callback_data == "pcpg:1:10" for b in buttons)
    assert any(b.callback_data == "paylump:1" for b in buttons)
    assert any(b.callback_data == "income:tenants" for b in buttons)
    await ha.payment_charge_start(_cb("payc:21"), state)
    assert (await state.get_data())["charge_id"] == 21
    assert await state.get_state() == ha.PayFSM.amount.state


async def test_quick_payment_previous_month_and_replay(picker_env):
    from sqlalchemy import select
    from app.db.models import Payment

    factory, screens = picker_env
    await _populate(factory, 1)
    state = _state()
    current = ha.billing_service.period_start(date.today())
    previous = ha._shift_month(current, -1)
    code = ha._period_code(previous)
    await ha.payment_manual_pick(_cb("pm:1"), state)
    assert any(b.callback_data == f"paymonth:1:{code}" for b in _buttons(screens[-1]))
    await ha.payment_month_preview(_cb(f"paymonth:1:{code}"), state)
    assert "1000" in screens[-1][0]
    await ha.payment_month_confirm(_cb(f"paymonthok:1:{code}"), state)
    assert "отмечена" in screens[-1][0]
    replay = _cb(f"paymonthok:1:{code}")
    await ha.payment_month_confirm(replay, state)
    replay.answer.assert_awaited_once()
    async with factory() as session:
        payments = (await session.execute(select(Payment))).scalars().all()
        assert len(payments) == 1 and payments[0].period == previous


async def test_reset_requires_admin_and_confirmation(picker_env, monkeypatch):
    factory, screens = picker_env
    await _populate(factory, 1)
    state = _state()
    monkeypatch.setattr(ha, "_is_admin", AsyncMock(return_value=False))
    denied = _cb("reset:menu")
    await ha.reset_menu(denied, state)
    denied.answer.assert_awaited_once()
    monkeypatch.setattr(ha, "_is_admin", AsyncMock(return_value=True))
    await ha.reset_menu(_cb("reset:menu"), state)
    assert any(b.callback_data == "reset:prepare:all" for b in _buttons(screens[-1]))
    rejected = _cb("reset:confirm:all")
    await ha.reset_confirm(rejected, state)
    rejected.answer.assert_awaited_once()
    await ha.reset_prepare(_cb("reset:prepare:all"), state)
    await ha.reset_confirm(_cb("reset:confirm:all"), state)
    assert "сброшены" in screens[-1][0]
    replay = _cb("reset:confirm:all")
    await ha.reset_confirm(replay, state)
    replay.answer.assert_awaited_once()


async def test_income_menu_and_one_click_rent(picker_env):
    from sqlalchemy import select
    from app.db.models import Payment

    factory, screens = picker_env
    await _populate(factory, 1)
    state = _state()
    await ha.payment_manual_menu(_cb("menu:pay"), state)
    assert [b.text for b in _buttons(screens[-1])][:4] == ["🏠 Рента ежемесячная", "⚡ Электричество", "💰 Произвольная сумма", "👥 По арендаторам"]
    await ha.income_unpaid(_cb("income:rent"), state)
    rent_button = next(b for b in _buttons(screens[-1]) if b.callback_data.startswith("incrent:"))
    assert "Арендатор" in screens[-1][0]
    await ha.income_rent_mark(_cb(rent_button.callback_data), state)
    assert "✅ Рента отмечена" in screens[-1][0]
    assert not any(b.callback_data.startswith("incrent:") for b in _buttons(screens[-1]))
    repeated = _cb(rent_button.callback_data)
    await ha.income_rent_mark(repeated, state)
    assert repeated.answer.await_args.kwargs["show_alert"] is True
    async with factory() as session:
        payments = (await session.execute(select(Payment))).scalars().all()
        charges = (await session.execute(select(Charge))).scalars().all()
        assert len(payments) == 1
        assert len(charges) == 1 and charges[0].type == ChargeType.rent and charges[0].paid_amount == Decimal("1000")


async def test_tenant_menu_includes_tenant_without_contract(picker_env):
    factory, screens = picker_env
    await _populate(factory, 1)
    async with factory() as session:
        session.add(Tenant(landlord_id=1, name="Без договора", type=OrgType.ooo, inn="7100000002"))
        await session.commit()
    state = _state()
    await ha.income_tenants(_cb("income:tenants"), state)
    assert "Арендатор" in screens[-1][0] and "Без договора" in screens[-1][0]
    await ha.income_tenant_pick(_cb("inctenant:2"), state)
    assert "договоров нет" in screens[-1][0]


async def test_income_amount_entry_validation():
    assert ha._valid_income_amount("1200,50") == Decimal("1200.50")
    for value in ("NaN", "Infinity", "-1", "0", "1.001", "10000000000", "abc"):
        assert ha._valid_income_amount(value) is None


async def test_electricity_and_standalone_entry_flows(picker_env, monkeypatch):
    from sqlalchemy import select
    from app.db.models import StandaloneReceipt

    factory, screens = picker_env
    await _populate(factory, 1)
    async def reply(message, text, reply_markup=None):
        screens.append((text, reply_markup))
    monkeypatch.setattr(ha, "wiz_reply", reply)
    state = _state()
    await ha.income_unpaid(_cb("income:electricity"), state)
    button = next(b for b in _buttons(screens[-1]) if b.callback_data.startswith("incelec:"))
    await ha.income_electricity_start(_cb(button.callback_data), state)
    assert await state.get_state() == ha.IncomeFSM.electricity.state
    message = SimpleNamespace(text="425,50", from_user=SimpleNamespace(id=1))
    await ha.income_electricity_save(message, state)
    assert "425.50" in screens[-1][0]
    await ha.income_unpaid(_cb("income:electricity"), state)
    assert not any(b.callback_data.startswith("incelec:") for b in _buttons(screens[-1]))
    await ha.income_cash_start(_cb("income:cash"), state)
    await ha.income_cash_save(SimpleNamespace(text="100", from_user=SimpleNamespace(id=1)), state)
    async with factory() as session:
        receipt = (await session.execute(select(StandaloneReceipt))).scalar_one()
        assert receipt.amount == Decimal("100") and receipt.period == date.today().replace(day=1)


async def test_tenant_contracts_are_paginated_and_include_ended(picker_env):
    from app.db.enums import LeaseStatus
    factory, screens = picker_env
    await _populate(factory, 12)
    async with factory() as session:
        lease = await session.get(Lease, 12)
        lease.status = LeaseStatus.ended
        await session.commit()
    state = _state()
    await ha.income_tenant_pick(_cb("inctenant:1"), state)
    assert any(b.callback_data == "inctenant:1:10" for b in _buttons(screens[-1]))
    await ha.income_tenant_pick(_cb("inctenant:1:10"), state)
    assert any(b.callback_data == "pm:12" and "завершён" in b.text for b in _buttons(screens[-1]))
    await ha.payment_manual_pick(_cb("pm:12"), state)
    async with factory() as session:
        from sqlalchemy import select
        assert not (await session.execute(select(Charge).where(Charge.lease_id == 12))).scalars().all()
