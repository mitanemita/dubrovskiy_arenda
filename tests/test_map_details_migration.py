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
    migrate("upgrade", "head")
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
