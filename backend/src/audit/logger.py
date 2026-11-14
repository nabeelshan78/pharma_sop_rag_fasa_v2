# backend/src/audit/logger.py
import json
import hashlib
import uuid
from datetime import datetime, timezone
from src.auth.database import get_connection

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
    # Ensure UTC ISO-8601 string
    timestamp_utc = datetime.now(timezone.utc).isoformat()
    
    if isinstance(details, str):
        details_str = details
    elif details is not None:
        details_str = json.dumps(details)
    else:
        details_str = None
    
    conn = get_connection()
    c = conn.cursor()
    
    try:
        # Get the previous hash to build the chain
        c.execute("SELECT record_hash FROM audit_logs ORDER BY id DESC LIMIT 1")
        row = c.fetchone()
        previous_hash = row[0] if row else "GENESIS_BLOCK"
        
        # Build the immutable data string to hash
        data_to_hash = (
            f"{previous_hash}{event_id}{timestamp_utc}{user_id or ''}{user_role or ''}"
            f"{ip_address or ''}{device_info or ''}{event_category}{event_action}"
            f"{previous_value or ''}{new_value or ''}{justification or ''}{details_str or ''}"
        )
        
        # Compute SHA-256 tamper-evident hash
        new_hash = hashlib.sha256(data_to_hash.encode('utf-8')).hexdigest()
        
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
        
        conn.commit()
        return event_id
    except Exception as e:
        print(f"Failed to write audit log: {e}")
        raise
    finally:
        conn.close()
