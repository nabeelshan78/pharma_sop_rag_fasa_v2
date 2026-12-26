# backend/src/audit/verify_chain.py
"""
Audit trail integrity check (read-only).

Walks the whole audit_logs table in record order and recomputes every record's SHA-256 hash
from its own fields and the previous record's stored hash. A record is reported as BROKEN
when the recomputed hash differs from the stored one, which happens if:
  - the record's content was changed,
  - the previous record was changed, removed or inserted out of order (broken link).

Command line (from the backend folder):
    python -m src.audit.verify_chain            # FASA database
    python -m src.audit.verify_chain --db PATH  # any copy of the database
Exit code: 0 = chain intact and complete, 1 = broken links or missing records, 2 = database cannot be read.

Completeness (independent of the chain): continuous record ids, SQLite's highest assigned id,
and the latest expected record named by the anchor file outside the database (anchor.py).
"""
import argparse
import sqlite3
import sys
from pathlib import Path
from datetime import datetime, timezone

from src.audit.logger import compute_record_hash, GENESIS_HASH

_COLUMNS = ("id, event_id, timestamp_utc, user_id, user_role, ip_address, device_info, "
            "event_category, event_action, previous_value, new_value, justification, "
            "details, record_hash")


def verify_audit_chain(db_path: str = None, max_reported: int = 50) -> dict:
    """
    Returns {
      "intact": bool, "total_records": int, "broken_links": int,
      "first_broken_id": int|None, "broken_records": [{"id", "event_id", "timestamp_utc"}...],
      "last_record_id": int|None, "last_record_hash": str|None, "checked_at_utc": str
    }
    Only reads the database (opened read-only).
    """
    # The completeness anchor belongs to the live database; for a copy given explicitly (--db) it is
    # checked only if an anchor file lies next to that copy.
    require_anchor = db_path is None
    if db_path is None:
        from src.auth import database as _database
        db_path = _database.DB_PATH

    # Read-only URI (also refuses to create an empty database if the path is wrong)
    conn = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
    try:
        c = conn.cursor()
        c.execute(f"SELECT {_COLUMNS} FROM audit_logs ORDER BY id ASC")
        previous_hash = GENESIS_HASH
        total, broken, first_broken = 0, 0, None
        broken_records = []
        last_id, last_hash = None, None
        while True:
            rows = c.fetchmany(5000)
            if not rows:
                break
            for (rec_id, event_id, ts, user_id, user_role, ip, device, category, action,
                 prev_val, new_val, justification, details, stored_hash) in rows:
                total += 1
                expected = compute_record_hash(
                    previous_hash, event_id, ts, user_id, user_role, ip, device,
                    category, action, prev_val, new_val, justification, details
                )
                if expected != stored_hash:
                    broken += 1
                    if first_broken is None:
                        first_broken = rec_id
                    if len(broken_records) < max_reported:
                        broken_records.append({"id": rec_id, "event_id": event_id, "timestamp_utc": ts})
                # The next record must chain to THIS record's stored hash
                previous_hash = stored_hash
                last_id, last_hash = rec_id, stored_hash
        completeness = _check_completeness(c, db_path, total, last_id, last_hash, require_anchor)
    finally:
        conn.close()

    return {
        "intact": broken == 0,
        # Completeness, checked independently of the hash chain (see _check_completeness)
        "complete": completeness["complete"],
        "completeness_checks": completeness["checks"],
        "expected_last_record_id": completeness["expected_last_record_id"],
        "total_records": total,
        "broken_links": broken,
        "first_broken_id": first_broken,
        "broken_records": broken_records,
        "last_record_id": last_id,
        "last_record_hash": last_hash,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def _check_completeness(c, db_path, total, last_id, last_hash, require_anchor=True) -> dict:
    """
    Completeness of the audit trail, independent of the hash chain:
      1. Record ids are continuous from #1 to the last record (no record missing in between).
      2. SQLite's own counter of the highest id ever assigned (sqlite_sequence) is not higher than
         the last record: no newest record was removed.
      3. The completeness anchor stored OUTSIDE the database (data/audit_anchor.json, written after
         every record) names the latest expected record: it must still exist with the same hash,
         and the database must not end before it.
    """
    checks = []
    c.execute("SELECT MIN(id), MAX(id), COUNT(*) FROM audit_logs")
    min_id, max_id, count = c.fetchone()
    continuous = count == 0 or (min_id == 1 and max_id == count)
    checks.append({"check": "Record ids are continuous (no missing record)", "passed": continuous,
                   "detail": None if continuous else f"{count} records, ids {min_id}..{max_id}"})

    seq = None
    try:
        row = c.execute("SELECT seq FROM sqlite_sequence WHERE name = 'audit_logs'").fetchone()
        seq = row[0] if row else None
    except sqlite3.DatabaseError:
        pass
    seq_ok = seq is None or (max_id or 0) >= seq
    checks.append({"check": "No newest record removed (highest id ever assigned is present)", "passed": seq_ok,
                   "detail": None if seq_ok else f"highest id assigned #{seq}, last record #{max_id}"})

    from src.audit.anchor import read_anchor
    anchor = read_anchor(db_path)
    expected_last = max(x for x in (seq or 0, max_id or 0) if x is not None) or None
    if anchor is None and not require_anchor:
        anchor_ok = None
        detail = "not checked: no anchor file next to this database copy"
    elif anchor is None:
        anchor_ok = count == 0
        detail = None if anchor_ok else "anchor file data/audit_anchor.json is missing"
    else:
        a_id, a_hash = int(anchor.get("last_record_id") or 0), anchor.get("last_record_hash")
        expected_last = max(expected_last or 0, a_id)
        row = c.execute("SELECT record_hash FROM audit_logs WHERE id = ?", (a_id,)).fetchone()
        anchor_ok = row is not None and row[0] == a_hash and (max_id or 0) >= a_id
        detail = None if anchor_ok else (
            f"latest expected record #{a_id} is missing" if row is None
            else f"latest expected record #{a_id} has a different hash" if row[0] != a_hash
            else f"database ends at #{max_id}, expected at least #{a_id}")
    checks.append({"check": "Latest expected record (completeness anchor) is present and unchanged",
                   "passed": anchor_ok, "detail": detail,
                   "anchor_record_id": anchor.get("last_record_id") if anchor else None})
    return {"complete": all(ch["passed"] is not False for ch in checks), "checks": checks,
            "expected_last_record_id": expected_last}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Verify the FASA audit trail hash chain (read-only).")
    parser.add_argument("--db", help="Path to the FASA database (default: the FASA data folder)")
    args = parser.parse_args(argv)

    try:
        result = verify_audit_chain(args.db)
    except Exception as e:
        print(f"ERROR: could not read the audit trail: {e}")
        return 2

    print("FASA audit trail integrity check")
    print(f"  Checked at (UTC) : {result['checked_at_utc']}")
    print(f"  Records checked  : {result['total_records']}")
    print(f"  Broken links     : {result['broken_links']}")
    if result["last_record_id"] is not None:
        print(f"  Last record      : #{result['last_record_id']}  {result['last_record_hash']}")
    for ch in result["completeness_checks"]:
        mark = "SKIP  " if ch["passed"] is None else ("OK    " if ch["passed"] else "FAILED")
        print(f"  {mark} {ch['check']}" + (f" ({ch['detail']})" if ch.get("detail") else ""))
    if result["intact"] and result["complete"]:
        print("  RESULT: OK - the hash chain is intact and the audit trail is complete.")
        return 0
    if result["intact"]:
        print("  RESULT: INCOMPLETE - the hash chain is intact, but records are missing (see above).")
        return 1
    print(f"  RESULT: BROKEN - first broken record: #{result['first_broken_id']}")
    for r in result["broken_records"]:
        print(f"    - record #{r['id']}  {r['timestamp_utc']}  event {r['event_id']}")
    if result["broken_links"] > len(result["broken_records"]):
        print(f"    ... and {result['broken_links'] - len(result['broken_records'])} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
