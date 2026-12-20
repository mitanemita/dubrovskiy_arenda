"""Кабинет оператора на общем веб-сервере бота."""
import asyncio
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from aiohttp import web
from sqlalchemy import select
from app.db.models import Notification
from app.db.enums import NotifStatus

from app.config import get_settings
from app.db.base import async_session_factory
from app.db.enums import LeaseStatus
from app.karta.karta import STATUS_BADGE
from app.services import (
    directory_service,
    expense_service,
    karta_service,
    lease_history,
    report_service,
    task_service,
)
from app.web import context as ctx
from app.web import directory as directory_forms
from app.web import finance as finance_forms
from app.web import payments, settings, tasks
from app.web.auth import (
    COOKIE,
    SESSION_TTL,
    Auth,
    client_ip,
    LoginLimit,
    Submissions,
)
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
    db, landlord = request[ctx.db], request[ctx.landlord]
    summary = await report_service.monthly_summary(db, landlord, month(request))
    unread = await task_service.count_task_notifications(db, landlord)
    today = finance_forms.today()
    expiring = await directory_service.expiring_leases(db, landlord, today)
    alert_class = "panel lease-expiry"
    alert_title = "Сроки договоров"
    alert_content = '<p>В ближайший месяц договоры не истекают.</p>'
    if expiring:
        alert_class += " lease-expiry--soon"
        alert_title = "Скоро истекают договоры"
        rows = "".join(
            f'<li><a href="/app/directory/leases/{lease.id}">Договор №{e(lease.contract_no)} · {e(tenant)}</a>'
            f'<span><time datetime="{lease.end_date.isoformat()}">{lease.end_date:%d.%m.%Y}</time> · '
            f'{"истекает сегодня" if lease.end_date == today else f"осталось дней: {(lease.end_date - today).days}"}'
            '</span></li>' for lease, tenant in expiring
        )
        alert_content = f'<ul>{rows}</ul>'
    return page("Обзор", f"""<div class="section-head"><h1>Обзор</h1><a href="/app/tasks/inbox">Напоминания ({unread})</a></div>
<div class="stack"><section class="{alert_class}" aria-labelledby="lease-expiry-title">
<h2 id="lease-expiry-title">{alert_title}</h2>{alert_content}</section>
{stats(summary)}<section class="panel"><h2>Рабочие разделы</h2>
<div class="grid quick-links"><a href="/app/finance/contracts">Отметить оплату</a><a href="/app/tasks">Открыть задачи</a>
<a href="/app/finance">Расходы и показания</a><a href="/app/map">Посмотреть карту</a></div></section></div>""", signed_in=True)


async def finance(request):
    db, landlord, period = request[ctx.db], request[ctx.landlord], month(request)
    expenses = await expense_service.list_expenses(db, landlord, period)
    debtors = await report_service.tenant_payment_status(db, landlord, period)
    summary = await report_service.monthly_summary(db, landlord, period, status=debtors)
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
    reviews = await db.scalars(select(Notification).where(
        Notification.landlord_id == landlord, Notification.type == "finance_review",
        Notification.status == NotifStatus.queued).order_by(Notification.id.desc()).limit(20))
    notices = "".join(f'<li>{e(row.subject)} · {e(row.body)}</li>' for row in reviews)
    if notices:
        blocks = (f'<section class="panel"><h2>Требуется сверка</h2><ul>{notices}</ul>'
                  '<a href="/app/tasks/inbox">Проверить уведомления</a></section>') + blocks
    if expenses:
        links = "".join(f'<li><a href="/app/finance/correct/expense/{x.id}">{finance_forms.EXPENSES[x.category]} · {x.amount} ₽</a></li>' for x in expenses)
        blocks += f'<section class="panel"><h2>Корректировки расходов</h2><ul>{links}</ul></section>'
    return page("Финансы", f"""<div class="section-head"><h1>Учёт и финансы</h1>
<form method="get" class="month-picker"><label>Месяц<input type="month" name="month" value="{period:%Y-%m}" required></label>
<button>Показать</button></form><a class="button" href="/app/finance/contracts?month={period:%Y-%m}">Оплаты по договорам</a></div><div class="stack">{stats(summary)}{await finance_forms.forms(request, period)}{blocks}</div>""", signed_in=True)


async def directory(request):
    db, landlord = request[ctx.db], request[ctx.landlord]
    service = directory_service
    period = month(request) if request.query.get("month") else None
    premises = await service.list_premises(db, landlord)
    occupants = await service.active_occupants(db, landlord)
    tenants = await service.list_tenants(db, landlord)
    leases = await service.list_leases(db, landlord)
    meters = await service.list_meters(db, landlord)
    premises_names = {x.id: service.premises_title(x) for x in premises}
    premises_literas = {x.id: x.litera for x in premises if x.litera}
    occupancy = request.query.get("occupancy", "all")
    if occupancy not in {"free", "occupied"}:
        occupancy = "all"
    else:
        premises = [x for x in premises if bool(occupants.get(x.id) or x.is_occupied) == (occupancy == "occupied")]
    tenant_names = {x.id: x.name for x in tenants}
    current_day = finance_forms.today()
    archived = [lease for lease in leases if lease.status == LeaseStatus.ended
                or (lease.end_date and lease.end_date < current_day)]
    archived_ids = {lease.id for lease in archived}
    history = await lease_history.for_month(db, landlord, archived, period) if period else {}
    current_leases, archived_leases = [], []
    for lease in leases:
        labels = [tenant_names.get(lease.tenant_id)]
        if litera := premises_literas.get(lease.premises_id):
            labels.append(f"Литера {litera}")
        if lease.end_date:
            labels.append(f"Окончание {lease.end_date:%d.%m.%Y}")
        if lease.id in history:
            info = history[lease.id]
            if not info.charges and not lease_history.overlaps(lease, period):
                continue
            labels.append(payments.month_summary(info))
        else:
            labels.append(f"День оплаты — {lease.payment_day}-е число")
        rows = archived_leases if lease.id in archived_ids else current_leases
        rows.append((lease.id, lease.contract_no, " · ".join(label for label in labels if label), ""))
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
        status_label = "Занято" if status == "occupied" else STATUS_BADGE.get(status)
        badge = f'<span class="status-chip">{e(status_label)}</span>' if status else ""
        metadata = f'<span class="metadata">{e(detail)}</span>' if detail else ""
        style = f' data-room-status="{status}"' if status else ""
        return (f'<article class="list-item directory-item" data-search-item{style}>'
                f'<details id="directory-{key}" data-directory-panel="{path}">'
                f'<summary>{e(title)} {badge}{metadata}</summary>'
                f'<div class="detail-body" data-panel-target><a href="{path}">Открыть карточку</a></div>'
                '</details></article>')

    blocks = []
    month_value = f"{period:%Y-%m}" if period else ""
    month_query = f"&amp;month={month_value}" if period else ""
    for title, kind, rows in sections:
        path_kind = "leases" if kind == "lease-history" else kind
        suffix = f"?month={month_value}" if period and kind == "lease-history" else ""
        items = "".join(card(f"/app/directory/{path_kind}/{item_id}{suffix}", f"{kind}-{item_id}", label, detail, status)
                        for item_id, label, detail, status in sorted(rows, key=lambda row: alphabetical(row[1])))
        filters = ""
        if kind == "lease-history":
            reset = f'<a href="?occupancy={occupancy}&amp;month=#directory-section-lease-history">Все месяцы</a>' if period else ""
            filters = f"""<form method="get" action="/app/directory#directory-section-lease-history" class="month-picker" data-month-picker>
<input type="hidden" name="occupancy" value="{occupancy}">
<label>Месяц действия договора<input type="month" name="month" value="{month_value}" required></label>
<button class="secondary">Показать</button>{reset}</form>"""
        if kind == "premises":
            filters = '<nav class="tabs" aria-label="Занятость помещений">' + "".join(
                f'<a href="?occupancy={key}{month_query}" {"aria-current=page" if key == occupancy else ""}>{name}</a>'
                for key, name in (("all", "Все"), ("free", "Свободные"), ("occupied", "Занятые"))
            ) + '</nav>'
        count = len(rows)
        add = "" if kind == "lease-history" else card(f"/app/directory/{kind}/new", f"{kind}-new", "Добавить")
        expanded = "month" in request.query if kind == "lease-history" else (kind == "premises" or count < 10)
        opened = " open" if expanded else ""
        empty = (f"За {period:%m.%Y} завершённых договоров нет."
                 if period and kind == "lease-history" else "Записей пока нет.")
        blocks.append(f'<details class="panel" id="directory-section-{kind}"{opened}>'
                      f'<summary>{title} · {count}</summary>{filters}{add}'
                      f'{items or f"<p>{empty}</p>"}</details>')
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
    db = request[ctx.db]
    try:
        litera = directory_service.normalize_litera(str(form.get("litera", "")), required=True) if action == "assign" else None
        await karta_service.update_technical_literas(db, request[ctx.landlord], contours, litera)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return invalid(str(exc))
    if wants_json:
        return web.json_response({"ok": True})
    return web.HTTPSeeOther("/app/map")


def _map_amount(value, unit, estimated=False):
    if value is None:
        return "Не указана"
    return f"{'≈ ' if estimated else ''}{value.replace('.', ',')} {unit}"


async def map_litera(request):
    data = await karta_service.technical_map_data(request[ctx.db], request[ctx.landlord])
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
        litera = room["litera"] if room else data["overrides"].get(contour_id)
        if not litera:
            continue
        key = karta_service._key(litera)
        names.setdefault(key, litera)
        number = data["room_numbers"][contour_id]
        label = f"№{number} · {contour['floor']} этаж"
        if room:
            shown.add(room["id"])
        if room and room["area"] is not None:
            label += " · " + _map_amount(room["area"], "м²", room.get("area_estimated"))
        if not room:
            label += " (без записи БД)"
        members[key].append(label)
    for row in data["rooms"]:
        if row["litera"] and row["id"] not in shown:
            key = karta_service._key(row["litera"])
            names.setdefault(key, row["litera"])
            area = " · " + _map_amount(row["area"], "м²", row.get("area_estimated")) if row["area"] is not None else ""
            detail = "запись на всю литеру" if row["litera_record"] else "без контура"
            members[key].append(f"{row['label']} ({detail}){area}")
    rows = []
    for key, name in sorted(names.items(), key=lambda item: alphabetical(item[1])):
        summary = summaries.get(key, {})
        area_text = _map_amount(summary.get("area"), "м²", summary.get("area_estimated"))
        fact_rate_text = _map_amount(summary.get("fact_rate"), "₽/м²", summary.get("area_estimated"))
        rate_text = _map_amount(summary.get("rate"), "₽/м²")
        if summary.get("rate_varies"):
            rate_text += " (разные)"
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
    db = request[ctx.db]
    try:
        name = directory_service.normalize_litera(str(form.get("litera", "")), required=True)
        fields = karta_service.LITERA_FIELDS | karta_service.LITERA_ACCOUNTING_FIELDS
        parameters = {field: str(form.get(field, "")).strip() for field in fields}
        if any(len(value) > 1000 for value in parameters.values()):
            raise ValueError("Параметр должен быть не длиннее 1000 символов.")
        await karta_service.update_litera_parameters(db, request[ctx.landlord], name, parameters)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return finance_forms.form_error(str(exc))
    return web.HTTPSeeOther("/app/map")


async def map_plan(request):
    html = await karta_service.render_technical_html(request[ctx.db], request[ctx.landlord])
    return web.Response(body=html, content_type="text/html", charset="utf-8")


def mount(app: web.Application, auth: Auth, public_url: str, *, is_allowed, landlord_id, operator_id, is_admin, key_url="", cleanup_key_messages=None):
    url = urlsplit(public_url)
    origin = f"{url.scheme}://{url.netloc}"
    secure = url.scheme == "https"
    submissions = Submissions(get_settings().bot_token)
    login_lock = asyncio.Lock()
    limiter = LoginLimit()
    proxies = {v.strip() for v in get_settings().trusted_proxy_ips.split(",") if v.strip()}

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
                if not token:
                    raise web.HTTPSeeOther("/app/login")
                async with async_session_factory() as lookup:
                    employee_id = await auth.user(lookup, token)
                if employee_id is None or not await is_allowed(employee_id):
                    raise web.HTTPSeeOther("/app/login")
                async with async_session_factory() as db:
                    landlord = await landlord_id(db, employee_id)
                    if landlord is None:
                        raise web.HTTPServiceUnavailable(text="Рабочая база ещё не настроена.")
                    request[ctx.db], request[ctx.landlord] = db, landlord
                    request[ctx.new_submission] = lambda purpose="": submissions.begin(token, purpose)
                    request[ctx.valid_submission] = lambda key: submissions.valid(token, key, request.path)
                    if request.path.startswith(("/app/settings", "/app/directory/landlord/")):
                        request[ctx.is_admin] = await is_admin(db, employee_id)
                        if request.method == "POST" and not request[ctx.is_admin]:
                            raise web.HTTPForbidden(text="Для изменения финансовых настроек нужны права администратора.")
                    if request.method == "POST":
                        request[ctx.operator_id] = await operator_id(db, employee_id)
                    response = await handler(request)
        except web.HTTPException as exc:
            response = exc
        response.headers["Content-Security-Policy"] = "object-src 'none'; base-uri 'none'; form-action 'self'"
        if secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Robots-Tag"] = "noindex"
        # Браузер подставляет Origin: null для POST HTML-формы при no-referrer.
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "SAMEORIGIN" if request.path == "/app/map/plan" else "DENY"
        if isinstance(response, web.HTTPException):
            raise response
        return response

    async def login_start(request):
        if not limiter.allow(client_ip(request, proxies)):
            raise web.HTTPTooManyRequests(headers={"Retry-After": "60"})
        data = await request.post()
        digest = digest_key(str(data.get("access_key", "")).strip())
        employee_id = None
        if digest is not None:
            async with async_session_factory() as db:
                employee_id = await key_owner(db, digest)
        if employee_id is None or not await is_allowed(employee_id):
            return login("Ключ не подходит. Проверьте его или получите новый.", key_url=key_url)
        async with login_lock:
            async with async_session_factory() as db:
                messages = await consume_key(db, employee_id, digest)
                if messages is None:
                    return login("Ключ уже использован или заменён. Получите новый через /webkey.", key_url=key_url)
                session = await auth.open_session(db, employee_id)
                await db.commit()
        if cleanup_key_messages and messages.chat_id is not None:
            await cleanup_key_messages(messages.chat_id, messages.command_message_id, messages.key_message_id)
        response = web.HTTPSeeOther("/app/")
        response.set_cookie(COOKIE, session, max_age=SESSION_TTL, secure=secure, httponly=True,
                            samesite="Strict", path="/app/")
        return response

    async def logout(request):
        await auth.close_session(request[ctx.db], request.cookies.get(COOKIE, ""))
        await request[ctx.db].commit()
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
