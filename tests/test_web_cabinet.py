"""Проверка рабочих маршрутов кабинета на временной базе."""
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
import os
import re

import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select

from app.db.base import async_session_factory
from app.db.enums import ExpenseCategory, OrgType
from app.db.models import Adjustment, Charge, Expense, Landlord, Payment
from app.services import directory_service
from app.web import server
from app.web.auth import Auth, COOKIE, LOGIN_COOKIE
from app.web.keys import issue_key


@pytest_asyncio.fixture
async def web_session(session):
    if os.environ.get("CABINET_POSTGRES_TEST") == "1":
        async with async_session_factory() as pg_session:
            yield pg_session
    else:
        yield session


async def test_cabinet_records_rent_once_and_scope_checks_corrections(web_session, monkeypatch):
    session = web_session
    owner = Landlord(name="База", inn="1234567890", type=OrgType.ooo)
    other = Landlord(name="Другая база", inn="2345678901", type=OrgType.ooo)
    session.add_all([owner, other])
    await session.flush()
    premises = await directory_service.create_premises(session, landlord_id=owner.id, label="Склад")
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
        return employee_id == 123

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
    server.mount(app, auth, "http://localhost", is_allowed=allow, landlord_id=landlord_id,
                 operator_id=operator_id, is_admin=non_admin, delivery_url=lambda token: "/")
    headers = {"Origin": "http://localhost"}
    path = f"/app/finance/contracts/{lease.id}"
    async with TestClient(TestServer(app)) as client:
        login_page = await client.get("/app/login")
        assert login_page.headers["Referrer-Policy"] == "same-origin"
        for origin in ("null", "https://other.example"):
            blocked = await client.post("/app/login", headers={"Origin": origin},
                                        data={"access_key": old_key}, allow_redirects=False)
            assert blocked.status == 403
            assert LOGIN_COOKIE not in blocked.cookies
        rejected = await client.post("/app/login", headers=headers, data={"access_key": "123"})
        assert LOGIN_COOKIE not in rejected.cookies
        started = await client.post("/app/login", headers=headers, data={"access_key": old_key})
        old_browser = started.cookies[LOGIN_COOKIE].value
        delivery = auth.pending(old_browser).delivery_token
        assert auth.issue_code(delivery, 456) is None
        old_code = auth.issue_code(delivery, 123)

        key = await issue_key(session, 123)
        await session.commit()
        stale = await client.post("/app/confirm", headers={**headers, "Cookie": f"{LOGIN_COOKIE}={old_browser}"},
                                  data={"code": old_code}, allow_redirects=False)
        assert COOKIE not in stale.cookies
        rejected = await client.post("/app/login", headers=headers, data={"access_key": old_key})
        assert LOGIN_COOKIE not in rejected.cookies
        started = await client.post("/app/login", headers=headers, data={"access_key": key})
        browser = started.cookies[LOGIN_COOKIE].value
        code = auth.issue_code(auth.pending(browser).delivery_token, 123)
        signed_in = await client.post("/app/confirm", headers={**headers, "Cookie": f"{LOGIN_COOKIE}={browser}"},
                                      data={"code": code}, allow_redirects=False)
        assert signed_in.status == 303
        credential = signed_in.cookies[COOKIE].value
        headers["Cookie"] = f"{COOKIE}={credential}"
        for route in ["/app/directory", "/app/directory/premises/new", "/app/settings", "/app/finance"]:
            response = await client.get(route, headers=headers)
            assert response.status == 200, route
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
