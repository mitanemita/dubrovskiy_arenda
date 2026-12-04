"""Карта Краснодара по явно привязанным к площадке помещениям.

Кабинет дополнительно показывает прежние записи без площадки и отмечает их отдельно.
Сведения об арендаторах берутся из действующих договоров.
"""
from __future__ import annotations

import copy
import json
import os
import re
from datetime import datetime
from decimal import Decimal
from html import escape
from functools import lru_cache
from pathlib import Path

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import LeaseStatus
from app.db.models import Landlord, Lease, Premises, PropertySite, Tenant
from app.karta import karta
from app.services.directory_service import normalize_litera
from app.services.settings_service import get_setting, set_setting

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "karta" / "Karta-krasnodar.html"
TECHNICAL_IMPORT_KEY = "technical_map_import_v1"
TECHNICAL_LITERA_KEY = "technical_map_literas_v1"
TECHNICAL_TEMPLATE_PATH = TEMPLATE_PATH.with_name("technical.html")
TECHNICAL_DATA = re.compile(r'(<script id="technical-map-data" type="application/json">).*?(</script>)', re.S)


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
        r["readiness"].append(p.readiness)
        r["rooms"].append({
            "label": p.label,
            "area": str(p.area) if p.area is not None and p.area > 0 else None,
            "tenants": ", ".join(dict.fromkeys(tenant for tenant, _ in leases)),
            "readiness": p.readiness,
            "occupied": bool(leases) or p.is_occupied,
        })
        r["rates"].append(p.asking_rate)
        if p.area is None or p.area <= 0:
            r["area_known"] = False
        else:
            r["total_area"] += p.area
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
        # Технические участки заданы планом и не требуют записей в справочнике.
        if item.get("kind") == "tech" or item["id"] == "Е8":
            if item["id"] == "Е8":
                on_plan.add(k)
            karta.update(data, item["id"], status="tech")
            continue
        on_plan.add(k)
        info = assigned.get(k)
        # Описания и цены из шаблона не являются текущими данными учёта.
        for field in ("tenant", "rent_fact", "rate", "ready", "kind", "badge"):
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


@lru_cache(maxsize=1)
def _technical_template():
    html = TECHNICAL_TEMPLATE_PATH.read_text(encoding="utf-8")

    def geometry(name):
        match = re.search(rf'<script id="{name}" type="application/json">(.*?)</script>', html, re.S)
        if not match:
            raise ValueError(f"Missing geometry block: {name}")
        return json.loads(match[1])

    rooms = {room["id"]: room for room in geometry("room-geometry")}
    stairs = {
        f"stair-{stair['id']}@{location['floor']}": location
        for stair in geometry("stair-geometry") for location in stair["locations"]
    }
    return html, rooms, stairs


def _technical_bindings(room_ids, stair_ids):
    bindings = json.loads(os.getenv("KARTA_TECHNICAL_BINDINGS") or "{}")
    if not isinstance(bindings, dict) or set(bindings) - {"rooms", "stairs"}:
        raise ValueError("Invalid KARTA_TECHNICAL_BINDINGS")
    rooms, stairs = bindings.get("rooms", {}), bindings.get("stairs", {})
    if not isinstance(rooms, dict) or not isinstance(stairs, dict):
        raise ValueError("Room and stair bindings must be objects")
    if any(not re.fullmatch(r"[1-9][0-9]*", key) or not isinstance(value, str) or value not in room_ids
           for key, value in rooms.items()) or len(set(rooms.values())) != len(rooms):
        raise ValueError("Invalid or repeated room contour binding")
    if any(key not in stair_ids or not isinstance(value, str) or not 1 <= len(value.strip()) <= 32
           for key, value in stairs.items()):
        raise ValueError("Invalid stair contour binding")
    return rooms, stairs


def premises_status(room: Premises, has_lease: bool) -> str:
    if has_lease:
        return "busy"
    if room.is_occupied:
        return "unknown"
    return {"ready": "free", "notready": "notready", "closed": "closed",
            "tech": "tech", "build": "build"}.get(room.readiness, "unknown")


async def technical_map_data(session: AsyncSession, landlord_id: int) -> dict:
    _, room_ids, stair_ids = _technical_template()
    room_bindings, stair_bindings = _technical_bindings(room_ids, stair_ids)
    import_report = await get_setting(session, landlord_id, TECHNICAL_IMPORT_KEY)
    if import_report is not None:
        room_bindings = {}
    premises, by_premises = await _krasnodar_premises(session, landlord_id, include_unassigned=True)
    overrides = json.loads(await get_setting(session, landlord_id, TECHNICAL_LITERA_KEY) or "{}")
    data = {"rooms": [], "stairs": [], "overrides": {key: value for key, value in overrides.items() if key in room_ids}}
    bound = {room.map_contour_id for room in premises if room.map_contour_id}
    for room in premises:
        leases = by_premises.get(room.id, [])
        rents = [rent for _, rent in leases]
        status = premises_status(room, bool(leases))
        fallback = room_bindings.get(str(room.id))
        data["rooms"].append({
            "id": room.id,
            "contour_id": room.map_contour_id or (fallback if fallback not in bound else None),
            "litera": room.litera,
            "label": room.label,
            "address": room.address,
            "occupied": room.is_occupied or bool(leases),
            "site_unassigned": room.site_id is None,
            "area": str(room.area) if room.area is not None and room.area > 0 else None,
            "readiness": room.readiness,
            "status": status,
            "tenants": ", ".join(dict.fromkeys(tenant for tenant, _ in leases)) or None,
            "rent_fact": str(sum(rents, Decimal(0))) if rents and all(rent is not None for rent in rents) else None,
            "rate": str(room.asking_rate) if room.asking_rate is not None else None,
            "map_reference": room.map_details,
        })
    data["stairs"] = [
        {"contour_id": key, "litera": overrides.get(key, stair_bindings.get(key)), "status": "tech"}
        for key in stair_ids if key in overrides or key in stair_bindings
    ]
    return data


async def technical_contour_options(session: AsyncSession, landlord_id: int) -> list:
    _, rooms, stairs = _technical_template()
    data = await technical_map_data(session, landlord_id)
    labels = {row["contour_id"]: row["litera"] for row in data["rooms"] + data["stairs"] if row["contour_id"]}
    return [
        (key, room["floor"], f'{room["plan"]} №{room["number"]}',
         labels.get(key, data["overrides"].get(key, room["drawingLitera"])))
        for key, room in rooms.items()
    ] + [
        (key, stair["floor"], stair["name"], labels.get(key)) for key, stair in stairs.items()
    ]


async def update_technical_literas(session: AsyncSession, landlord_id: int, contour_ids: list[str], litera: str | None) -> None:
    _, room_ids, stair_ids = _technical_template()
    keys = set(contour_ids)
    if not keys or not keys <= (room_ids.keys() | stair_ids.keys()):
        raise ValueError("Выберите помещения или лестницы из списка.")
    litera = normalize_litera(litera)
    await session.scalar(select(Landlord.id).where(Landlord.id == landlord_id).with_for_update())
    data = await technical_map_data(session, landlord_id)
    linked = {row["id"]: row["contour_id"] for row in data["rooms"] if row["contour_id"] in keys}
    overrides = json.loads(await get_setting(session, landlord_id, TECHNICAL_LITERA_KEY) or "{}")
    if linked:
        premises = await session.scalars(select(Premises).where(
            Premises.id.in_(list(linked)), Premises.landlord_id == landlord_id,
        ).order_by(Premises.id).with_for_update())
        for room in premises:
            contour = linked[room.id]
            # Save explicit bindings previously supplied via environment as well.
            if room.map_contour_id in (None, contour):
                room.map_contour_id = contour
                room.litera = litera
                keys.remove(contour)
                overrides.pop(contour, None)
    for contour in keys:
        overrides[contour] = litera
    await set_setting(session, landlord_id, TECHNICAL_LITERA_KEY, json.dumps(overrides, ensure_ascii=False))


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
    out = out.replace("</head>", "<style>.c-unknown{fill:#fff;stroke:#555;stroke-dasharray:20,12}</style></head>", 1)
    out = out.replace('<span><i style="background:#d14b4b"></i>Стройка</span>',
                      '<span><i style="background:#d14b4b"></i>Стройка</span>'
                      '<span><i style="background:#fff;border:1px dashed #555"></i>Нет данных</span>', 1)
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
        f"⚪ Нет подтверждённых данных: {c.get('unknown', 0)}",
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
