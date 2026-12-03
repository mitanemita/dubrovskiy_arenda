"""Кабинет оператора на общем веб-сервере бота."""
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import re

from aiohttp import web

from app.config import get_settings
from app.db.base import async_session_factory
from app.services import directory_service, expense_service, karta_service, report_service, task_service
from app.services.landlord_service import get_default_landlord_id
from app.web import finance as finance_forms, tasks
from app.web.auth import Auth, CapacityExceeded, COOKIE, LOGIN_COOKIE, LOGIN_TTL, SESSION_TTL
from app.web.pages import e, login, page

ASSETS = Path(__file__).with_name("assets")
PUBLIC_ROUTES = {"app-login", "app-login-submit", "app-confirm", "app-manifest", "app-asset"}


def month(request):
    today = datetime.now(ZoneInfo(get_settings().timezone)).date()
    raw = request.query.get("month", today.strftime("%Y-%m"))
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", raw):
        raise web.HTTPBadRequest(text="Укажите месяц в формате ГГГГ-ММ.")
    try:
        return today.fromisoformat(raw + "-01")
    except ValueError as exc:
        raise web.HTTPBadRequest(text="Укажите корректный месяц.") from exc


def table(headings, rows):
    head = "".join(f"<th scope='col'>{e(name)}</th>" for name in headings)
    body = "".join("<tr>" + "".join(f"<td>{e(value)}</td>" for value in row) + "</tr>" for row in rows)
    if not body:
        return '<p class="muted">Записей пока нет.</p>'
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def stats(summary):
    labels = {"income": "Поступления", "expense": "Расходы", "electricity": "Начислено за свет", "total_debt": "Долг"}
    return '<div class="grid">' + "".join(
        f'<div class="metric">{label}<strong>{summary[key]:,.2f} ₽</strong></div>'.replace(",", " ")
        for key, label in labels.items()
    ) + "</div>"


async def dashboard(request):
    db, landlord = request["db"], request["landlord"]
    summary = await report_service.monthly_summary(db, landlord, month(request))
    unread = await task_service.count_task_notifications(db, landlord)
    return page("Обзор", f"""<div class="section-head"><h1>Обзор</h1><a href="/app/tasks/inbox">Напоминания ({unread})</a></div>
<div class="stack">{stats(summary)}<section class="panel"><h2>Рабочие разделы</h2>
<div class="grid"><a href="/app/tasks">Задачи</a><a href="/app/finance">Учёт и финансы</a>
<a href="/app/directory">Справочники</a><a href="/app/map">Карта базы</a></div></section></div>""", signed_in=True)


async def finance(request):
    db, landlord, period = request["db"], request["landlord"], month(request)
    summary = await report_service.monthly_summary(db, landlord, period)
    expenses = await expense_service.list_expenses(db, landlord, period)
    debtors = await report_service.tenant_payment_status(db, landlord, period)
    electricity = await report_service.electricity_status(db, landlord, period)
    payments = await report_service.payments_by_premises(db, landlord, period)
    reports = [
        ("Расходы", ("Категория", "Сумма", "Описание"), ((finance_forms.EXPENSES[x.category], x.amount, x.description) for x in expenses)),
        ("Поступления по помещениям", ("Помещение", "Оплачено"), ((x["premises"], x["confirmed_total"]) for x in payments)),
        ("Договоры и задолженность", ("Арендатор", "Помещение", "Начислено", "Оплачено", "Долг"),
         ((x["tenant"], x["premises"], x["charged"], x["paid"], x["debt"]) for x in debtors["rows"])),
        ("Электричество", ("Помещение", "Показания", "Расход", "Начислено", "Оплачено"),
         ((x["premises"], "Есть" if x["has_reading"] else "Нет", x["consumption"], x["charged"], x["paid"]) for x in electricity)),
    ]
    blocks = "".join(f'<section class="panel"><h2>{title}</h2>{table(head, rows)}</section>' for title, head, rows in reports)
    return page("Финансы", f"""<div class="section-head"><h1>Учёт и финансы</h1>
<form method="get"><label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<button>Показать</button></form></div><div class="stack">{stats(summary)}{await finance_forms.forms(request, period)}{blocks}</div>""", signed_in=True)


async def directory(request):
    db, landlord = request["db"], request["landlord"]
    service = directory_service
    premises = await service.list_premises(db, landlord)
    occupants = await service.active_occupants(db, landlord)
    tenants = await service.list_tenants(db, landlord)
    leases = await service.list_leases(db, landlord)
    meters = await service.list_meters(db, landlord)
    premises_names = {x.id: service.premises_title(x) for x in premises}
    tenant_names = {x.id: x.name for x in tenants}
    sections = [
        ("Помещения", ("Название", "Арендаторы"), ((premises_names[x.id], ", ".join(occupants.get(x.id, []))) for x in premises)),
        ("Арендаторы", ("Название", "ИНН", "Телефон"), ((x.name, x.inn, x.phone) for x in tenants)),
        ("Договоры", ("Номер", "Арендатор", "Помещение"), ((x.contract_no, tenant_names.get(x.tenant_id), premises_names.get(x.premises_id)) for x in leases)),
        ("Счётчики", ("Помещение", "Номер", "Название"), ((name, meter.serial_no, meter.label) for meter, name in meters)),
    ]
    blocks = "".join(f'<section class="panel"><h2>{title}</h2>{table(head, rows)}</section>' for title, head, rows in sections)
    return page("Справочники", f'<div class="section-head"><h1>Справочники</h1></div><div class="stack">{blocks}</div>', signed_in=True)


async def map_page(request):
    return page("Карта базы", '<h1>Карта базы</h1><iframe title="План помещений" src="/app/map/plan" sandbox="allow-scripts"></iframe>', signed_in=True)


async def map_plan(request):
    html, _ = await karta_service.render_html(request["db"], request["landlord"])
    return web.Response(body=html, content_type="text/html", charset="utf-8")


def mount(app: web.Application, auth: Auth, public_url: str, *, is_allowed, operator_id, delivery_url):
    url = urlsplit(public_url)
    origin = f"{url.scheme}://{url.netloc}"
    secure = url.scheme == "https"

    @web.middleware
    async def cabinet(request, handler):
        if not request.path.startswith("/app/"):
            return await handler(request)
        try:
            if request.method == "POST" and request.headers.get("Origin") != origin:
                raise web.HTTPForbidden()
            if request.match_info.route.name in PUBLIC_ROUTES:
                response = await handler(request)
            else:
                token = request.cookies.get(COOKIE, "")
                employee_id = auth.user(token)
                if employee_id is None or not await is_allowed(employee_id):
                    raise web.HTTPSeeOther("/app/login")
                async with async_session_factory() as db:
                    landlord = await get_default_landlord_id(db)
                    if landlord is None:
                        raise web.HTTPServiceUnavailable(text="Рабочая база ещё не настроена.")
                    request["db"], request["landlord"] = db, landlord
                    if request.method == "POST":
                        request["operator_id"] = await operator_id(db, employee_id)
                    response = await handler(request)
        except CapacityExceeded as exc:
            response = page("Вход в кабинет", f'<p role="alert">{e(exc)}</p>', status=429)
        except web.HTTPException as exc:
            response = exc
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Robots-Tag"] = "noindex"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "SAMEORIGIN" if request.path == "/app/map/plan" else "DENY"
        return response

    def login_state(token, error=""):
        pending = auth.pending(token)
        link = delivery_url(pending.delivery_token) if pending else ""
        return login(error, url=link)

    async def login_start(request):
        data = await request.post()
        raw = str(data.get("employee_id", "")).strip()
        if not re.fullmatch(r"[0-9]{1,19}", raw) or not 0 < int(raw) < 2**63:
            return login("Введите числовой ID сотрудника.")
        token = auth.begin(int(raw))
        response = login_state(token)
        response.set_cookie(LOGIN_COOKIE, token, max_age=LOGIN_TTL, secure=secure, httponly=True, samesite="Strict", path="/app/")
        return response

    async def login_finish(request):
        token = request.cookies.get(LOGIN_COOKIE, "")
        pending = auth.pending(token)
        if pending is None:
            return login("Время подтверждения истекло. Начните вход заново.")
        data = await request.post()
        code = str(data.get("code", "")).strip()
        if not re.fullmatch(r"[0-9]{6}", code) or not await is_allowed(pending.employee_id):
            return login_state(token, "Проверьте одноразовый код.")
        session = auth.finish(token, code)
        if session is None:
            if pending.attempts >= 5:
                return login("Попытки исчерпаны. Начните вход заново.")
            return login_state(token, "Проверьте одноразовый код.")
        response = web.HTTPSeeOther("/app/")
        response.del_cookie(LOGIN_COOKIE, path="/app/")
        old = request.cookies.get(COOKIE, "")
        auth.sessions.pop(old, None)
        response.set_cookie(COOKIE, session, max_age=SESSION_TTL, secure=secure, httponly=True, samesite="Strict", path="/app/")
        return response

    async def logout(request):
        auth.sessions.pop(request.cookies.get(COOKIE, ""), None)
        response = web.HTTPSeeOther("/app/login")
        response.del_cookie(COOKIE, path="/app/")
        return response

    async def login_page(request):
        return login()

    async def home_redirect(request):
        return web.HTTPSeeOther("/app/")

    async def asset(request):
        filename = request.match_info["file"]
        return web.FileResponse(ASSETS / filename)

    async def manifest(request):
        return web.FileResponse(ASSETS / "manifest.webmanifest", headers={"Content-Type": "application/manifest+json"})

    app.middlewares.append(cabinet)
    app.add_routes([
        web.get("/", home_redirect),
        web.get("/app", home_redirect),
        web.get("/app/login", login_page, name="app-login"),
        web.post("/app/login", login_start, name="app-login-submit"),
        web.post("/app/confirm", login_finish, name="app-confirm"),
        web.get("/app/manifest.webmanifest", manifest, name="app-manifest"),
        web.get(r"/app/assets/{file:app\.css|app\.js|icon-(192|512)\.png}", asset, name="app-asset"),
        web.post("/app/logout", logout),
        web.get("/app/", dashboard),
        web.get("/app/tasks", tasks.index),
        web.post("/app/tasks", tasks.save),
        web.get("/app/tasks/inbox", tasks.inbox),
        web.post("/app/tasks/inbox", tasks.read_inbox),
        web.get(r"/app/tasks/{id:[0-9]{1,9}}", tasks.detail),
        web.post(r"/app/tasks/{id:[0-9]{1,9}}", tasks.save),
        web.post(r"/app/tasks/{id:[0-9]{1,9}}/action", tasks.action),
        web.get("/app/finance", finance),
        web.post("/app/finance/expense", finance_forms.save_expense),
        web.post("/app/finance/reading", finance_forms.save_reading),
        web.post("/app/finance/receipt", finance_forms.save_receipt),
        web.get("/app/directory", directory),
        web.get("/app/map", map_page),
        web.get("/app/map/plan", map_plan),
    ])
