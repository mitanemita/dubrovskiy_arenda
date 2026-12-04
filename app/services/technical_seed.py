"""One-time import of the surveyed Krasnodar premises."""
from collections import Counter, defaultdict
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Landlord, Premises, PropertySite
from app.services import karta_service, settings_service

IMPORT_KEY = karta_service.TECHNICAL_IMPORT_KEY
BINDINGS_REPAIR_KEY = "technical_map_bindings_repair_v1"
EXPANDED_BINDINGS_REPAIR_KEY = "technical_map_expanded_bindings_repair_v1"
FLOOR_SUFFIX = re.compile(r"\s*·\s*([12])\s+этаж\s*$", re.I)


@lru_cache(maxsize=1)
def catalogue() -> dict:
    path = Path(__file__).resolve().parents[1] / "karta" / "technical-premises.json"
    return {entry["contour_id"]: entry for entry in json.loads(path.read_text(encoding="utf-8"))}


def title(entry: dict) -> str:
    return f"{entry['plan']} №{entry['number']} · {entry['floor']} этаж"


def _room_code(label: str) -> str:
    # Only explicit drawing codes, e.g. К3.2 and К3 №2, qualify.
    match = re.fullmatch(r"\s*([A-ZА-ЯЁ]+[0-9]*)\s*[.№]\s*([0-9]{1,6})\s*", label, re.I)
    return karta_service._key(match[1]) + "." + str(int(match[2])) if match else ""


def original_contour_for_expanded_litera(room: Premises, current_contours) -> str | None:
    """Match a legacy record to the single original room of its current litera."""
    litera = karta_service._key(room.litera)
    if not litera or room.area is None or len(current_contours) < 2:
        return None
    name = karta_service.KRASNODAR_PREFIX.sub("", room.label.strip(), count=1)
    floor = FLOOR_SUFFIX.search(name)
    name = name[:floor.start()] if floor else name
    if karta_service._key(re.sub(r"^литера\s+", "", name, flags=re.I)) != litera:
        return None
    _, drawing, _ = karta_service._technical_template()
    original = [contour for contour in drawing.values()
                if karta_service._key(contour.get("drawingLitera")) == litera]
    if len(original) != 1:
        return None
    contour = original[0]
    area = contour.get("drawingArea")
    if (contour["id"] not in current_contours or contour.get("drawingEstimated") or area is None
            or Decimal(area) != room.area or (floor and contour["floor"] != int(floor[1]))):
        return None
    return contour["id"]


def detach_reference(room: Premises) -> None:
    defaults = catalogue().get(room.map_contour_id, {}).get("details", {})
    retained = {key: value for key, value in (room.map_details or {}).items() if value != defaults.get(key)}
    room.map_details = retained or None
    room.map_contour_id = None


def assign_reference(room: Premises, contour_id: str) -> None:
    entry = catalogue()[contour_id]
    if room.map_contour_id != contour_id:
        detach_reference(room)
    room.map_contour_id = contour_id
    room.map_details = {**entry["details"], **(room.map_details or {})}
    if room.readiness is None and entry["readiness"] is not None:
        room.readiness = entry["readiness"]


async def import_once(session: AsyncSession, landlord_id: int) -> dict | None:
    # Hold the row lock until bootstrap commits data and the marker together.
    await session.scalar(select(Landlord.id).where(Landlord.id == landlord_id).with_for_update())
    if await settings_service.get_setting(session, landlord_id, IMPORT_KEY) is not None:
        return None

    sites = list(await session.scalars(select(PropertySite).where(PropertySite.landlord_id == landlord_id)))
    krasnodar = [site for site in sites if site.template_key == "krasnodar"]
    if not krasnodar:
        site = next((site for site in sites if site.name.casefold() == "краснодар"), None)
        if site is None:
            site = PropertySite(landlord_id=landlord_id, name="Краснодар")
            session.add(site)
        site.template_key = "krasnodar"
        await session.flush()
        krasnodar = [site]
    site_ids = {site.id for site in krasnodar}

    rooms = list(await session.scalars(select(Premises).where(Premises.landlord_id == landlord_id)))
    eligible = [room for room in rooms if room.site_id is None or room.site_id in site_ids]
    entries = catalogue()
    _, _, stair_ids = karta_service._technical_template()
    configured, _ = karta_service._technical_bindings(set(entries), stair_ids)
    occupied = {room.map_contour_id for room in rooms if room.map_contour_id}
    matched = created = 0

    codes = {contour_id: karta_service._key(entry["plan"]) + "." + str(entry["number"])
             for contour_id, entry in entries.items()}
    code_counts = Counter(codes.values())
    for contour_id, entry in entries.items():
        if contour_id in occupied:
            continue
        key = karta_service._key(entry["litera"])
        explicit = [room for room in eligible if not room.map_contour_id
                    and configured.get(str(room.id)) == contour_id]
        candidates = explicit or [
            room for room in eligible if not room.map_contour_id and str(room.id) not in configured
            and karta_service._key(room.litera) == key and code_counts[codes[contour_id]] == 1
            and _room_code(room.label) == codes[contour_id]
        ]
        if len(candidates) != 1:
            continue
        room = candidates[0]
        if room.site_id is None and len(krasnodar) != 1:
            continue
        if room.site_id is None:
            room.site_id = krasnodar[0].id
        if not room.litera:
            room.litera = entry["litera"]
        assign_reference(room, contour_id)
        occupied.add(contour_id)
        matched += 1

    # An unrecognised records group may already account for the drawn rooms.
    # Skip that group rather than duplicating its area or rent inventory.
    unmatched = [room for room in eligible if not room.map_contour_id]
    ambiguous = {karta_service._key(room.litera) for room in unmatched if room.litera}
    unnamed_on_site = any(room.site_id in site_ids and not room.litera for room in unmatched)
    deferred = []
    for contour_id, entry in entries.items():
        if contour_id in occupied:
            continue
        if len(krasnodar) != 1 or unnamed_on_site or karta_service._key(entry["litera"]) in ambiguous:
            deferred.append(contour_id)
            continue
        room = Premises(landlord_id=landlord_id, site_id=krasnodar[0].id,
                        label=title(entry), litera=entry["litera"])
        assign_reference(room, contour_id)
        session.add(room)
        created += 1

    report = {"created": created, "matched": matched, "deferred": deferred}
    await settings_service.set_setting(session, landlord_id, IMPORT_KEY, json.dumps(report))
    return report


async def repair_bindings_once(session: AsyncSession, landlord_id: int) -> dict | None:
    """Reconnect pre-existing accounting records to unambiguous contours in the current plan."""
    await session.scalar(select(Landlord.id).where(Landlord.id == landlord_id).with_for_update())
    if await settings_service.get_setting(session, landlord_id, BINDINGS_REPAIR_KEY) is not None:
        return None

    spaces, _ = await karta_service._map_registry(session, landlord_id)
    if not spaces:
        return None
    sites = list(await session.scalars(select(PropertySite).where(PropertySite.landlord_id == landlord_id)))
    krasnodar = {site.id for site in sites if site.template_key == "krasnodar"}
    rooms = list(await session.scalars(select(Premises).where(Premises.landlord_id == landlord_id)
                                      .order_by(Premises.id).with_for_update()))
    occupied = {room.map_contour_id for room in rooms if room.map_contour_id}
    city_rooms = [room for room in rooms if room.site_id in krasnodar or room.site_id is None]
    rooms_by_litera = defaultdict(list)
    for room in city_rooms:
        rooms_by_litera[karta_service._key(room.litera)].append(room)
    spaces_by_litera = defaultdict(list)
    for space in spaces:
        if space.litera_key and "location" not in space.drawing:
            spaces_by_litera[space.litera_key].append(space)

    matched = 0
    for litera, contours in spaces_by_litera.items():
        records = rooms_by_litera.get(litera, [])
        candidates = defaultdict(list)
        for room in records:
            if room.map_contour_id:
                continue
            name, has_city = karta_service.KRASNODAR_PREFIX.subn("", room.label.strip(), count=1)
            if room.site_id is None and not has_city and not (len(sites) == 1 and krasnodar):
                continue
            floor = FLOOR_SUFFIX.search(name)
            code = _room_code(name[:floor.start()] if floor else name)
            if code:
                possible = [space for space in contours
                            if _room_code(f"{space.drawing['plan']}.{space.drawing['number']}") == code
                            and (floor is None or space.drawing["floor"] == int(floor[1]))]
            elif len(records) == len(contours) == 1 and (floor is None or contours[0].drawing["floor"] == int(floor[1])):
                possible = contours
            else:
                continue
            if len(possible) == 1 and possible[0].contour_id not in occupied:
                candidates[possible[0].contour_id].append(room)
        for contour_id, candidates_for_contour in candidates.items():
            if len(candidates_for_contour) == 1:
                candidates_for_contour[0].map_contour_id = contour_id
                occupied.add(contour_id)
                matched += 1

    report = {
        "matched": matched,
        "unmatched": [{"id": room.id, "litera": room.litera}
                      for room in city_rooms if not room.map_contour_id],
        "unmatched_contours": [{"id": space.contour_id, "litera": space.litera_key}
                               for space in spaces
                               if "location" not in space.drawing and space.contour_id not in occupied],
    }
    await settings_service.set_setting(session, landlord_id, BINDINGS_REPAIR_KEY, json.dumps(report, ensure_ascii=False))
    return report


async def repair_expanded_bindings_once(session: AsyncSession, landlord_id: int) -> int | None:
    """Revisit records left unmatched by the original pass without reattaching later detaches."""
    await session.scalar(select(Landlord.id).where(Landlord.id == landlord_id).with_for_update())
    if await settings_service.get_setting(session, landlord_id, EXPANDED_BINDINGS_REPAIR_KEY) is not None:
        return None
    previous = await settings_service.get_setting(session, landlord_id, BINDINGS_REPAIR_KEY)
    if previous is None:
        return None
    unmatched = {row["id"] for row in json.loads(previous)["unmatched"]}
    spaces, _ = await karta_service._map_registry(session, landlord_id)
    sites = list(await session.scalars(select(PropertySite).where(PropertySite.landlord_id == landlord_id)))
    city_sites = {site.id for site in sites if site.template_key == "krasnodar"}
    rooms = list(await session.scalars(select(Premises).where(Premises.landlord_id == landlord_id)
                                      .order_by(Premises.id).with_for_update()))
    occupied = {room.map_contour_id for room in rooms if room.map_contour_id}
    records = defaultdict(list)
    for room in rooms:
        if room.site_id in city_sites or room.site_id is None:
            records[karta_service._key(room.litera)].append(room)
    contours = defaultdict(set)
    for space in spaces:
        if space.litera_key and "location" not in space.drawing:
            contours[space.litera_key].add(space.contour_id)

    matched = 0
    for key, entries in records.items():
        if len(entries) != 1:
            continue
        room = entries[0]
        if room.id not in unmatched or room.map_contour_id:
            continue
        if room.site_id is None and not (len(sites) == len(city_sites) == 1 or
                                         karta_service.KRASNODAR_PREFIX.match(room.label.strip())):
            continue
        contour = original_contour_for_expanded_litera(room, contours[key])
        if contour and contour not in occupied:
            room.map_contour_id = contour
            occupied.add(contour)
            matched += 1
    await settings_service.set_setting(session, landlord_id, EXPANDED_BINDINGS_REPAIR_KEY, str(matched))
    return matched
