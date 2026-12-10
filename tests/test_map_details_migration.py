"""Новые сведения карты не изменяют существующие данные."""
import json
from decimal import Decimal


async def test_map_details_migration_keeps_existing_records(postgres_engine, migrate):
    await migrate("upgrade", "0009")
    tables = ("landlords", "tenants", "premises", "leases", "payments", "property_sites")
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        await conn.exec_driver_sql("INSERT INTO tenants (id,landlord_id,name,type,inn) VALUES (1,1,'Арендатор','ooo','1234567890')")
        await conn.exec_driver_sql("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        await conn.exec_driver_sql("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,is_occupied) "
                     "VALUES (1,1,'Склад','Д',1,200,true)")
        await conn.exec_driver_sql("INSERT INTO leases (id,tenant_id,premises_id,contract_no,contract_date,rent_amount,"
                     "payment_day,penalty_rate,penalty_base,status) VALUES (1,1,1,'A','2026-01-01',10000,5,0.1,'full','active')")
        await conn.exec_driver_sql("INSERT INTO payments (id,lease_id,amount,source,status) VALUES (1,1,5000,'manual','confirmed')")
        columns = {table: ", ".join((await conn.exec_driver_sql(f"SELECT * FROM {table} LIMIT 0")).keys())
                   for table in tables}
        before = {t: (await conn.exec_driver_sql(f"SELECT {columns[t]} FROM {t}")).fetchall() for t in tables}
    await migrate("upgrade", "0016")
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,'Д','Д',$1)",
                     (json.dumps({"total_area": "200", "state": "Сохранённое"}),))
        await conn.exec_driver_sql("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,'room-1','Д',$1)",
                     (json.dumps({"id": "room-1", "shape": {"points": "0,0 1,0 0,1"},
                                  "drawingArea": "150", "drawingLitera": "А", "drawingEstimated": True}),))
    await migrate("upgrade", "0017")
    async with postgres_engine.begin() as conn:
        for table in tables:
            rows = (await conn.exec_driver_sql(f"SELECT {columns[table]} FROM {table}")).fetchall()
            assert rows == before[table]
        assert (await conn.exec_driver_sql(
            "SELECT asking_rate,readiness,map_contour_id,map_details FROM premises"
        )).fetchall() == [(None, None, None, None)]
        drawing, litera = (await conn.exec_driver_sql("SELECT drawing,litera_key FROM map_spaces")).fetchone()
        assert litera == "Д"
        assert drawing == {"id": "room-1", "shape": {"points": "0,0 1,0 0,1"}}
        assert (await conn.exec_driver_sql("SELECT parameters FROM map_literas")).scalar_one() == {
            "total_area": "200", "state": "Сохранённое",
        }
    await migrate("downgrade", "0009")
    async with postgres_engine.begin() as conn:
        assert {t: (await conn.exec_driver_sql(f"SELECT * FROM {t}")).fetchall() for t in tables} == before


async def test_room_accounting_migration_restores_missing_areas_without_overwriting_contracts(postgres_engine, migrate):
    await migrate("upgrade", "0017")
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        await conn.exec_driver_sql("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        await conn.exec_driver_sql("INSERT INTO tenants (id,landlord_id,name,type,inn) VALUES (1,1,'Арендатор','ooo','1234567890')")
        await conn.exec_driver_sql("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,$1,$2,'{}')",
                         [(name, name) for name in ("И5", "И4", "И3", "И1")])
        await conn.exec_driver_sql("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,$1,$2,$3)",
                         [(cid, name, json.dumps({"id": cid})) for cid, name in [
                             ("room-112", "И5"), ("room-113", "И5"), ("room-114", "И5"),
                             ("room-115", "И3"), ("room-104", "И1"),
                         ]])
        await conn.exec_driver_sql("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,asking_rate,readiness,"
                         "map_contour_id,is_occupied) VALUES ($1,1,$2,$3,1,$4,$5,$6,$7,$8)", [
            (25, "Краснодар И4", "И4", 72.8, 300, None, None, False),
            (26, "Краснодар И5", "И5", 16.7, 800, None, "room-112", True),
            (27, "Краснодар И3", "И3", 25, 500, None, "room-115", False),
            (28, "Краснодар И1", "И1", 90.6, 750, None, None, True),
        ])
        await conn.exec_driver_sql("INSERT INTO leases (id,tenant_id,premises_id,contract_no,contract_date,rent_amount,"
                         "payment_day,penalty_rate,penalty_base,status) VALUES ($1,1,$2,$3,'2026-01-01',$4,5,0.1,'full','active')", [
            (1, 26, "I5", 30000), (2, 28, "I1", 60000),
        ])
        await conn.exec_driver_sql(
            "SELECT setval(pg_get_serial_sequence('premises', 'id'), (SELECT max(id) FROM premises))"
        )

    await migrate("upgrade", "head")
    await migrate("upgrade", "head")
    async with postgres_engine.begin() as conn:
        assert (await conn.exec_driver_sql("SELECT map_contour_id,area,asking_rate FROM premises WHERE litera='И5' "
                            "ORDER BY map_contour_id")).fetchall() == [
            ("room-112", Decimal("16.7"), 800), ("room-113", Decimal("22.2"), 300),
            ("room-114", Decimal("50.6"), 300),
        ]
        assert (await conn.exec_driver_sql("SELECT area,readiness FROM premises WHERE id=27")).fetchone() == (25, "ready")
        assert (await conn.exec_driver_sql("SELECT map_contour_id,area FROM premises WHERE id=28")).fetchone() == (None, Decimal("90.6"))
        assert (await conn.exec_driver_sql("SELECT premises_id,rent_amount FROM leases ORDER BY id")).fetchall() == [(26, 30000), (28, 60000)]
        assert (await conn.exec_driver_sql("SELECT drawing FROM map_spaces WHERE contour_id='room-113'")).fetchone()[0] == {"id": "room-113"}


async def test_whole_litera_migration_keeps_lease_and_adds_individual_rooms(postgres_engine, migrate):
    await migrate("upgrade", "0018")
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        await conn.exec_driver_sql("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        await conn.exec_driver_sql("INSERT INTO tenants (id,landlord_id,name,type,inn) VALUES (1,1,'Арендатор','ooo','1234567890')")
        await conn.exec_driver_sql("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,$1,$2,'{}')",
                         [(name, name) for name in ("К5", "Е3", "О2")])
        await conn.exec_driver_sql("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,$1,$2,$3)",
                         [(f"room-{n}", litera, json.dumps({"id": f"room-{n}"}))
                          for litera, numbers in (("К5", range(6, 14)), ("Е3", range(91, 97)), ("О2", (122, 123)))
                          for n in numbers])
        await conn.exec_driver_sql("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,map_contour_id,is_occupied) "
                         "VALUES ($1,1,$2,$3,1,$4,$5,$6)", [
            (25, "Краснодар К5", "К5", 163.5, None, True),
            (26, "Краснодар Е3", "Е3", 53, "room-91", True),
            (27, "Краснодар О2", "О2", 70.1, "room-122", True),
        ])
        await conn.exec_driver_sql("INSERT INTO leases (id,tenant_id,premises_id,contract_no,contract_date,rent_amount,"
                         "payment_day,penalty_rate,penalty_base,status) VALUES ($1,1,$2,$3,'2026-01-01',$4,5,0.1,'full','active')", [
            (1, 25, "K5", 40000), (2, 26, "E3", 30000), (3, 27, "O2", 25000),
        ])
        await conn.exec_driver_sql(
            "SELECT setval(pg_get_serial_sequence('premises', 'id'), (SELECT max(id) FROM premises))"
        )

    await migrate("upgrade", "head")
    async with postgres_engine.begin() as conn:
        assert (await conn.exec_driver_sql("SELECT premises_id,rent_amount FROM leases ORDER BY id")).fetchall() == [
            (25, 40000), (26, 30000), (27, 25000),
        ]
        assert (await conn.exec_driver_sql("SELECT map_contour_id,area FROM premises WHERE id IN (25,26,27) ORDER BY id")).fetchall() == [
            (None, 163.5), (None, 53), ("room-122", Decimal("70.1")),
        ]
        for parent_id, count, area in [(25, 8, 163.5), (26, 6, 53), (27, 0, 0)]:
            rooms = (await conn.exec_driver_sql("SELECT area FROM premises WHERE lease_scope_id=$1", (parent_id,))).fetchall()
            assert len(rooms) == count
            assert round(sum(room[0] for room in rooms), 2) == area


async def test_room_area_migration_covers_every_contour_and_preserves_saved_values(postgres_engine, migrate):
    from app.services.karta_service import _technical_template

    await migrate("upgrade", "0019")
    _, contours, _ = _technical_template()
    async with postgres_engine.begin() as conn:
        await conn.exec_driver_sql("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        await conn.exec_driver_sql("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        await conn.exec_driver_sql("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,'И4','И4','{}')")
        await conn.exec_driver_sql("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,$1,$2,$3)",
                         [(cid, "И4" if cid == "room-113" else None, json.dumps({"id": cid})) for cid in contours])
        await conn.exec_driver_sql("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,map_contour_id,is_occupied) "
                         "VALUES ($1,1,$2,$3,1,$4,$5,false)", [
            (1, "Краснодар И4 №1", "И4", 28.5, None),
            (2, "Старый пустой метраж", None, 0, "room-101"),
            (3, "Уточнённая вручную", None, 101.2, "room-102"),
        ])
        await conn.exec_driver_sql(
            "SELECT setval(pg_get_serial_sequence('premises', 'id'), (SELECT max(id) FROM premises))"
        )

    await migrate("upgrade", "head")
    async with postgres_engine.begin() as conn:
        rooms = {cid: (area, estimated, litera) for cid, area, estimated, litera in (await conn.exec_driver_sql(
            "SELECT map_contour_id,area,area_estimated,litera FROM premises"
        ))}
        assert rooms.keys() == contours.keys()
        assert (await conn.exec_driver_sql("SELECT id FROM premises WHERE map_contour_id='room-113'")).fetchone() == (1,)
        assert rooms["room-113"] == (Decimal("28.5"), False, "И4")
        assert rooms["room-101"] == (Decimal("11.9"), True, None)
        assert rooms["room-102"] == (Decimal("101.2"), False, None)
        assert sum(estimated for _, estimated, _ in rooms.values()) == 19
        assert all(area > 0 for area, _, _ in rooms.values())
