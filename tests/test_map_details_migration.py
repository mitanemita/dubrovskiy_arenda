"""Новые сведения карты не изменяют существующие данные."""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def test_map_details_migration_keeps_existing_records(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    db = tmp_path / "records.sqlite"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite+aiosqlite:///{db}"

    def migrate(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=repo, env=env,
                       check=True, capture_output=True, text=True)

    migrate("upgrade", "0009")
    tables = ("landlords", "tenants", "premises", "leases", "payments", "property_sites")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        conn.execute("INSERT INTO tenants (id,landlord_id,name,type,inn) VALUES (1,1,'Арендатор','ooo','1234567890')")
        conn.execute("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        conn.execute("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,is_occupied) "
                     "VALUES (1,1,'Склад','Д',1,200,1)")
        conn.execute("INSERT INTO leases (id,tenant_id,premises_id,contract_no,contract_date,rent_amount,"
                     "payment_day,penalty_rate,penalty_base,status) VALUES (1,1,1,'A','2026-01-01',10000,5,0.1,'full','active')")
        conn.execute("INSERT INTO payments (id,lease_id,amount,source,status) VALUES (1,1,5000,'manual','confirmed')")
        columns = {t: ", ".join(column[1] for column in conn.execute(f"PRAGMA table_info({t})"))
                   for t in tables}
        before = {t: conn.execute(f"SELECT {columns[t]} FROM {t}").fetchall() for t in tables}
    migrate("upgrade", "0016")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,'Д','Д',?)",
                     (json.dumps({"total_area": "200", "state": "Сохранённое"}),))
        conn.execute("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,'room-1','Д',?)",
                     (json.dumps({"id": "room-1", "shape": {"points": "0,0 1,0 0,1"},
                                  "drawingArea": "150", "drawingLitera": "А", "drawingEstimated": True}),))
    migrate("upgrade", "0017")
    with sqlite3.connect(db) as conn:
        for table in tables:
            rows = conn.execute(f"SELECT {columns[table]} FROM {table}").fetchall()
            assert rows == before[table]
        assert conn.execute(
            "SELECT asking_rate,readiness,map_contour_id,map_details FROM premises"
        ).fetchall() == [(None, None, None, None)]
        drawing, litera = conn.execute("SELECT drawing,litera_key FROM map_spaces").fetchone()
        assert litera == "Д"
        assert json.loads(drawing) == {"id": "room-1", "shape": {"points": "0,0 1,0 0,1"}}
        assert json.loads(conn.execute("SELECT parameters FROM map_literas").fetchone()[0]) == {
            "total_area": "200", "state": "Сохранённое",
        }
    migrate("downgrade", "0009")
    with sqlite3.connect(db) as conn:
        assert {t: conn.execute(f"SELECT * FROM {t}").fetchall() for t in tables} == before


def test_room_accounting_migration_restores_missing_areas_without_overwriting_contracts(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    db = tmp_path / "room-accounting.sqlite"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}"}

    def migrate(revision):
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision], cwd=repo, env=env,
                       check=True, capture_output=True, text=True)

    migrate("0017")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        conn.execute("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        conn.execute("INSERT INTO tenants (id,landlord_id,name,type,inn) VALUES (1,1,'Арендатор','ooo','1234567890')")
        conn.executemany("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,?,?,'{}')",
                         [(name, name) for name in ("И5", "И4", "И3", "И1")])
        conn.executemany("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,?,?,?)",
                         [(cid, name, json.dumps({"id": cid})) for cid, name in [
                             ("room-112", "И5"), ("room-113", "И5"), ("room-114", "И5"),
                             ("room-115", "И3"), ("room-104", "И1"),
                         ]])
        conn.executemany("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,asking_rate,readiness,"
                         "map_contour_id,is_occupied) VALUES (?,1,?,?,1,?,?,?,?,?)", [
            (25, "Краснодар И4", "И4", 72.8, 300, None, None, False),
            (26, "Краснодар И5", "И5", 16.7, 800, None, "room-112", True),
            (27, "Краснодар И3", "И3", 25, 500, None, "room-115", False),
            (28, "Краснодар И1", "И1", 90.6, 750, None, None, True),
        ])
        conn.executemany("INSERT INTO leases (id,tenant_id,premises_id,contract_no,contract_date,rent_amount,"
                         "payment_day,penalty_rate,penalty_base,status) VALUES (?,1,?,?,'2026-01-01',?,5,0.1,'full','active')", [
            (1, 26, "I5", 30000), (2, 28, "I1", 60000),
        ])
    migrate("head")
    migrate("head")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT map_contour_id,area,asking_rate FROM premises WHERE litera='И5' "
                            "ORDER BY map_contour_id").fetchall() == [
            ("room-112", 16.7, 800), ("room-113", 22.2, 300), ("room-114", 50.6, 300),
        ]
        assert conn.execute("SELECT area,readiness FROM premises WHERE id=27").fetchone() == (25, "ready")
        assert conn.execute("SELECT map_contour_id,area FROM premises WHERE id=28").fetchone() == (None, 90.6)
        assert conn.execute("SELECT premises_id,rent_amount FROM leases ORDER BY id").fetchall() == [(26, 30000), (28, 60000)]
        assert conn.execute("SELECT drawing FROM map_spaces WHERE contour_id='room-113'").fetchone()[0] == '{"id": "room-113"}'


def test_whole_litera_migration_keeps_lease_and_adds_individual_rooms(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    db = tmp_path / "whole-litera.sqlite"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}"}

    def migrate(revision):
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision], cwd=repo, env=env,
                       check=True, capture_output=True, text=True)

    migrate("0018")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        conn.execute("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        conn.execute("INSERT INTO tenants (id,landlord_id,name,type,inn) VALUES (1,1,'Арендатор','ooo','1234567890')")
        conn.executemany("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,?,?,'{}')",
                         [(name, name) for name in ("К5", "Е3", "О2")])
        conn.executemany("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,?,?,?)",
                         [(f"room-{n}", litera, json.dumps({"id": f"room-{n}"}))
                          for litera, numbers in (("К5", range(6, 14)), ("Е3", range(91, 97)), ("О2", (122, 123)))
                          for n in numbers])
        conn.executemany("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,map_contour_id,is_occupied) "
                         "VALUES (?,1,?,?,1,?,?,?)", [
            (25, "Краснодар К5", "К5", 163.5, None, True),
            (26, "Краснодар Е3", "Е3", 53, "room-91", True),
            (27, "Краснодар О2", "О2", 70.1, "room-122", True),
        ])
        conn.executemany("INSERT INTO leases (id,tenant_id,premises_id,contract_no,contract_date,rent_amount,"
                         "payment_day,penalty_rate,penalty_base,status) VALUES (?,1,?,?,'2026-01-01',?,5,0.1,'full','active')", [
            (1, 25, "K5", 40000), (2, 26, "E3", 30000), (3, 27, "O2", 25000),
        ])
    migrate("head")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT premises_id,rent_amount FROM leases ORDER BY id").fetchall() == [
            (25, 40000), (26, 30000), (27, 25000),
        ]
        assert conn.execute("SELECT map_contour_id,area FROM premises WHERE id IN (25,26,27) ORDER BY id").fetchall() == [
            (None, 163.5), (None, 53), ("room-122", 70.1),
        ]
        for parent_id, count, area in [(25, 8, 163.5), (26, 6, 53), (27, 0, 0)]:
            rooms = conn.execute("SELECT area FROM premises WHERE lease_scope_id=?", (parent_id,)).fetchall()
            assert len(rooms) == count
            assert round(sum(room[0] for room in rooms), 2) == area


def test_room_area_migration_covers_every_contour_and_preserves_saved_values(tmp_path):
    from app.services.karta_service import _technical_template

    repo = Path(__file__).resolve().parents[1]
    db = tmp_path / "all-room-areas.sqlite"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}"}

    def migrate(revision):
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision], cwd=repo, env=env,
                       check=True, capture_output=True, text=True)

    migrate("0019")
    _, contours, _ = _technical_template()
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        conn.execute("INSERT INTO property_sites (id,landlord_id,name,template_key) VALUES (1,1,'Краснодар','krasnodar')")
        conn.execute("INSERT INTO map_literas (landlord_id,key,name,parameters) VALUES (1,'И4','И4','{}')")
        conn.executemany("INSERT INTO map_spaces (landlord_id,contour_id,litera_key,drawing) VALUES (1,?,?,?)",
                         [(cid, "И4" if cid == "room-113" else None, json.dumps({"id": cid})) for cid in contours])
        conn.executemany("INSERT INTO premises (id,landlord_id,label,litera,site_id,area,map_contour_id,is_occupied) "
                         "VALUES (?,1,?,?,1,?,?,0)", [
            (1, "Краснодар И4 №1", "И4", 28.5, None),
            (2, "Старый пустой метраж", None, 0, "room-101"),
            (3, "Уточнённая вручную", None, 101.2, "room-102"),
        ])

    migrate("head")
    with sqlite3.connect(db) as conn:
        rooms = {cid: (area, estimated, litera) for cid, area, estimated, litera in conn.execute(
            "SELECT map_contour_id,area,area_estimated,litera FROM premises"
        )}
        assert rooms.keys() == contours.keys()
        assert conn.execute("SELECT id FROM premises WHERE map_contour_id='room-113'").fetchone() == (1,)
        assert rooms["room-113"] == (28.5, 0, "И4")
        assert rooms["room-101"] == (11.9, 1, None)
        assert rooms["room-102"] == (101.2, 0, None)
        assert sum(estimated for _, estimated, _ in rooms.values()) == 19
        assert all(area > 0 for area, _, _ in rooms.values())
