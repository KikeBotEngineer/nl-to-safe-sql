import sqlite3

import pytest

from app import db

if not db.Path(db.DB_PATH).is_file():
    pytest.skip(
        "data/chinook.db no existe: ejecuta scripts/download_chinook.py", allow_module_level=True
    )


def test_insert_fails():
    conn = db.connect()
    with pytest.raises(sqlite3.DatabaseError):  # el autorizador deniega antes de query_only
        conn.execute("INSERT INTO Genre (GenreId, Name) VALUES (999, 'x')")
    conn.close()


def test_timeout():
    sql = (
        "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c WHERE x < 1000000000) "
        "SELECT count(*) FROM c"
    )
    with pytest.raises(db.QueryTimeout):
        db.run(sql, [], timeout=0.2)


def test_missing_db(monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", "no/existe.db")
    with pytest.raises(FileNotFoundError, match="no/existe|existe.db"):
        db.connect()


def test_catalogs():
    c = db.load_catalogs()
    assert all(c.values())
    assert "Led Zeppelin" in [n for _, n in c["artists"]]
    assert "Luís Gonçalves" in [n for _, n in c["customers"]]


def test_invoice_dates():
    r = db.run("SELECT MIN(InvoiceDate) a, MAX(InvoiceDate) b FROM Invoice", [])[0]
    assert r["a"].startswith("2009") and r["b"].startswith("2013")
