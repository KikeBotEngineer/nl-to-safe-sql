import os
import sqlite3
import time
from pathlib import Path

DB_PATH = os.environ.get("CHINOOK_DB") or str(
    Path(__file__).resolve().parent.parent / "data" / "chinook.db"
)


# Capa 5: solo lectura. Todo lo demás (ATTACH, PRAGMA, escrituras, DDL) se deniega.
_ALLOWED = frozenset({
    sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE,
})


class QueryTimeout(Exception):
    pass


def _dict_row(cur, row):
    return {d[0]: v for d, v in zip(cur.description, row)}


def connect() -> sqlite3.Connection:
    path = Path(DB_PATH).resolve()
    if not path.is_file():
        raise FileNotFoundError(
            f"Base de datos no encontrada: {path} (ejecuta scripts/download_chinook.py)"
        )
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    conn.execute("PRAGMA query_only = ON")
    conn.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)  # sin ATTACH: no crea archivos nuevos
    conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_OK if action in _ALLOWED
                        else sqlite3.SQLITE_DENY)
    conn.row_factory = _dict_row
    return conn


def run(sql: str, params: list | dict, timeout: float = 2.0) -> list[dict]:
    conn = connect()
    deadline = time.monotonic() + timeout
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as e:
        if "interrupted" in str(e) and time.monotonic() > deadline:
            raise QueryTimeout(f"consulta excedió {timeout}s") from e
        raise
    finally:
        conn.close()


def load_catalogs() -> dict:
    conn = connect()

    def q(sql):
        return conn.execute(sql).fetchall()

    try:
        return {
            "artists": [(r["ArtistId"], r["Name"]) for r in q("SELECT ArtistId, Name FROM Artist")],
            "genres": [(r["GenreId"], r["Name"]) for r in q("SELECT GenreId, Name FROM Genre")],
            "countries": [r["Country"] for r in q(
                "SELECT DISTINCT Country FROM Customer WHERE Country IS NOT NULL ORDER BY 1")],
            "customers": [(r["CustomerId"], f"{r['FirstName']} {r['LastName']}") for r in q(
                "SELECT CustomerId, FirstName, LastName FROM Customer")],
        }
    finally:
        conn.close()
