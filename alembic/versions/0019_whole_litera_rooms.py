"""Preserve whole-litera contracts while importing their individual rooms."""

from collections import defaultdict
from decimal import Decimal
import json
from pathlib import Path
import re

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

CITY = re.compile(r"^краснодар(?:\s*[,.:–—-]\s*|\s+)", re.I)


def key(value):
    name = "".join((value or "").split()).upper()
    name = name.translate(str.maketrans("ABCEHKMOPTXY", "АВСЕНКМОРТХУ"))
    return "Г3" if name == "ГЗ" else name


def whole_name(label):
    label = CITY.sub("", label.strip(), count=1)
    return key(re.sub(r"^литера\s+", "", label, flags=re.I))


def upgrade():
    with op.batch_alter_table("premises") as batch:
        batch.add_column(sa.Column("lease_scope_id", sa.Integer, nullable=True))
        batch.create_foreign_key("fk_premises_lease_scope", "premises", ["lease_scope_id"], ["id"], ondelete="SET NULL")

    seed = json.loads(Path(__file__).with_name("0018_room_accounting.json").read_text(encoding="utf-8"))
    source = defaultdict(set)
    for cid, item in seed.items():
        if item["litera"]:
            source[key(item["litera"])].add(cid)

    db = op.get_bind()
    meta = sa.MetaData()
    premises, sites, spaces, literas = [sa.Table(name, meta, autoload_with=db)
                                       for name in ("premises", "property_sites", "map_spaces", "map_literas")]
    for owner in db.execute(sa.select(spaces.c.landlord_id).distinct()).scalars().all():
        owner_sites = db.execute(sa.select(sites).where(sites.c.landlord_id == owner)).mappings().all()
        city_sites = [site["id"] for site in owner_sites if site["template_key"] == "krasnodar"]
        if len(city_sites) != 1:
            continue
        city = city_sites[0]
        rows = db.execute(sa.select(premises).where(premises.c.landlord_id == owner)).mappings().all()
        assigned = dict(db.execute(sa.select(spaces.c.contour_id, literas.c.name).join(
            literas, sa.and_(literas.c.landlord_id == spaces.c.landlord_id, literas.c.key == spaces.c.litera_key)
        ).where(spaces.c.landlord_id == owner)).all())
        occupied = {room["map_contour_id"]: room for room in rows if room["map_contour_id"]}
        groups = defaultdict(list)
        for room in rows:
            if room["site_id"] in (None, city):
                groups[key(room["litera"])].append(room)

        for litera, contours in source.items():
            current = {cid for cid in contours if key(assigned.get(cid)) == litera}
            if not current or len(contours) <= 1:
                continue
            records = groups[litera]
            named = [room for room in records if whole_name(room["label"]) == litera and (
                room["site_id"] == city or len(owner_sites) == 1 or CITY.match(room["label"].strip())
            )]
            if len(named) != 1:
                continue
            parent = named[0]
            if any(room["id"] != parent["id"] and not room["map_contour_id"] for room in records):
                continue
            if any(occupied[cid]["site_id"] not in (None, city) for cid in current & occupied.keys()):
                continue
            if parent["map_contour_id"]:
                areas = [seed[cid]["area"] for cid in contours]
                if (current != contours or parent["map_contour_id"] not in current or not all(areas)
                        or parent["area"] != sum(Decimal(area) for area in areas)):
                    continue
                db.execute(premises.update().where(premises.c.id == parent["id"]).values(map_contour_id=None))
                del occupied[parent["map_contour_id"]]

            for cid in sorted(current):
                entry = seed[cid]
                area = Decimal(entry["area"]) if entry["area"] else None
                if cid in occupied:
                    room = occupied[cid]
                    values = {"lease_scope_id": parent["id"]}
                    if room["area"] is None and area is not None:
                        values["area"] = area
                    if room["readiness"] is None and entry["readiness"]:
                        values["readiness"] = entry["readiness"]
                    db.execute(premises.update().where(premises.c.id == room["id"]).values(**values))
                else:
                    db.execute(premises.insert().values(
                        landlord_id=owner, site_id=city, litera=assigned[cid], map_contour_id=cid,
                        label=f'{entry["plan"]} №{entry["number"]} · {entry["floor"]} этаж',
                        lease_scope_id=parent["id"], area=area, asking_rate=parent["asking_rate"],
                        readiness=entry["readiness"], is_occupied=False,
                    ))


def downgrade():
    with op.batch_alter_table("premises") as batch:
        batch.drop_constraint("fk_premises_lease_scope", type_="foreignkey")
        batch.drop_column("lease_scope_id")
