"""Проверка рабочих маршрутов кабинета на временной базе."""
import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import json
import re

from multidict import MultiDict

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.enums import ExpenseCategory, LeaseStatus, OrgType
from app.db.models import Adjustment, Charge, Expense, Landlord, Lease, Payment, PaymentAllocation, Premises, StandaloneReceipt, Task, WebAccessKey
from app.scheduler import jobs
from app.services import billing_service, directory_service
from app.web import server
from app.web.auth import Auth, COOKIE
from app.web.keys import consume_key, digest_key, issue_key, key_owner, record_messages


@pytest_asyncio.fixture
async def web_session(postgres_engine, migrate):
    await migrate("upgrade", "head")
    sessions = async_sessionmaker(postgres_engine, expire_on_commit=False, autoflush=False)
    async with sessions() as session:
        yield session


async def current_revision(client, path, headers=None):
    html = await (await client.get(path, headers=headers)).text()
    return re.search(r'name="revision" value="([^"]*)"', html)[1]


async def test_key_expiration_and_reissue(web_session):
    db = web_session
    employee_id = 770001
    stale_key = digest_key(await issue_key(db, employee_id))
    assert await key_owner(db, stale_key) == employee_id

    for deadline in (None, datetime.now(UTC) - timedelta(seconds=1)):
        await db.execute(update(WebAccessKey).where(WebAccessKey.employee_id == employee_id)
                         .values(expires_at=deadline))
        assert await key_owner(db, stale_key) is None
        assert await consume_key(db, employee_id, stale_key) is None

    fresh_key = digest_key(await issue_key(db, employee_id))
    assert await key_owner(db, stale_key) is None
    assert await consume_key(db, employee_id, fresh_key) is not None
    assert await consume_key(db, employee_id, fresh_key) is None
    await db.commit()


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
        assert await auth.user(session, credential) == 123 and await auth.user(session, second_credential) == 456

        new_key = await issue_key(session, 123)
        await session.commit()
        assert await auth.user(session, credential) == 123
        again = await client.post("/app/login", headers=headers, data={"access_key": new_key}, allow_redirects=False)
        assert await auth.user(session, credential) is None and await auth.user(session, second_credential) == 456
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
        assert (await client.post("/app/settings", headers=headers, data={})).status == 403
        assert (await client.post("/app/directory/landlord/new", headers=headers, data={})).status == 403

        tasks = [Task(landlord_id=owner_id, title=title, due_date=date(2027, 1, 25)) for title in ("Одна", "Две")]
        session.add_all(tasks)
        await session.commit()
        task_list = await client.get("/app/tasks", headers=headers)
        assert 'id="task-workspace"' in await task_list.text()
        changed = await client.post(f"/app/tasks/{tasks[0].id}", headers=headers, allow_redirects=False,
                                    data={"revision": await current_revision(client, f"/app/tasks/{tasks[0].id}", headers), "title": "Одна", "priority": "high", "due_date": "2027-01-25"})
        assert changed.status == 303 and tasks[0].due_date == date(2027, 1, 25)
        assert tasks[0].priority.value == "high"
        task_list = await client.get("/app/tasks", headers=headers)
        assert 'data-priority="high"' in await task_list.text()
        cleared_due = await client.post(f"/app/tasks/{tasks[0].id}", headers=headers, allow_redirects=False,
                                        data={"revision": await current_revision(client, f"/app/tasks/{tasks[0].id}", headers), "title": "Одна", "priority": "high", "due_date": ""})
        assert cleared_due.status == 303 and tasks[0].due_date is None
        stale = await client.post("/app/tasks/complete", headers=headers, data={"task": str(tasks[0].id)})
        assert stale.status == 409
        selected = MultiDict([("task", f"{task.id}:" + await current_revision(client, f"/app/tasks/{task.id}", headers))
                              for task in tasks])
        completed = await client.post("/app/tasks/complete", headers=headers,
                                      data=selected,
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

        ending = date(2026, 12, 1)
        monkeypatch.setattr(server.directory_forms, "today", lambda: ending - timedelta(days=30))
        contract_path = f"/app/directory/leases/{lease_id}"
        edited_lease = await client.post(contract_path, headers=headers, allow_redirects=False, data={
            "revision": await current_revision(client, contract_path, headers),
            "premises_id": str(premises_id), "rent_amount": "1000", "payment_day": "5", "lease_months": "23",
        })
        assert edited_lease.status == 303 and lease.end_date == ending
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
                                    data={"revision": await current_revision(client, contract_path, headers), "confirmation": "УДАЛИТЬ", "action": "delete"}, allow_redirects=False)
        assert deleted.status == 422
        assert "Договор с начислениями или оплатами" in await deleted.text()
        assert (await client.get(contract_path, headers=headers, allow_redirects=False)).status == 200


async def test_lease_term_and_dashboard_warning(web_session, monkeypatch):
    db = web_session
    owner = Landlord(name="Сроки договоров", inn="2026022801", type=OrgType.ooo)
    other = Landlord(name="Другая база сроков", inn="2026022802", type=OrgType.ooo)
    db.add_all([owner, other])
    await db.flush()
    room = await directory_service.create_premises(db, landlord_id=owner.id, label="Склад сроков")
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Аренда <склад>", type=OrgType.ooo, inn="2026022803",
    )
    other_room = await directory_service.create_premises(db, landlord_id=other.id, label="Другой склад")
    other_tenant = await directory_service.create_tenant(
        db, landlord_id=other.id, name="Другой арендатор", type=OrgType.ooo, inn="2026022804",
    )
    await db.flush()
    await directory_service.create_lease(
        db, tenant_id=other_tenant.id, premises_id=other_room.id, contract_no="Чужой договор",
        contract_date=date(2025, 4, 30), end_date=date(2026, 3, 31), rent_amount=Decimal(1000),
    )
    owner_id = owner.id
    await db.commit()

    @asynccontextmanager
    async def factory():
        yield db

    async def allow(_):
        return True

    async def landlord_id(_, __):
        return owner_id

    async def operator_id(_, __):
        return None

    current_day = date(2026, 2, 27)
    monkeypatch.setattr(server, "async_session_factory", factory)
    monkeypatch.setattr(server.finance_forms, "today", lambda: current_day)
    monkeypatch.setattr(server.directory_forms, "today", lambda: current_day)
    app = web.Application()
    auth = Auth()
    server.mount(app, auth, "http://localhost", is_allowed=allow, landlord_id=landlord_id,
                 operator_id=operator_id, is_admin=operator_id)
    headers = {"Origin": "http://localhost", "Cookie": f"{COOKIE}={await auth.open_session(db, 123)}"}
    fields = {"premises_id": str(room.id), "rent_amount": "1000", "payment_day": "5"}
    new_url = "/app/directory/leases/new"

    async with TestClient(TestServer(app)) as client:
        async def post(path, data):
            if path.startswith("/app/directory/") and not path.endswith("/new"):
                data = {**data, "revision": await current_revision(client, path, headers)}
            return await client.post(path, headers=headers, data=data, allow_redirects=False)

        async def dashboard():
            return await (await client.get("/app/", headers=headers)).text()

        form = await (await client.get(new_url, headers=headers)).text()
        assert 'max="120" value="11"' in form
        assert 'data-lease-step="-1"' in form and 'data-lease-step="1"' in form
        assert 'name="end_date"' not in form and "<output" in form
        for number, start, extra, expected in (
            ("Стандарт", "2025-04-30", {}, date(2026, 3, 30)),
            ("Другой срок", "2025-12-31", {"lease_months": "3"}, date(2026, 3, 31)),
            ("Дальний срок", "2026-02-27", {"lease_months": "11", "end_date": "2026-04-01"}, date(2027, 1, 27)),
        ):
            result = await post(new_url, {**fields, **extra, "tenant_id": str(tenant.id),
                                          "contract_no": number, "contract_date": start})
            assert result.status == 303
            lease = await db.scalar(select(Lease).where(Lease.tenant_id == tenant.id, Lease.contract_no == number))
            assert lease.end_date == expected

        assert 'class="panel lease-expiry"' in await dashboard()
        current_day = date(2026, 2, 28)
        body = await dashboard()
        assert body.index('class="panel lease-expiry lease-expiry--soon"') < body.index('class="metric"')
        assert "Стандарт" in body and "Другой срок" in body and "Аренда &lt;склад&gt;" in body
        assert "Дальний срок" not in body and "Чужой договор" not in body
        current_day = date(2026, 3, 31)
        body = await dashboard()
        assert "Стандарт" not in body and "истекает сегодня" in body
        current_day = date(2026, 4, 2)
        assert 'class="panel lease-expiry"' in await dashboard()

        # A saved date outside the month selector's options survives an unrelated edit.
        lease.end_date = date(2027, 1, 28)
        await db.commit()
        path = f"/app/directory/leases/{lease.id}"
        form = await (await client.get(path, headers=headers)).text()
        assert 'name="end_date"' not in form and "28.01.2027" in form
        assert (await post(path, {**fields, "lease_months": ""})).status == 303
        assert lease.end_date == date(2027, 1, 28)
        assert (await post(path, {**fields, "lease_months": "0"})).status == 422
        assert (await post(path, {**fields, "lease_months": "3"})).status == 303
        assert lease.end_date == date(2026, 5, 27)


@pytest.mark.parametrize("other_active", [False, True])
async def test_move_out_preserves_partial_payment_and_blocks_deletion(web_session, monkeypatch, other_active):
    db = web_session
    period = date(2025, 1, 1)
    ending = date(2025, 2, 1)
    current_day = ending
    owner = Landlord(name="Проверка выезда", inn="3123123123", type=OrgType.ooo)
    db.add(owner)
    await db.flush()
    room = await directory_service.create_premises(db, landlord_id=owner.id, label="Помещение выезда")
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner.id, name="Арендатор", type=OrgType.ooo, inn="3213213210",
    )
    await db.flush()
    owner_id, premises_id, tenant_id = owner.id, room.id, tenant.id
    key = await issue_key(db, 123)
    await db.commit()

    @asynccontextmanager
    async def factory():
        yield db

    async def allow(_):
        return True

    async def landlord_id(_, __):
        return owner_id

    async def operator_id(_, __):
        return None

    async def non_admin(_, __):
        return False

    monkeypatch.setattr(server, "async_session_factory", factory)
    for module in (server.directory_forms, server.finance_forms, server.payments):
        monkeypatch.setattr(module, "today", lambda: current_day)
    app = web.Application()
    server.mount(app, Auth(), "http://localhost", is_allowed=allow, landlord_id=landlord_id,
                 operator_id=operator_id, is_admin=non_admin)
    headers = {"Origin": "http://localhost"}
    lease_fields = {"premises_id": str(premises_id), "rent_amount": "1000", "payment_day": "5"}
    delete_form = {"action": "delete", "confirmation": "УДАЛИТЬ"}

    async with TestClient(TestServer(app)) as client:
        async def post(path, data):
            if path.startswith("/app/directory/") and not path.endswith("/new"):
                data = {**data, "revision": await current_revision(client, path, headers)}
            return await client.post(path, headers=headers, data=data, allow_redirects=False)

        async def create_contract(number):
            response = await post("/app/directory/leases/new", {
                **lease_fields, "tenant_id": str(tenant_id), "contract_date": period.isoformat(),
                "contract_no": number,
            })
            assert response.status == 303
            return await db.scalar(select(Lease).where(Lease.tenant_id == tenant_id, Lease.contract_no == number))

        login = await post("/app/login", {"access_key": key})
        assert login.status == 303
        headers["Cookie"] = f"{COOKIE}={login.cookies[COOKIE].value}"
        lease = await create_contract("Выезд")
        lease_id = lease.id
        if other_active:
            await create_contract("Другой действующий")
        charge = await billing_service.create_rent_charge(db, lease, period)
        await db.flush()
        charge_id = charge.id
        await db.commit()

        card = f"/app/directory/leases/{lease_id}"
        payments = f"/app/finance/contracts/{lease_id}"
        rejected = await post(card, delete_form)
        assert rejected.status == 422
        assert "Договор с начислениями или оплатами" in await rejected.text()
        page = await client.get(f"{payments}?month=2025-01", headers=headers)
        submission = re.search(r'name="submission" value="([^"]+)"', await page.text())[1]
        paid = await post(payments, {
            "operation": f"charge.{charge_id}", "month": "2025-01", "amount": "400",
            "submission": submission,
        })
        assert paid.status == 303
        payment = await db.scalar(select(Payment).where(Payment.lease_id == lease_id))
        payment_id = payment.id

        saved = await post(card, {**lease_fields, "lease_months": "1"})
        assert saved.status == 303
        await jobs.process_lease_ends(db, current_day)
        await db.commit()
        assert (await db.get(Lease, lease_id)).status == LeaseStatus.active
        assert (await db.get(Premises, premises_id)).is_occupied
        directory = await client.get("/app/directory", headers=headers)
        assert f'id="directory-leases-{lease_id}"' in await directory.text()

        current_day += timedelta(days=1)
        await jobs.process_lease_ends(db, current_day)
        await db.commit()
        assert (await db.get(Lease, lease_id)).status == LeaseStatus.ended
        assert (await db.get(Premises, premises_id)).is_occupied == other_active
        directory = await client.get("/app/directory?occupancy=free", headers=headers)
        body = await directory.text()
        assert f'id="directory-lease-history-{lease_id}"' in body
        assert (f'id="directory-premises-{premises_id}"' in body) == (not other_active)

        restored = await post(card, {**lease_fields, "lease_months": "2"})
        assert restored.status == 303
        lease = await db.get(Lease, lease_id)
        assert lease.status == LeaseStatus.active and lease.end_date == date(2025, 3, 1)
        assert (await db.get(Premises, premises_id)).is_occupied
        body = await (await client.get("/app/directory", headers=headers)).text()
        assert f'id="directory-leases-{lease_id}"' in body
        assert f'id="directory-lease-history-{lease_id}"' not in body
        body = await (await client.get("/app/", headers=headers)).text()
        assert 'class="panel lease-expiry lease-expiry--soon"' in body
        assert f'<a href="{card}">Договор №Выезд' in body
        actions = await (await client.get(card, headers=headers)).text()
        assert "Подтвердить завершение" in actions and "Подтвердить удаление" in actions
        assert 'name="confirmation"' not in actions
        await jobs.process_lease_ends(db, current_day)
        await db.commit()

        finished = await post(card, {"action": "finish"})
        assert finished.status == 303
        assert lease.status == LeaseStatus.ended and lease.end_date == current_day
        assert (await db.get(Premises, premises_id)).is_occupied == other_active
        assert (await post(card, {"action": "finish"})).status == 303
        assert lease.end_date == current_day
        body = await (await client.get("/app/", headers=headers)).text()
        assert 'class="panel lease-expiry"' in body and "Договор №Выезд" not in body
        body = await (await client.get("/app/tasks/inbox", headers=headers)).text()
        assert "Окончание договора №Выезд" not in body

        for path in (card, f"/app/directory/tenants/{tenant_id}"):
            rejected = await post(path, delete_form)
            assert rejected.status == 422
            assert "Договор с начислениями или оплатами" in await rejected.text()
        rejected = await post(f"/app/directory/premises/{premises_id}", delete_form)
        assert rejected.status == 422
        assert "пока с ним связаны договоры" in await rejected.text()
        assert (await client.get(card, headers=headers)).status == 200
        charge = await db.get(Charge, charge_id)
        payment = await db.get(Payment, payment_id)
        allocation = await db.scalar(select(PaymentAllocation).where(PaymentAllocation.payment_id == payment_id))
        assert (charge.amount, charge.paid_amount) == (Decimal("1000"), Decimal("400"))
        assert payment.amount == Decimal("400")
        assert (allocation.charge_id, allocation.amount) == (charge_id, Decimal("400"))

        history = await client.get(f"{payments}?month=2025-01", headers=headers)
        body = await history.text()
        assert 'data-label="Остаток, ₽">600' in body
        submission = re.search(r'name="submission" value="([^"]+)"', body)[1]
        paid = await post(payments, {
            "operation": f"charge.{charge_id}", "month": "2025-01", "amount": "600",
            "submission": submission,
        })
        assert paid.status == 303
        assert (await db.get(Charge, charge_id)).paid_amount == Decimal("1000")

        empty_id = (await create_contract("Ошибочная запись")).id
        empty_card = f"/app/directory/leases/{empty_id}"
        deleted = await post(empty_card, {"action": "delete"})
        assert deleted.status == 303
        assert (await client.get(empty_card, headers=headers)).status == 404

        payment_only_id = (await create_contract("Нераспределённый платёж")).id
        payment_only_url = f"/app/finance/contracts/{payment_only_id}"
        page = await client.get(f"{payment_only_url}?month=2025-01", headers=headers)
        submission = re.search(r'name="submission" value="([^"]+)"', await page.text())[1]
        paid = await post(payment_only_url, {
            "operation": "arbitrary", "month": "2025-01", "amount": "50", "submission": submission,
        })
        assert paid.status == 303
        rejected = await post(f"/app/directory/leases/{payment_only_id}", delete_form)
        assert rejected.status == 422
        assert "Договор с начислениями или оплатами" in await rejected.text()
        assert await db.scalar(select(Charge.id).where(Charge.lease_id == payment_only_id)) is None
        assert await db.scalar(select(Payment.amount).where(Payment.lease_id == payment_only_id)) == Decimal("50")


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


async def test_change_contract_target_by_whole_litera(operator_cabinet):
    from app.db.models import PropertySite

    client, db, owner_id, other_id = operator_cabinet
    site = PropertySite(landlord_id=owner_id, name="Краснодар")
    second = PropertySite(landlord_id=owner_id, name="Северная база")
    db.add_all([site, second])
    await db.flush()
    group = Premises(landlord_id=owner_id, label="Краснодар О2", litera="О2")
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner_id, name="Арендатор литеры", type=OrgType.ooo, inn="7182910041",
    )
    db.add(group)
    await db.flush()
    source = [Premises(landlord_id=owner_id, site_id=site.id, litera="О2", label=f"Стартовый склад №{number}",
                       lease_scope_id=group.id) for number in (1, 2)]
    target = [Premises(landlord_id=owner_id, site_id=site.id, litera="К5", label=f"Новый склад №{number}")
              for number in (1, 2)]
    elsewhere = Premises(landlord_id=owner_id, site_id=second.id, litera="К5", label="Другой склад")
    unassigned = Premises(landlord_id=owner_id, label="Склад без литеры")
    foreign = Premises(landlord_id=other_id, litera="У9", label="Чужой склад")
    db.add_all([*source, *target, elsewhere, unassigned, foreign])
    await db.flush()
    lease = await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=group.id, contract_no="Переезд между литерами",
        contract_date=date(2025, 1, 1), rent_amount=Decimal("9000"),
    )
    charge = await billing_service.create_rent_charge(db, lease, date(2025, 1, 1))
    await db.flush()
    lease_url = f"/app/directory/leases/{lease.id}"
    charge_id = charge.id
    old_choice, new_choice = f"litera:{site.id}:О2", f"litera:{site.id}:К5"
    await db.commit()

    page = await (await client.get(lease_url)).text()
    assert f'<option value="{old_choice}" selected>Литера О2</option>' in page
    assert f'<option value="{new_choice}" >Литера К5 · Краснодар</option>' in page
    assert "Литера К5 · Северная база" in page
    assert all(room.label not in page for room in [*source, *target, elsewhere, unassigned, foreign])

    fields = {"premises_id": new_choice, "rent_amount": "9000", "payment_day": "5"}
    fields["revision"] = await current_revision(client, lease_url)
    result = await client.post(lease_url, data=fields, allow_redirects=False)
    assert result.status == 303
    parent_id = lease.premises_id
    assert parent_id != group.id and parent_id not in {room.id for room in target}
    assert all(room.lease_scope_id == parent_id for room in target)
    assert elsewhere.lease_scope_id is None and all(room.lease_scope_id == group.id for room in source)
    occupants = await directory_service.active_occupants(db, owner_id)
    assert all(occupants.get(room.id) == [tenant.name] for room in target)
    assert not any(room.id in occupants for room in [*source, elsewhere])
    assert (await db.get(Charge, charge_id)).lease_id == lease.id

    fields["revision"] = await current_revision(client, lease_url)
    result = await client.post(lease_url, data=fields, allow_redirects=False)
    assert result.status == 303 and lease.premises_id == parent_id
    fields["revision"] = await current_revision(client, lease_url)
    result = await client.post(lease_url, data={**fields, "premises_id": "litera:0:У9"}, allow_redirects=False)
    assert result.status == 422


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
    first, repeat = await asyncio.gather(post(original), post(original))
    assert sorted((first.status, repeat.status)) == [303, 422]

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


async def test_production_blocks_even_admin_reset(operator_cabinet, monkeypatch):
    from app.config import get_settings
    client, db, owner, _ = operator_cabinet
    monkeypatch.setattr(get_settings(), "environment", "production")
    assert "/app/settings/reset" not in await (await client.get("/app/settings")).text()
    assert (await client.post("/app/settings/reset", data={"confirmation": "СБРОС", "scope": "all"})).status == 403


async def test_login_http_limit(operator_cabinet):
    client, _, _, _ = operator_cabinet
    for _ in range(29):
        assert (await client.post("/app/login", data={"access_key": "invalid"})).status == 200
    limited = await client.post("/app/login", headers={"X-Forwarded-For": "192.0.2.1"})
    assert limited.status == 429 and limited.headers["Retry-After"] == "60"


async def test_external_reference_across_forms(operator_cabinet):
    client, db, _, _ = operator_cabinet
    route = "/app/finance/receipt"
    async def submit(reference):
        html = await (await client.get("/app/finance")).text()
        return await client.post(route, data={"month": "2026-03", "amount": "50", "external_id": reference,
                                              "submission": submission_key(html, route)}, allow_redirects=False)
    assert (await submit("bank:A-1")).status == 303
    assert (await submit(" bank:A-1 ")).status == 422
    assert (await submit("bank:A-2")).status == 303
    assert (await submit("")).status == (await submit("")).status == 303
    assert len((await db.scalars(select(StandaloneReceipt))).all()) == 4


async def test_stale_tenant_and_settings_forms(operator_cabinet):
    client, db, owner, _ = operator_cabinet
    tenant = await directory_service.create_tenant(db, landlord_id=owner, name="Initial",
                                                   type=OrgType.ooo, inn="0123456789")
    await db.commit()
    path = f"/app/directory/tenants/{tenant.id}"
    form = {"revision": await current_revision(client, path), "name": "Current", "inn": tenant.inn}
    assert (await client.post(path, data=form, allow_redirects=False)).status == 303
    assert (await client.post(path, data={**form, "name": "Stale"})).status == 409
    assert (await client.post(path, data={"name": "Stale"})).status == 409
    await db.refresh(tenant)
    assert tenant.name == "Current"
    path = "/app/settings"
    form = {key: "1" for key in server.settings.EDITABLE}
    form.update(revision=await current_revision(client, path), penalty_enabled="0")
    assert (await client.post(path, data=form, allow_redirects=False)).status == 303
    assert (await client.post(path, data=form, allow_redirects=False)).status == 409


async def test_review_visible_in_finance(operator_cabinet):
    from app.services import terms
    client, db, owner, other = operator_cabinet
    await terms.notify(db, owner, date(2026, 1, 1), "Общий счётчик")
    await terms.notify(db, other, date(2026, 1, 1), "Другой оператор")
    await db.commit()
    body = await (await client.get("/app/finance")).text()
    assert "Общий счётчик" in body and "Другой оператор" not in body


async def test_bank_reference_race(operator_cabinet, postgres_engine):
    from app.web import context as ctx
    from app.web.finance import claim_submission
    from app.db.models import FinanceSubmission

    _, _, owner, _ = operator_cabinet
    factory = async_sessionmaker(postgres_engine)

    async def attempt(nonce):
        async with factory.begin() as db:
            request = {ctx.db: db, ctx.landlord: owner, ctx.valid_submission: lambda token: token == nonce}
            try:
                await claim_submission(request, {"submission": nonce, "external_id": "bank:42"}, incoming=True)
            except ValueError:
                return False
            return True

    assert sum(await asyncio.gather(attempt("a"), attempt("b"))) == 1
    async with factory() as db:
        assert len((await db.scalars(select(FinanceSubmission))).all()) == 1


async def test_sections_start_collapsed(operator_cabinet):
    client, *_ = operator_cabinet
    for path in ("/app/finance", "/app/directory", "/app/directory?occupancy=free",
                 "/app/directory?month=2024-02", "/app/tasks", "/app/finance/contracts"):
        response = await client.get(path)
        assert response.status == 200 and response.url.path == path.split("?")[0]
        html = await response.text()
        assert "<details" in html
        assert not re.search(r"<details\b[^>]*\sopen(?=[\s=>])", html, re.I), path


async def test_history_filters_by_month_and_keeps_period_in_card(operator_cabinet):
    client, db, owner, other = operator_cabinet

    async def ended(landlord, number, month):
        room = await directory_service.create_premises(db, landlord_id=landlord, label=number)
        tenant = await directory_service.create_tenant(
            db, landlord_id=landlord, name="Арендатор", type=OrgType.ooo, inn=f"{landlord:08d}{month:02d}",
        )
        await db.flush()
        lease = await directory_service.create_lease(
            db, tenant_id=tenant.id, premises_id=room.id, contract_no=number, payment_day=31,
            contract_date=date(2024, month, 10), end_date=date(2024, month, 28), rent_amount=Decimal("850"),
        )
        await directory_service.end_expired_leases(db, [lease], date(2024, 4, 1))
        return lease

    jan = await ended(owner, "H-JAN", 1)
    feb = await ended(owner, "H-FEB", 2)
    foreign = await ended(other, "H-FOREIGN", 2)
    await db.commit()
    all_months = await (await client.get("/app/directory")).text()
    assert "История договоров · 2" in all_months and "День оплаты — 31-е число" in all_months
    assert "H-FOREIGN" not in all_months
    jan_key = f'id="directory-lease-history-{jan.id}"'
    feb_key = f'id="directory-lease-history-{feb.id}"'
    jan_html = await (await client.get("/app/directory?month=2024-01")).text()
    feb_html = await (await client.get("/app/directory?month=2024-02&occupancy=free")).text()
    assert jan_key in jan_html and feb_key not in jan_html
    assert feb_key in feb_html and jan_key not in feb_html and "H-FOREIGN" not in feb_html
    assert 'id="directory-section-lease-history">' in feb_html
    assert '#directory-section-premises"' in feb_html
    assert 'name="occupancy" value="free"' in feb_html and "Все месяцы" in feb_html
    assert 'name="month" value="2024-02"' in feb_html and "Срок оплаты 29.02.2024" in feb_html
    card = f"/app/directory/leases/{feb.id}?month=2024-02"
    assert f'data-directory-panel="{card}"' in feb_html
    card_html = await (await client.get(card)).text()
    assert f'href="/app/finance/contracts/{feb.id}?month=2024-02"' in card_html
    assert "История договоров · 0" in await (await client.get("/app/directory?month=2024-03")).text()
    assert (await client.get("/app/directory?month=2024-13")).status == 400
    assert (await client.get(f"/app/finance/contracts/{foreign.id}?month=2024-02")).status == 404


async def test_history_shows_due_date_and_split_receipts_by_charge_month(operator_cabinet):
    from app.services import payment_service, terms

    client, db, owner, _ = operator_cabinet
    room = await directory_service.create_premises(db, landlord_id=owner, label="Секция")
    tenant = await directory_service.create_tenant(
        db, landlord_id=owner, name="Арендатор", type=OrgType.ooo, inn="1234567890",
    )
    await db.flush()
    jan, feb = date(2025, 1, 1), date(2025, 2, 1)
    lease = await directory_service.create_lease(
        db, tenant_id=tenant.id, premises_id=room.id, contract_no="H-25", payment_day=7,
        contract_date=jan, end_date=date(2025, 3, 31), rent_amount=Decimal("1000"),
    )
    first = await billing_service.create_rent_charge(db, lease, jan)
    await db.flush()
    terms.record(db, owner, f"day/{lease.id}", 31, feb)
    await billing_service.create_rent_charge(db, lease, feb)
    await db.flush()
    for day, amount in [(date(2025, 1, 9), "400"), (date(2025, 2, 3), "250")]:
        await payment_service.pay_charge(db, first, Decimal(amount), confirmed_by_id=None, today=day)
        await db.flush()
    await directory_service.end_expired_leases(db, [lease], date(2025, 4, 1))
    await db.commit()

    link = f"/app/finance/contracts/{lease.id}"
    january = await (await client.get(link + "?month=2025-01")).text()
    assert "Начисления за 01.2025" in january and "07.01.2025" in january
    assert "09.01.2025 · 400.00 ₽" in january and "03.02.2025 · 250.00 ₽" in january
    assert 'data-label="Остаток, ₽">350' in january and 'name="month" value="2025-01"' in january
    assert "Оплатить месяц" not in january and "Записать оплату" in january
    february = await (await client.get(link + "?month=2025-02")).text()
    assert "Начисления за 02.2025" in february and "28.02.2025" in february
    assert "09.01.2025" not in february and "03.02.2025" not in february
    assert "Начисления за 02.2025" in await (await client.get(link)).text()
    march = await (await client.get(link + "?month=2025-03")).text()
    assert "31.03.2025" in march and "За 03.2025 начислений нет" in march
    for url in ("/app/directory", "/app/finance/contracts"):
        history = await (await client.get(url + "?month=2025-01")).text()
        assert "Даты оплаты 09.01.2025, 03.02.2025" in history
        assert "Оплачено 650.00 ₽" in history and "Срок оплаты 07.01.2025" in history
        assert 'name="rent"' not in history
    assert "H-25" not in await (await client.get("/app/finance/contracts?month=2025-04")).text()
