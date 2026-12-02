"""Descarga Chinook (lerocha/chinook-database v1.4.5, facturas 2009-2013) a data/chinook.db."""
import hashlib
import os
import tempfile
import urllib.request
from pathlib import Path

URL = "https://github.com/lerocha/chinook-database/releases/download/v1.4.5/Chinook_Sqlite.sqlite"
SHA256 = "bdf635be69850bd3be09c9a2dbeef7ddfb80036bd3ef3381383cd03b61e4a61a"
DEST = Path(__file__).resolve().parent.parent / "data" / "chinook.db"


def main() -> None:
    if DEST.exists() and hashlib.sha256(DEST.read_bytes()).hexdigest() == SHA256:
        print(f"ok: {DEST} ya existe")
        return
    with urllib.request.urlopen(URL, timeout=60) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != SHA256:
        raise SystemExit(f"SHA-256 no coincide: {got} != {SHA256}")
    DEST.parent.mkdir(exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DEST.parent)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, DEST)
    print(f"descargado: {DEST}")


if __name__ == "__main__":
    main()
