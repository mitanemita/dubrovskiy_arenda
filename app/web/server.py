"""Кабинет оператора на общем веб-сервере бота."""
import asyncio
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import re

from aiohttp import web

from app.config import get_settings
from app.db.base import async_session_factory
from app.karta.karta import STATUS_BADGE
from app.db.enums import LeaseStatus
from app.services import directory_service, expense_service, karta_service, report_service, task_service
from app.web import directory as directory_forms, finance as finance_forms, payments, settings, tasks
from app.web.auth import Auth, CapacityExceeded, COOKIE, Submissions, SESSION_TTL
from app.web.keys import consume_key, digest_key, key_owner
from app.web.pages import alphabetical, e, login, page

ASSETS = Path(__file__).with_name("assets")
PUBLIC_ROUTES = {"app-login", "app-login-submit", "app-manifest", "app-asset"}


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
    body = "".join("<tr>" + "".join(f'<td data-label="{e(label)}">{e(value)}</td>'
                                    for label, value in zip(headings, row)) + "</tr>" for row in rows)
    if not body:
        return '<p class="muted">Записей пока нет.</p>'
    return f'<div class="table-wrap report-table"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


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
<div class="grid quick-links"><a href="/app/finance/contracts">Отметить оплату</a><a href="/app/tasks">Открыть задачи</a>
<a href="/app/finance">Расходы и показания</a><a href="/app/map">Посмотреть карту</a></div></section></div>""", signed_in=True)


async def finance(request):
    db, landlord, period = request["db"], request["landlord"], month(request)
    summary = await report_service.monthly_summary(db, landlord, period)
    expenses = await expense_service.list_expenses(db, landlord, period)
    debtors = await report_service.tenant_payment_status(db, landlord, period)
    electricity = await report_service.electricity_status(db, landlord, period)
    payments = await report_service.payments_by_premises(db, landlord, period)
    expenses = sorted(expenses, key=lambda item: alphabetical(finance_forms.EXPENSES[item.category]))
    payments = sorted(payments, key=lambda item: alphabetical(item["premises"]))
    electricity = sorted(electricity, key=lambda item: alphabetical(item["premises"]))
    debt_rows = sorted(debtors["rows"], key=lambda item: alphabetical(item["tenant"]))
    reports = [
        ("Расходы", ("Категория", "Сумма", "Описание"), ((finance_forms.EXPENSES[x.category], x.amount, x.description) for x in expenses)),
        ("Поступления по помещениям", ("Помещение", "Оплачено"), ((x["premises"], x["confirmed_total"]) for x in payments)),
        ("Договоры и задолженность", ("Арендатор", "Телефон", "Помещение", "Начислено", "Оплачено", "Долг", "Что не оплачено"),
         ((x["tenant"], x["phone"], x["premises"], x["charged"], x["paid"], x["debt"], x["unpaid_detail"]) for x in debt_rows)),
        ("Электричество", ("Помещение", "Показания", "Расход", "Начислено", "Оплачено"),
         ((x["premises"], "Есть" if x["has_reading"] else "Нет", x["consumption"], x["charged"], x["paid"]) for x in electricity)),
    ]
    blocks = "".join(f'<details class="panel" open><summary>{title}</summary>{table(head, rows)}</details>'
                     for title, head, rows in reports)
    if expenses:
        links = "".join(f'<li><a href="/app/finance/correct/expense/{x.id}">{finance_forms.EXPENSES[x.category]} · {x.amount} ₽</a></li>' for x in expenses)
        blocks += f'<section class="panel"><h2>Корректировки расходов</h2><ul>{links}</ul></section>'
    return page("Финансы", f"""<div class="section-head"><h1>Учёт и финансы</h1>
<form method="get" class="month-picker"><label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<button>Показать</button></form><a class="button" href="/app/finance/contracts?month={period:%Y-%m}">Оплаты по договорам</a></div><div class="stack">{stats(summary)}{await finance_forms.forms(request, period)}{blocks}</div>""", signed_in=True)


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
    current_day = finance_forms.today()
    current_leases, archived_leases = [], []
    for lease in leases:
        labels = [tenant_names.get(lease.tenant_id)]
        if lease.end_date:
            labels.append(f"Окончание {lease.end_date:%d.%m.%Y}")
        row = (lease.id, lease.contract_no, " · ".join(label for label in labels if label), "")
        if lease.status == LeaseStatus.ended or (lease.end_date and lease.end_date < current_day):
            archived_leases.append(row)
        else:
            current_leases.append(row)
    sections = [
        ("Арендаторы", "tenants", [(x.id, x.name, x.inn, "") for x in tenants]),
        ("Действующие договоры", "leases", current_leases),
        ("История договоров", "lease-history", archived_leases),
        ("Помещения", "premises", [
            (x.id, premises_names[x.id], ", ".join(sorted(occupants.get(x.id, []), key=alphabetical)),
             karta_service.premises_status(x, bool(occupants.get(x.id))))
            for x in premises
        ]),
        ("Счётчики", "meters", [(meter.id, meter.label or meter.serial_no or name, name, "") for meter, name in meters]),
    ]

    def card(path, key, title, detail="", status=""):
        badge = f'<span class="status-chip">{e(STATUS_BADGE[status])}</span>' if status else ""
        metadata = f'<span class="metadata">{e(detail)}</span>' if detail else ""
        style = f' data-room-status="{status}"' if status else ""
        return (f'<article class="list-item directory-item" data-search-item{style}>'
                f'<details id="directory-{key}" data-directory-panel="{path}">'
                f'<summary>{e(title)} {badge}{metadata}</summary>'
                f'<div class="detail-body" data-panel-target><a href="{path}">Открыть карточку</a></div>'
                '</details></article>')

    blocks = []
    for title, kind, rows in sections:
        path_kind = "leases" if kind == "lease-history" else kind
        items = "".join(card(f"/app/directory/{path_kind}/{item_id}", f"{kind}-{item_id}", label, detail, status)
                        for item_id, label, detail, status in sorted(rows, key=lambda row: alphabetical(row[1])))
        filters = ""
        if kind == "premises":
            filters = '<nav class="tabs" aria-label="Занятость помещений">' + "".join(
                f'<a href="?occupancy={key}" {"aria-current=page" if key == occupancy else ""}>{name}</a>'
                for key, name in (("all", "Все"), ("free", "Свободные"), ("occupied", "Занятые"))
            ) + '</nav>'
        count = len(rows)
        add = "" if kind == "lease-history" else card(f"/app/directory/{kind}/new", f"{kind}-new", "Добавить")
        opened = " open" if kind == "premises" or (count < 10 and kind != "lease-history") else ""
        blocks.append(f'<details class="panel" id="directory-section-{kind}"{opened}>'
                      f'<summary>{title} · {count}</summary>{filters}{add}'
                      f'{items or "<p>Записей пока нет.</p>"}</details>')
    owner = card("/app/directory/landlord/new", "owner", "Реквизиты арендодателя")
    return page("Справочники", '<div class="section-head"><h1>Справочники</h1></div>'
                '<div class="stack" id="directory-workspace" data-inline-region><label class="search">Поиск по справочникам'
                '<input type="search" data-filter placeholder="Помещение, договор, арендатор или счётчик"></label>'
                f'{owner}{"".join(blocks)}</div>', signed_in=True)

async def map_page(request):
    return page("Карта базы", """<div class="section-head"><h1>Карта базы</h1>
<div class="toolbar"><a href="/app/directory" class="button secondary">Помещения</a>
<a href="/app/map/plan?edit=1" class="button">Изменить карту</a>
<a href="/app/map/litera" class="button secondary">Параметры литер</a></div></div>
<a class="button map-fullscreen" href="/app/map/plan">Открыть карту на весь экран</a>
<iframe title="План помещений" src="/app/map/plan" sandbox="allow-scripts"></iframe>""", signed_in=True)


async def map_settings(request):
    return web.HTTPSeeOther("/app/map/plan?edit=1")


async def map_save_settings(request):
    wants_json = request.headers.get("Accept") == "application/json"

    def invalid(message):
        if wants_json:
            return web.json_response({"error": message}, status=400)
        return finance_forms.form_error(message)

    form = await request.post()
    action = form.get("action")
    if action not in {"assign", "clear"}:
        return invalid("Выберите действие.")
    contours = form.getall("contour", [])
    if not contours or any(not isinstance(key, str) or len(key) > 64 for key in contours):
        return invalid("Выберите помещения или лестницы на карте.")
    db = request["db"]
    try:
        litera = directory_service.normalize_litera(str(form.get("litera", "")), required=True) if action == "assign" else None
        await karta_service.update_technical_literas(db, request["landlord"], contours, litera)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return invalid(str(exc))
    if wants_json:
        return web.json_response({"ok": True})
    return web.HTTPSeeOther("/app/map")


async def map_litera(request):
    data = await karta_service.technical_map_data(request["db"], request["landlord"])
    profiles = data["litera_profiles"]
    summaries = data["litera_summaries"]
    names = {key: profile["name"] for key, profile in profiles.items()}
    members = defaultdict(list)
    geometry = data.get("geometry")
    if geometry is None:
        geometry = karta_service._technical_template()[1].values()
    bound = {row["contour_id"]: row for row in data["rooms"] if row["contour_id"]}
    shown = set()
    for contour in geometry:
        if "location" in contour:
            continue
        contour_id = contour["id"]
        room = bound.get(contour_id)
        litera = room["litera"] if room else data["overrides"].get(contour_id, contour["drawingLitera"])
        if not litera:
            continue
        key = karta_service._key(litera)
        names.setdefault(key, litera)
        label = f"№{contour['number']} · {contour['floor']} этаж"
        if room:
            shown.add(room["id"])
        if room and room["area"] is not None:
            label += f" · {room['area'].replace('.', ',')} м²"
        elif (drawing_area := contour.get("drawingArea")) is not None:
            source = "оценка по чертежу" if contour.get("drawingEstimated") else "по чертежу"
            label += f" · {drawing_area.replace('.', ',')} м² ({source})"
        if not room:
            label += " (без записи БД)"
        members[key].append(label)
    for row in data["rooms"]:
        if row["litera"] and row["id"] not in shown:
            key = karta_service._key(row["litera"])
            names.setdefault(key, row["litera"])
            area = f" · {row['area'].replace('.', ',')} м²" if row["area"] is not None else ""
            detail = "запись на всю литеру" if row["litera_record"] else "без контура"
            members[key].append(f"{row['label']} ({detail}){area}")
    rows = []
    for key, name in sorted(names.items(), key=lambda item: alphabetical(item[1])):
        summary = summaries.get(key, {})
        area = summary.get("area")
        known_area = summary.get("known_area")
        area_text = f"{area.replace('.', ',')} м²" if area is not None else "Не указана"
        if area is None and known_area is not None:
            area_text = f"{known_area.replace('.', ',')} м² (известная часть)"
        if summary.get("area_uses_drawing"):
            area_text += " · включает площади по чертежу"
        if (inventory_area := summary.get("inventory_area")) is not None:
            source = "с учётом чертежа" if summary["inventory_area_uses_drawing"] else "по составу помещений"
            area_text += f" · {inventory_area.replace('.', ',')} м² ({source})"
        total_rate = summary.get("rent_per_total_area")
        fact_rate = total_rate or summary.get("fact_rate")
        fact_rate_text = f"{fact_rate.replace('.', ',')} ₽/м²" if fact_rate is not None else "Не указана"
        if summary.get("area_uses_drawing" if total_rate is not None else "fact_rate_uses_drawing"):
            fact_rate_text += " · включает площадь по чертежу"
        if total_rate is not None:
            fact_rate_text += " · на всю литеру"
        elif summary.get("fact_rate_partial"):
            fact_rate_text += " · по части помещений"
        if total_rate is None and (rate_area := summary.get("fact_rate_area")) is not None:
            fact_rate_text += f" · на {rate_area.replace('.', ',')} м²"
        rate = summary.get("rate")
        rate_text = f"{rate.replace('.', ',')} ₽/м²" if rate is not None else "Не указана"
        if summary.get("rate_varies"):
            rate_text = "Разные ставки"
        elif summary.get("rate_partial"):
            rate_text += " (указана не для всех помещений)"
        state = profiles.get(key, {}).get("parameters", {}).get("state")
        rooms = " • ".join(sorted(members[key], key=alphabetical))
        rows.append((name, state or "Не указано", area_text, fact_rate_text, rate_text, rooms or "Нет помещений"))
    overview = table(("Литера", "Состояние", "Площадь", "Фактическая ставка", "Предполагаемая ставка", "Помещения"), rows)
    current_key = karta_service._key(request.query.get("litera"))
    current = names.get(current_key)
    options = "".join(
        f'<option value="{e(name)}" {"selected" if name == current else ""}>{e(name)}</option>'
        for name in sorted(names.values(), key=alphabetical)
    )
    fields = ""
    if current:
        parameters = profiles.get(current_key, {}).get("parameters", {})
        inherited_rate = summaries.get(current_key, {}).get("rate")
        inputs = "".join(
            f'<label>{e(label)}<textarea name="{field}" maxlength="1000" rows="2">{e(parameters.get(field))}</textarea></label>'
            for field, label in karta_service.LITERA_FIELDS.items()
        )
        accounting_inputs = "".join(
            f'<label>{e(label)}<input name="{field}" inputmode="decimal" maxlength="13" '
            f'value="{e(parameters.get(field))}" placeholder="{e(inherited_rate if field == "asking_rate" else None)}"></label>'
            for field, label in karta_service.LITERA_ACCOUNTING_FIELDS.items()
        )
        fields = f"""<section class="panel"><h2>Литера {e(current)}</h2>
<form method="post" action="/app/map/litera"><input type="hidden" name="litera" value="{e(current)}">
<p>Площадь рассчитывается по помещениям в базе. Здесь можно указать площадь на случай неполных данных.</p>
<p>Если ставка литеры не задана, используется ставка из учёта помещений.</p>
<div class="grid">{accounting_inputs}{inputs}</div><button>Сохранить параметры</button></form></section>"""
    return page("Параметры литер", f"""<div class="section-head"><h1>Параметры литер</h1>
<a class="button secondary" href="/app/map">К карте</a></div><div class="stack"><section class="panel">
<form method="get" action="/app/map/litera"><label>Литера<select name="litera" required>
<option value="">Выберите литеру</option>{options}</select></label><button>Открыть</button></form></section>{fields}
<section class="panel">{overview}</section></div>""", signed_in=True)


async def map_save_litera(request):
    form = await request.post()
    db = request["db"]
    try:
        name = directory_service.normalize_litera(str(form.get("litera", "")), required=True)
        fields = karta_service.LITERA_FIELDS | karta_service.LITERA_ACCOUNTING_FIELDS
        parameters = {field: str(form.get(field, "")).strip() for field in fields}
        if any(len(value) > 1000 for value in parameters.values()):
            raise ValueError("Параметр должен быть не длиннее 1000 символов.")
        await karta_service.update_litera_parameters(db, request["landlord"], name, parameters)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return finance_forms.form_error(str(exc))
    return web.HTTPSeeOther("/app/map")


async def map_plan(request):
    html = await karta_service.render_technical_html(request["db"], request["landlord"])
    return web.Response(body=html, content_type="text/html", charset="utf-8")


def mount(app: web.Application, auth: Auth, public_url: str, *, is_allowed, landlord_id, operator_id, is_admin, key_url="", cleanup_key_messages=None):
    url = urlsplit(public_url)
    origin = f"{url.scheme}://{url.netloc}"
    secure = url.scheme == "https"
    submissions = Submissions()
    login_lock = asyncio.Lock()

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

    async def login_start(request):
        data = await request.post()
        digest = digest_key(str(data.get("access_key", "")).strip())
        employee_id = None
        if digest is not None:
            async with async_session_factory() as db:
                employee_id = await key_owner(db, digest)
        if employee_id is None or not await is_allowed(employee_id):
            return login("Ключ не подходит. Проверьте его или получите новый.", key_url=key_url)
        async with login_lock:
            auth.ensure_capacity(employee_id)
            async with async_session_factory() as db:
                messages = await consume_key(db, employee_id, digest)
                if messages is None:
                    return login("Ключ уже использован или заменён. Получите новый через /webkey.", key_url=key_url)
                await db.commit()
            session = auth.open_session(employee_id)
        if cleanup_key_messages and messages.chat_id is not None:
            await cleanup_key_messages(messages.chat_id, messages.command_message_id, messages.key_message_id)
        response = web.HTTPSeeOther("/app/")
        response.set_cookie(COOKIE, session, max_age=SESSION_TTL, secure=secure, httponly=True,
                            samesite="Strict", path="/app/")
        return response

    async def logout(request):
        auth.close_session(request.cookies.get(COOKIE, ""))
        response = web.HTTPSeeOther("/app/login")
        response.del_cookie(COOKIE, path="/app/")
        return response

    async def login_page(request):
        return login(key_url=key_url)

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
        web.get("/app/manifest.webmanifest", manifest, name="app-manifest"),
        web.get(r"/app/assets/{file:app\.css|app\.js|icon-(192|512)\.png}", asset, name="app-asset"),
        web.post("/app/logout", logout),
        web.get("/app/", dashboard),
        web.get("/app/tasks", tasks.index),
        web.post("/app/tasks", tasks.save),
        web.post("/app/tasks/bulk", tasks.bulk),
        web.post("/app/tasks/complete", tasks.complete_selected),
        web.get("/app/tasks/inbox", tasks.inbox),
        web.post("/app/tasks/inbox", tasks.read_inbox),
        web.post(r"/app/tasks/inbox/{id:[0-9]{1,10}}", tasks.read_one),
        web.get(r"/app/tasks/{id:[0-9]{1,10}}", tasks.detail),
        web.post(r"/app/tasks/{id:[0-9]{1,10}}", tasks.save),
        web.post(r"/app/tasks/{id:[0-9]{1,10}}/action", tasks.action),
        web.get("/app/finance", finance),
        web.get("/app/finance/contracts", payments.contract_index),
        web.post("/app/finance/contracts/batch", payments.record_selected),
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
        web.get("/app/map/settings", map_settings),
        web.post("/app/map/settings", map_save_settings),
        web.get("/app/map/litera", map_litera),
        web.post("/app/map/litera", map_save_litera),
    ])
