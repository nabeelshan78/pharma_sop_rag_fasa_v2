# backend/src/audit/logger.py
import json
import hashlib
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from src.auth import database as _database

GENESIS_HASH = "GENESIS_BLOCK"

# Concurrency: reading the previous hash, computing the new hash and inserting the record
# run inside ONE "BEGIN IMMEDIATE" transaction (SQLite write lock), so two simultaneous
# events can never chain to the same previous record. Other writers wait for the lock
# (a few milliseconds per audit record) instead of failing.
_LOCK_TIMEOUT_SECONDS = 10   # how long one attempt waits for the write lock
_MAX_ATTEMPTS = 3            # attempts before the error is raised to the caller


def compute_record_hash(previous_hash, event_id, timestamp_utc, user_id, user_role,
                        ip_address, device_info, event_category, event_action,
                        previous_value, new_value, justification, details_str) -> str:
    """SHA-256 of a record chained to the previous record's hash (unchanged formula)."""
    data_to_hash = (
        f"{previous_hash}{event_id}{timestamp_utc}{user_id or ''}{user_role or ''}"
        f"{ip_address or ''}{device_info or ''}{event_category}{event_action}"
        f"{previous_value or ''}{new_value or ''}{justification or ''}{details_str or ''}"
    )
    return hashlib.sha256(data_to_hash.encode('utf-8')).hexdigest()


def _is_lock_error(e: Exception) -> bool:
    msg = str(e).lower()
    return isinstance(e, sqlite3.OperationalError) and ("locked" in msg or "busy" in msg)


def log_audit_event(
    event_category: str,
    event_action: str,
    user_id: str = None,
    user_role: str = None,
    ip_address: str = None,
    device_info: str = None,
    previous_value: str = None,
    new_value: str = None,
    justification: str = None,
    details: dict = None
) -> str:
    """
    Logs an event to the tamper-evident audit_logs table.
    Returns the generated event_id.
    """
    event_id = str(uuid.uuid4())

    if isinstance(details, str):
        details_str = details
    elif details is not None:
        details_str = json.dumps(details)
    else:
        details_str = None

    # Stored exactly as hashed: a non-text value (e.g. True, 5) is kept as its text, so the
    # record verifies later (SQLite would otherwise store True as 1).
    def _text(value):
        return value if value is None or isinstance(value, str) else str(value)
    user_id, user_role, ip_address, device_info = _text(user_id), _text(user_role), _text(ip_address), _text(device_info)
    event_category, event_action = _text(event_category), _text(event_action)
    previous_value, new_value, justification = _text(previous_value), _text(new_value), _text(justification)

    last_error = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        # isolation_level=None: transactions are controlled explicitly below
        try:
            conn = sqlite3.connect(_database.DB_PATH, timeout=_LOCK_TIMEOUT_SECONDS,
                                   isolation_level=None, check_same_thread=False)
        except Exception as e:
            print(f"Failed to write audit log (database could not be opened): {e}")
            raise
        c = conn.cursor()
        in_transaction = False
        try:
            # 1. Take the write lock BEFORE reading the previous hash
            c.execute("BEGIN IMMEDIATE")
            in_transaction = True

            # 2. Previous hash (nobody else can insert until COMMIT)
            c.execute("SELECT record_hash FROM audit_logs ORDER BY id DESC LIMIT 1")
            row = c.fetchone()
            previous_hash = row[0] if row else GENESIS_HASH

            # Ensure UTC ISO-8601 string (taken under the lock: timestamps follow record order)
            timestamp_utc = datetime.now(timezone.utc).isoformat()

            # 3. Compute SHA-256 tamper-evident hash
            new_hash = compute_record_hash(
                previous_hash, event_id, timestamp_utc, user_id, user_role,
                ip_address, device_info, event_category, event_action,
                previous_value, new_value, justification, details_str
            )

            # 4. Insert and commit (releases the lock)
            c.execute('''
                INSERT INTO audit_logs (
                    event_id, timestamp_utc, user_id, user_role, ip_address, device_info,
                    event_category, event_action, previous_value, new_value, justification,
                    details, record_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                event_id, timestamp_utc, user_id, user_role, ip_address, device_info,
                event_category, event_action, previous_value, new_value, justification,
                details_str, new_hash
            ))
            record_id = c.lastrowid
            c.execute("COMMIT")
            in_transaction = False
            # Completeness anchor ("latest expected record", stored outside the database).
            # Never makes the audit write fail.
            try:
                from src.audit.anchor import update_anchor
                update_anchor(record_id, new_hash, timestamp_utc)
            except Exception as anchor_err:
                print(f"[WARN] Audit completeness anchor not updated: {anchor_err}")
            return event_id
        except Exception as e:
            last_error = e
            if in_transaction:
                try:
                    c.execute("ROLLBACK")
                except Exception:
                    pass
            if _is_lock_error(e) and attempt < _MAX_ATTEMPTS:
                print(f"[WARN] Audit log busy (attempt {attempt}/{_MAX_ATTEMPTS}), retrying: {e}")
                time.sleep(0.2 * attempt)
                continue
            print(f"Failed to write audit log: {e}")
            raise
        finally:
            conn.close()
    # Not reached (the last attempt returns or raises); kept for safety.
    raise last_error
