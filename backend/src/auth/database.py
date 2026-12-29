# File: src/auth/database.py Handles SQLite interactions.
# src/auth/database.py
import sqlite3
import os
from datetime import datetime, timezone
from .security import hash_password, verify_password
from src.config import CFG

DB_PATH = CFG.DB_PATH

# Document numbers that mean "not provided" (compared trimmed, case-insensitive). Such
# documents are never grouped as versions of each other. Shared by the approval rules
# (routes_sops_review._doc_number_key) and the one-active-version index below.
UNKNOWN_DOC_NUMBERS = frozenset({"", "unknown", "unknown doc", "---", "-", "n/a", "na", "none", "null"})

# Same identity as the app (trimmed, case-insensitive). SQLite's trim/lower are never STRICTER
# than Python's strip().lower(), so the index can never block an approval the app allows.
_DOC_KEY_SQL = "lower(trim(doc_number, char(32, 9, 10, 11, 12, 13)))"

def _ensure_one_active_version_index(c):
    """
    DATABASE-LEVEL SAFETY NET for "one active version per document": at most one row per
    normalized document number may have status 'Active' (placeholder numbers excluded).
    The approval workflow already guarantees this (old version deactivated before the new
    one is activated); this index makes the database itself refuse a second Active row.
    """
    placeholders = ", ".join("'" + v.replace("'", "''") + "'" for v in sorted(UNKNOWN_DOC_NUMBERS))
    try:
        c.execute(f'''
            CREATE UNIQUE INDEX IF NOT EXISTS ux_documents_one_active_version
            ON documents ({_DOC_KEY_SQL})
            WHERE status = 'Active' AND doc_number IS NOT NULL
              AND {_DOC_KEY_SQL} NOT IN ({placeholders})
        ''')
    except sqlite3.DatabaseError as e:
        # Only possible if the database already holds two Active versions of a document.
        print(f"[WARN] One-active-version index not created ({e}). "
              f"Deactivate the duplicate Active versions; the index is created at the next start.")

HARDCODED_SUPER_ADMIN_USERNAME = "root"
HARDCODED_SUPER_ADMIN_PASSWORD = "password123!"
# The Super Admin emergency override key is no longer in the code: each installation
# generates its own at the first start (see src/auth/emergency_key.py).

def get_connection():
    return sqlite3.connect(DB_PATH, check_same_thread=False)

def init_db(root_password=None):
    """
    Creates tables and the initial FASA SUPER ADMIN account.
    """
    if root_password is None:
        root_password = HARDCODED_SUPER_ADMIN_PASSWORD
    root_username = HARDCODED_SUPER_ADMIN_USERNAME

    conn = get_connection()
    c = conn.cursor()
    
    # 1. Users Table
    c.execute('''
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL,
            created_at TEXT,
            created_by TEXT,
            password_last_changed TEXT DEFAULT CURRENT_TIMESTAMP,
            force_password_reset INTEGER DEFAULT 0
        )
    ''')

    # Schema migration for Feature 1: Login Lockouts
    try:
        c.execute("ALTER TABLE users ADD COLUMN failed_attempts INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
        
    try:
        c.execute("ALTER TABLE users ADD COLUMN locked_until TEXT DEFAULT NULL")
    except sqlite3.OperationalError:
        pass

    try:
        c.execute("ALTER TABLE users ADD COLUMN is_locked INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
        
    try:
        c.execute("ALTER TABLE users ADD COLUMN lock_reason TEXT DEFAULT NULL")
    except sqlite3.OperationalError:
        pass

    try:
        c.execute("ALTER TABLE users ADD COLUMN is_active INTEGER DEFAULT 1")
    except sqlite3.OperationalError:
        pass

    
    # 2. System Config Table
    c.execute('''
        CREATE TABLE IF NOT EXISTS system_config (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    ''')
    
    # 2.5 Documents Table (File Registry)
    c.execute('''
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sop_id TEXT UNIQUE NOT NULL,
            original_filename TEXT NOT NULL,
            file_hash TEXT UNIQUE,
            doc_number TEXT,
            title TEXT,
            version TEXT,
            status TEXT DEFAULT 'Pending',
            ingested_at TEXT
        )
    ''')
    
    # 2.6 One active version per document (database-level constraint)
    _ensure_one_active_version_index(c)

    # 2.7 Content integrity check results per document (see src/ingestion/content_integrity.py):
    # differences between the PDF text and the indexed text, and the reviewer's decision.
    c.execute('''
        CREATE TABLE IF NOT EXISTS content_integrity (
            sop_id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            checked_at TEXT NOT NULL,
            report_json TEXT NOT NULL,
            reviewed_by TEXT,
            reviewed_at TEXT,
            review_decision TEXT
        )
    ''')

    # 3. Audit Logs Table (Tamper-Evident Ledger)
    c.execute('''
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL,
            timestamp_utc TEXT NOT NULL,
            user_id TEXT,
            user_role TEXT,
            ip_address TEXT,
            device_info TEXT,
            event_category TEXT NOT NULL,
            event_action TEXT NOT NULL,
            previous_value TEXT,
            new_value TEXT,
            justification TEXT,
            details TEXT,
            record_hash TEXT NOT NULL
        )
    ''')

    # Triggers to prevent updates and deletes on audit_logs
    c.execute('''
        CREATE TRIGGER IF NOT EXISTS prevent_audit_update
        BEFORE UPDATE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'Audit logs are immutable.');
        END;
    ''')
    
    c.execute('''
        CREATE TRIGGER IF NOT EXISTS prevent_audit_delete
        BEFORE DELETE ON audit_logs
        BEGIN
            SELECT RAISE(ABORT, 'Audit logs are immutable.');
        END;
    ''')
    
    # 3. Create Root User if not exists
    # FIRST-LOGIN PASSWORD CHANGE: root is created with the default password and
    # force_password_reset = 1, so the first sign-in only opens the change-password
    # screen. Nobody can use the Super Admin until their own password is set; setting
    # it (update_password) clears the flag, so later sign-ins are never forced again.
    c.execute("SELECT password_hash, force_password_reset FROM users WHERE username = ?", (root_username,))
    root_row = c.fetchone()
    if not root_row:
        hashed = hash_password(root_password)
        c.execute(
            "INSERT INTO users (username, password_hash, role, created_at, created_by, force_password_reset) VALUES (?, ?, ?, ?, ?, ?)",
            (root_username, hashed, "FASA SUPER ADMIN", datetime.now(timezone.utc).isoformat(), "SYSTEM", 1)
        )
    elif not root_row[1]:
        # Existing installations (root created before this rule): if root still has the
        # default password, require the change too. A root whose password was already
        # changed does not match the default and is left untouched.
        try:
            still_default = verify_password(HARDCODED_SUPER_ADMIN_PASSWORD, root_row[0])
        except Exception:
            still_default = False
        if still_default:
            c.execute("UPDATE users SET force_password_reset = 1 WHERE username = ?", (root_username,))

    # Local imports to prevent circular dependencies
    from src.rag.prompts import STRICT_QA_PROMPT_STR, REFINE_QA_PROMPT_STR, QUERY_REWRITE_PROMPT_STR

    # 4. Set Default Configs
    defaults = {
        "session_timeout_minutes": CFG.DEFAULT_SESSION_TIMEOUT,
        "max_failed_logins": "3",
        "password_expiration_days": "90",
        "min_password_length": "5",
        "max_chat_queue_size": "5",
        "query_rewrite_enabled": "true",
        "debug_save_chunks": str(CFG.DEBUG_SAVE_CHUNKS).lower(),
        "language_selector_enabled": "true",
        "admin_can_delete_users": "false",
        "main_system_prompt": STRICT_QA_PROMPT_STR,
        "refine_system_prompt": REFINE_QA_PROMPT_STR,
        "query_rewrite_prompt": QUERY_REWRITE_PROMPT_STR,
        "llm_temperature": str(CFG.LLM_TEMPERATURE),
        "llm_context_window": str(CFG.LLM_CONTEXT_WINDOW),
        "retrieval_top_k": str(CFG.RETRIEVAL_TOP_K),
        "rerank_top_n": str(CFG.RERANK_TOP_N),
        "retrieval_alpha": str(CFG.RETRIEVAL_ALPHA),
        "document_prefixes": "PROC-, SUP-, DOC-",
        "version_prefixes": "V, V., Ver, Version, Rev, Rev.",
        "active_model": CFG.DEFAULT_LLM_MODEL,
    }
    for k, v in defaults.items():
        try:
            c.execute("INSERT INTO system_config (key, value) VALUES (?, ?)", (k, v))
        except sqlite3.IntegrityError:
            pass

    # 5. Super Admin emergency override key: created once per installation (first start),
    #    stored only as a hash; the readable key goes to data/FASA_EMERGENCY_KEY.txt.
    from .emergency_key import ensure_emergency_key, KEY_FILE_NAME
    emergency_key_created = False
    try:
        emergency_key_created = ensure_emergency_key(conn)
    except Exception as e:
        # Nothing is stored if the key file cannot be written; it is retried at the next start.
        print(f"[WARN] Could not create the Super Admin emergency key file ({e}). Retrying at the next start.")

    conn.commit()
    conn.close()

    if emergency_key_created:
        try:
            from src.audit.logger import log_audit_event  # after commit: the logger uses its own connection
            log_audit_event(
                event_category="SECURITY",
                event_action="EMERGENCY_KEY_GENERATED",
                user_id="SYSTEM",
                details={"message": "Unique Super Admin emergency override key created for this installation (stored as a hash only).",
                         "key_file": KEY_FILE_NAME},
            )
        except Exception as e:
            print(f"[WARN] Emergency key created, but the audit record could not be written: {e}")

# --- GETTERS & SETTERS ---

def get_user(username):
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT username, password_hash, role, failed_attempts, locked_until, is_locked, lock_reason, password_last_changed, force_password_reset, is_active FROM users WHERE username = ?", (username,))
    user = c.fetchone()
    conn.close()
    return user

def create_user(username, password, role, created_by):
    conn = get_connection()
    c = conn.cursor()
    hashed = hash_password(password)
    try:
        c.execute(
            "INSERT INTO users (username, password_hash, role, created_at, created_by, password_last_changed, force_password_reset, is_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (username, hashed, role, datetime.now(timezone.utc).isoformat(), created_by, str(datetime.utcnow()), 0, 1)
        )
        conn.commit()
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()

def delete_user(username):
    conn = get_connection()
    c = conn.cursor()
    c.execute("DELETE FROM users WHERE username = ?", (username,))
    conn.commit()
    conn.close()

def get_all_users():
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT username, role, created_at, created_by, is_locked, is_active FROM users")
    users = c.fetchall()
    conn.close()
    return users

def get_config(key):
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT value FROM system_config WHERE key = ?", (key,))
    result = c.fetchone()
    conn.close()
    return result[0] if result else None

def update_config(key, value):
    conn = get_connection()
    c = conn.cursor()
    c.execute("REPLACE INTO system_config (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()

def increment_failed_attempts(username, lock_until_time=None):
    conn = get_connection()
    c = conn.cursor()
    if lock_until_time:
        c.execute("UPDATE users SET failed_attempts = failed_attempts + 1, locked_until = ? WHERE username = ?", (lock_until_time, username))
    else:
        c.execute("UPDATE users SET failed_attempts = failed_attempts + 1 WHERE username = ?", (username,))
    conn.commit()
    conn.close()

def reset_failed_attempts(username):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE users SET failed_attempts = 0, locked_until = NULL WHERE username = ?", (username,))
    conn.commit()
    conn.close()

def update_user_lock_status(username, is_locked, lock_reason=None):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE users SET is_locked = ?, failed_attempts = 0, lock_reason = ? WHERE username = ?", (int(is_locked), lock_reason, username))
    conn.commit()
    conn.close()

def update_user_activation_status(username, is_active):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE users SET is_active = ? WHERE username = ?", (int(is_active), username))
    conn.commit()
    conn.close()

def update_password(username, new_hashed_password):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE users SET password_hash = ?, password_last_changed = ?, force_password_reset = 0 WHERE username = ?", (new_hashed_password, str(datetime.utcnow()), username))
    conn.commit()
    conn.close()

def flag_user_for_reset(username):
    conn = get_connection()
    c = conn.cursor()
    c.execute("UPDATE users SET force_password_reset = 1 WHERE username = ?", (username,))
    conn.commit()
    conn.close()

# --- DOCUMENT REGISTRY ---

def get_document_by_hash(file_hash):
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT sop_id, original_filename, status FROM documents WHERE file_hash = ?", (file_hash,))
    doc = c.fetchone()
    conn.close()
    return doc

def add_pending_document(original_filename, file_hash):
    """
    Inserts a pending document, computes the 10-digit zero-padded sop_id from its autoincrement ID,
    and returns the sop_id.
    """
    conn = get_connection()
    c = conn.cursor()
    # Insert a placeholder sop_id first to get the auto-incremented ID
    try:
        c.execute(
            "INSERT INTO documents (sop_id, original_filename, file_hash, status) VALUES (?, ?, ?, ?)",
            ("TEMP_" + file_hash[:10], original_filename, file_hash, "Pending")
        )
        row_id = c.lastrowid
        # Compute the 10-digit sop_id safely
        # sop_id = f"{row_id:010d}"
        sop_id = f"{row_id:015d}"
        
        c.execute("UPDATE documents SET sop_id = ? WHERE id = ?", (sop_id, row_id))
        conn.commit()
        return sop_id
    except sqlite3.IntegrityError:
        conn.rollback()
        return None
    finally:
        conn.close()

def get_all_documents():
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT sop_id, original_filename, doc_number, title, version, status, ingested_at, file_hash FROM documents")
    docs = c.fetchall()
    conn.close()
    return docs

def get_document_by_sop_id(sop_id):
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT sop_id, original_filename, doc_number, title, version, status, ingested_at FROM documents WHERE sop_id = ?", (sop_id,))
    doc = c.fetchone()
    conn.close()
    return doc

def get_document_statuses(sop_ids):
    """Returns {sop_id: status} for the given sop_ids (ids missing from the registry are absent)."""
    sop_ids = [s for s in dict.fromkeys(sop_ids or []) if s]
    if not sop_ids:
        return {}
    conn = get_connection()
    c = conn.cursor()
    placeholders = ",".join("?" for _ in sop_ids)
    c.execute(f"SELECT sop_id, status FROM documents WHERE sop_id IN ({placeholders})", sop_ids)
    rows = c.fetchall()
    conn.close()
    return {sop_id: status for sop_id, status in rows}

def get_document_by_details(doc_number, version):
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT sop_id, original_filename, status FROM documents WHERE doc_number = ? AND version = ?", (doc_number, version))
    doc = c.fetchone()
    conn.close()
    return doc

def get_documents_by_doc_number(doc_number):
    conn = get_connection()
    c = conn.cursor()
    c.execute("SELECT sop_id, version FROM documents WHERE doc_number = ?", (doc_number,))
    docs = c.fetchall()
    conn.close()
    return docs

# The three writers below roll back and close their connection when the write fails
# (e.g. the one-active-version index refuses it): a failed write must never leave the
# database locked for the rollback that follows.
def update_document_metadata(sop_id, doc_number, title, version, status):
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute(
            "UPDATE documents SET doc_number = ?, title = ?, version = ?, status = ?, ingested_at = ? WHERE sop_id = ?",
            (doc_number, title, version, status, datetime.now(timezone.utc).isoformat(), sop_id)
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def update_documents_metadata_atomic(items):
    """
    items: [(sop_id, doc_number, title, version, status)], written in ONE transaction.
    Document numbers are cleared first, so exchanging numbers between Active documents
    (e.g. A: PROC-1 -> PROC-2 and B: PROC-2 -> PROC-1) never trips the one-active-version
    index half-way. Either all rows are updated or none.
    """
    conn = get_connection()
    try:
        c = conn.cursor()
        now = datetime.now(timezone.utc).isoformat()
        for sop_id, _, _, _, _ in items:
            c.execute("UPDATE documents SET doc_number = NULL WHERE sop_id = ?", (sop_id,))
        for sop_id, doc_number, title, version, status in items:
            c.execute(
                "UPDATE documents SET doc_number = ?, title = ?, version = ?, status = ?, ingested_at = ? WHERE sop_id = ?",
                (doc_number, title, version, status, now, sop_id)
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def change_document_status(sop_id, new_status):
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("UPDATE documents SET status = ? WHERE sop_id = ?", (new_status, sop_id))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def delete_document_record(sop_id):
    conn = get_connection()
    try:
        c = conn.cursor()
        c.execute("DELETE FROM documents WHERE sop_id = ?", (sop_id,))
        for table in ("content_integrity", "reindex_previous_status"):
            try:
                c.execute(f"DELETE FROM {table} WHERE sop_id = ?", (sop_id,))
            except sqlite3.OperationalError:
                pass  # table not present (not created yet, or database restored from an older backup)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
