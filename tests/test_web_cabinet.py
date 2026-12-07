"""Проверка рабочих маршрутов кабинета на временной базе."""
import asyncio
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
import re

from multidict import MultiDict

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.enums import ChargeType, ExpenseCategory, NotifChannel, NotifStatus, OrgType, TaskStatus
from app.db.models import Adjustment, Charge, Expense, Landlord, Lease, Notification, Payment, PaymentAllocation, Premises, PropertySite, StandaloneReceipt, Task
from app.services import directory_service, notification_service
from app.web import server
from app.web.auth import Auth, COOKIE
from app.web.keys import issue_key, record_messages


@pytest_asyncio.fixture
async def web_session(session):
    if os.environ.get("CABINET_POSTGRES_TEST") == "1":
        engine = create_async_engine(get_settings().sqlalchemy_dsn, pool_pre_ping=True)
        try:
            sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
            async with sessions() as pg_session:
                yield pg_session
        finally:
            await engine.dispose()
    else:
        yield session


async def test_cabinet_records_rent_once_and_scope_checks_corrections(web_session, monkeypatch):
    session = web_session
    owner = Landlord(name="База", inn="1234567890", type=OrgType.ooo)
    other = Landlord(name="Другая база", inn="2345678901", type=OrgType.ooo)
    session.add_all([owner, other])
    await session.flush()
    premises = await directory_service.create_premises(
        session, landlord_id=owner.id, label="Склад", litera="К3", area=Decimal("444.00"),
    )
    premises.asking_rate = Decimal("700.00")
    tenant = await directory_service.create_tenant(session, landlord_id=owner.id, name="Арендатор",
                                                  type=OrgType.ooo, inn="3456789012")
    await session.flush()
    lease = await directory_service.create_lease(
        session, tenant_id=tenant.id, premises_id=premises.id, contract_no="001",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("1000"),
    )
    foreign_expense = Expense(landlord_id=other.id, category=ExpenseCategory.other,
                              period=date(2025, 1, 1), amount=Decimal("20"))
    session.add(foreign_expense)
    await session.flush()
    owner_id, foreign_id = owner.id, foreign_expense.id
    await session.commit()

    @asynccontextmanager
    async def factory():
        yield session

    async def allow(employee_id):
        return employee_id in {123, 456}

    async def landlord_id(db, employee_id):
        return owner_id

    async def operator_id(db, employee_id):
        return None

    async def non_admin(db, employee_id):
        return False

    monkeypatch.setattr(server, "async_session_factory", factory)
    auth = Auth()
    old_key = await issue_key(session, 123)
    await session.commit()
    app = web.Application()
    cleared = []

    async def clear_key_messages(*messages):
        cleared.append(messages)

    server.mount(app, auth, "http://localhost", is_allowed=allow, landlord_id=landlord_id,
                 operator_id=operator_id, is_admin=non_admin, cleanup_key_messages=clear_key_messages)
    headers = {"Origin": "http://localhost"}
    lease_id, premises_id = lease.id, premises.id
    path = f"/app/finance/contracts/{lease_id}"
    async with TestClient(TestServer(app)) as client:
        denied_map = await client.get("/app/map/plan", allow_redirects=False)
        assert denied_map.status == 303
        login_page = await client.get("/app/login")
        assert login_page.headers["Referrer-Policy"] == "same-origin"
        for origin in ("null", "https://other.example"):
            blocked = await client.post("/app/login", headers={"Origin": origin},
                                        data={"access_key": old_key}, allow_redirects=False)
            assert blocked.status == 403
            assert COOKIE not in blocked.cookies
        rejected = await client.post("/app/login", headers=headers, data={"access_key": "123"})
        assert COOKIE not in rejected.cookies
        key = await issue_key(session, 123)
        await record_messages(session, key, 123, 41, 42)
        await session.commit()
        rejected = await client.post("/app/login", headers=headers, data={"access_key": old_key})
        assert COOKIE not in rejected.cookies
        signed_in = await client.post("/app/login", headers=headers, data={"access_key": key}, allow_redirects=False)
        assert signed_in.status == 303
        credential = signed_in.cookies[COOKIE].value
        reused = await client.post("/app/login", headers=headers, data={"access_key": key}, allow_redirects=False)
        assert reused.status == 200 and COOKIE not in reused.cookies
        assert cleared == [(123, 41, 42)]

        second_key = await issue_key(session, 456)
        await session.commit()
        second = await client.post("/app/login", headers=headers, data={"access_key": second_key}, allow_redirects=False)
        second_credential = second.cookies[COOKIE].value
        assert auth.user(credential) == 123 and auth.user(second_credential) == 456

        new_key = await issue_key(session, 123)
        await session.commit()
        assert auth.user(credential) == 123
        again = await client.post("/app/login", headers=headers, data={"access_key": new_key}, allow_redirects=False)
        assert auth.user(credential) is None and auth.user(second_credential) == 456
        credential = again.cookies[COOKIE].value
        headers["Cookie"] = f"{COOKIE}={credential}"
        for route in ["/app/directory", "/app/directory/premises/new", "/app/settings", "/app/finance"]:
            response = await client.get(route, headers=headers)
            assert response.status == 200, route
        map_response = await client.get("/app/map/plan", headers=headers)
        assert map_response.status == 200
        assert map_response.headers["Cache-Control"] == "no-store"
        html = await map_response.text()
        block = server.karta_service.TECHNICAL_DATA.search(html)
        data = json.loads(html[block.end(1):block.start(2)])
        assert any(row["litera"] == "К3" and row["tenants"] == "Арендатор" and
                   row["area"] == "444.00" and row["rent_fact"] == "1000.00" and
                   row["fact_rate"] == "2.25" and row["rate"] == "700.00" and
                   row["site_unassigned"] for row in data["rooms"])
        settings = await client.get("/app/map/settings", headers=headers, allow_redirects=False)
        assert settings.status == 303
        assert settings.headers["Location"] == "/app/map/plan?edit=1"
        editor = await client.get(settings.headers["Location"], headers=headers)
        assert 'id="map-editor"' in await editor.text()
        json_headers = {**headers, "Accept": "application/json"}
        invalid_update = await client.post("/app/map/settings", headers=json_headers,
                                           data={"action": "clear", "contour": "missing"})
        assert invalid_update.status == 400
        assert (await invalid_update.json())["error"]
        settings_update = await client.post("/app/map/settings", headers=json_headers, allow_redirects=False,
                                            data=MultiDict([("action", "assign"), ("litera", "К9"),
                                                            ("contour", "room-67"), ("contour", "stair-k3_1@1")]))
        assert settings_update.status == 200
        assert await settings_update.json() == {"ok": True}
        data = await server.karta_service.technical_map_data(session, owner_id)
        assert data["overrides"]["room-67"] == "К9"
        assert data["stairs"] == [{"contour_id": "stair-k3_1@1", "litera": "К9", "status": "tech"}]
        assert premises.litera == "К3"
        assert len(data["geometry"]) == 156
        saved_profile = await client.post("/app/map/litera", headers=headers, allow_redirects=False,
                                          data={"litera":"К9", "state":"Новый ремонт", "note":"Проверено",
                                                "total_area":"350,50", "asking_rate":"0"})
        assert saved_profile.status == 303
        data = await server.karta_service.technical_map_data(session, owner_id)
        assert data["litera_profiles"]["К9"]["parameters"] == {
            "state":"Новый ремонт", "note":"Проверено", "total_area":"350.50", "asking_rate":"0",
        }
        assert data["litera_summaries"]["К9"]["area"] == "350.50"
        assert data["litera_summaries"]["К9"]["area"] == "350.50"
        assert data["litera_summaries"]["К9"]["rate"] == "0"
        litera_response = await client.get("/app/map/litera?litera=К3", headers=headers)
        assert litera_response.status == 200
        litera_page = await litera_response.text()
        k9_row = re.search(r'<tr>(?:(?!</tr>).)*>К9</td>(.*?)</tr>', litera_page).group(1)
        assert "Новый ремонт" in k9_row and "0 ₽/м²" in k9_row
        assert "№1 · 1 этаж (без записи БД)" in k9_row
        k3_row = re.search(r'<tr>(?:(?!</tr>).)*>К3</td>(.*?)</tr>', litera_page).group(1)
        assert "Склад (без контура)" in k3_row
        removed = await client.post("/app/map/settings", headers=json_headers,
                                    data={"action": "clear", "litera": "К9", "contour": "room-67"})
        assert removed.status == 200
        data = await server.karta_service.technical_map_data(session, owner_id)
        assert data["overrides"]["room-67"] is None
        after_clear = await (await client.get("/app/map/litera", headers=headers)).text()
        k9_row = re.search(r'<tr>(?:(?!</tr>).)*>К9</td>(.*?)</tr>', after_clear).group(1)
        assert "Нет помещений" in k9_row
        foreign = await client.get(f"/app/finance/correct/expense/{foreign_id}", headers=headers)
        assert foreign.status == 404
        response = await client.get(f"{path}?month=2025-01", headers=headers)
        assert response.status == 200
        body = await response.text()
        key = re.search(r'name="submission" value="([^"]+)"', body)[1]
        form = {"operation": "rent", "expected": "1000.00", "month": "2025-01", "submission": key}
        paid = await client.post(path, headers=headers, data=form, allow_redirects=False)
        assert paid.status == 303
        duplicate = await client.post(path, headers=headers, data=form, allow_redirects=False)
        assert duplicate.status == 422
        assert len((await session.scalars(select(Payment))).all()) == 1
        charge = await session.scalar(select(Charge))
        assert charge.paid_amount == Decimal("1000.00")
        correction = await client.post(f"/app/finance/correct/charge/{charge.id}", headers=headers,
                                       data={"previous": "1000", "amount": "1100", "reason": "Уточнение"},
                                       allow_redirects=False)
        assert correction.status == 303
        assert (await session.scalar(select(Adjustment))).reason == "Уточнение"
        assert (await client.post("/app/settings/reset", headers=headers, data={})).status == 403

        tasks = [Task(landlord_id=owner_id, title=title, due_date=date(2027, 1, 25)) for title in ("Одна", "Две")]
        session.add_all(tasks)
        await session.commit()
        task_list = await client.get("/app/tasks", headers=headers)
        assert 'id="task-workspace"' in await task_list.text()
        changed = await client.post(f"/app/tasks/{tasks[0].id}", headers=headers, allow_redirects=False,
                                    data={"title": "Одна", "priority": "high", "due_date": "2027-01-25"})
        assert changed.status == 303 and tasks[0].due_date == date(2027, 1, 25)
        assert tasks[0].priority.value == "high"
        task_list = await client.get("/app/tasks", headers=headers)
        assert 'data-priority="high"' in await task_list.text()
        cleared_due = await client.post(f"/app/tasks/{tasks[0].id}", headers=headers, allow_redirects=False,
                                        data={"title": "Одна", "priority": "high", "due_date": ""})
        assert cleared_due.status == 303 and tasks[0].due_date is None
        completed = await client.post("/app/tasks/complete", headers=headers,
                                      data=MultiDict(("task", str(task.id)) for task in tasks),
                                      allow_redirects=False)
        assert completed.status == 303
        assert all(task.status.value == "done" for task in tasks)

        queue = await client.get("/app/finance/contracts?month=2025-02", headers=headers)
        assert queue.status == 200
        queue_html = await queue.text()
        assert 'id="payment-workspace"' in queue_html
        batch_key = re.search(r'name="submission" value="([^"]+)"', queue_html)[1]
        selected = await client.post("/app/finance/contracts/batch", headers=headers, allow_redirects=False,
                                     data={"rent": f"{lease_id}:1000.00", "month": "2025-02", "submission": batch_key})
        assert selected.status == 303
        assert len((await session.scalars(select(Payment))).all()) == 2

        ending = server.finance_forms.today() + timedelta(days=30)
        contract_path = f"/app/directory/leases/{lease_id}"
        edited_lease = await client.post(contract_path, headers=headers, allow_redirects=False, data={
            "premises_id": str(premises_id), "rent_amount": "1000", "payment_day": "5", "end_date": ending.isoformat(),
        })
        assert edited_lease.status == 303 and lease.end_date == ending
        from app.scheduler import jobs
        await jobs.process_lease_ends(session, ending - timedelta(days=30))
        await session.commit()
        inbox_html = await (await client.get("/app/tasks/inbox", headers=headers)).text()
        assert "Окончание договора №001" in inbox_html
        archived = await jobs.process_lease_ends(session, ending + timedelta(days=1))
        await session.commit()
        assert archived["leases_ended"] == 1
        directory_html = await (await client.get("/app/directory", headers=headers)).text()
        assert "История договоров · 1" in directory_html and "Действующие договоры · 0" in directory_html
        assert (await client.get(contract_path, headers=headers)).status == 200
        assert len((await session.scalars(select(Payment).where(Payment.lease_id == lease_id))).all()) == 2
        history_payment = await client.get(f"{path}?month=2025-01", headers=headers)
        history_body = await history_payment.text()
        history_key = re.search(r'name="submission" value="([^"]+)"', history_body)[1]
        historic_rent = await session.scalar(select(Charge).where(
            Charge.lease_id == lease_id, Charge.period == date(2025, 1, 1),
        ))
        paid_residual = await client.post(path, headers=headers, allow_redirects=False, data={
            "operation": f"charge.{historic_rent.id}", "month": "2025-01", "amount": "100",
            "submission": history_key,
        })
        assert paid_residual.status == 303 and historic_rent.paid_amount == Decimal("1100")
        deleted = await client.post(contract_path, headers=headers,
                                    data={"confirmation": "УДАЛИТЬ", "action": "delete"}, allow_redirects=False)
        assert deleted.status == 303 and deleted.headers["Location"] == "/app/directory"
        assert (await client.get(contract_path, headers=headers, allow_redirects=False)).status == 404
        assert "Окончание договора №001" not in await (await client.get("/app/tasks/inbox", headers=headers)).text()


async def test_map_registry_keeps_geometry_separate_from_accounting(web_session):
    from app.db.models import MapSpace, Premises
    from app.services import karta_service

    db = web_session
    owner = Landlord(name="Карта", inn="2234567890", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    room = Premises(landlord_id=owner.id, label="К1 №2", litera="К1", map_contour_id="room-61",
                    area=Decimal("444"), map_details={"state": "Сохранённое состояние"})
    db.add(room)
    await db.flush()
    await karta_service.initialize_map_registry(db, owner.id)
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["overrides"]["room-61"] == "К1"
    assert data["overrides"]["room-62"] is None
    assert data["litera_profiles"]["К1"]["parameters"] == {}
    space = await db.get(MapSpace, (owner.id, "room-61"))
    space.drawing = {**space.drawing, "drawingArea": "999", "drawingLitera": "К9"}
    room.area = None
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["overrides"]["room-61"] == "К1"
    assert all("drawingArea" not in contour and "drawingLitera" not in contour for contour in data["geometry"])
    assert data["rooms"][0]["area"] is None and data["litera_summaries"]["К1"]["area"] is None
    assert data["rooms"][0]["map_reference"] == {"state": "Сохранённое состояние"}


async def test_map_litera_totals_and_rent_are_independent_of_room_selection(web_session):
    from app.db.models import Premises
    from app.services import karta_service, technical_seed

    db = web_session
    owner = Landlord(name="Сверка", inn="8234567890", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Арендатор склада", type=OrgType.ooo, inn="8254567890",
    )
    first = Premises(landlord_id=owner.id, label="К1 №1", litera="К1", map_contour_id="room-60",
                     area=Decimal("100.25"), asking_rate=Decimal("200.00"), map_details={"state": "Описание комнаты"})
    second = Premises(landlord_id=owner.id, label="К1 №2", litera="K1", map_contour_id="room-61",
                      area=Decimal("20.50"))
    third = Premises(landlord_id=owner.id, label="К1 №3", litera="К1", map_contour_id="room-146")
    db.add_all([first, second, third])
    await db.flush()
    await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=first.id, contract_no="К1-1",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("3000"),
    )
    await karta_service.initialize_map_registry(db, owner.id)
    await karta_service.update_litera_parameters(db, owner.id, "K1", {"state": "Ремонт всего здания", "comm": "Вода"})
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_profiles"]["К1"]["parameters"] == {"state": "Ремонт всего здания", "comm": "Вода"}
    assert data["litera_summaries"]["К1"] == {
        "area": None, "known_area": "120.75", "tenants": tenant.name, "rent_fact": "3000.00",
        "fact_rate": None, "rate": None, "rate_varies": False, "status": "busy",
    }
    rooms = {row["id"]: row for row in data["rooms"]}
    assert rooms[first.id]["map_reference"] == {"state": "Описание комнаты"}
    assert rooms[first.id]["area"] == "100.25" and rooms[second.id]["area"] == "20.50"
    assert rooms[second.id]["fact_rate"] is None and rooms[second.id]["rate"] is None
    await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=third.id, contract_no="К1-3",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("1000"),
    )
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К1"]["rent_fact"] == "4000.00"
    assert data["litera_summaries"]["К1"]["fact_rate"] is None

    aggregate = Premises(landlord_id=owner.id, label="Краснодар К1", litera="К1",
                         area=Decimal("160.00"), asking_rate=Decimal("250.00"), map_details={"state": "Старое описание"})
    legacy = Premises(landlord_id=owner.id, label="Краснодар К2", litera="К2",
                      map_details={"state": "Проверено до переноса"})
    db.add_all([aggregate, legacy])
    await db.flush()
    await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=aggregate.id, contract_no="К1-литера",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("4800"),
    )
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К1"] == {
        "area": "160.00", "known_area": None, "tenants": tenant.name, "rent_fact": "4800.00",
        "fact_rate": "30.00", "rate": "250.00", "rate_varies": False, "status": "busy",
    }
    assert next(row for row in data["rooms"] if row["id"] == aggregate.id)["litera_record"]
    assert data["litera_profiles"]["К1"]["parameters"]["state"] == "Ремонт всего здания"
    assert data["litera_profiles"]["К2"]["parameters"]["state"] == "Проверено до переноса"
    await karta_service.update_litera_parameters(db, owner.id, "К2", {"asking_rate": "300", "note": "Сохранённое"})
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_profiles"]["К2"]["parameters"] == {
        "state": "Проверено до переноса", "asking_rate": "300", "note": "Сохранённое",
    }
    aggregate.area = Decimal("115.00")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К1"]["area"] is None
    assert data["litera_summaries"]["К1"]["known_area"] == "120.75"
    aggregate.area = Decimal("160.00")
    await karta_service.update_litera_parameters(db, owner.id, "К1", {"total_area": "200"})
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К1"]["area"] == "200"
    assert data["litera_summaries"]["К1"]["fact_rate"] == "24.00"
    aggregate.area = Decimal("115.00")
    await karta_service.update_litera_parameters(db, owner.id, "К1", {"total_area": "200", "asking_rate": "310"})
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К1"]["area"] == "200"
    assert data["litera_summaries"]["К1"]["fact_rate"] == "24.00"
    assert data["litera_summaries"]["К1"]["rate"] == "310"
    await karta_service.update_litera_parameters(db, owner.id, "К1", {})
    aggregate.area = Decimal("160.00")
    await db.flush()
    await karta_service.update_technical_literas(db, owner.id, ["room-61"], "К11")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К11"]["area"] == "20.50"
    assert data["litera_summaries"]["К1"]["area"] == "160.00"
    technical_seed.detach_reference(first)
    technical_seed.assign_reference(first, "room-112")
    assert first.map_details["state"] == "Описание комнаты"
    assert first.area == Decimal("100.25") and first.asking_rate == Decimal("200.00")


async def test_litera_rate_uses_only_saved_areas_after_room_transfer(web_session):
    from app.db.models import Premises
    from app.services import karta_service

    db = web_session
    owner = Landlord(name="Расчёт карты", inn="9234567890", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Арендатор", type=OrgType.ooo, inn="9254567890",
    )
    first = Premises(landlord_id=owner.id, label="Помещение 1", litera="И5", map_contour_id="room-112",
                    area=Decimal("16.70"), asking_rate=Decimal("800"))
    second = Premises(landlord_id=owner.id, label="Помещение 2", litera="И5", map_contour_id="room-113")
    third = Premises(landlord_id=owner.id, label="Помещение 3", litera="И4", map_contour_id="room-114",
                     area=Decimal("50.60"))
    db.add_all([first, second, third])
    await db.flush()
    await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=first.id, contract_no="1",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("30000"),
    )
    await karta_service.initialize_map_registry(db, owner.id)
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["И5"]["area"] is None
    assert data["litera_summaries"]["И5"]["fact_rate"] is None
    assert data["litera_summaries"]["И5"]["rate"] is None

    second.area = Decimal("22.20")
    await karta_service.update_technical_literas(db, owner.id, ["room-114"], "И5")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["И5"]["area"] == "89.50"
    assert data["litera_summaries"]["И5"]["fact_rate"] == "335.20"
    assert data["litera_summaries"]["И4"]["area"] is None
    assert next(row for row in data["rooms"] if row["id"] == first.id)["fact_rate"] == "1796.41"
    second.asking_rate = third.asking_rate = Decimal("200")
    second.readiness = third.readiness = "ready"
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    summary = data["litera_summaries"]["И5"]
    assert summary["rate"] == "400.00" and summary["rate_varies"]
    assert summary["fact_rate"] == "335.20"
    assert summary["status"] == "busy"
    assert {row["status"] for row in data["rooms"]} == {"busy", "free"}


async def test_whole_litera_lease_colors_its_rooms_and_rent_is_counted_once(web_session):
    from app.db.models import Premises
    from app.services import karta_service

    db = web_session
    owner = Landlord(name="Группа", inn="9234567891", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Арендатор", type=OrgType.ooo, inn="9254567891",
    )
    group = Premises(landlord_id=owner.id, label="Краснодар О2", litera="О2", area=Decimal("97.6"))
    db.add(group)
    await db.flush()
    rooms = [Premises(landlord_id=owner.id, label=cid, litera="О2", map_contour_id=cid,
                      lease_scope_id=group.id, area=Decimal(area), readiness="ready")
             for cid, area in (("room-122", "70.1"), ("room-123", "27.5"))]
    db.add_all(rooms)
    await db.flush()
    await karta_service.initialize_map_registry(db, owner.id)
    lease = await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=group.id, contract_no="О2",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("48800"),
    )
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    summary = data["litera_summaries"]["О2"]
    assert Decimal(summary["area"]) == Decimal("97.6") and summary["fact_rate"] == "500.00"
    assert summary["rent_fact"] == "48800.00"
    for row in (row for row in data["rooms"] if row["contour_id"]):
        assert row["status"] == "busy" and row["tenants"] == tenant.name and row["rent_fact"] is None
    occupants = await directory_service.active_occupants(db, owner.id)
    assert all(occupants.get(room.id) == [tenant.name] for room in rooms)
    await karta_service.update_technical_literas(db, owner.id, ["room-123"], "Е3")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    by_contour = {row["contour_id"]: row for row in data["rooms"] if row["contour_id"]}
    assert by_contour["room-122"]["status"] == "busy"
    assert by_contour["room-123"]["status"] == "free"
    assert by_contour["room-123"]["tenants"] is None
    assert data["litera_summaries"]["О2"]["status"] == "busy"
    assert data["litera_summaries"]["Е3"]["status"] == "free"
    lease.end_date = date(2025, 2, 1)
    assert await directory_service.end_expired_leases(db, [lease], date(2025, 2, 2)) == 1
    rooms[1].is_occupied = True
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert {row["status"] for row in data["rooms"] if row["contour_id"]} == {"free", "occupied"}
    assert data["litera_summaries"]["О2"]["status"] == "free"
    assert data["litera_summaries"]["Е3"]["status"] == "occupied"


def test_map_reconciliation_checks_all_literas_without_splitting_aggregate_records():
    from app.db.models import MapSpace, Premises, PropertySite
    from app.scripts.reconcile_map import build_report
    from app.services import karta_service

    _, drawing, _ = karta_service._technical_template()
    spaces = [
        MapSpace(contour_id=cid, litera_key=litera, drawing=drawing[cid])
        for cid, litera in [
            ("room-112", "И5"), ("room-113", "И5"), ("room-114", "И5"),
            ("room-68", "К3"), ("room-126", "А"),
        ]
    ]
    rooms = [
        Premises(id=25, site_id=1, label="Краснодар И4", litera="И4", area=Decimal("72.80")),
        Premises(id=26, label="Краснодар И5", litera="И5", area=Decimal("16.70")),
        Premises(id=27, site_id=1, label="К3 №2", litera="К3"),
        Premises(id=28, site_id=2, label="К3 №2", litera="К3"),
        Premises(id=29, label="Краснодар А", litera="А"),
    ]
    sites = [PropertySite(id=1, template_key="krasnodar"), PropertySite(id=2)]
    changes = {"room-113": "И4", "room-114": "И4"}

    before = build_report(spaces, rooms, sites, {})
    assert "room-112" not in before["привязать_контур_к_записи"]

    report = build_report(spaces, rooms, sites, changes)
    assert report["привязать_контур_к_записи"] == {"room-112": 26, "room-126": 29, "room-68": 27}
    assert report["записи_без_однозначного_контура"] == [
        {"запись": 25, "литера": "И4", "площадь": "72.80", "контуры_литеры": ["room-113", "room-114"]},
    ]
    assert spaces[1].litera_key == "И5" and rooms[1].map_contour_id is None


async def test_map_room_numbers_are_unique_after_a_litera_assignment(web_session):
    from app.services import karta_service

    db = web_session
    owner = Landlord(name="Нумерация", inn="7234567891", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    contours = ["room-112", "room-113", "room-114", "room-115"]
    await karta_service.update_technical_literas(db, owner.id, contours, "И5")
    await db.commit()

    data = await karta_service.technical_map_data(db, owner.id)
    assert [data["room_numbers"][cid] for cid in contours] == [1, 3, 2, 4]
    geometry = {room["id"]: room for room in data["geometry"]}
    assert [geometry[cid]["number"] for cid in contours] == [1, 1, 2, 1]

    await karta_service.update_technical_literas(db, owner.id, ["room-113"], None)
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert [data["room_numbers"][cid] for cid in contours] == [1, 1, 2, 3]


def submission_key(html, route):
    forms = re.findall(r"<form\b.*?</form>", html, re.DOTALL)
    form = next(item for item in forms if f'action="{route}"' in item)
    return re.search(r'name="submission" value="([^"]+)"', form)[1]


@pytest_asyncio.fixture
async def operator_cabinet(web_session, monkeypatch):
    session = web_session
    owner = Landlord(name="Площадка оператора", inn="1000000000", type=OrgType.ooo)
    other = Landlord(name="Другая площадка", inn="2000000000", type=OrgType.ooo)
    session.add_all((owner, other))
    await session.flush()
    employee_id = 880001
    key = await issue_key(session, employee_id)
    await session.commit()

    @asynccontextmanager
    async def factory():
        yield session

    async def allow(tg_id):
        return tg_id == employee_id

    async def landlord_id(db, tg_id):
        return owner.id

    async def operator_id(db, tg_id):
        return None

    async def is_admin(db, tg_id):
        return True

    monkeypatch.setattr(server, "async_session_factory", factory)
    app = web.Application()
    server.mount(app, Auth(), "http://localhost", is_allowed=allow, landlord_id=landlord_id,
                 operator_id=operator_id, is_admin=is_admin)
    async with TestClient(TestServer(app), headers={"Origin": "http://localhost"}) as client:
        response = await client.post("/app/login", data={"access_key": key}, allow_redirects=False)
        assert response.status == 303 and COOKIE in response.cookies
        yield client, session, owner.id, other.id


async def test_cabinet_directory_preserves_lease_when_moving_site(operator_cabinet):
    client, session, owner_id, other_id = operator_cabinet
    index = "/app/directory"
    empty = await client.get(index)
    assert empty.status == 200
    empty_html = await empty.text()
    assert "Помещения · 0" in empty_html and "/app/directory/premises/new" in empty_html

    room = await directory_service.create_premises(session, landlord_id=owner_id,
                                                   label="Склад <запад>", litera="К6")
    free_room = await directory_service.create_premises(session, landlord_id=owner_id, label="Свободный")
    foreign = await directory_service.create_premises(session, landlord_id=other_id, label="Чужой")
    tenant = await directory_service.create_tenant(session, landlord_id=owner_id, name="Арендатор",
                                                  type=OrgType.ooo, inn="1000000001")
    await session.flush()
    lease = await directory_service.create_lease(
        session, tenant_id=tenant.id, premises_id=room.id, contract_no="Перенос",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("1500"),
    )
    await session.commit()

    room_path = f"{index}/premises/{room.id}"
    free_path = f"{index}/premises/{free_room.id}"
    occupied = await (await client.get(f"{index}?occupancy=occupied")).text()
    assert room_path in occupied and free_path not in occupied
    assert "Склад &lt;запад&gt;" in occupied and "Арендатор" in occupied and "Занято" in occupied
    free = await (await client.get(f"{index}?occupancy=free")).text()
    assert free_path in free and room_path not in free
    assert (await client.get(room_path)).status == 200
    assert (await client.get(f"{index}/premises/{foreign.id}")).status == 404

    lease_path = f"{index}/leases/{lease.id}"
    rejected = await client.post(lease_path, data={"premises_id": str(foreign.id),
                                 "rent_amount": "1500", "payment_day": "5"}, allow_redirects=False)
    assert rejected.status == 404
    for site, contour in (("Краснодар", "room-1"), ("Вторая площадка", "")):
        saved = await client.post(room_path, data={
            "label": room.label, "litera": "К6", "site": site,
            "readiness": "notready", "map_contour_id": contour,
        }, allow_redirects=False)
        assert saved.status == 303
        current = await session.get(Premises, room.id, populate_existing=True)
        assert (await session.get(PropertySite, current.site_id)).name == site
        assert current.map_contour_id == (contour or None)
        assert current.readiness == "notready" and current.is_occupied
    current_lease = await session.get(Lease, lease.id, populate_existing=True)
    assert (current_lease.premises_id, current_lease.rent_amount) == (room.id, Decimal("1500"))


async def test_cabinet_electricity_receipt_expense_correction_and_reset(operator_cabinet):
    client, session, owner_id, _ = operator_cabinet
    period = date(2025, 2, 1)
    room = await directory_service.create_premises(session, landlord_id=owner_id, label="Склад")
    tenant = await directory_service.create_tenant(session, landlord_id=owner_id, name="Арендатор",
                                                  type=OrgType.ooo, inn="1000000002")
    await session.flush()
    lease = await directory_service.create_lease(
        session, tenant_id=tenant.id, premises_id=room.id, contract_no="Электричество",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("1000"),
    )
    await session.commit()

    path = f"/app/finance/contracts/{lease.id}"
    html = await (await client.get(f"{path}?month=2025-02")).text()
    forms = re.findall(r"<form\b.*?</form>", html, re.DOTALL)
    form = next(item for item in forms if 'value="electricity"' in item)
    key = re.search(r'name="submission" value="([^"]+)"', form)[1]
    paid = await client.post(path, data={"operation": "electricity", "month": "2025-02",
                                         "amount": "40", "submission": key}, allow_redirects=False)
    assert paid.status == 303
    electric = await session.scalar(select(Charge).where(Charge.lease_id == lease.id, Charge.type == ChargeType.electricity))
    assert (electric.period, electric.paid_amount, electric.amount) == (period, Decimal("40"), Decimal("40"))

    finance_url = "/app/finance?month=2025-02"
    finance_html = await (await client.get(finance_url)).text()
    receipt_key = submission_key(finance_html, "/app/finance/receipt")
    receipt = await client.post("/app/finance/receipt",
                                data={"month": "2025-02", "amount": "25", "submission": receipt_key},
                                allow_redirects=False)
    assert receipt.status == 303
    receipt_query = select(StandaloneReceipt).where(StandaloneReceipt.landlord_id == owner_id)
    assert (await session.scalar(receipt_query)).amount == Decimal("25")

    expense_key = submission_key(finance_html, "/app/finance/expense")
    expense = await client.post("/app/finance/expense",
                                data={"month": "2025-02", "amount": "7", "category": "other", "submission": expense_key},
                                allow_redirects=False)
    assert expense.status == 303
    record = await session.scalar(select(Expense).where(Expense.landlord_id == owner_id))
    correction_path = f"/app/finance/correct/expense/{record.id}"
    correction_html = await (await client.get(correction_path)).text()
    assert "02.2025" in correction_html
    correction = await client.post(correction_path, data={"previous": "7", "amount": "5", "reason": "Сверка"},
                                   allow_redirects=False)
    assert correction.status == 303 and correction.headers["Location"] == "/app/finance?month=2025-02"
    adjustment = await session.scalar(select(Adjustment).where(Adjustment.landlord_id == owner_id))
    assert adjustment.entity_id == record.id and adjustment.reason == "Сверка"
    assert record.amount == Decimal("5")

    settings_html = await (await client.get("/app/settings")).text()
    reset_key = re.search(r'name="submission" value="([^"]+)"', settings_html)[1]
    data = {"confirmation": "СБРОС", "scope": "month", "month": "2025-02", "submission": reset_key}
    reset_path = "/app/settings/reset"
    rejected = await client.post(reset_path, data={**data, "confirmation": "нет"}, allow_redirects=False)
    assert rejected.status == 422 and await session.scalar(receipt_query) is not None
    reset = await client.post(reset_path, data=data, allow_redirects=False)
    assert reset.status == 303 and await session.scalar(receipt_query) is None
    assert electric.paid_amount == 0 and record.amount == Decimal("5")
    assert (await client.post(reset_path, data=data, allow_redirects=False)).status == 422


async def test_cabinet_task_history_and_read_reminders_are_scoped(operator_cabinet):
    client, session, owner_id, other_id = operator_cabinet
    created = await client.post("/app/tasks", data={"title": "Сделать сверку", "priority": "high"},
                                allow_redirects=False)
    assert created.status == 303
    task = await session.scalar(select(Task).where(Task.landlord_id == owner_id))
    legacy = Task(landlord_id=owner_id, title="Старая задача", status=TaskStatus.done,
                  updated_at=datetime(2025, 1, 12, 12, tzinfo=timezone.utc))
    session.add(legacy)
    own = await notification_service.enqueue(session, landlord_id=owner_id, channel=NotifChannel.telegram,
                                             type="task_reminder", subject="Наше напоминание",
                                             related_task_id=task.id)
    foreign = await notification_service.enqueue(session, landlord_id=other_id, channel=NotifChannel.telegram,
                                                 type="task_reminder", subject="Чужое напоминание")
    await session.commit()

    inbox = "/app/tasks/inbox"
    html = await (await client.get(inbox)).text()
    assert "Наше напоминание" in html and "Чужое напоминание" not in html
    assert (await client.post(f"{inbox}/{foreign.id}", allow_redirects=False)).status == 404
    read = await client.post(f"{inbox}/{own.id}", allow_redirects=False)
    assert read.status == 303 and read.headers["Location"] == f"/app/tasks/{task.id}"
    assert (await client.post(inbox, allow_redirects=False)).status == 303
    assert own.status == NotifStatus.sent and foreign.status == NotifStatus.queued

    action = f"/app/tasks/{task.id}/action"
    assert (await client.post(action, data={"action": "done"}, allow_redirects=False)).status == 303
    finished_at = task.completed_at
    assert finished_at is not None
    assert (await client.post(action, data={"action": "done"}, allow_redirects=False)).status == 303
    assert task.completed_at == finished_at
    history = await (await client.get("/app/tasks?view=done")).text()
    assert "Сделать сверку" in history and "Старая задача" in history
    assert "12.01.2025" in history and finished_at.strftime("%d.%m.%Y") in history


@pytest.mark.parametrize("kind,model", [("receipt", StandaloneReceipt), ("expense", Expense)])
async def test_manual_finance_form_is_idempotent(operator_cabinet, monkeypatch, kind, model):
    client, session, owner_id, _ = operator_cabinet
    monkeypatch.setattr(server, "async_session_factory",
                        async_sessionmaker(session.bind, expire_on_commit=False, autoflush=False))
    page_url = "/app/finance?month=2025-02"
    path = f"/app/finance/{kind}"
    html = await (await client.get(page_url)).text()
    other_path = "/app/finance/expense" if kind == "receipt" else "/app/finance/receipt"
    data = {"month": "2025-02", "amount": "25", "category": "other"}
    async def post(form):
        return await client.post(path, data=form, allow_redirects=False)

    assert (await post({**data, "submission": submission_key(html, other_path)})).status == 422

    original = {**data, "submission": submission_key(html, path)}
    if session.get_bind().dialect.name == "postgresql":
        first, repeat = await asyncio.gather(post(original), post(original))
        assert sorted((first.status, repeat.status)) == [303, 422]
    else:
        assert (await post(original)).status == 303
        assert (await post(original)).status == 422

    new_html = await (await client.get(page_url)).text()
    assert (await post({**data, "submission": submission_key(new_html, path)})).status == 303
    amounts = (await session.scalars(select(model.amount).where(model.landlord_id == owner_id))).all()
    assert amounts == [Decimal("25"), Decimal("25")]


async def test_finance_form_can_retry_after_failed_commit(operator_cabinet, monkeypatch):
    client, session, owner_id, _ = operator_cabinet
    path = "/app/finance/expense"
    html = await (await client.get("/app/finance?month=2025-02")).text()
    submissions = async_sessionmaker(session.bind, expire_on_commit=False, autoflush=False)

    @asynccontextmanager
    async def fail_commit():
        async with submissions() as db:
            async def fail():
                await db.flush()
                raise RuntimeError("искусственный сбой до COMMIT")
            db.commit = fail
            yield db

    data = {"month": "2025-02", "amount": "25", "category": "other", "submission": submission_key(html, path)}
    monkeypatch.setattr(server, "async_session_factory", fail_commit)
    assert (await client.post(path, data=data, allow_redirects=False)).status == 500
    monkeypatch.setattr(server, "async_session_factory", submissions)
    assert (await client.post(path, data=data, allow_redirects=False)).status == 303
    assert (await client.post(path, data=data, allow_redirects=False)).status == 422
    amounts = (await session.scalars(select(Expense.amount).where(Expense.landlord_id == owner_id))).all()
    assert amounts == [Decimal("25")]


async def test_cabinet_reconciles_income_and_preserves_other_month_on_reset(operator_cabinet):
    from app.services import billing_service, payment_service, report_service

    client, db, owner_id, _ = operator_cabinet
    january, february, march = (date(2025, month, 1) for month in (1, 2, 3))
    charges = []
    for i, litera in enumerate(("Н1", "Н2"), 1):
        room = await directory_service.create_premises(db, landlord_id=owner_id, label="Склад", litera=litera)
        tenant = await directory_service.create_tenant(db, landlord_id=owner_id, name=f"Арендатор {i}",
                                                      type=OrgType.ooo, inn=f"500000000{i}")
        await db.flush()
        lease = await directory_service.create_lease(
            db, tenant_id=tenant.id, premises_id=room.id, contract_no=f"Отчёт-{i}",
            contract_date=january, rent_amount=Decimal("100"),
        )
        await db.flush()
        january_rent = await billing_service.create_rent_charge(db, lease, january)
        february_rent = await billing_service.create_rent_charge(db, lease, february)
        await db.flush()
        charges.append((lease, january_rent, february_rent))
    payments = []
    for (lease, _, _), chosen_month, amount in zip(charges, (february, march), ("250", "230")):
        payment = await payment_service.register_payment(db, lease.id, Decimal(amount), payment_date=march)
        payment.period = chosen_month
        await db.flush()
        await payment_service.confirm_payment(db, payment, None, march)
        payments.append(payment)
    db.add(StandaloneReceipt(landlord_id=owner_id, period=february, amount=Decimal("60"), payment_date=march))
    await db.commit()

    html = await (await client.get("/app/finance?month=2025-02")).text()
    assert "лит. Н1 · Склад" in html and "лит. Н2 · Склад" in html
    assert "<dt>По начислениям</dt><dd>200.00 ₽</dd>" in html
    assert "<dt>Без договора</dt><dd>60.00 ₽</dd>" in html
    assert "<dt>Нераспределённые</dt><dd>50.00 ₽</dd>" in html
    assert "Поступления<strong>310.00 ₽" in html

    settings_html = await (await client.get("/app/settings")).text()
    key = submission_key(settings_html, "/app/settings/reset")
    response = await client.post("/app/settings/reset", allow_redirects=False, data={
        "scope": "month", "month": "2025-02", "confirmation": "СБРОС", "submission": key,
    })
    assert response.status == 303
    assert [payment.amount for payment in payments] == [Decimal("100"), Decimal("130")]
    for payment, (_, january_charge, february_charge) in zip(payments, charges):
        allocations = (await db.scalars(select(PaymentAllocation).where(PaymentAllocation.payment_id == payment.id))).all()
        assert [(part.charge_id, part.amount) for part in allocations] == [(january_charge.id, Decimal("100"))]
        assert january_charge.paid_amount == 100 and february_charge.paid_amount == 0
    assert (await report_service.monthly_summary(db, owner_id, january))["income"] == 200
    assert (await report_service.monthly_summary(db, owner_id, february))["income"] == 0
    assert (await report_service.monthly_summary(db, owner_id, march))["unallocated_income"] == 30


async def test_monthly_missing_readings_reminder_is_visible_once(operator_cabinet):
    from app.scheduler.jobs import generate_period_charges

    client, db, owner_id, _ = operator_cabinet
    period = date(2025, 2, 1)
    room = await directory_service.create_premises(db, landlord_id=owner_id, label="Склад")
    tenant = await directory_service.create_tenant(db, landlord_id=owner_id, name="Арендатор",
                                                  type=OrgType.ooo, inn="7000000001")
    await db.flush()
    await directory_service.create_meter(db, premises_id=room.id, label="Счётчик")
    await directory_service.create_lease(db, tenant_id=tenant.id, premises_id=room.id, contract_no="Замер",
                                         contract_date=date(2025, 1, 1), rent_amount=Decimal("100"))
    await db.commit()

    await generate_period_charges(db, period)
    await db.commit()
    notice_query = select(Notification).where(Notification.landlord_id == owner_id,
                                              Notification.type == notification_service.MISSING_READINGS_TYPE)
    notice = (await db.scalars(notice_query)).one()
    inbox = "/app/tasks/inbox"
    html = await (await client.get(inbox)).text()
    assert "Нет показаний счётчика" in html and "02.2025" in html
    response = await client.post(f"{inbox}/{notice.id}", allow_redirects=False)
    assert response.status == 303 and response.headers["Location"] == "/app/finance?month=2025-02"

    await generate_period_charges(db, period)
    await db.commit()
    assert (await db.scalars(notice_query)).one().status == NotifStatus.sent
    assert "Нет показаний счётчика" not in await (await client.get(inbox)).text()
