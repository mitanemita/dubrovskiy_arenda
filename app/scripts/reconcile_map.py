"""Preview and apply Krasnodar map bindings."""

import argparse
import asyncio
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
import re

from sqlalchemy import select

from app.db.base import async_session_factory
from app.db.models import Landlord, MapSpace, Premises, PropertySite
from app.services import karta_service as karta, technical_seed


def build_report(spaces, rooms, sites, changes):
    city_sites = {site.id for site in sites if site.template_key == "krasnodar"}
    if not city_sites:
        raise ValueError("В справочнике нет площадки с картой Краснодара.")

    occupied = {room.map_contour_id: room for room in rooms if room.map_contour_id}
    contours = {space.contour_id: space for space in spaces if "location" not in space.drawing}
    for contour, litera in changes.items():
        if contour not in contours or not litera:
            raise ValueError(f"Недопустимое назначение {contour}={litera}.")
        if contour in occupied:
            raise ValueError(f"{contour} уже привязан к записи БД. Проверьте её в справочнике.")

    assignments = {cid: karta._key(changes.get(cid, space.litera_key)) for cid, space in contours.items()}
    contours_by_litera = defaultdict(list)
    for cid, litera in assignments.items():
        contours_by_litera[litera].append(cid)

    records = defaultdict(list)
    names = {}
    outside_scope = []
    for room in rooms:
        if room.site_id is not None and room.site_id not in city_sites:
            continue
        name, has_city = karta.KRASNODAR_PREFIX.subn("", room.label.strip(), count=1)
        if room.site_id is None and not (has_city or len(sites) == 1 or room.map_contour_id in contours):
            outside_scope.append(room.id)
            continue
        names[room.id] = name
        records[karta._key(room.litera)].append(room)

    candidates = defaultdict(list)
    for litera, entries in records.items():
        if not litera:
            continue
        ids = contours_by_litera[litera]
        for room in entries:
            if room.map_contour_id:
                continue
            name = names[room.id]
            floor = technical_seed.FLOOR_SUFFIX.search(name)
            if floor:
                name = name[:floor.start()]
            code = technical_seed._room_code(name)
            possible = [cid for cid in ids if not floor or contours[cid].drawing["floor"] == int(floor[1])]
            if code:
                possible = [
                    cid for cid in possible if code == technical_seed._room_code(
                        f'{contours[cid].drawing["plan"]}.{contours[cid].drawing["number"]}'
                    )
                ]
            else:
                name = re.sub(r"^литера\s+", "", name, flags=re.I)
                if karta._key(name) != litera or len(entries) != 1:
                    continue
                if len(ids) != 1:
                    original = [cid for cid, space in contours.items()
                                if karta._key(space.drawing.get("drawingLitera")) == litera]
                    # Check the original contour, not another same-sized room added later.
                    if len(original) != 1 or original[0] not in possible:
                        continue
                    drawing = contours[original[0]].drawing
                    area = drawing.get("drawingArea")
                    if area is None or drawing.get("drawingEstimated") or Decimal(area) != room.area:
                        continue
                    possible = original
            if len(possible) == 1 and possible[0] not in occupied:
                candidates[possible[0]].append(room.id)

    bindings = {cid: ids[0] for cid, ids in sorted(candidates.items()) if len(ids) == 1}
    bound_records = set(bindings.values())
    return {
        "назначить_литеру": {
            cid: {"было": contours[cid].litera_key, "будет": litera}
            for cid, litera in changes.items()
            if karta._key(contours[cid].litera_key) != karta._key(litera)
        },
        "привязать_контур_к_записи": bindings,
        "отличия_от_чертежа_для_проверки": [
            {"контур": cid, "чертёж": space.drawing.get("drawingLitera"),
             "реестр": assignments[cid], "запись": occupied[cid].id if cid in occupied else None}
            for cid, space in contours.items()
            if assignments[cid] != karta._key(space.drawing.get("drawingLitera"))
        ],
        "связанные_с_расхождением": [
            {"запись": room.id, "литера_записи": room.litera, "контур": cid, "реестр": assignments.get(cid)}
            for cid, room in sorted(occupied.items())
            if room.id in names and (cid not in contours or karta._key(room.litera) != assignments[cid])
        ],
        "записи_без_однозначного_контура": [
            {"запись": room.id, "литера": room.litera, "площадь": str(room.area) if room.area is not None else None,
             "контуры_литеры": contours_by_litera[litera]}
            for litera, entries in records.items() for room in entries
            if not room.map_contour_id and room.id not in bound_records
        ],
        "контуры_без_записи": [
            {"контур": cid, "литера": litera}
            for cid, litera in assignments.items() if cid not in occupied and cid not in bindings
        ],
        "записи_без_подтверждённой_площадки": outside_scope,
    }


async def reconcile(changes, expected):
    async with async_session_factory() as db:
        owner_query = select(Landlord.id)
        if expected is not None:
            owner_query = owner_query.with_for_update()
        owner = (await db.scalars(owner_query)).one()
        room_query = select(Premises).where(Premises.landlord_id == owner).order_by(Premises.id)
        if expected is not None:
            room_query = room_query.with_for_update()
        rooms = list(await db.scalars(room_query))
        sites = list(await db.scalars(select(PropertySite).where(PropertySite.landlord_id == owner)))
        spaces = list(await db.scalars(select(MapSpace).where(MapSpace.landlord_id == owner)
                                      .order_by(MapSpace.contour_id)))
        if not spaces:
            raise ValueError("Реестр карты ещё не заполнен.")
        report = build_report(spaces, rooms, sites, changes)
        current = await karta.technical_map_data(db, owner)
        report["текущая_сводка_по_литерам"] = {
            litera: {
                "площадь": row["area"], "известная_часть_площади": row["known_area"],
                "площадь_записи_без_контура": row.get("legacy_area"),
                "площадь_включает_чертёж": row["area_uses_drawing"],
                "есть_действующая_аренда": bool(row["tenants"]),
                "фактическая_ставка": row["fact_rate"], "предполагаемая_ставка": row["rate"],
                "фактическая_ставка_по_части_площади": row["fact_rate_partial"],
                "фактическая_ставка_учитывает_чертёж": row["fact_rate_uses_drawing"],
                "площадь_для_расчёта_ставки": row.get("fact_rate_area"),
                "разные_предполагаемые_ставки": row["rate_varies"],
            }
            for litera, row in current["litera_summaries"].items()
        }
        preview = json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2)
        code = sha256(preview.encode()).hexdigest()[:16]
        if expected is None:
            print(preview)
            print(f"Код применения: {code}")
            return
        if code != expected:
            raise ValueError("Данные изменились. Сформируйте новый отчёт.")

        for cid, item in report["назначить_литеру"].items():
            space = await db.get(MapSpace, (owner, cid))
            space.litera_key = await karta._ensure_litera(db, owner, item["будет"])
        by_id = {room.id: room for room in rooms}
        for cid, room_id in report["привязать_контур_к_записи"].items():
            by_id[room_id].map_contour_id = cid
        await db.commit()
        print(f'Назначено литер: {len(report["назначить_литеру"])}. '
              f'Привязано записей: {len(report["привязать_контур_к_записи"])}.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set-litera", action="append", default=[], metavar="КОНТУР=ЛИТЕРА")
    parser.add_argument("--apply", metavar="КОД")
    args = parser.parse_args()
    changes = {}
    try:
        for item in args.set_litera:
            contour, litera = item.split("=", 1)
            if contour in changes:
                raise ValueError(f"Повторное назначение контура {contour}.")
            changes[contour] = karta.normalize_litera(litera, required=True)
        asyncio.run(reconcile(changes, args.apply))
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
