# backend/src/auth/emergency_key.py
"""
Super Admin emergency override key (per installation).

If the Super Admin (root) account is locked, root can sign in with this key instead of
the password and then unlock the account in User Management.

  * The key is UNIQUE to each installation. It is generated at the very first start
    (init_db), only when no key exists yet, so later starts never change it.
  * Only a bcrypt hash of the key is stored (table `system_secrets`), like a password.
    The readable key is written ONCE to  data/FASA_EMERGENCY_KEY.txt  (next to the
    database) for the person who installed FASA. That file is not part of backups,
    git or the delivery packages. It should be stored safely and then deleted.
"""

import os
import secrets
import sqlite3
from datetime import datetime, timezone

from src.config import CFG

SECRET_NAME = "super_admin_emergency_key"
KEY_FILE_NAME = "FASA_EMERGENCY_KEY.txt"

# 20 characters from 31 unambiguous symbols (no 0/O, 1/I/L) -> about 99 bits, shown as XXXX-XXXX-XXXX-XXXX-XXXX
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_KEY_LENGTH = 20
_GROUP = 4

REGENERATE_COMMAND_DOCKER = "docker exec fasa_backend python -m src.auth.emergency_key --regenerate"
REGENERATE_COMMAND_DEV = "python -m src.auth.emergency_key --regenerate   (in the backend folder, venv active)"


def key_file_path() -> str:
    """data/FASA_EMERGENCY_KEY.txt (the folder of the database, not raw_sops)."""
    return os.path.join(os.path.dirname(CFG.DB_PATH), KEY_FILE_NAME)


def normalize_key(value) -> str:
    """Case, dashes and spaces do not matter when the key is typed."""
    return "".join(ch for ch in str(value or "").upper() if ch.isalnum())


def _generate_key() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(_KEY_LENGTH))
    return "-".join(raw[i:i + _GROUP] for i in range(0, _KEY_LENGTH, _GROUP))


def _ensure_table(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS system_secrets (
            name TEXT PRIMARY KEY,
            value_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )


def _write_key_file(key: str, created_at: datetime, reason: str) -> str:
    """Writes the readable key next to the database. Atomic (temp file + replace)."""
    path = key_file_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = (
        "FASA - Super Admin emergency override key\n"
        "==========================================\n"
        "\n"
        f"Key:      {key}\n"
        f"Created:  {created_at.strftime('%Y-%m-%d %H:%M:%S')} UTC ({reason})\n"
        "\n"
        "What it is for:\n"
        "  If the Super Admin account (root) is locked, sign in as root with this key\n"
        "  instead of the password, then unlock the account in User Management.\n"
        "  Every use is recorded in the audit trail.\n"
        "\n"
        "This key is unique to this installation. FASA stores only a one-way hash of it\n"
        "and cannot show it again.\n"
        "\n"
        "  1. Store the key in a safe, controlled place (e.g. sealed envelope or password manager).\n"
        "  2. Then DELETE this file.\n"
    )
    tmp_path = path + ".tmp"
    with open(tmp_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write(text)
    os.replace(tmp_path, path)
    return path


def _create_and_store(conn, reason: str) -> str:
    """Generates a new key, writes the file FIRST, then stores only its hash.
    If the file cannot be written nothing is stored (so a key is never lost unseen)."""
    from src.auth.security import hash_password  # local import: security <- database <- this module

    _ensure_table(conn)
    key = _generate_key()
    created_at = datetime.now(timezone.utc)
    path = _write_key_file(key, created_at, reason)
    conn.execute(
        "INSERT OR REPLACE INTO system_secrets (name, value_hash, created_at) VALUES (?, ?, ?)",
        (SECRET_NAME, hash_password(normalize_key(key)), created_at.isoformat()),
    )
    return path


def ensure_emergency_key(conn) -> bool:
    """
    Called by init_db (open connection, committed by the caller). Creates the key only if
    this installation has none yet, i.e. on the first start. Returns True if created.
    Raises if the key file cannot be written (nothing is stored then; retried next start).
    """
    _ensure_table(conn)
    row = conn.execute("SELECT 1 FROM system_secrets WHERE name = ?", (SECRET_NAME,)).fetchone()
    if row:
        return False
    _create_and_store(conn, reason="first start")
    return True


def verify_emergency_key(candidate) -> bool:
    """True if `candidate` is this installation's emergency key."""
    normalized = normalize_key(candidate)
    if len(normalized) != _KEY_LENGTH:
        return False  # cannot be the key (also avoids a bcrypt check for ordinary passwords)
    from src.auth.database import get_connection
    from src.auth.security import verify_password

    conn = get_connection()
    try:
        row = conn.execute("SELECT value_hash FROM system_secrets WHERE name = ?", (SECRET_NAME,)).fetchone()
    except sqlite3.OperationalError:
        row = None  # table not created yet
    finally:
        conn.close()
    if not row:
        return False
    try:
        return verify_password(normalized, row[0])
    except Exception:
        return False


def emergency_key_exists() -> bool:
    from src.auth.database import get_connection

    conn = get_connection()
    try:
        return conn.execute("SELECT 1 FROM system_secrets WHERE name = ?", (SECRET_NAME,)).fetchone() is not None
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


def regenerate_emergency_key() -> str:
    """Server-side only (command line). Replaces the key; the old one stops working."""
    from src.auth.database import get_connection

    conn = get_connection()
    try:
        path = _create_and_store(conn, reason="regenerated on the server")
        conn.commit()
    finally:
        conn.close()
    try:
        from src.audit.logger import log_audit_event
        log_audit_event(
            event_category="SECURITY",
            event_action="EMERGENCY_KEY_REGENERATED",
            user_id="SYSTEM",
            details={"message": "Super Admin emergency override key regenerated on the server. The previous key no longer works.",
                     "key_file": KEY_FILE_NAME},
        )
    except Exception as e:
        print(f"[WARN] Emergency key regenerated, but the audit record could not be written: {e}")
    return path


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="FASA Super Admin emergency override key")
    parser.add_argument("--regenerate", action="store_true",
                        help="create a new key (the old one stops working) and write it to the key file")
    args = parser.parse_args()

    if not os.path.isfile(CFG.DB_PATH):
        raise SystemExit(f"FASA database not found at {CFG.DB_PATH}. Start FASA once first.")

    if args.regenerate:
        written = regenerate_emergency_key()
        print(f"New emergency key written to: {written}")
        print("Store it safely, then delete the file. The previous key no longer works.")
    else:
        print(f"Emergency key configured: {'yes' if emergency_key_exists() else 'no'}")
        print(f"Key file present: {'yes' if os.path.isfile(key_file_path()) else 'no'} ({key_file_path()})")
        print("To create a new key: python -m src.auth.emergency_key --regenerate")
