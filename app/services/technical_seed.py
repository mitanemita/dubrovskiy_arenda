"""One-time import of the surveyed Krasnodar premises."""
from collections import Counter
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


def assign_reference(room: Premises, contour_id: str) -> None:
    entry = catalogue()[contour_id]
    previous = room.map_details if room.map_contour_id == contour_id else None
    room.map_contour_id = contour_id
    room.map_details = {**entry["details"], **(previous or {})}
    if room.area is None and entry["area"] is not None:
        room.area = Decimal(entry["area"])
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
