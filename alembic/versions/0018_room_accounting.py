"""Move confirmed legacy room data into the premises register once."""

from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
import re

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

CITY = re.compile(r"^краснодар(?:\s*[,.:–—-]\s*|\s+)", re.I)
ROOM_CODE = re.compile(r"([A-ZА-ЯЁ]+\d*)\s*[.№]\s*(\d+)(?:\s*·\s*([12])\s+этаж)?", re.I)


def key(value):
    name = "".join((value or "").split()).upper()
    name = name.translate(str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ"))
    return "Г3" if name == "ГЗ" else name


def upgrade():
    seed = json.loads(Path(__file__).with_name("0018_room_accounting.json").read_text(encoding="utf-8"))
    db = op.get_bind()
    meta = sa.MetaData()
    premises, sites, spaces, literas, leases, meters = [
        sa.Table(name, meta, autoload_with=db)
        for name in ("premises", "property_sites", "map_spaces", "map_literas", "leases", "meters")
    ]
    owners = db.execute(sa.select(spaces.c.landlord_id).distinct()).scalars()
    for owner in owners:
        owner_sites = db.execute(sa.select(sites).where(sites.c.landlord_id == owner)).mappings().all()
        city_sites = {site["id"] for site in owner_sites if site["template_key"] == "krasnodar"}
        if not city_sites:
            continue
        city = next(iter(city_sites)) if len(city_sites) == 1 else None
        current = dict(db.execute(sa.select(spaces.c.contour_id, literas.c.name).join(
            literas, sa.and_(literas.c.landlord_id == spaces.c.landlord_id, literas.c.key == spaces.c.litera_key)
        ).where(spaces.c.landlord_id == owner)).all())
        current = {cid: name for cid, name in current.items() if cid in seed}
        rows = db.execute(sa.select(premises).where(premises.c.landlord_id == owner)
                          .order_by(premises.c.id)).mappings().all()
        occupied = {room["map_contour_id"] for room in rows if room["map_contour_id"]}
        original = defaultdict(set)
        for cid, entry in seed.items():
            original[key(entry["litera"])].add(cid)

        def imported(cid):
            entry = seed[cid]
            return {"area": Decimal(entry["area"]) if entry["area"] else None,
                    "readiness": entry["readiness"]}

        def write_room(room, cid, *, bind=False, split=False):
            changes = {field: value for field, value in imported(cid).items()
                       if value is not None and (room[field] is None or (split and field == "area"))}
            if bind:
                changes.update(map_contour_id=cid, litera=current[cid])
                occupied.add(cid)
            if changes:
                db.execute(premises.update().where(premises.c.id == room["id"]).values(**changes))

        pending = defaultdict(list)
        for room in rows:
            if room["site_id"] is not None and room["site_id"] not in city_sites:
                continue
            label, named_city = CITY.subn("", room["label"].strip(), count=1)
            confirmed_site = room["site_id"] in city_sites or named_city or len(owner_sites) == len(city_sites) == 1
            cid = room["map_contour_id"]
            if cid in seed:
                write_room(room, cid)
            elif cid is None:
                pending[key(room["litera"])].append((room, label if confirmed_site else ""))

        blocked = set()
        for litera, group in pending.items():
            source = original[litera]
            candidates = source.intersection(current)
            blocked.update(source)
            blocked.update(cid for cid, name in current.items() if key(name) == litera)
            numbered = defaultdict(list)
            for room, label in group:
                code = ROOM_CODE.fullmatch(label)
                if code:
                    plan, number, floor = code.groups()
                    matches = [cid for cid, entry in seed.items() if cid in current
                               and key(entry["plan"]) == key(plan) and entry["number"] == int(number)
                               and (floor is None or entry["floor"] == int(floor))]
                    if len(matches) == 1 and key(current[matches[0]]) == litera:
                        numbered[matches[0]].append(room)
                    continue
                if len(group) != 1 or key(re.sub(r"^литера\s+", "", label, flags=re.I)) != litera:
                    continue
                if not source or candidates != source or occupied.intersection(source):
                    continue
                if len(source) == 1:
                    cid = next(iter(source))
                    if key(current[cid]) == litera:
                        write_room(room, cid, bind=True)
                    continue
                values = [imported(cid)["area"] for cid in source]
                if not all(values) or room["area"] != sum(values, Decimal(0)) or room["is_occupied"]:
                    continue
                if any(db.scalar(sa.select(table.c.id).where(table.c.premises_id == room["id"]).limit(1))
                       is not None for table in (leases, meters)):
                    continue
                if city is None and room["site_id"] is None:
                    continue
                first, *rest = sorted(source, key=lambda cid: (seed[cid]["floor"], seed[cid]["number"]))
                write_room(room, first, bind=True, split=True)
                for cid in rest:
                    entry = seed[cid]
                    db.execute(premises.insert().values(
                        landlord_id=owner, site_id=room["site_id"] or city,
                        label=f'{entry["plan"]} №{entry["number"]} · {entry["floor"]} этаж',
                        litera=current[cid], map_contour_id=cid, address=room["address"],
                        asking_rate=room["asking_rate"], map_details=room["map_details"],
                        is_occupied=False, **imported(cid),
                    ))
                    occupied.add(cid)
            for cid, matches in numbered.items():
                if len(matches) == 1 and cid not in occupied:
                    write_room(matches[0], cid, bind=True)

        if city is None:
            continue
        for cid, litera in current.items():
            if cid in occupied or cid in blocked or not seed[cid]["area"]:
                continue
            entry = seed[cid]
            db.execute(premises.insert().values(
                landlord_id=owner, site_id=city, litera=litera, map_contour_id=cid,
                label=f'{entry["plan"]} №{entry["number"]} · {entry["floor"]} этаж',
                is_occupied=False, **imported(cid),
            ))


def downgrade():
    pass  # The imported fields are now normal accounting data and may have been edited.
