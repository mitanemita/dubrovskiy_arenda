"""Карточки справочников и формы, работающие с текущими записями."""
from datetime import date
from decimal import Decimal
import re

from aiohttp import web
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.enums import OrgType
from app.db.models import Landlord, Lease, Meter, Premises, PropertySite, Tenant
from app.services import directory_service as service
from app.services import karta_service, technical_seed
from app.web.finance import form_error, today
from app.web.pages import alphabetical, e, page
from app.web.payments import amount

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


async def owned(request, kind, key, *, lock=False):
    model = MODELS[kind]
    query = select(model).where(model.id == key)
    if kind == "leases":
        query = query.join(Tenant).where(Tenant.landlord_id == request["landlord"])
    elif kind == "meters":
        query = query.join(Premises).where(Premises.landlord_id == request["landlord"])
    else:
        query = query.where(model.landlord_id == request["landlord"])
    obj = await request["db"].scalar(query.with_for_update(of=model) if lock else query)
    if obj is None:
        raise web.HTTPNotFound()
    return obj


async def edit(request):
    db, landlord = request["db"], request["landlord"]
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
        choices = {"": "Выберите помещение", **{p.id: service.premises_title(p) for p in premises}}
        if kind == "meters" and obj:
            fields_html = f'<p>Помещение: {e(choices.get(obj.premises_id))}</p><input type="hidden" name="premises_id" value="{obj.premises_id}">'
        else:
            fields_html = select_field("premises_id", "Помещение", choices, obj.premises_id if obj else "")
        if kind == "leases":
            fields_html += text_fields({"rent_amount": "Аренда, ₽/мес", "payment_day": "День оплаты"},
                                       {"rent_amount": obj.rent_amount if obj else "", "payment_day": obj.payment_day if obj else 5})
            if obj is None:
                tenants = await service.list_tenants(db, landlord)
                fields_html += select_field("tenant_id", "Арендатор", {"": "Выберите арендатора", **{t.id: t.name for t in tenants}})
                fields_html += text_fields({"contract_no": "Номер договора"}, {})
                fields_html += f'''<label>Дата договора<input type="date" name="contract_date" max="9999-12-31" required></label>
<fieldset class="lease-term"><legend>Срок договора, мес.</legend><div class="lease-term-stepper">
<button type="button" class="secondary" data-lease-step="-1" aria-label="Убавить месяц" hidden>−</button>
<input type="number" inputmode="numeric" name="lease_months" aria-label="Срок договора в месяцах"
       min="1" max="{MAX_LEASE_MONTHS}" value="{DEFAULT_LEASE_MONTHS}" required>
<button type="button" class="secondary" data-lease-step="1" aria-label="Прибавить месяц" hidden>+</button>
</div></fieldset>'''
            else:
                fields_html += f'<p><a href="/app/finance/contracts/{obj.id}">Начисления и оплаты по договору</a></p>'
            start_date = (obj.start_date or obj.contract_date) if obj else None
            fields_html += (f'<label>Дата окончания договора<input type="date" name="end_date" '
                            f'value="{e(obj.end_date if obj else "")}" min="{e(start_date)}" max="9999-12-31"></label>')
        else:
            fields_html += text_fields({"serial_no": "Серийный номер", "label": "Название (необязательно)", "coefficient": "Коэффициент"},
                                       {key: getattr(obj, key, "") for key in ("serial_no", "label", "coefficient")}, required=())
    action = f"/app/directory/{kind}/{record_id or 'new'}"
    delete = ""
    if record_id:
        delete = f"""<section class="panel"><details><summary>Удаление записи</summary>
<p>Связанные записи могут быть удалены вместе с этой записью. Действие необратимо.</p>
<form method="post" action="{action}" data-inline><label>Введите УДАЛИТЬ<input name="confirmation" required autocomplete="off"></label>
<button name="action" value="delete">Подтвердить удаление</button></form></details></section>"""
    title = TITLES[kind]
    lease_term = " data-lease-term" if kind == "leases" and obj is None else ""
    return page(title, f"""<div class="section-head"><h1>{title}</h1><a href="/app/directory">Справочники</a></div>
<div class="stack" data-directory-content><section class="panel">
<form method="post" action="{action}" data-inline{lease_term}><div class="grid">{fields_html}</div>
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
    db, landlord = request["db"], request["landlord"]
    if kind == "premises":
        await db.scalar(select(Landlord.id).where(Landlord.id == landlord).with_for_update())
    obj = await owned(request, kind, int(record_id), lock=True) if record_id else None
    try:
        if data.get("action") == "delete":
            if obj is None or value(data, "confirmation") != "УДАЛИТЬ":
                raise ValueError("Подтвердите удаление записи.")
            await DELETE[kind](db, obj.id)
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
            premises = await owned(request, "premises", object_id(data, "premises_id"))
            if kind == "leases":
                day = object_id(data, "payment_day")
                rent = amount(value(data, "rent_amount"))
                raw_end_date = value(data, "end_date")
                try:
                    end_date = date.fromisoformat(raw_end_date) if raw_end_date else None
                except ValueError as exc:
                    raise ValueError("Укажите правильную дату окончания договора.") from exc
                if obj:
                    if "end_date" in data:
                        await service.set_lease_end(db, obj, end_date)
                    await service.update_lease(db, obj.id, rent_amount=rent, payment_day=day, premises_id=premises.id)
                else:
                    tenant = await owned(request, "tenants", object_id(data, "tenant_id"))
                    try:
                        contract_date = date.fromisoformat(value(data, "contract_date"))
                    except ValueError as exc:
                        raise ValueError("Укажите дату договора.") from exc
                    if end_date is None:
                        months = value(data, "lease_months") or str(DEFAULT_LEASE_MONTHS)
                        if not re.fullmatch(r"[0-9]{1,3}", months) or not 1 <= int(months) <= MAX_LEASE_MONTHS:
                            raise ValueError(f"Укажите срок от 1 до {MAX_LEASE_MONTHS} месяцев.")
                        try:
                            end_date = service.shift_months(contract_date, int(months))
                        except ValueError as exc:
                            raise ValueError("Укажите допустимую дату окончания договора.") from exc
                    obj = await service.create_lease(db, tenant_id=tenant.id, premises_id=premises.id,
                                                     rent_amount=rent, payment_day=day, contract_date=contract_date,
                                                     contract_no=value(data, "contract_no"), end_date=end_date)
                await service.end_expired_leases(db, [obj], today())
            else:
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
