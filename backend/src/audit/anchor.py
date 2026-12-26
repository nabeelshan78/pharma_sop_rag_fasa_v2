# backend/src/audit/anchor.py
"""
Audit trail completeness anchor
================================
The hash chain proves that no record was changed, removed or inserted IN THE MIDDLE of the
audit trail, but it cannot show that the NEWEST records were removed (the shortened chain is
still consistent). The anchor closes that gap:

  - After every audit record is committed, its id, hash and timestamp are written to
    data/audit_anchor.json — a file OUTSIDE the database ("latest expected record").
  - The integrity check (verify_chain.py) confirms that this record still exists with the
    same hash and that nothing newer is missing, independently of the chain check.

The anchor only moves forward. It is reset to the database's last record only when the whole
database is legitimately replaced (system restore or its rollback), and created from the last
record at the first start if it does not exist yet.
"""
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

_LOCK = threading.Lock()


def _db_path() -> str:
    from src.auth import database as _database
    return _database.DB_PATH


def anchor_path(db_path: str = None) -> str:
    return os.path.join(os.path.dirname(db_path or _db_path()), "audit_anchor.json")


def read_anchor(db_path: str = None):
    try:
        with open(anchor_path(db_path), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) and "last_record_id" in data else None
    except (FileNotFoundError, ValueError):
        return None


def _write(data: dict, db_path: str = None) -> None:
    path = anchor_path(db_path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({**data, "updated_utc": datetime.now(timezone.utc).isoformat()}, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def update_anchor(record_id: int, record_hash: str, timestamp_utc: str) -> None:
    """Called after an audit record was committed. Only moves forward (never backwards)."""
    if record_id is None:
        return
    with _LOCK:
        current = read_anchor()
        if current and int(current.get("last_record_id") or 0) >= int(record_id):
            return
        _write({"last_record_id": int(record_id), "last_record_hash": record_hash,
                "last_record_timestamp_utc": timestamp_utc})


def _db_tail(db_path: str):
    conn = sqlite3.connect(db_path, timeout=30)
    try:
        row = conn.execute("SELECT id, record_hash, timestamp_utc FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    return row


def reset_anchor_from_db(db_path: str = None) -> None:
    """Sets the anchor to the database's last record (after the database was legitimately replaced)."""
    db_path = db_path or _db_path()
    with _LOCK:
        row = _db_tail(db_path)
        if row is None:
            try:
                os.remove(anchor_path(db_path))
            except FileNotFoundError:
                pass
            return
        _write({"last_record_id": row[0], "last_record_hash": row[1], "last_record_timestamp_utc": row[2],
                "reset_reason": "database replaced (system restore or rollback)"}, db_path)


def ensure_anchor(db_path: str = None) -> None:
    """At start-up: creates the anchor from the last record if it does not exist yet."""
    db_path = db_path or _db_path()
    if read_anchor(db_path) is not None:
        return
    with _LOCK:
        row = _db_tail(db_path)
        if row is not None:
            _write({"last_record_id": row[0], "last_record_hash": row[1], "last_record_timestamp_utc": row[2],
                    "created_reason": "anchor created at start-up from the last record"}, db_path)
