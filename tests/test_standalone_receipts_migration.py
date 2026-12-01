"""Новая таблица добавляется без изменения существующих данных."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def test_standalone_receipts_migration_preserves_existing_data(tmp_path):
    repo = Path(__file__).resolve().parents[1]
    db = tmp_path / "records.sqlite"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}"}
    def migrate(*args):
        subprocess.run([sys.executable, "-m", "alembic", *args], cwd=repo, env=env, check=True, capture_output=True, text=True)
    migrate("upgrade", "0010")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO landlords (id,name,type,inn,tax_mode) VALUES (1,'Владелец','ip','123456789012','ausn')")
        before = conn.execute("SELECT * FROM landlords").fetchall()
    migrate("upgrade", "head")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT * FROM landlords").fetchall() == before
        conn.execute("INSERT INTO standalone_receipts (landlord_id,period,amount,payment_date) VALUES (1,'2026-11-01',100,'2026-11-30')")
        assert conn.execute("SELECT amount FROM standalone_receipts").fetchone()[0] == 100
    migrate("downgrade", "0010")
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT * FROM landlords").fetchall() == before
