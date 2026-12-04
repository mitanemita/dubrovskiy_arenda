"""Проверка рабочих маршрутов кабинета на временной базе."""
from contextlib import asynccontextmanager
from datetime import date, timedelta
from decimal import Decimal
import json
import os
import re

from multidict import MultiDict

import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.enums import ExpenseCategory, OrgType
from app.db.models import Adjustment, Charge, Expense, Landlord, Payment, Task
from app.services import directory_service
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
        assert data["litera_summaries"]["К9"]["inventory_area"] == "57"
        assert data["litera_summaries"]["К9"]["rate"] == "0"
        litera_response = await client.get("/app/map/litera?litera=К3", headers=headers)
        assert litera_response.status == 200
        litera_page = await litera_response.text()
        k9_row = re.search(r'<tr>(?:(?!</tr>).)*>К9</td>(.*?)</tr>', litera_page).group(1)
        assert "Новый ремонт" in k9_row and "0 ₽/м²" in k9_row
        assert "№1 · 1 этаж · 57 м² (по чертежу) (без записи БД)" in k9_row
        k3_row = re.search(r'<tr>(?:(?!</tr>).)*>К3</td>(.*?)</tr>', litera_page).group(1)
        assert "700,00 ₽/м²" in k3_row and "Склад (без контура)" in k3_row
        assert 'name="asking_rate" inputmode="decimal" maxlength="13" value="" placeholder="700.00"' in litera_page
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


async def test_technical_catalogue_initializes_once_and_preserves_existing_rooms(web_session, monkeypatch):
    from app.db.models import MapSpace, Premises
    from app.services import settings_service, technical_seed

    db = web_session
    monkeypatch.delenv("KARTA_TECHNICAL_BINDINGS", raising=False)
    owner = Landlord(name="Карта", inn="2234567890", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    matched = await directory_service.create_premises(
        db, landlord_id=owner.id, label="К1.2", litera="К1", area=Decimal("444.00"),
    )
    ambiguous = await directory_service.create_premises(
        db, landlord_id=owner.id, label="Склад без номера", litera="К3",
    )
    await db.flush()
    for room in (matched, ambiguous):
        await directory_service.update_premises_field(db, room.id, "site", "Краснодар")
    matched.asking_rate = Decimal("700")
    matched.readiness = "ready"
    await db.commit()

    report = await technical_seed.import_once(db, owner.id)
    await db.commit()
    assert report["matched"] == 1
    assert "room-68" in report["deferred"]
    assert matched.map_contour_id == "room-61"
    assert matched.area == Decimal("444") and matched.asking_rate == Decimal("700")
    assert matched.readiness == "ready" and ambiguous.map_contour_id is None

    entries = technical_seed.catalogue()
    assert len(entries) == 144
    _, drawn, _ = server.karta_service._technical_template()
    assert set(drawn) == set(entries)
    assert sum(room.get("drawingArea") is not None for room in drawn.values()) == 131
    assert sum(bool(room.get("drawingEstimated")) for room in drawn.values()) == 7
    rooms = list(await db.scalars(select(Premises).where(Premises.landlord_id == owner.id)))
    assert len(rooms) == report["created"] + 2
    assert any(room.map_details.get("estimated_area") and room.area is None
               for room in rooms if room.map_details)
    assert any(room.map_contour_id and room.readiness == "tech" for room in rooms)

    await settings_service.set_setting(db, owner.id, "technical_map_literas_v1", '{"room-67":"Новая","room-68":null}')
    await db.commit()
    await server.karta_service.initialize_map_registry(db, owner.id)
    data = await server.karta_service.technical_map_data(db, owner.id)
    assert data["overrides"]["room-67"] == "Новая" and data["overrides"]["room-68"] is None
    await server.karta_service.update_technical_literas(db, owner.id, ["room-61"], "К9")
    space = await db.get(MapSpace, (owner.id, "room-61"))
    assert space.litera_key == "К9"
    original = space.drawing
    new_shape = {**original["shape"], "center": [123, 456]}
    space.drawing = {**original, "shape": new_shape}
    await db.commit()
    data = await server.karta_service.technical_map_data(db, owner.id)
    assert next(row for row in data["geometry"] if row["id"] == "room-61")["shape"]["center"] == [123, 456]
    assert matched.litera == "К9"
    matched.litera = "К1"
    await db.commit()
    data = await server.karta_service.technical_map_data(db, owner.id)
    assert next(row for row in data["rooms"] if row["id"] == matched.id)["litera"] == "К9"
    await server.karta_service.update_technical_literas(db, owner.id, ["room-61"], None)
    await db.commit()
    data = await server.karta_service.technical_map_data(db, owner.id)
    assert data["overrides"]["room-61"] is None and matched.litera is None
    assert next(row for row in data["rooms"] if row["id"] == matched.id)["litera"] is None
    await directory_service.update_premises_field(db, matched.id, "litera", "К9")
    await db.commit()
    assert space.litera_key == "К9"
    matched.area = Decimal("123.45")
    await db.commit()
    await server.karta_service.initialize_map_registry(db, owner.id)
    assert (await db.get(MapSpace, (owner.id, "room-61"))).drawing["shape"]["center"] == [123, 456]
    assert await technical_seed.import_once(db, owner.id) is None
    rendered = (await server.karta_service.render_technical_html(db, owner.id)).decode()
    assert '"contour_id": "room-61", "litera": "К9"' in rendered
    assert '"area": "123.45"' in rendered
    await db.commit()

    fresh = Landlord(name="Пустая база", inn="3234567890", type=OrgType.ooo)
    db.add(fresh)
    await db.flush()
    report = await technical_seed.import_once(db, fresh.id)
    await db.commit()
    assert report == {"created": 144, "matched": 0, "deferred": []}
    data = await server.karta_service.technical_map_data(db, fresh.id)
    assert all(room["area"] is None for room in data["rooms"])


async def test_repair_legacy_map_bindings_checks_all_literas(web_session):
    from collections import Counter

    from app.db.models import PropertySite
    from app.services import technical_seed

    db = web_session
    owner = Landlord(name="Старая база", inn="7234567890", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    site = PropertySite(landlord_id=owner.id, name="Краснодар", template_key="krasnodar")
    other_site = PropertySite(landlord_id=owner.id, name="Другая площадка")
    db.add_all([site, other_site])
    await db.flush()

    catalogue = technical_seed.catalogue()
    counts = Counter(entry["litera"] for entry in catalogue.values())
    singles = {}
    for contour, entry in catalogue.items():
        litera = entry["litera"]
        if litera and counts[litera] == 1:
            singles[contour] = await directory_service.create_premises(
                db, landlord_id=owner.id, label=f"Краснодар {litera}", litera=litera, area=Decimal("248.50"),
            )
    a = singles["room-126"]
    a.area, a.asking_rate = Decimal("284.60"), Decimal("400.00")
    i5 = singles["room-112"]
    i5.area = Decimal("16.70")
    aggregate, numbered, duplicate, duplicate2, foreign = [
        await directory_service.create_premises(db, landlord_id=owner.id, label=label, litera=litera)
        for label, litera in [
            ("Краснодар И8", "И8"), ("Краснодар, К3 №2", "К3"),
            ("Краснодар Л.2", "Л"), ("Краснодар, Л №2", "Л"), ("Краснодар А", "А"),
        ]
    ]
    foreign.site_id = other_site.id
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Арендатор А", type=OrgType.ooo, inn="7254567890",
    )
    await db.flush()
    lease = await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=a.id, contract_no="А-1",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("120000"),
    )
    await technical_seed.import_once(db, owner.id)
    await server.karta_service.initialize_map_registry(db, owner.id)

    report = await technical_seed.repair_bindings_once(db, owner.id)
    await db.commit()
    assert report["matched"] == len(singles) + 1
    assert all(room.map_contour_id == contour for contour, room in singles.items())
    assert numbered.map_contour_id == "room-68"
    assert {row["id"] for row in report["unmatched"]} == {aggregate.id, duplicate.id, duplicate2.id}
    assert all(room.map_contour_id is None for room in (aggregate, duplicate, duplicate2, foreign))
    data = await server.karta_service.technical_map_data(db, owner.id)
    by_contour = {row["contour_id"]: row for row in data["rooms"]}
    assert by_contour["room-112"]["area"] == "16.70"
    a_data = by_contour["room-126"]
    assert a_data["area"] == "284.60" and a_data["tenants"] == "Арендатор А"
    assert a_data["rent_fact"] == "120000.00" and a_data["fact_rate"] == "421.64" and a_data["rate"] == "400.00"
    assert lease.premises_id == a.id
    await server.karta_service.update_litera_parameters(db, owner.id, "А", {"total_area": "300"})
    await db.commit()
    data = await server.karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["А"]["area"] == "284.60"

    # Older linked records can lack a litera even when the map registry has one.
    a.litera = None
    await db.commit()
    data = await server.karta_service.technical_map_data(db, owner.id)
    a_data = next(row for row in data["rooms"] if row["id"] == a.id)
    assert a_data["litera"] == "А"
    assert data["litera_summaries"]["А"]["tenants"] == "Арендатор А"

    a.area = None
    await server.karta_service.update_litera_parameters(db, owner.id, "А", {"total_area": "284.60"})
    await db.commit()
    data = await server.karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["А"]["fact_rate"] == "421.64"

    a.map_contour_id = None
    await db.commit()
    assert await technical_seed.repair_bindings_once(db, owner.id) is None
    assert a.map_contour_id is None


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
        "area": "132.85", "known_area": None, "area_uses_drawing": True, "tenants": tenant.name,
        "rent_fact": "3000.00", "fact_rate": "29.93", "fact_rate_partial": False, "fact_rate_uses_drawing": False,
        "fact_rate_area": "100.25", "rent_per_total_area": "22.58",
        "rate": "200.00", "rate_varies": False, "rate_partial": True,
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
    assert data["litera_summaries"]["К1"]["fact_rate"] == "35.60"
    assert not data["litera_summaries"]["К1"]["fact_rate_partial"]
    assert data["litera_summaries"]["К1"]["fact_rate_uses_drawing"]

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
        "area": "160.00", "known_area": None, "area_uses_drawing": False, "tenants": tenant.name,
        "inventory_area": "132.85", "inventory_area_uses_drawing": True,
        "rent_fact": "4800.00", "fact_rate": "30.00", "fact_rate_partial": False, "fact_rate_uses_drawing": False,
        "rate": "250.00", "rate_varies": False, "rate_partial": False,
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
    assert data["litera_summaries"]["К1"]["area"] == "132.85"
    assert data["litera_summaries"]["К1"]["legacy_area"] == "115.00"
    aggregate.area = Decimal("160.00")
    await karta_service.update_litera_parameters(db, owner.id, "К1", {"total_area": "200"})
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К1"]["area"] == "200"
    assert data["litera_summaries"]["К1"]["fact_rate"] == "30.00"
    aggregate.area = Decimal("115.00")
    await karta_service.update_litera_parameters(db, owner.id, "К1", {"total_area": "200", "asking_rate": "310"})
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["К1"]["area"] == "200"
    assert data["litera_summaries"]["К1"]["fact_rate"] == "41.74"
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


async def test_moving_a_room_recalculates_both_literas_and_uses_drawing_area_if_needed(web_session):
    from app.db.models import Premises
    from app.services import karta_service

    db = web_session
    owner = Landlord(name="Расчёт карты", inn="9234567890", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Арендатор", type=OrgType.ooo, inn="9254567890",
    )
    moved = Premises(landlord_id=owner.id, label="И4 №1", litera="И4", map_contour_id="room-113",
                     asking_rate=Decimal("250"))
    other = Premises(landlord_id=owner.id, label="И5 №1", litera="И5", map_contour_id="room-112",
                     area=Decimal("16.70"), asking_rate=Decimal("650"))
    db.add_all([moved, other])
    await db.flush()
    for room, rent in [(moved, "3000"), (other, "16700")]:
        await directory_service.create_lease(
            db, tenant_id=tenant.id, premises_id=room.id, contract_no=room.label,
            contract_date=date(2025, 1, 1), rent_amount=Decimal(rent),
        )
    await karta_service.initialize_map_registry(db, owner.id)
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["И4"]["area"] == "72.8"
    assert data["litera_summaries"]["И4"]["fact_rate"] == "135.14"
    assert data["litera_summaries"]["И5"]["fact_rate"] == "1000.00"

    await karta_service.update_technical_literas(db, owner.id, ["room-113"], "И5")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    old = data["litera_summaries"]["И4"]
    new = data["litera_summaries"]["И5"]
    assert old["area"] == "50.6" and old["fact_rate"] is None
    assert new["area"] == "38.90" and new["fact_rate"] == "506.43"
    assert new["area_uses_drawing"] and new["fact_rate_uses_drawing"] and new["rate_varies"]
    assert moved.area is None

    moved.area = Decimal("25.00")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    new = data["litera_summaries"]["И5"]
    assert new["area"] == "41.70" and new["fact_rate"] == "472.42"
    assert not new["area_uses_drawing"] and not new["fact_rate_uses_drawing"]


async def test_expanded_litera_uses_current_contours_instead_of_legacy_contract_area(web_session):
    from app.db.models import Premises
    from app.services import karta_service, technical_seed

    db = web_session
    owner = Landlord(name="Расширенная литера", inn="9254567891", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Арендатор", type=OrgType.ooo, inn="9254567892",
    )
    legacy = Premises(landlord_id=owner.id, label="Краснодар И5", litera="И5",
                      area=Decimal("16.70"), asking_rate=Decimal("800"))
    db.add(legacy)
    await db.flush()
    await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=legacy.id, contract_no="И5",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("30000"),
    )
    await karta_service.update_litera_parameters(db, owner.id, "И5", {"total_area": "16.70"})
    await karta_service.update_technical_literas(db, owner.id, ["room-113", "room-114"], "И5")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    summary = data["litera_summaries"]["И5"]
    assert summary["area"] == "89.5" and summary["area_uses_drawing"]
    assert summary["legacy_area"] == summary["fact_rate_area"] == "16.70"
    assert summary["fact_rate"] == "1796.41" and summary["rent_per_total_area"] == "335.20"
    assert Decimal(summary["rate"]) == Decimal("800") and summary["rate_partial"]
    assert legacy.map_contour_id is None and legacy.area == Decimal("16.70")

    report = await technical_seed.repair_bindings_once(db, owner.id)
    assert {"id": legacy.id, "litera": "И5"} in report["unmatched"]
    await db.flush()
    assert await technical_seed.repair_expanded_bindings_once(db, owner.id) == 1
    await db.commit()
    assert legacy.map_contour_id == "room-112"
    data = await karta_service.technical_map_data(db, owner.id)
    summary = data["litera_summaries"]["И5"]
    assert summary["area"] == "89.50"
    assert "legacy_area" not in summary and summary["rent_per_total_area"] == "335.20"
    assert any(row["contour_id"] == "room-112" and row["tenants"] == tenant.name for row in data["rooms"])
    assert await technical_seed.repair_expanded_bindings_once(db, owner.id) is None

    await karta_service.update_technical_literas(db, owner.id, ["room-113", "room-114"], "И4")
    await db.commit()
    data = await karta_service.technical_map_data(db, owner.id)
    assert data["litera_summaries"]["И5"]["area"] == "16.70"
    assert "rent_per_total_area" not in data["litera_summaries"]["И5"]
    assert data["litera_summaries"]["И4"]["area"] == "72.8"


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
    assert [row["контур"] for row in before["отличия_от_чертежа_для_проверки"]] == ["room-113", "room-114"]
    assert before["привязать_контур_к_записи"]["room-112"] == 26
    rooms[1].area = Decimal("22.20")
    assert "room-112" not in build_report(spaces, rooms, sites, {})["привязать_контур_к_записи"]
    rooms[1].area = Decimal("16.70")

    report = build_report(spaces, rooms, sites, changes)
    assert report["привязать_контур_к_записи"] == {"room-112": 26, "room-126": 29, "room-68": 27}
    assert report["записи_без_однозначного_контура"] == [
        {"запись": 25, "литера": "И4", "площадь": "72.80", "контуры_литеры": ["room-113", "room-114"]},
    ]
    assert spaces[1].litera_key == "И5" and rooms[1].map_contour_id is None
