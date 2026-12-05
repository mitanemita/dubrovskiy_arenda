"""Populate the premises register for all room contours."""

from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
import re

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

CITY = re.compile(r"^краснодар(?:\s*[,.:–—-]\s*|\s+)", re.I)
ROOM_CODE = re.compile(r"([A-ZА-ЯЁ]+\d*)\s*[.№]\s*(\d+)(?:\s*·\s*([12])\s+этаж)?", re.I)


def key(value):
    name = "".join((value or "").split()).upper()
    name = name.translate(str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ"))
    return "Г3" if name == "ГЗ" else name


def upgrade():
    op.add_column("premises", sa.Column("area_estimated", sa.Boolean, nullable=False, server_default=sa.false()))
    seed = json.loads(Path(__file__).with_name("0018_room_accounting.json").read_text(encoding="utf-8"))
    # Areas of the remaining 20 polygons were calibrated against confirmed
    # room areas on the same plan/floor, or nearby rooms of comparable size.
    estimates = json.loads(Path(__file__).with_name("0020_room_area_estimates.json").read_text(encoding="utf-8"))
    missing = {cid for cid, item in seed.items() if not item["area"]}
    if missing != estimates.keys():
        raise ValueError("Missing or unexpected estimated room areas")
    db = op.get_bind()
    meta = sa.MetaData()
    premises, sites, spaces, literas = [sa.Table(name, meta, autoload_with=db)
                                       for name in ("premises", "property_sites", "map_spaces", "map_literas")]
    for owner in db.execute(sa.select(spaces.c.landlord_id).distinct()).scalars().all():
        owner_sites = db.execute(sa.select(sites).where(sites.c.landlord_id == owner)).mappings().all()
        city_sites = [site["id"] for site in owner_sites if site["template_key"] == "krasnodar"]
        city = city_sites[0] if len(city_sites) == 1 else None
        bound = sa.and_(literas.c.landlord_id == spaces.c.landlord_id, literas.c.key == spaces.c.litera_key)
        registered = dict(db.execute(sa.select(spaces.c.contour_id, literas.c.name).outerjoin(
            literas, bound
        ).where(spaces.c.landlord_id == owner)).all())
        registered = {cid: name for cid, name in registered.items() if cid in seed}
        rows = db.execute(sa.select(premises).where(premises.c.landlord_id == owner)).mappings().all()
        occupied = {room["map_contour_id"]: room for room in rows if room["map_contour_id"]}
        scopes = defaultdict(set)
        candidates = defaultdict(list)
        for room in rows:
            if room["site_id"] is not None and room["site_id"] not in city_sites:
                continue
            cid = room["map_contour_id"]
            if cid in registered and room["lease_scope_id"]:
                original = key(seed[cid]["litera"])
                if original and key(registered[cid]) == original:
                    scopes[original].add(room["lease_scope_id"])
            if cid is not None:
                continue
            label, named_city = CITY.subn("", room["label"].strip(), count=1)
            if room["site_id"] is None and not (named_city or len(owner_sites) == len(city_sites) == 1):
                continue
            if (code := ROOM_CODE.fullmatch(label)) is None:
                continue
            plan, number, floor = code.groups()
            matches = [cid for cid, litera in registered.items() if cid not in occupied
                       and key(litera) == key(room["litera"]) and key(seed[cid]["plan"]) == key(plan)
                       and seed[cid]["number"] == int(number)
                       and (floor is None or seed[cid]["floor"] == int(floor))]
            if len(matches) == 1:
                candidates[matches[0]].append(room)

        for cid, litera in registered.items():
            entry = seed[cid]
            exact = entry["area"]
            values = {"area": Decimal(exact or estimates[cid]), "area_estimated": exact is None}
            room = occupied.get(cid)
            if room is not None:
                if room["area"] is None or room["area"] <= 0:
                    db.execute(premises.update().where(premises.c.id == room["id"]).values(**values))
                continue

            matches = candidates[cid]
            if len(matches) == 1:
                room = matches[0]
                changes = {"map_contour_id": cid, "litera": litera}
                if room["area"] is None or room["area"] <= 0:
                    changes.update(values)
                db.execute(premises.update().where(premises.c.id == room["id"]).values(**changes))
                continue

            original = key(entry["litera"])
            scope_ids = scopes[original] if original and key(litera) == original else set()
            scope_id = next(iter(scope_ids)) if len(scope_ids) == 1 and not matches else None
            db.execute(premises.insert().values(
                landlord_id=owner, site_id=city, litera=litera, map_contour_id=cid,
                label=f'{entry["plan"]} №{entry["number"]} · {entry["floor"]} этаж',
                lease_scope_id=scope_id, readiness=entry["readiness"], is_occupied=False, **values,
            ))


def downgrade():
    op.drop_column("premises", "area_estimated")
