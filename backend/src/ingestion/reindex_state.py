# backend/src/ingestion/reindex_state.py
"""
Approved status of documents during a Full Re-Index
=====================================================
A Full Re-Index rebuilds the search data of every document from its PDF. It must never change the
approved state of a document: an Active document stays Active, a withdrawn (Inactive) document stays
Inactive, and the approved document number, title and version are kept.

While an approved document is being re-indexed, its approved status is remembered here (a table of its
own, so it survives an interrupted re-index). It is forgotten as soon as the document has its status
back. If the document cannot get it back automatically (its content check reports differences, or it
could not be processed), the status stays remembered: the signed approval then returns the document to
exactly that status (a withdrawn document is approved as Inactive, never activated).
"""
from datetime import datetime, timezone

_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS reindex_previous_status (
        sop_id TEXT PRIMARY KEY,
        previous_status TEXT NOT NULL,
        remembered_at TEXT NOT NULL
    )
"""
APPROVED_STATUSES = ("Active", "Inactive")


def _connect():
    from src.auth.database import get_connection
    conn = get_connection()
    conn.execute(_TABLE_SQL)
    return conn


def remember(sop_id: str, previous_status: str) -> None:
    """Remembers the approved status (kept if one is already remembered from an earlier re-index)."""
    conn = _connect()
    try:
        conn.execute("INSERT OR IGNORE INTO reindex_previous_status (sop_id, previous_status, remembered_at) "
                     "VALUES (?, ?, ?)", (sop_id, previous_status, datetime.now(timezone.utc).isoformat()))
        conn.commit()
    finally:
        conn.close()


def get(sop_id: str):
    return get_many([sop_id]).get(sop_id)


def get_many(sop_ids) -> dict:
    sop_ids = [s for s in dict.fromkeys(sop_ids or []) if s]
    if not sop_ids:
        return {}
    conn = _connect()
    try:
        rows = conn.execute(f"SELECT sop_id, previous_status FROM reindex_previous_status WHERE sop_id IN "
                            f"({','.join('?' for _ in sop_ids)})", sop_ids).fetchall()
    finally:
        conn.close()
    return {r[0]: r[1] for r in rows}


def forget(sop_id: str) -> None:
    conn = _connect()
    try:
        conn.execute("DELETE FROM reindex_previous_status WHERE sop_id = ?", (sop_id,))
        conn.commit()
    finally:
        conn.close()
