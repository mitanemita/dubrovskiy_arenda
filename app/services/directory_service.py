"""Справочники: создание и выборка помещений, арендаторов, договоров, счётчиков.

Вводятся оператором через бота (инлайн-мастера). Вся бизнес-валидация — здесь,
чтобы её можно было покрыть тестами независимо от Telegram-слоя.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date
from decimal import Decimal
import re

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import LeaseStatus, OrgType
from app.db.models import Charge, Landlord, Lease, Meter, MeterReading, Payment, Premises, PropertySite, Tenant
from app.services import terms
from app.domain.money import stored_amount
from app.services.notification_service import close_lease_reminders

# Реквизиты арендодателя, правимые через бота: поле -> (подпись, тип валидации)
LANDLORD_FIELDS: dict[str, str] = {
    "name": "Наименование",
    "inn": "ИНН",
    "kpp": "КПП",
    "ogrn": "ОГРН/ОГРНИП",
    "address": "Адрес",
    "bank_name": "Банк",
    "bik": "БИК",
    "account": "Расчётный счёт",
    "corr_account": "Корр. счёт",
}


def _clean_inn(inn: str) -> str:
    """Проверяет ИНН: только цифры, длина 10 (юрлицо) или 12 (ИП/физлицо)."""
    digits = inn.strip()
    if not digits.isdigit() or len(digits) not in (10, 12):
        raise ValueError("ИНН должен состоять из 10 или 12 цифр.")
    return digits


# --- Реквизиты арендодателя ------------------------------------------------
async def get_landlord(session: AsyncSession, landlord_id: int) -> Landlord | None:
    return await session.get(Landlord, landlord_id)


async def update_landlord_field(session: AsyncSession, landlord_id: int, field: str, value: str) -> Landlord:
    """Обновляет одно поле реквизитов арендодателя (с валидацией по полю)."""
    if field not in LANDLORD_FIELDS:
        raise ValueError(f"Недопустимое поле: {field}")
    value = value.strip()
    if field in ("name",) and not value:
        raise ValueError("Наименование не может быть пустым.")
    if field == "inn":
        value = _clean_inn(value)
    if field == "kpp" and value and (not value.isdigit() or len(value) != 9):
        raise ValueError("КПП должен состоять из 9 цифр.")
    if field == "bik" and value and (not value.isdigit() or len(value) != 9):
        raise ValueError("БИК должен состоять из 9 цифр.")
    if field in ("account", "corr_account") and value and (not value.isdigit() or len(value) != 20):
        raise ValueError("Номер счёта должен состоять из 20 цифр.")
    landlord = await session.get(Landlord, landlord_id)
    if landlord is None:
        raise ValueError("Арендодатель не найден.")
    setattr(landlord, field, value or None)
    return landlord


# --- Помещения -------------------------------------------------------------
READINESS_LABELS = {
    "ready": "Готово к сдаче",
    "notready": "Не готово к сдаче",
    "closed": "Не сдаётся",
    "tech": "Техническое",
    "build": "Стройка",
}
LITERA_MAX_LEN = 32


def normalize_litera(value: str | None, *, required: bool = False) -> str | None:
    """Литера помещения: свободный текст (у разных баз свои литеры), без лишних пробелов.

    Со списком литер карты НЕ сверяется. Пустое значение -> None (или ошибка, если required).
    """
    litera = " ".join((value or "").split())
    if not litera:
        if required:
            raise ValueError("Укажите литеру помещения.")
        return None
    if len(litera) > LITERA_MAX_LEN:
        raise ValueError(f"Литера слишком длинная (до {LITERA_MAX_LEN} символов).")
    return litera


def premises_title(premises: Premises) -> str:
    """Подпись помещения для списков и карточек: «лит. К1 · Склад» или просто название."""
    return f"лит. {premises.litera} · {premises.label}" if premises.litera else premises.label


def litera_key(value: str | None) -> str:
    key = "".join((value or "").split()).upper().translate(str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ"))
    return "Г3" if key == "ГЗ" else key


def lease_literas(premises: list[Premises]) -> dict[str, list[Premises]]:
    parents = {room.id: room for room in premises if room.site_id is None}
    linked_sites: dict[int, set[int]] = {}
    for room in premises:
        parent = parents.get(room.lease_scope_id)
        if parent and room.site_id is not None and litera_key(parent.litera) == litera_key(room.litera):
            linked_sites.setdefault(parent.id, set()).add(room.site_id)
    groups: dict[str, list[Premises]] = {}
    for room in premises:
        if key := litera_key(room.litera):
            inferred = linked_sites.get(room.id, set())
            site_id = room.site_id or (next(iter(inferred)) if len(inferred) == 1 else 0)
            groups.setdefault(f"litera:{site_id}:{key}", []).append(room)
    return groups


def whole_litera_record(room: Premises) -> bool:
    if room.map_contour_id or room.lease_scope_id:
        return False
    label = re.sub(r"^краснодар(?:\s*[,.:–—-]\s*|\s+)", "", room.label.strip(), count=1, flags=re.I)
    label = re.sub(r"^литера\s+", "", label, flags=re.I)
    return bool(room.litera and litera_key(label) == litera_key(room.litera))


async def resolve_lease_litera(session: AsyncSession, landlord_id: int, choice: str) -> Premises:
    """Use the whole-litera record as the contract's single accounting target."""
    await session.scalar(select(Landlord.id).where(Landlord.id == landlord_id).with_for_update())
    rooms = lease_literas(await list_premises(session, landlord_id)).get(choice)
    if not rooms:
        raise ValueError("Выберите литеру из списка.")
    parents = [room for room in rooms if whole_litera_record(room)]
    if len(parents) > 1:
        linked = {room.lease_scope_id for room in rooms if room.lease_scope_id}
        parents = [room for room in parents if room.id in linked]
        if len(parents) != 1:
            raise ValueError("Для этой литеры есть несколько общих записей. Проверьте справочник помещений.")
    if len(rooms) == 1:
        return rooms[0]
    if parents:
        parent = parents[0]
    else:
        sample = rooms[0]
        parent = Premises(landlord_id=landlord_id, site_id=sample.site_id,
                          litera=sample.litera, label=sample.litera)
        session.add(parent)
        await session.flush()
    for room in rooms:
        if room.id != parent.id and not whole_litera_record(room):
            room.lease_scope_id = parent.id
    return parent


async def create_premises(
    session: AsyncSession,
    *,
    landlord_id: int,
    label: str,
    address: str | None = None,
    area: Decimal | None = None,
    is_occupied: bool = False,
    litera: str | None = None,
) -> Premises:
    label = label.strip()
    if not label:
        raise ValueError("Название помещения не может быть пустым.")
    if area is not None and area <= 0:
        raise ValueError("Площадь должна быть больше нуля.")
    premises = Premises(
        landlord_id=landlord_id, label=label, address=address, area=area, is_occupied=is_occupied,
        litera=normalize_litera(litera), readiness="ready",
    )
    session.add(premises)
    return premises


async def list_premises(session: AsyncSession, landlord_id: int) -> list[Premises]:
    result = await session.execute(
        select(Premises).where(Premises.landlord_id == landlord_id).order_by(Premises.id)
    )
    return list(result.scalars().all())


async def active_occupants(session: AsyncSession, landlord_id: int) -> dict[int, list[str]]:
    """Кто занимает помещения: {premises_id: [имена арендаторов по активным договорам]}."""
    rows = (await session.execute(
        select(Lease.premises_id, Tenant.name)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Tenant.landlord_id == landlord_id, Lease.status == LeaseStatus.active)
        .order_by(Lease.premises_id)
    )).all()
    result: dict[int, list[str]] = {}
    for pid, name in rows:
        result.setdefault(pid, []).append(name)
    if result:
        scope_rooms = (await session.execute(select(Premises.id, Premises.lease_scope_id).where(
            Premises.landlord_id == landlord_id, Premises.lease_scope_id.in_(tuple(result)),
        ))).all()
        for room_id, scope_id in scope_rooms:
            result[room_id] = list(dict.fromkeys([*result.get(room_id, []), *result[scope_id]]))
    return result


# --- Арендаторы ------------------------------------------------------------
async def create_tenant(
    session: AsyncSession,
    *,
    landlord_id: int,
    name: str,
    type: OrgType,
    inn: str,
    kpp: str | None = None,
    address: str | None = None,
    email: str | None = None,
    phone: str | None = None,
) -> Tenant:
    name = name.strip()
    if not name:
        raise ValueError("Наименование арендатора не может быть пустым.")
    tenant = Tenant(
        landlord_id=landlord_id,
        name=name,
        type=type,
        inn=_clean_inn(inn),
        kpp=kpp,
        address=address,
        email=email,
        phone=phone,
    )
    session.add(tenant)
    return tenant


async def list_tenants(session: AsyncSession, landlord_id: int) -> list[Tenant]:
    result = await session.execute(
        select(Tenant).where(Tenant.landlord_id == landlord_id).order_by(Tenant.id)
    )
    return list(result.scalars().all())


# --- Договоры --------------------------------------------------------------
def shift_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))


def validate_lease_end(end_date: date | None, start_date: date) -> None:
    if end_date is not None and end_date < start_date:
        raise ValueError("Дата окончания должна быть не раньше начала договора.")


async def _write_lease_end(session: AsyncSession, lease: Lease, end_date: date | None) -> None:
    lease.end_date = end_date
    lease.end_reminded_for = None
    await close_lease_reminders(session, lease.id)


async def set_lease_end(session: AsyncSession, lease: Lease, end_date: date | None, *, today: date) -> None:
    validate_lease_end(end_date, lease.start_date or lease.contract_date)
    if end_date != lease.end_date:
        await _write_lease_end(session, lease, end_date)
        if lease.status == LeaseStatus.ended and end_date is not None and end_date >= today:
            lease.status = LeaseStatus.active
            await session.flush()
            await _sync_occupancy(session, lease.premises_id)


async def end_lease_early(session: AsyncSession, lease: Lease, today: date) -> None:
    if lease.status == LeaseStatus.ended:
        return
    end_date = min(today, lease.end_date or today)
    validate_lease_end(end_date, lease.start_date or lease.contract_date)
    await _write_lease_end(session, lease, end_date)
    lease.status = LeaseStatus.ended
    await session.flush()
    await _sync_occupancy(session, lease.premises_id)


async def end_expired_leases(session: AsyncSession, leases: list[Lease], today: date) -> int:
    expired = [lease for lease in leases if lease.status == LeaseStatus.active
               and lease.end_date is not None and lease.end_date < today]
    for lease in expired:
        lease.status = LeaseStatus.ended
    if expired:
        await session.flush()
        for premises_id in sorted({lease.premises_id for lease in expired}):
            await _sync_occupancy(session, premises_id)
    return len(expired)


async def _check_owner(session: AsyncSession, tenant_id: int, premises_id: int) -> None:
    match = select(Tenant.id).join(Premises, Premises.landlord_id == Tenant.landlord_id).where(
        Tenant.id == tenant_id, Premises.id == premises_id
    )
    if await session.scalar(match) is None:
        raise ValueError("Арендатор и помещение должны принадлежать одному арендодателю.")


async def create_lease(
    session: AsyncSession,
    *,
    tenant_id: int,
    premises_id: int,
    contract_no: str,
    contract_date: date,
    rent_amount: Decimal,
    payment_day: int = 5,
    litera: str | None = None,
    end_date: date | None = None,
) -> Lease:
    """Создаёт договор. litera — литера помещения, указанная при добавлении арендатора:
    записывается в помещение (заменяет прежнюю)."""
    validate_lease_end(end_date, contract_date)
    contract_no = contract_no.strip()
    if not contract_no:
        raise ValueError("Номер договора не может быть пустым.")
    rent_amount = stored_amount(rent_amount)
    if rent_amount <= 0:
        raise ValueError("Сумма аренды должна быть больше нуля.")
    if not 1 <= payment_day <= 31:
        raise ValueError("День оплаты должен быть в диапазоне 1..31.")
    await _check_owner(session, tenant_id, premises_id)
    litera = normalize_litera(litera)
    lease = Lease(
        tenant_id=tenant_id,
        premises_id=premises_id,
        contract_no=contract_no,
        contract_date=contract_date,
        end_date=end_date,
        rent_amount=rent_amount,
        payment_day=payment_day,
        status=LeaseStatus.active,
    )
    session.add(lease)
    await session.flush()
    owner = await session.scalar(select(Tenant.landlord_id).where(Tenant.id == tenant_id))
    terms.record(session, owner, f"rent/{lease.id}", rent_amount, contract_date)
    terms.record(session, owner, f"day/{lease.id}", payment_day, contract_date)
    premises = await session.get(Premises, premises_id, with_for_update={"key_share": True})
    if premises is not None:
        premises.is_occupied = True
        if litera:
            premises.litera = litera
            if premises.map_contour_id:
                from app.services.karta_service import sync_directory_room

                await sync_directory_room(session, premises)
    return lease


async def list_leases(session: AsyncSession, landlord_id: int) -> list[Lease]:
    """Договоры арендодателя (через связь арендатора)."""
    result = await session.execute(
        select(Lease)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Tenant.landlord_id == landlord_id)
        .order_by(Lease.id)
    )
    return list(result.scalars().all())


async def expiring_leases(session: AsyncSession, landlord_id: int, today: date):
    last_possible_end = date.fromordinal(min(today.toordinal() + 31, date.max.toordinal()))
    rows = await session.execute(
        select(Lease, Tenant.name)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Tenant.landlord_id == landlord_id, Lease.status == LeaseStatus.active,
               Lease.end_date.between(today, last_possible_end))
        .order_by(Lease.end_date, Lease.id)
    )
    return [(lease, tenant) for lease, tenant in rows if shift_months(lease.end_date, -1) <= today]


async def _sync_occupancy(session: AsyncSession, premises_id: int) -> None:
    """Пересчитывает занятость помещения по наличию активных договоров."""
    premises = await session.get(Premises, premises_id, with_for_update={"key_share": True})
    if premises is None:
        return
    has_active = (await session.execute(
        select(Lease.id).where(Lease.premises_id == premises_id, Lease.status == LeaseStatus.active).limit(1)
    )).first() is not None
    premises.is_occupied = has_active


async def update_lease(
    session: AsyncSession,
    lease_id: int,
    *,
    rent_amount: Decimal | None = None,
    payment_day: int | None = None,
    premises_id: int | None = None,
) -> Lease | None:
    """Правит договор. При смене помещения освобождает старое и занимает новое."""
    await session.flush()
    lease = await session.get(Lease, lease_id, with_for_update=True, populate_existing=True)
    if lease is None:
        return None
    owner = await session.scalar(select(Tenant.landlord_id).where(Tenant.id == lease.tenant_id))
    effective = max(terms.month(), lease.contract_date.replace(day=1))
    if premises_id is not None:
        await _check_owner(session, lease.tenant_id, premises_id)
    if rent_amount is not None:
        rent_amount = stored_amount(rent_amount)
        if not rent_amount:
            raise ValueError("Сумма аренды должна быть больше нуля.")
        if lease.rent_amount != rent_amount:
            terms.record(session, owner, f"rent/{lease.id}", rent_amount, effective)
            lease.rent_amount = rent_amount
    if payment_day is not None:
        if not 1 <= payment_day <= 31:
            raise ValueError("День оплаты должен быть в диапазоне 1..31.")
        if lease.payment_day != payment_day:
            terms.record(session, owner, f"day/{lease.id}", payment_day, effective)
            lease.payment_day = payment_day
    if premises_id is not None and premises_id != lease.premises_id:
        old = lease.premises_id
        lease.premises_id = premises_id
        await session.flush()
        for affected_id in sorted((old, premises_id)):
            terms.record(session, owner, f"move/{affected_id}", lease.id)
            await _sync_occupancy(session, affected_id)
    return lease


async def _require_no_lease_finances(session: AsyncSession, lease_ids: list[int]) -> None:
    """Проверяет начисления и оплаты после блокировки строк договоров."""
    charges = select(Charge.id).where(Charge.lease_id.in_(lease_ids)).exists()
    payments = select(Payment.id).where(Payment.lease_id.in_(lease_ids)).exists()
    if await session.scalar(select(or_(charges, payments))):
        raise ValueError("Договор с начислениями или оплатами можно завершить, чтобы сохранить финансовую историю.")


async def delete_lease(session: AsyncSession, lease_id: int) -> bool:
    """Удаляет пустой договор и пересчитывает занятость помещения."""
    lease = await session.get(Lease, lease_id, with_for_update=True)
    if lease is None:
        return False
    await _require_no_lease_finances(session, [lease.id])
    await close_lease_reminders(session, lease.id)
    premises_id = lease.premises_id
    await session.delete(lease)
    await session.flush()
    await _sync_occupancy(session, premises_id)
    return True


async def delete_tenant(session: AsyncSession, tenant_id: int) -> bool:
    """Удаляет арендатора, если его договоры не содержат начислений или оплат."""
    tenant = await session.get(Tenant, tenant_id, with_for_update=True)
    if tenant is None:
        return False
    leases = (await session.execute(
        select(Lease.id, Lease.premises_id).where(Lease.tenant_id == tenant_id)
        .order_by(Lease.id).with_for_update()
    )).all()
    if leases:
        await _require_no_lease_finances(session, [lease.id for lease in leases])
    await session.delete(tenant)
    await session.flush()
    for pid in sorted({lease.premises_id for lease in leases}):
        await _sync_occupancy(session, pid)
    return True


async def delete_meter(session: AsyncSession, meter_id: int) -> bool:
    await session.flush()
    meter = await session.get(Meter, meter_id, with_for_update=True)
    if meter is None:
        return False
    if await session.scalar(select(MeterReading.id).where(MeterReading.meter_id == meter_id).limit(1)):
        raise ValueError("Нельзя удалить счётчик с показаниями.")
    await session.delete(meter)
    return True


async def delete_premises(session: AsyncSession, premises_id: int) -> bool:
    """Удаляет помещение, если с ним не связаны договоры."""
    await session.flush()
    premises = await session.get(Premises, premises_id, with_for_update=True)
    if premises is None:
        return False
    if await session.scalar(select(Meter.id).where(Meter.premises_id == premises_id).limit(1)):
        raise ValueError("Сначала проверьте привязанные счётчики. Удалять можно только пустые.")
    has_lease = (await session.execute(
        select(Lease.id).where(Lease.premises_id == premises_id).limit(1)
    )).first() is not None
    if has_lease:
        raise ValueError("Нельзя удалить помещение, пока с ним связаны договоры.")
    await session.delete(premises)
    return True


# Поля арендатора/помещения, правимые через бота: ключ -> подпись
TENANT_FIELDS: dict[str, str] = {
    "name": "Наименование",
    "inn": "ИНН",
    "kpp": "КПП",
    "address": "Адрес",
    "email": "Email",
    "phone": "Телефон",
}
PREMISES_FIELDS: dict[str, str] = {
    "litera": "Литера",
    "site": "Площадка / город",
    "label": "Название/№",
    "address": "Адрес",
    "area": "Площадь, м²",
    "asking_rate": "Предполагаемая ставка, ₽/м²",
}


async def update_tenant_field(session: AsyncSession, tenant_id: int, field: str, value: str) -> Tenant:
    if field not in TENANT_FIELDS:
        raise ValueError(f"Недопустимое поле: {field}")
    value = value.strip()
    if field == "name" and not value:
        raise ValueError("Наименование не может быть пустым.")
    if field == "inn":
        value = _clean_inn(value)
    if field == "kpp" and value and (not value.isdigit() or len(value) != 9):
        raise ValueError("КПП должен состоять из 9 цифр.")
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise ValueError("Арендатор не найден.")
    setattr(tenant, field, value if field in ("name", "inn") else (value or None))
    return tenant


async def update_premises_field(
    session: AsyncSession, premises_id: int, field: str, value: str, *, sync_map: bool = True,
) -> Premises:
    if field not in PREMISES_FIELDS:
        raise ValueError(f"Недопустимое поле: {field}")
    value = value.strip()
    premises = await session.get(Premises, premises_id)
    if premises is None:
        raise ValueError("Помещение не найдено.")
    if field == "label":
        if not value:
            raise ValueError("Название не может быть пустым.")
        premises.label = value
    elif field == "litera":
        premises.litera = normalize_litera(value)
        if sync_map and premises.map_contour_id:
            from app.services.karta_service import sync_directory_room

            await sync_directory_room(session, premises)
    elif field == "site":
        name = " ".join(value.split())
        if len(name) > 120:
            raise ValueError("Название площадки слишком длинное (до 120 символов).")
        if not name:
            premises.site_id = None
        else:
            sites = (await session.execute(select(PropertySite).where(
                PropertySite.landlord_id == premises.landlord_id,
            ))).scalars().all()
            site = next((s for s in sites if s.name.casefold() == name.casefold()), None)
            if site is None:
                site = PropertySite(landlord_id=premises.landlord_id, name=name,
                                    template_key="krasnodar" if name.casefold() == "краснодар" else None)
                session.add(site)
                await session.flush()
            premises.site_id = site.id
    elif field == "address":
        premises.address = value or None
    elif field == "asking_rate":
        if not value:
            premises.asking_rate = None
        else:
            try:
                rate = Decimal(value.replace(",", ".").replace(" ", ""))
            except Exception as exc:
                raise ValueError("Ставка должна быть числом.") from exc
            if not rate.is_finite() or rate < 0 or rate > Decimal("9999999999.99"):
                raise ValueError("Ставка должна быть от 0 до 9 999 999 999,99 ₽/м².")
            if rate.as_tuple().exponent < -2:
                raise ValueError("Укажите не более двух знаков после запятой.")
            premises.asking_rate = rate
    elif field == "area":
        if not value:
            premises.area = None
            premises.area_estimated = False
        else:
            try:
                area = Decimal(value.replace(",", "."))
            except Exception as exc:  # noqa: BLE001
                raise ValueError("Площадь должна быть числом.") from exc
            if not area.is_finite() or area <= 0:
                raise ValueError("Площадь должна быть больше нуля.")
            if area != premises.area:
                premises.area_estimated = False
            premises.area = area
    return premises


# --- Счётчики --------------------------------------------------------------
async def create_meter(
    session: AsyncSession,
    *,
    premises_id: int,
    serial_no: str | None = None,
    label: str | None = None,
    coefficient: Decimal | None = None,
) -> Meter:
    if coefficient is not None and coefficient <= 0:
        raise ValueError("Коэффициент должен быть больше нуля.")
    meter = Meter(
        premises_id=premises_id,
        serial_no=serial_no,
        label=label,
        coefficient=coefficient,
    )
    session.add(meter)
    await session.flush()
    owner = await session.scalar(select(Premises.landlord_id).where(Premises.id == premises_id))
    terms.record(session, owner, f"meter/{meter.id}", coefficient if coefficient is not None else "default")
    return meter


async def list_meters(session: AsyncSession, landlord_id: int) -> list[tuple[Meter, str]]:
    """Счётчики арендодателя со ссылкой на помещение (Meter, premises_label)."""
    result = await session.execute(
        select(Meter, Premises.label)
        .join(Premises, Premises.id == Meter.premises_id)
        .where(Premises.landlord_id == landlord_id)
        .order_by(Meter.id)
    )
    return [(m, label) for m, label in result.all()]
