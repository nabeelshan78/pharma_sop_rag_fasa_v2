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
Exit code: 0 = chain intact, 1 = broken links found, 2 = database cannot be read.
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
    finally:
        conn.close()

    return {
        "intact": broken == 0,
        "total_records": total,
        "broken_links": broken,
        "first_broken_id": first_broken,
        "broken_records": broken_records,
        "last_record_id": last_id,
        "last_record_hash": last_hash,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
    }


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
    if result["intact"]:
        print("  RESULT: OK - the hash chain is intact.")
        return 0
    print(f"  RESULT: BROKEN - first broken record: #{result['first_broken_id']}")
    for r in result["broken_records"]:
        print(f"    - record #{r['id']}  {r['timestamp_utc']}  event {r['event_id']}")
    if result["broken_links"] > len(result["broken_records"]):
        print(f"    ... and {result['broken_links'] - len(result['broken_records'])} more")
    return 1


if __name__ == "__main__":
    sys.exit(main())
