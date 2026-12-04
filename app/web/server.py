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
from app.web import directory as directory_forms, finance as finance_forms, payments, settings, tasks
from app.web.auth import Auth, CapacityExceeded, COOKIE, Submissions, LOGIN_COOKIE, LOGIN_TTL, SESSION_TTL
from app.web.keys import digest_key, key_owner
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
        ("Договоры и задолженность", ("Арендатор", "Телефон", "Помещение", "Начислено", "Оплачено", "Долг", "Что не оплачено"),
         ((x["tenant"], x["phone"], x["premises"], x["charged"], x["paid"], x["debt"], x["unpaid_detail"]) for x in debtors["rows"])),
        ("Электричество", ("Помещение", "Показания", "Расход", "Начислено", "Оплачено"),
         ((x["premises"], "Есть" if x["has_reading"] else "Нет", x["consumption"], x["charged"], x["paid"]) for x in electricity)),
    ]
    blocks = "".join(f'<section class="panel"><h2>{title}</h2>{table(head, rows)}</section>' for title, head, rows in reports)
    if expenses:
        links = "".join(f'<li><a href="/app/finance/correct/expense/{x.id}">{finance_forms.EXPENSES[x.category]} · {x.amount} ₽</a></li>' for x in expenses)
        blocks += f'<section class="panel"><h2>Корректировки расходов</h2><ul>{links}</ul></section>'
    return page("Финансы", f"""<div class="section-head"><h1>Учёт и финансы</h1>
<form method="get"><label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<button>Показать</button></form><a class="button" href="/app/finance/contracts">Оплаты по договорам</a></div><div class="stack">{stats(summary)}{await finance_forms.forms(request, period)}{blocks}</div>""", signed_in=True)


async def directory(request):
    db, landlord = request["db"], request["landlord"]
    service = directory_service
    premises = await service.list_premises(db, landlord)
    occupants = await service.active_occupants(db, landlord)
    tenants = await service.list_tenants(db, landlord)
    leases = await service.list_leases(db, landlord)
    meters = await service.list_meters(db, landlord)
    premises_names = {x.id: service.premises_title(x) for x in premises}
    occupancy = request.query.get("occupancy", "all")
    if occupancy in {"free", "occupied"}:
        premises = [x for x in premises if bool(occupants.get(x.id) or x.is_occupied) == (occupancy == "occupied")]
    tenant_names = {x.id: x.name for x in tenants}
    sections = [
        ("Помещения", "premises", ((x.id, premises_names[x.id], ", ".join(occupants.get(x.id, [])) or ("Занято" if x.is_occupied else "Свободно")) for x in premises)),
        ("Арендаторы", "tenants", ((x.id, x.name, x.inn) for x in tenants)),
        ("Договоры", "leases", ((x.id, x.contract_no, tenant_names.get(x.tenant_id)) for x in leases)),
        ("Счётчики", "meters", ((meter.id, meter.label or meter.serial_no or name, name) for meter, name in meters)),
    ]
    blocks = []
    for title, kind, rows in sections:
        items = "".join(
            f'<li><a href="/app/directory/{kind}/{item_id}">{e(label)}</a> <span class="muted">{e(detail)}</span></li>'
            for item_id, label, detail in rows
        )
        filters = '<p><a href="?occupancy=all">Все</a> · <a href="?occupancy=free">Свободные</a> · <a href="?occupancy=occupied">Занятые</a></p>' if kind == "premises" else ""
        blocks.append(f'<section class="panel"><h2>{title}</h2>{filters}<ul>{items}</ul>'
                      f'<a href="/app/directory/{kind}/new">Добавить</a></section>')
    return page("Справочники", f'<div class="section-head"><h1>Справочники</h1>'
                f'<a href="/app/directory/landlord/new">Реквизиты арендодателя</a></div>'
                f'<div class="grid">{"".join(blocks)}</div>', signed_in=True)


async def map_page(request):
    return page("Карта базы", '<h1>Карта базы</h1><iframe title="План помещений" src="/app/map/plan" sandbox="allow-scripts"></iframe>', signed_in=True)


async def map_plan(request):
    html, _ = await karta_service.render_html(request["db"], request["landlord"])
    return web.Response(body=html, content_type="text/html", charset="utf-8")


def mount(app: web.Application, auth: Auth, public_url: str, *, is_allowed, landlord_id, operator_id, is_admin, delivery_url):
    url = urlsplit(public_url)
    origin = f"{url.scheme}://{url.netloc}"
    secure = url.scheme == "https"
    submissions = Submissions()

    @web.middleware
    async def cabinet(request, handler):
        if not request.path.startswith("/app/"):
            return await handler(request)
        try:
            record_id = request.match_info.get("id")
            if record_id is not None and not 0 < int(record_id) < 2**31:
                raise web.HTTPNotFound()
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
                    landlord = await landlord_id(db, employee_id)
                    if landlord is None:
                        raise web.HTTPServiceUnavailable(text="Рабочая база ещё не настроена.")
                    request["db"], request["landlord"] = db, landlord
                    request["new_submission"] = lambda: submissions.begin(token)
                    request["take_submission"] = lambda key: submissions.take(token, key)
                    if request.path.startswith("/app/settings"):
                        request["is_admin"] = await is_admin(db, employee_id)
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
        # Браузер подставляет Origin: null для POST HTML-формы при no-referrer.
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "SAMEORIGIN" if request.path == "/app/map/plan" else "DENY"
        return response

    def login_state(token, error=""):
        pending = auth.pending(token)
        link = delivery_url(pending.delivery_token) if pending else ""
        return login(error, url=link)

    async def login_start(request):
        data = await request.post()
        digest = digest_key(str(data.get("access_key", "")).strip())
        employee_id = None
        if digest is not None:
            async with async_session_factory() as db:
                employee_id = await key_owner(db, digest)
        if employee_id is None or not await is_allowed(employee_id):
            return login("Ключ не подходит. Проверьте его или получите новый.")
        token = auth.begin(employee_id, digest)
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
        async with async_session_factory() as db:
            owner = await key_owner(db, pending.key_digest) if pending.key_digest is not None else None
        if owner != pending.employee_id:
            return login("Ключ изменился. Начните вход с новым ключом.")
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
        web.post("/app/tasks/bulk", tasks.bulk),
        web.get("/app/tasks/inbox", tasks.inbox),
        web.post("/app/tasks/inbox", tasks.read_inbox),
        web.post(r"/app/tasks/inbox/{id:[0-9]{1,10}}", tasks.read_one),
        web.get(r"/app/tasks/{id:[0-9]{1,10}}", tasks.detail),
        web.post(r"/app/tasks/{id:[0-9]{1,10}}", tasks.save),
        web.post(r"/app/tasks/{id:[0-9]{1,10}}/action", tasks.action),
        web.get("/app/finance", finance),
        web.get("/app/finance/contracts", payments.contract_index),
        web.get(r"/app/finance/contracts/{id:[0-9]{1,10}}", payments.contract),
        web.post(r"/app/finance/contracts/{id:[0-9]{1,10}}", payments.record),
        web.get(r"/app/finance/correct/{kind:charge|expense}/{id:[0-9]{1,10}}", payments.correction),
        web.post(r"/app/finance/correct/{kind:charge|expense}/{id:[0-9]{1,10}}", payments.save_correction),
        web.post("/app/finance/expense", finance_forms.save_expense),
        web.post("/app/finance/reading", finance_forms.save_reading),
        web.post("/app/finance/receipt", finance_forms.save_receipt),
        web.get("/app/directory", directory),
        web.get(r"/app/directory/{kind:premises|tenants|leases|meters|landlord}/new", directory_forms.edit),
        web.post(r"/app/directory/{kind:premises|tenants|leases|meters|landlord}/new", directory_forms.save),
        web.get(r"/app/directory/{kind:premises|tenants|leases|meters}/{id:[0-9]{1,10}}", directory_forms.edit),
        web.post(r"/app/directory/{kind:premises|tenants|leases|meters}/{id:[0-9]{1,10}}", directory_forms.save),
        web.get("/app/settings", settings.index),
        web.post("/app/settings", settings.save),
        web.post("/app/settings/reset", settings.reset),
        web.get("/app/map", map_page),
        web.get("/app/map/plan", map_plan),
    ])
