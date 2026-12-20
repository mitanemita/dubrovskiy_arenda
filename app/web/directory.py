"""Карточки справочников и формы, работающие с текущими записями."""
import re
from collections import Counter
from datetime import date
from decimal import Decimal

from aiohttp import web
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.enums import LeaseStatus, OrgType
from app.db.models import Landlord, Lease, Meter, Premises, PropertySite, Tenant
from app.services import directory_service as service
from app.services import karta_service, technical_seed
from app.web import context as ctx, revisions
from app.services import terms
from app.web.finance import form_error, today
from app.web.pages import alphabetical, e, page
from app.web.payments import amount, selected_month

TITLES = {"premises": "Помещение", "tenants": "Арендатор", "leases": "Договор", "meters": "Счётчик",
          "landlord": "Реквизиты арендодателя"}
ORG = {OrgType.ooo.value: "ООО / юрлицо", OrgType.ip.value: "ИП", OrgType.fiz.value: "Физическое лицо"}
DELETE = {"premises": service.delete_premises, "tenants": service.delete_tenant,
          "leases": service.delete_lease, "meters": service.delete_meter}
MODELS = {"premises": Premises, "tenants": Tenant, "leases": Lease, "meters": Meter}
LIMITS = {"name": 500, "label": 500, "email": 255, "phone": 32, "kpp": 9, "inn": 12,
          "site": 120, "litera": 32, "serial_no": 64, "ogrn": 15, "bik": 9, "account": 20,
          "corr_account": 20, "contract_no": 100}
DEFAULT_LEASE_MONTHS = 11
MAX_LEASE_MONTHS = 120


def value(data, key):
    raw = str(data.get(key, "")).strip()
    if len(raw) > LIMITS.get(key, 500):
        raise ValueError(f"Допустимая длина поля — до {LIMITS.get(key, 500)} символов.")
    return raw


def select_field(name, title, choices, current="", *, required=True):
    options = "".join(
        f'<option value="{e(key)}" {"selected" if str(key) == str(current) else ""}>{e(label)}</option>'
        for key, label in sorted(choices.items(), key=lambda item: (item[0] != "", alphabetical(item[1])))
    )
    return f'<label>{e(title)}<select name="{e(name)}" {"required" if required else ""}>{options}</select></label>'


def text_fields(fields, current, *, required=("name", "inn", "contract_no", "label")):
    return "".join(
        f'<label>{e(title)}<input name="{e(key)}" value="{e(current.get(key))}" maxlength="{LIMITS.get(key, 500)}"'
        f' {"required" if key in required else ""}></label>'
        for key, title in fields.items()
    )


def lease_term_field(lease):
    start = (lease.start_date or lease.contract_date) if lease else None
    end = lease.end_date if lease else None
    months = "" if lease else DEFAULT_LEASE_MONTHS
    if end:
        saved_months = (end.year - start.year) * 12 + end.month - start.month
        if 1 <= saved_months <= MAX_LEASE_MONTHS and service.shift_months(start, saved_months) == end:
            months = saved_months
    displayed_end = f"{end:%d.%m.%Y}" if end else "Не указана" if lease else "Рассчитается по дате договора"
    return f'''<fieldset class="lease-term" data-lease-term data-start-date="{e(start)}"><legend>Срок договора, мес.</legend>
<div class="lease-term-stepper">
<button type="button" class="secondary" data-lease-step="-1" aria-label="Убавить месяц" hidden>−</button>
<input type="number" inputmode="numeric" name="lease_months" aria-label="Срок договора в месяцах"
       min="1" max="{MAX_LEASE_MONTHS}" value="{months}" {"required" if lease is None else ""}>
<button type="button" class="secondary" data-lease-step="1" aria-label="Прибавить месяц" hidden>+</button>
</div><p class="metadata">Дата окончания: <output aria-live="polite">{displayed_end}</output></p></fieldset>'''


def lease_end_from_term(start, months):
    if not re.fullmatch(r"[0-9]{1,3}", months) or not 1 <= int(months) <= MAX_LEASE_MONTHS:
        raise ValueError(f"Укажите срок от 1 до {MAX_LEASE_MONTHS} месяцев.")
    try:
        return service.shift_months(start, int(months))
    except ValueError as exc:
        raise ValueError("Укажите допустимый срок договора.") from exc


def lease_actions(lease, path, day):
    finish = ""
    if lease.status == LeaseStatus.active and (lease.start_date or lease.contract_date) <= day:
        finish = f'''<details><summary class="button secondary">Завершить договор</summary>
<p>Договор сразу перейдёт в историю. Начисления и оплаты останутся доступны.</p>
<form method="post" action="{path}" data-inline>{revisions.field(revisions.version(lease))}
<button name="action" value="finish">Подтвердить завершение</button></form></details>'''
    return f'''<section class="panel stack">{finish}<details><summary class="button secondary">Удалить договор</summary>
<p>Удалить можно договор без начислений и оплат.</p>
<form method="post" action="{path}" data-inline>{revisions.field(revisions.version(lease))}
<button name="action" value="delete">Подтвердить удаление</button></form></details></section>'''


async def lease_litera_field(db, landlord_id, premises, lease):
    groups = service.lease_literas(premises)
    duplicates = Counter(choice.split(":", 2)[2] for choice in groups)
    sites = dict((await db.execute(select(PropertySite.id, PropertySite.name).where(
        PropertySite.landlord_id == landlord_id,
    ))).all())
    choices = {"": "Выберите литеру"}
    selected = lease.premises_id if lease else ""
    for choice, rooms in groups.items():
        _, site, key = choice.split(":", 2)
        parents = [room for room in rooms if service.whole_litera_record(room)]
        preferred = parents[0] if len(parents) == 1 else rooms[0]
        label = f"Литера {preferred.litera}"
        if duplicates[key] > 1:
            label += f" · {sites.get(int(site), 'без площадки')}"
        choices[choice] = label
        if any(room.id == selected for room in rooms):
            if len(rooms) == 1 or (len(parents) == 1 and preferred.id == selected):
                selected = choice
            else:
                choices[selected] = f"{label} · текущая привязка"
    choices.update({room.id: f"Без литеры · {room.label}" for room in premises
                    if (not groups or room.id == selected) and not service.litera_key(room.litera)})
    return select_field("premises_id", "Литера", choices, selected)


async def owned(request, kind, key, *, lock=False):
    model = MODELS[kind]
    query = select(model).where(model.id == key)
    if kind == "leases":
        query = query.join(Tenant).where(Tenant.landlord_id == request[ctx.landlord])
    elif kind == "meters":
        query = query.join(Premises).where(Premises.landlord_id == request[ctx.landlord])
    else:
        query = query.where(model.landlord_id == request[ctx.landlord])
    obj = await request[ctx.db].scalar(query.with_for_update(of=model).execution_options(populate_existing=True) if lock else query.execution_options(populate_existing=True))
    if obj is None:
        raise web.HTTPNotFound()
    return obj


async def edit(request):
    db, landlord = request[ctx.db], request[ctx.landlord]
    kind = request.match_info["kind"]
    record_id = request.match_info.get("id")
    obj = await owned(request, kind, int(record_id)) if record_id else None
    if kind == "landlord":
        obj = await service.get_landlord(db, landlord)
    if kind in {"premises", "tenants", "landlord"}:
        fields = {"premises": service.PREMISES_FIELDS, "tenants": service.TENANT_FIELDS,
                  "landlord": service.LANDLORD_FIELDS}[kind]
        current = {key: getattr(obj, key, "") for key in fields}
        if kind == "premises":
            if obj and obj.site_id:
                site = await db.get(PropertySite, obj.site_id)
                current["site"] = site.name if site else ""
            fields_html = text_fields(fields, current)
            if obj and obj.area_estimated:
                fields_html += '<p class="metadata">≈ Площадь указана приблизительно</p>'
            fields_html += select_field("readiness", "Готовность", {"": "Не указана", **service.READINESS_LABELS},
                                        (obj.readiness or "") if obj else "ready", required=False)
            taken_contours = set(await db.scalars(select(Premises.map_contour_id).where(
                Premises.landlord_id == landlord, Premises.map_contour_id.is_not(None),
            )))
            selected_contour = obj.map_contour_id if obj else None
            choices = {"": "Не привязан"}
            choices.update({key: technical_seed.title(entry) for key, entry in sorted(
                technical_seed.catalogue().items(),
                key=lambda pair: (pair[1]["floor"], pair[1]["plan"], pair[1]["number"]),
            ) if key not in taken_contours or key == selected_contour})
            fields_html += select_field("map_contour_id", "Контур карты Краснодара", choices,
                                        selected_contour or "", required=False)
        else:
            fields_html = text_fields(fields, current)
            if kind == "tenants" and obj is None:
                fields_html += select_field("type", "Организационная форма", ORG)
    else:
        premises = await service.list_premises(db, landlord)
        if kind == "leases":
            fields_html = await lease_litera_field(db, landlord, premises, obj)
            fields_html += text_fields({"rent_amount": "Аренда, ₽/мес", "payment_day": "День оплаты"},
                                       {"rent_amount": obj.rent_amount if obj else "", "payment_day": obj.payment_day if obj else 5})
            if obj is None:
                tenants = await service.list_tenants(db, landlord)
                fields_html += select_field("tenant_id", "Арендатор", {"": "Выберите арендатора", **{t.id: t.name for t in tenants}})
                fields_html += text_fields({"contract_no": "Номер договора"}, {})
                fields_html += '<label>Дата договора<input type="date" name="contract_date" max="9999-12-31" required></label>'
            else:
                suffix = ""
                if request.query.get("month"):
                    try:
                        period = selected_month(request.query["month"])
                    except ValueError as exc:
                        return form_error(str(exc))
                    suffix = f"?month={period:%Y-%m}"
                fields_html += f'<p><a href="/app/finance/contracts/{obj.id}{suffix}">Начисления и оплаты по договору</a></p>'
            fields_html += lease_term_field(obj)
        else:
            choices = {"": "Выберите помещение", **{p.id: service.premises_title(p) for p in premises}}
            if obj:
                fields_html = (f'<p>Помещение: {e(choices.get(obj.premises_id))}</p>'
                               f'<input type="hidden" name="premises_id" value="{obj.premises_id}">')
            else:
                fields_html = select_field("premises_id", "Помещение", choices)
            fields_html += text_fields({"serial_no": "Серийный номер", "label": "Название (необязательно)", "coefficient": "Коэффициент"},
                                       {key: getattr(obj, key, "") for key in ("serial_no", "label", "coefficient")}, required=())
    if kind == "landlord" and not request[ctx.is_admin]:
        return page(TITLES[kind], '<p>Изменение доступно администратору.</p>'
                    + '<fieldset disabled>' + fields_html + '</fieldset>', signed_in=True)
    action = f"/app/directory/{kind}/{record_id or 'new'}"
    delete = ""
    if kind == "leases" and obj:
        delete = lease_actions(obj, action, today())
    elif record_id:
        delete = f"""<section class="panel"><details><summary>Удаление записи</summary>
<p>Связанные записи могут быть удалены вместе с этой записью. Действие необратимо.</p>
<form method="post" action="{action}" data-inline>{revisions.field(revisions.version(obj))}<label>Введите УДАЛИТЬ<input name="confirmation" required autocomplete="off"></label>
<button name="action" value="delete">Подтвердить удаление</button></form></details></section>"""
    title = f"Договор №{obj.contract_no}" if kind == "leases" and obj else TITLES[kind]
    return page(title, f"""<div class="section-head"><h1>{e(title)}</h1><a href="/app/directory">Справочники</a></div>
<div class="stack" data-directory-content><section class="panel">
<form method="post" action="{action}" data-inline>{revisions.field(revisions.version(obj))}<div class="grid">{fields_html}</div>
<button>Сохранить</button></form></section>{delete}</div>""", signed_in=True)


def object_id(data, field):
    raw = value(data, field)
    if not re.fullmatch(r"[0-9]{1,10}", raw) or not 0 < int(raw) < 2**31:
        raise ValueError("Выберите запись из списка.")
    return int(raw)


async def save(request):
    kind = request.match_info["kind"]
    record_id = request.match_info.get("id")
    data = await request.post()
    db, landlord = request[ctx.db], request[ctx.landlord]
    if kind == "premises":
        await db.scalar(select(Landlord.id).where(Landlord.id == landlord).with_for_update())
    obj = await owned(request, kind, int(record_id), lock=True) if record_id else None
    if kind == "landlord":
        obj = await db.get(Landlord, landlord, with_for_update=True, populate_existing=True)
    if obj is not None:
        revisions.verify(data, revisions.version(obj), request.path)
    try:
        action = data.get("action")
        if action == "delete":
            if obj is None or (kind != "leases" and value(data, "confirmation") != "УДАЛИТЬ"):
                raise ValueError("Подтвердите удаление записи.")
            await DELETE[kind](db, obj.id)
        elif action == "finish":
            if kind != "leases" or obj is None:
                raise web.HTTPBadRequest()
            await service.end_lease_early(db, obj, today())
        elif kind == "premises":
            raw_area = value(data, "area")
            area = amount(raw_area) if raw_area else None
            if area is not None and not 0 < area < Decimal("100000000"):
                raise ValueError("Укажите площадь от 0,01 до 99 999 999,99 м².")
            if obj is None:
                obj = await service.create_premises(db, landlord_id=landlord, label=value(data, "label"), area=area,
                                                    address=value(data, "address") or None, litera=value(data, "litera"))
                await db.flush()
            for field in service.PREMISES_FIELDS:
                raw = str(area) if field == "area" and area is not None else value(data, field)
                await service.update_premises_field(db, obj.id, field, raw, sync_map=False)
            readiness = value(data, "readiness")
            if readiness and readiness not in service.READINESS_LABELS:
                raise ValueError("Выберите допустимую готовность.")
            obj.readiness = readiness or None
            if "map_contour_id" in data:
                contour = value(data, "map_contour_id")
                if contour != (obj.map_contour_id or ""):
                    if not contour:
                        technical_seed.detach_reference(obj)
                    else:
                        site = await db.get(PropertySite, obj.site_id) if obj.site_id else None
                        if not site or site.template_key != "krasnodar" or contour not in technical_seed.catalogue():
                            raise ValueError("Для привязки контура выберите площадку Краснодар и контур из списка.")
                        technical_seed.assign_reference(obj, contour)
            await karta_service.sync_directory_room(db, obj)
        elif kind == "tenants":
            fields = {key: value(data, key) for key in service.TENANT_FIELDS}
            if obj is None:
                org = value(data, "type")
                if org not in ORG:
                    raise ValueError("Укажите организационную форму.")
                obj = await service.create_tenant(db, landlord_id=landlord, type=OrgType(org), name=fields["name"], inn=fields["inn"])
                await db.flush()
            for field, raw in fields.items():
                await service.update_tenant_field(db, obj.id, field, raw)
        elif kind == "landlord":
            current = await service.get_landlord(db, landlord)
            for field in service.LANDLORD_FIELDS:
                raw = value(data, field)
                if raw != (getattr(current, field) or ""):
                    await service.update_landlord_field(db, landlord, field, raw)
        else:
            if kind == "leases":
                choice = value(data, "premises_id")
                premises = (await service.resolve_lease_litera(db, landlord, choice) if choice.startswith("litera:")
                            else await owned(request, "premises", object_id(data, "premises_id")))
                current_day = today()
                day = object_id(data, "payment_day")
                rent = amount(value(data, "rent_amount"))
                months = value(data, "lease_months")
                if obj:
                    await service.update_lease(db, obj.id, rent_amount=rent, payment_day=day, premises_id=premises.id)
                    if months:
                        end_date = lease_end_from_term(obj.start_date or obj.contract_date, months)
                        await service.set_lease_end(db, obj, end_date, today=current_day)
                else:
                    tenant = await owned(request, "tenants", object_id(data, "tenant_id"))
                    try:
                        contract_date = date.fromisoformat(value(data, "contract_date"))
                    except ValueError as exc:
                        raise ValueError("Укажите дату договора.") from exc
                    end_date = lease_end_from_term(contract_date, months if "lease_months" in data else str(DEFAULT_LEASE_MONTHS))
                    obj = await service.create_lease(db, tenant_id=tenant.id, premises_id=premises.id,
                                                     rent_amount=rent, payment_day=day, contract_date=contract_date,
                                                     contract_no=value(data, "contract_no"), end_date=end_date)
                await service.end_expired_leases(db, [obj], current_day)
            else:
                premises = await owned(request, "premises", object_id(data, "premises_id"))
                raw = value(data, "coefficient").replace(",", ".")
                if raw and not re.fullmatch(r"[0-9]{1,2}(?:\.[0-9]{1,4})?", raw):
                    raise ValueError("Укажите коэффициент с точностью до четырёх знаков.")
                coeff = Decimal(raw) if raw else None
                if coeff is not None and coeff <= 0:
                    raise ValueError("Коэффициент должен быть больше нуля.")
                serial, label = value(data, "serial_no") or None, value(data, "label") or None
                if obj:
                    if obj.premises_id != premises.id:
                        raise ValueError("У существующего счётчика нельзя изменить помещение.")
                    if obj.coefficient != coeff:
                        terms.record(db, landlord, f"meter/{obj.id}", coeff if coeff is not None else "default")
                    obj.serial_no, obj.label, obj.coefficient = serial, label, coeff
                else:
                    await service.create_meter(db, premises_id=premises.id, serial_no=serial, label=label, coefficient=coeff)
        await db.commit()
    except ValueError as exc:
        await db.rollback()
        return form_error(str(exc))
    except IntegrityError:
        await db.rollback()
        return form_error("Не удалось сохранить запись. Проверьте связанные записи и повторите действие.")
    return web.HTTPSeeOther("/app/directory")
