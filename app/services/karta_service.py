"""Карта Краснодара по явно привязанным к площадке помещениям.

Кабинет дополнительно показывает прежние записи без площадки и отмечает их отдельно.
Сведения об арендаторах берутся из действующих договоров.
"""
from __future__ import annotations

import copy
import json
import re
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from functools import lru_cache
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import LeaseStatus
from app.db.models import Landlord, Lease, MapLitera, MapSpace, Premises, PropertySite, Tenant
from app.karta import karta
from app.services.directory_service import normalize_litera
from app.services.settings_service import get_setting

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "karta" / "Karta-krasnodar.html"
TECHNICAL_LITERA_KEY = "technical_map_literas_v1"
TECHNICAL_TEMPLATE_PATH = TEMPLATE_PATH.with_name("technical.html")
TECHNICAL_DATA = re.compile(r'(<script id="technical-map-data" type="application/json">).*?(</script>)', re.S)
KRASNODAR_PREFIX = re.compile(r"^краснодар(?:\s*[,.:–—-]\s*|\s+)", re.I)


@lru_cache(maxsize=1)
def _template() -> tuple[str, list[dict]]:
    html = TEMPLATE_PATH.read_text(encoding="utf-8")
    return html, karta.load(html)


def _key(litera: str | None) -> str:
    """Сравнение литер без учёта регистра и пробелов; латиница-двойник -> кириллица."""
    s = "".join((litera or "").split()).upper()
    s = s.translate(str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ"))
    # Исторически на плане Г3 была ошибочно записана двумя буквами «ГЗ».
    return "Г3" if s == "ГЗ" else s


async def _krasnodar_premises(session: AsyncSession, landlord_id: int, *, include_unassigned: bool = False):
    """Краснодар и, для кабинета, прежние записи без назначенной площадки."""
    sites = (await session.execute(select(PropertySite).where(
        PropertySite.landlord_id == landlord_id
    ))).scalars().all()
    site_ids = [site.id for site in sites if site.template_key == "krasnodar"]
    if not site_ids and not include_unassigned:
        return [], {}
    site_scope = Premises.site_id.in_(site_ids)
    if include_unassigned:
        site_scope = or_(site_scope, Premises.site_id.is_(None))
    premises = (await session.execute(select(Premises).where(
        Premises.landlord_id == landlord_id, site_scope
    ).order_by(Premises.id))).scalars().all()
    active = (await session.execute(
        select(Premises.id, Tenant.name, Lease.rent_amount)
        .join(Lease, Lease.premises_id == Premises.id)
        .join(Tenant, Tenant.id == Lease.tenant_id)
        .where(Premises.landlord_id == landlord_id, site_scope,
               Tenant.landlord_id == landlord_id, Lease.status == LeaseStatus.active)
        .order_by(Premises.id, Lease.id)
    )).all()
    by_premises: dict[int, list] = {}
    for pid, tenant, rent in active:
        by_premises.setdefault(pid, []).append((tenant, rent))
    return premises, by_premises


async def _krasnodar_by_litera(session: AsyncSession, landlord_id: int) -> dict[str, dict]:
    premises, by_premises = await _krasnodar_premises(session, landlord_id)
    by_id = {room.id: room for room in premises}
    scopes_with_rooms = {room.lease_scope_id for room in premises if room.lease_scope_id}
    result: dict[str, dict] = {}
    for p in premises:
        if not p.litera:
            continue
        r = result.setdefault(_key(p.litera), {
            "litera": p.litera, "tenants": [], "rooms": [], "rent": Decimal(0), "uncertain": False,
            "rates": [], "readiness": [], "total_area": Decimal(0), "area_known": True,
            "rent_area": Decimal(0), "rent_area_known": True,
        })
        leases = by_premises.get(p.id, [])
        occupants = leases or by_premises.get(p.lease_scope_id, [])
        r["readiness"].append(p.readiness)
        r["rooms"].append({
            "label": p.label,
            "area": str(p.area) if p.area is not None and p.area > 0 else None,
            "tenants": ", ".join(dict.fromkeys(tenant for tenant, _ in occupants)),
            "readiness": p.readiness,
            "occupied": bool(occupants) or p.is_occupied,
        })
        r["rates"].append(p.asking_rate)
        scope = by_id.get(p.lease_scope_id)
        if not (scope and _key(scope.litera) == _key(p.litera) and scope.area is not None and scope.area > 0):
            if p.area is not None and p.area > 0:
                r["total_area"] += p.area
            elif p.id not in scopes_with_rooms:
                r["area_known"] = False
        if p.is_occupied and not leases:
            r["uncertain"] = True
        if leases:
            if p.area is None or p.area <= 0 or len(leases) != 1:
                r["rent_area_known"] = False
            else:
                r["rent_area"] += p.area
        for tenant, rent in leases:
            if tenant not in r["tenants"]:
                r["tenants"].append(tenant)
            r["rent"] += rent or Decimal(0)
    return result


async def build_data(session: AsyncSession, landlord_id: int) -> tuple[list[dict], list[str]]:
    """План Краснодара и привязанные к нему литеры, отсутствующие на плане."""
    _, base = _template()
    data = copy.deepcopy(base)
    assigned = await _krasnodar_by_litera(session, landlord_id)
    on_plan = set()
    readiness_labels = {
        "ready": "Готово к сдаче", "notready": "Не готово к сдаче",
        "closed": "Не сдаётся", "tech": "Техническое", "build": "Стройка",
    }
    statuses = {"ready": "free", "notready": "notready", "closed": "closed",
                "tech": "tech", "build": "build"}
    for item in data:
        k = _key(item["id"])
        for field in ("rooms", "rooms_count", "area", "state", "comm", "doors", "purpose", "look",
                      "tenant", "rent_fact", "rate", "ready", "hint", "display_rooms_by_floor"):
            item.pop(field, None)
        # Технические участки заданы планом и не требуют записей в справочнике.
        if item.get("kind") == "tech" or item["id"] == "Е8":
            if item["id"] == "Е8":
                on_plan.add(k)
            karta.update(data, item["id"], status="tech")
            continue
        on_plan.add(k)
        info = assigned.get(k)
        # Описания и цены из шаблона не являются текущими данными учёта.
        for field in ("kind", "badge"):
            item.pop(field, None)
        item["db_rooms"] = info["rooms"] if info else []
        item["db_area"] = None
        item["fact_area"] = None
        item["ready"] = "Не указана"
        if not info:
            karta.update(data, item["id"], status="unknown")
            continue
        if info["area_known"]:
            item["db_area"] = str(info["total_area"])
        if info["tenants"] and info["rent_area_known"] and not info["uncertain"]:
            item["fact_area"] = str(info["rent_area"])
        rates = set(info["rates"])
        if len(rates) == 1 and None not in rates:
            item["rate"] = str(next(iter(rates)))
        elif len(rates) > 1:
            item["rate_note"] = "разные или не указаны"
        # Для ранее созданных помещений без заданной готовности свободно — значение по умолчанию.
        readiness = {r if r is not None else "ready" for r in info["readiness"]}
        if len(readiness) == 1:
            value = next(iter(readiness))
            if value in readiness_labels:
                item["ready"] = readiness_labels[value]
        else:
            value = None
        if info["uncertain"]:
            status = "unknown"
        elif info["tenants"]:
            status = "busy"
        else:
            status = statuses.get(value, "unknown")
        if status == "tech":
            item["kind"] = "tech"
        fields = {"status": status}
        if info["tenants"]:
            fields.update(tenant=", ".join(info["tenants"]), rent_fact=str(info["rent"]))
        karta.update(data, item["id"], **fields)
    not_on_plan = sorted(v["litera"] for k, v in assigned.items() if k not in on_plan)
    return data, not_on_plan


def _drawing_block(html, name):
    match = re.search(rf'<script(?: [^>]*)? id="{name}"[^>]*>(.*?)</script>', html, re.S)
    if not match:
        raise ValueError(f"Missing geometry block: {name}")
    return json.loads(match[1])


@lru_cache(maxsize=1)
def _technical_template():
    html = TECHNICAL_TEMPLATE_PATH.read_text(encoding="utf-8")
    rooms = {room["id"]: room for room in _drawing_block(html, "room-geometry")}
    stairs = {
        f"stair-{stair['id']}@{location['floor']}": location
        for stair in _drawing_block(html, "stair-geometry") for location in stair["locations"]
    }
    return html, rooms, stairs


LITERA_FIELDS = {
    "state": "Состояние", "comm": "Коммуникации", "purpose": "Назначение",
    "doors": "Двери", "look": "Внешний вид", "note": "Примечание",
}
LITERA_ACCOUNTING_FIELDS = {
    "total_area": "Общая площадь литеры, м²",
    "asking_rate": "Предполагаемая ставка литеры, ₽/м²",
}


@lru_cache(maxsize=1)
def _registry_source():
    html, rooms, stairs = _technical_template()
    shapes = _drawing_block(html, "room-shapes")
    catalogue = {}
    for key, room in rooms.items():
        shape = shapes[f"{room['plan']}:{room['floor']}"]["rooms"][str(room["number"])]
        catalogue[key] = {**room, "shape": shape}
    for key, location in stairs.items():
        legacy_id = key.removeprefix("stair-").split("@", 1)[0]
        shape = next(item for item in shapes[f"{location['plan']}:{location['floor']}"]["structures"]
                     if item.get("id") == legacy_id)
        catalogue[key] = {"id": key, "location": location, "shape": shape}
    return catalogue


async def _ensure_litera(session, landlord_id, name) -> str | None:
    if not name:
        return None
    key = _key(name)
    if not await session.get(MapLitera, (landlord_id, key)):
        session.add(MapLitera(landlord_id=landlord_id, key=key, name=name,
                              parameters={}))
        await session.flush()
    return key


async def initialize_map_registry(session: AsyncSession, landlord_id: int) -> None:
    """Copy the drawing and saved assignments once, without editing accounting records."""
    await session.scalar(select(Landlord.id).where(Landlord.id == landlord_id).with_for_update())
    catalogue = _registry_source()
    existing = set(await session.scalars(select(MapSpace.contour_id).where(MapSpace.landlord_id == landlord_id)))
    if catalogue.keys() <= existing:
        return
    _, rooms, _ = _technical_template()
    legacy = json.loads(await get_setting(session, landlord_id, TECHNICAL_LITERA_KEY) or "{}")
    assignments = {key: legacy.get(key) for key in catalogue}
    premises, _ = await _krasnodar_premises(session, landlord_id, include_unassigned=True)
    for room in premises:
        if room.map_contour_id in rooms and room.litera:
            assignments[room.map_contour_id] = room.litera
    assignments = {key: name for key, name in assignments.items() if key not in existing}
    names = dict.fromkeys([*assignments.values(), *(room.litera for room in premises)])
    codes = {name: await _ensure_litera(session, landlord_id, name) for name in names}
    session.add_all(MapSpace(landlord_id=landlord_id, contour_id=key, drawing=catalogue[key],
                             litera_key=codes[name]) for key, name in assignments.items())
    await session.flush()


async def _map_registry(session, landlord_id):
    spaces = list(await session.scalars(select(MapSpace).where(MapSpace.landlord_id == landlord_id)
                                        .order_by(MapSpace.contour_id)))
    literas = {item.key: item for item in await session.scalars(
        select(MapLitera).where(MapLitera.landlord_id == landlord_id).order_by(MapLitera.key)
    )}
    return spaces, literas


async def update_litera_parameters(session, landlord_id, name, parameters):
    stored = {field: value for field, value in parameters.items() if field in LITERA_FIELDS and value}
    for field, label in LITERA_ACCOUNTING_FIELDS.items():
        value = parameters.get(field, "").strip().replace(",", ".")
        if not value:
            continue
        if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", value) or (field == "total_area" and Decimal(value) == 0):
            raise ValueError(f"{label}. Укажите допустимое число с точностью до двух знаков.")
        stored[field] = value
    await session.scalar(select(Landlord.id).where(Landlord.id == landlord_id).with_for_update())
    key = await _ensure_litera(session, landlord_id, normalize_litera(name, required=True))
    litera = await session.get(MapLitera, (landlord_id, key))
    litera.parameters = stored
    return litera.name


def premises_status(room: Premises, has_lease: bool) -> str:
    if has_lease:
        return "busy"
    if room.is_occupied:
        return "occupied"
    return {"ready": "free", "notready": "notready", "closed": "closed",
            "tech": "tech", "build": "build"}.get(room.readiness, "unknown")


def _technical_litera_summaries(rooms, contour_literas, by_premises, profiles):
    """Use accounting records and persisted contour assignments to summarize each litera."""
    records = defaultdict(list)
    contours = defaultdict(set)
    for room in rooms:
        if key := _key(room["litera"]):
            records[key].append(room)
    for contour, litera in contour_literas.items():
        if key := _key(litera):
            contours[key].add(contour)

    summaries = {}
    for key in records.keys() | contours.keys() | profiles.keys():
        entries = records[key]
        parameters = profiles.get(key, {}).get("parameters", {})
        saved_area = parameters.get("total_area")
        saved_rate = parameters.get("asking_rate")
        aggregates = [room for room in entries if room["litera_record"]]
        individual = [room for room in entries if not room["litera_record"]]
        aggregate = aggregates[0] if len(aggregates) == 1 else None
        mapped_aggregate = aggregate and any(room.get("lease_scope_id") == aggregate["id"] for room in individual)
        linked_by_contour = {room["contour_id"]: room for room in individual if room["contour_id"] in contours[key]}
        unbound_contours = contours[key] - linked_by_contour.keys()
        known_area = sum((Decimal(room["area"]) for room in individual if room["area"] is not None), Decimal(0))

        # A legacy aggregate can overlap the individual records. Never add it to their sum.
        aggregate_area = aggregate["area"] if aggregate else None
        area = next((value for value in (saved_area, aggregate_area)
                     if value is not None and Decimal(value) >= known_area), None)
        from_rooms = bool(individual and not unbound_contours and (contours[key] or not aggregates or mapped_aggregate)
                          and all(room["area"] for room in individual))
        if from_rooms:
            area = str(known_area)

        rented = [room for room in individual if by_premises.get(room["id"])]
        if aggregate and by_premises.get(aggregate["id"]):
            rented = [aggregate] + (
                [room for room in rented if room.get("lease_scope_id") != aggregate["id"]] if mapped_aggregate else []
            )
        rent = (sum((Decimal(room["rent_fact"]) for room in rented), Decimal(0))
                if rented and all(room["rent_fact"] is not None for room in rented) else None)
        fact_rate = karta.fact_rate({"fact_area": area, "rent_fact": rent})
        rate_records = [aggregate] if aggregate and aggregate["rate"] is not None else individual
        rates = [Decimal(room["rate"]) for room in rate_records if room["rate"] is not None]
        rate_varies = saved_rate is None and len(set(rates)) > 1
        rate = saved_rate
        if rate_varies:
            rate = str((sum(rates) / len(rates)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        elif rate is None and rates and len(rates) == len(rate_records):
            if rate_records is not individual or not unbound_contours:
                rate = str(rates[0])
        tenant_sources = {room["id"] for room in rented}
        tenant_sources.update(room["lease_scope_id"] for room in individual if room.get("lease_scope_id"))
        tenants = dict.fromkeys(tenant for pid in sorted(tenant_sources) for tenant, _ in by_premises.get(pid, []))
        summaries[key] = {
            "area": area,
            "known_area": str(known_area) if area is None and known_area > 0 else None,
            "tenants": ", ".join(tenants) or None,
            "rent_fact": str(rent) if rent is not None else None,
            "fact_rate": str(fact_rate) if fact_rate is not None else None,
            "rate": rate,
            "rate_varies": rate_varies,
        }
        statuses = {room["status"] for room in entries}
        if "busy" in statuses:
            status = "busy"
        elif "occupied" in statuses:
            status = "occupied"
        elif aggregate and aggregate["status"] != "unknown":
            status = aggregate["status"]
        else:
            status = next((value for value in ("closed", "build", "notready", "free", "tech")
                           if value in statuses), "unknown")
        summaries[key]["status"] = status
        if from_rooms and any(room.get("area_estimated") for room in individual):
            summaries[key]["area_estimated"] = True
    return summaries

def _technical_room_numbers(geometry, contour_literas):
    groups = defaultdict(list)
    numbers = {}
    for room in geometry:
        if "location" in room:
            continue
        contour = room["id"]
        numbers[contour] = room["number"]
        if litera := _key(contour_literas.get(contour)):
            groups[litera].append(room)

    for litera, rooms in groups.items():
        reserved = {room["number"] for room in rooms}
        kept = set()
        next_number = 1
        # Prefer the room whose original plan matches the current litera.
        for room in sorted(rooms, key=lambda r: (_key(r["plan"]) != litera, r["floor"], r["id"])):
            number = room["number"]
            if number in kept:
                while next_number in reserved:
                    next_number += 1
                numbers[room["id"]] = next_number
                reserved.add(next_number)
            else:
                kept.add(number)
    return numbers


async def technical_map_data(session: AsyncSession, landlord_id: int) -> dict:
    _, room_ids, stair_ids = _technical_template()
    premises, by_premises = await _krasnodar_premises(session, landlord_id, include_unassigned=True)
    spaces, literas = await _map_registry(session, landlord_id)
    names = {key: value.name for key, value in literas.items()}
    if spaces:
        assignments = {space.contour_id: names.get(space.litera_key) for space in spaces}
    else:
        assignments = json.loads(await get_setting(session, landlord_id, TECHNICAL_LITERA_KEY) or "{}")
    data = {"rooms": [], "stairs": [], "overrides": {key: name for key, name in assignments.items() if key in room_ids},
            "litera_profiles": {key: {"name": value.name, "parameters": dict(value.parameters)} for key, value in literas.items()}}
    if spaces:
        data["geometry"] = [{key: value for key, value in space.drawing.items()
                             if key in {"id", "plan", "number", "floor", "location", "shape"}} for space in spaces]
    contour_literas = {key: assignments.get(key) for key in room_ids}
    legacy_profiles = defaultdict(list)
    by_id = {room.id: room for room in premises}
    for room in premises:
        contour = room.map_contour_id
        if contour in data["overrides"]:
            litera = data["overrides"][contour]
        else:
            litera = room.litera or contour_literas.get(contour)
        litera_key = _key(litera)
        scope = by_id.get(room.lease_scope_id)
        scope_id = scope.id if scope and litera_key and _key(scope.litera) == litera_key else None
        leases = by_premises.get(room.id, [])
        occupants = leases or by_premises.get(scope_id, [])
        rents = [rent for _, rent in leases]
        rent_fact = sum(rents, Decimal(0)) if rents and all(rent is not None for rent in rents) else None
        area = room.area if room.area is not None and room.area > 0 else None
        fact_rate = karta.fact_rate({"fact_area": area, "rent_fact": rent_fact})
        label = KRASNODAR_PREFIX.sub("", room.label.strip(), count=1)
        label = re.sub(r"^литера\s+", "", label, flags=re.I)
        has_litera_label = bool(litera_key and _key(label) == litera_key)
        if has_litera_label and room.litera and room.map_details:
            legacy_profiles[litera_key].append(room)
        if contour in contour_literas:
            contour_literas[contour] = litera
        data["rooms"].append({
            "id": room.id,
            "contour_id": contour,
            "litera": litera,
            "litera_record": not contour and has_litera_label,
            "label": room.label,
            "address": room.address,
            "occupied": room.is_occupied or bool(occupants),
            "site_unassigned": room.site_id is None,
            "area": str(area) if area is not None else None,
            "readiness": room.readiness,
            "status": premises_status(room, bool(occupants)),
            "tenants": ", ".join(dict.fromkeys(tenant for tenant, _ in occupants)) or None,
            "rent_fact": str(rent_fact) if rent_fact is not None else None,
            "fact_rate": str(fact_rate) if fact_rate is not None else None,
            "rate": str(room.asking_rate) if room.asking_rate is not None else None,
            "map_reference": room.map_details,
        })
        if occupants and not leases:
            data["rooms"][-1]["covered_by_group_lease"] = True
        if room.area_estimated and area is not None:
            data["rooms"][-1]["area_estimated"] = True
        if scope_id:
            data["rooms"][-1]["lease_scope_id"] = scope_id
    for key, candidates in legacy_profiles.items():
        if len(candidates) != 1:
            continue
        source = candidates[0]
        profile = data["litera_profiles"].setdefault(key, {"name": source.litera, "parameters": {}})
        parameters = profile["parameters"]
        for field, value in source.map_details.items():
            if field in LITERA_FIELDS and value:
                parameters.setdefault(field, value)
    data["room_numbers"] = _technical_room_numbers(data.get("geometry", room_ids.values()), contour_literas)
    data["litera_summaries"] = _technical_litera_summaries(
        data["rooms"], contour_literas, by_premises, data["litera_profiles"],
    )
    data["stairs"] = [
        {"contour_id": key, "litera": assignments[key], "status": "tech"}
        for key in stair_ids if assignments.get(key)
    ]
    return data


async def update_technical_literas(session: AsyncSession, landlord_id: int, contour_ids: list[str], litera: str | None) -> None:
    _, room_ids, stair_ids = _technical_template()
    keys = set(contour_ids)
    if not keys or not keys <= (room_ids.keys() | stair_ids.keys()):
        raise ValueError("Выберите помещения или лестницы из списка.")
    litera = normalize_litera(litera)
    await initialize_map_registry(session, landlord_id)
    data = await technical_map_data(session, landlord_id)
    linked = {row["id"]: row["contour_id"] for row in data["rooms"] if row["contour_id"] in keys}
    if linked:
        premises = await session.scalars(select(Premises).where(
            Premises.id.in_(list(linked)), Premises.landlord_id == landlord_id,
        ).order_by(Premises.id).with_for_update())
        for room in premises:
            contour = linked[room.id]
            # Save explicit bindings previously supplied via environment as well.
            if room.map_contour_id in (None, contour):
                room.map_contour_id = contour
                if _key(room.litera) != _key(litera):
                    room.lease_scope_id = None
                room.litera = litera
    litera_key = await _ensure_litera(session, landlord_id, litera)
    for contour in keys:
        space = await session.get(MapSpace, (landlord_id, contour))
        space.litera_key = litera_key


async def sync_directory_room(session: AsyncSession, room: Premises) -> None:
    if not room.map_contour_id:
        return
    with session.no_autoflush:
        await session.scalar(select(Landlord.id).where(Landlord.id == room.landlord_id).with_for_update())
    space = await session.get(MapSpace, (room.landlord_id, room.map_contour_id))
    if space is not None:
        new_key = await _ensure_litera(session, room.landlord_id, room.litera)
        if space.litera_key != new_key:
            room.lease_scope_id = None
        space.litera_key = new_key


async def render_technical_html(session: AsyncSession, landlord_id: int) -> bytes:
    html, _, _ = _technical_template()
    data = await technical_map_data(session, landlord_id)
    payload = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    rendered, replacements = TECHNICAL_DATA.subn(lambda m: m[1] + payload + m[2], html)
    if replacements != 1:
        raise ValueError("Expected one server data block in technical.html")
    return rendered.encode("utf-8")


async def unassigned_count(session: AsyncSession, landlord_id: int) -> int:
    """Число помещений без назначенной площадки."""
    from sqlalchemy import func
    return (await session.execute(select(func.count(Premises.id)).where(
        Premises.landlord_id == landlord_id, Premises.site_id.is_(None)
    ))).scalar_one()


def summarize(data: list[dict], not_on_plan: list[str], *, now: datetime) -> dict:
    counts = {"busy": 0, "free": 0, "notready": 0, "closed": 0, "tech": 0,
              "build": 0, "unknown": 0, "other": 0}
    rent_total, no_rent = Decimal(0), 0
    for item in data:
        st = karta.compute_status(item)
        counts[st if st in counts else "other"] += 1
        if st == "busy":
            rf = karta._dec(item.get("rent_fact"))
            if rf is None:
                no_rent += 1
            else:
                rent_total += rf
    return {"counts": counts, "rent_total": rent_total, "no_rent": no_rent,
            "not_on_plan": not_on_plan, "now": now, "issues": karta.check(data)}


async def render_html(session: AsyncSession, landlord_id: int, *, now: datetime | None = None) -> tuple[bytes, dict]:
    """Готовый HTML (bytes) и сводка для подписи к файлу."""
    html, _ = _template()
    data, not_on_plan = await build_data(session, landlord_id)
    summary = summarize(data, not_on_plan, now=now or datetime.now())
    summary["unassigned"] = await unassigned_count(session, landlord_id)
    out = karta.apply(html, data)
    out = out.replace("</head>", "<style>.c-unknown{fill:#e2e8f0;stroke:#64748b;stroke-dasharray:20,12}</style></head>", 1)
    out = out.replace('<span><i style="background:#d14b4b"></i>Стройка</span>',
                      '<span><i style="background:#d14b4b"></i>Стройка</span>'
                      '<span><i style="background:#e2e8f0;border:1px dashed #64748b"></i>Нет данных</span>', 1)
    return out.encode("utf-8"), summary


def caption(summary: dict, *, link: bool = False) -> str:
    """Подпись к файлу карты (HTML-разметка Telegram, < 1024 символов)."""
    c = summary["counts"]
    total = summary["rent_total"].quantize(Decimal("0.01"))
    rent = (f"{total:,.2f}" if total % 1 else f"{total:,.0f}").replace(",", " ").replace(".", ",")
    lines = [
        f"<b>🗺 Краснодар на {summary['now']:%d.%m.%Y %H:%M}</b>",
        f"🔵 Арендовано {c['busy']} · 🟢 свободно {c['free']} · 🟠 не готово {c['notready']}",
        f"⚫ Не сдаётся {c.get('closed', 0)} · ⚙️ техническое {c.get('tech', 0)} · 🔴 стройка {c.get('build', 0)}",
        f"Нет подтверждённых данных: {c.get('unknown', 0)}",
        f"💰 Фактическая рента: {rent} ₽" + (f" (нет суммы у {summary['no_rent']})" if summary["no_rent"] else ""),
    ]
    if summary["not_on_plan"]:
        raw_names = ", ".join(summary["not_on_plan"][:15])
        parts, size = [], 0
        for char in raw_names:
            part = escape(char)
            if size + len(part) > 250:
                parts.append("…")
                break
            parts.append(part)
            size += len(part)
        lines.append(f"⚠️ Нет на этом плане: {''.join(parts)}")
    if summary["issues"]:
        lines.append("⚠️ Есть расхождения статусов — см. лог")
    lines.append("На карте только помещения с площадкой «Краснодар».")
    if summary.get("unassigned"):
        lines.append(f"⚠️ Без площадки: {summary['unassigned']} помещений.")
    lines.append("Нажмите «🗺 Открыть карту» — карта всегда по актуальным данным."
                 if link else "Откройте файл в браузере.")
    return "\n".join(lines)
