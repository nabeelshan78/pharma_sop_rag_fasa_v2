# backend/main.py
import os
import sys
import threading
import warnings

# =======================================================================
# THE NUCLEAR OPTION: SILENCE ALL AI LIBRARY NOISE & BARS
# MUST BE THE ABSOLUTE FIRST LINES OF CODE EXECUTED
# =======================================================================

# 1. OS-Level Silencers
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["HF_HUB_DISABLE_EXPERIMENTAL_WARNING"] = "1"
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
os.environ["TRANSFORMERS_NO_ADVISORY_WARNINGS"] = "1"
os.environ["HF_HUB_VERBOSITY"] = "error"  # <-- Kills the unauthenticated warning
os.environ["TQDM_DISABLE"] = "1"          # <-- Kills the "Loading weights" progress bars

# 2. Python Warnings Silencer (Catches the unauthenticated string specifically)
warnings.filterwarnings("ignore", message=".*unauthenticated requests.*")
warnings.filterwarnings("ignore")

# =======================================================================
# THE NUCLEAR OPTION: SILENCE ROGUE HUGGING FACE THREAD CRASHES
# =======================================================================
# Hugging Face spawns a background thread called 'Thread-auto_conversion' 
# that crashes and bypasses standard logging. This intercepts and kills it.
def quiet_thread_excepthook(args):
    if args.thread and args.thread.name == "Thread-auto_conversion":
        return  # Silently discard the error
    # For all other legitimate thread crashes, print normally
    sys.__excepthook__(args.exc_type, args.exc_value, args.exc_traceback)

threading.excepthook = quiet_thread_excepthook

import transformers
import logging
transformers.logging.set_verbosity_error()
logging.getLogger("fastembed").setLevel(logging.ERROR)
# =======================================================================

import warnings
warnings.filterwarnings("ignore")
# =======================================================================


import shutil
import json
from typing import List, Optional
from fastapi import FastAPI, Depends, HTTPException, status, UploadFile, File, BackgroundTasks, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from datetime import timedelta
from fastapi import Request, Response
from jose import jwt, JWTError
from datetime import datetime, timedelta
import hmac
import hashlib
import time

HEARTBEAT_SECRET = b"fasa-secure-hardware-lock-7f8a9b2c1d3e4f5a"
GLOBAL_STATE = {"last_heartbeat_time": time.time()}

from src.config import CFG

from src.auth.database import init_db, get_user, create_user, delete_user, get_all_users, get_config, update_config, add_pending_document, get_document_by_hash, get_all_documents, get_document_by_sop_id, change_document_status
from src.auth.security import verify_password, create_access_token, get_current_user, Token, verify_token_manually
from src.rag import FASAEngine
from src.ingestion.manager import delete_sop_workflow
from src.ingestion.pipeline import run_ingestion_pipeline
from src.config import CFG
from src.ingestion.task_runner import ingestion_worker_wrapper, STATUS_FILE
from src.audit.logger import log_audit_event
from fastapi.responses import StreamingResponse
from src.disaster_recovery import (
    export_snapshot,
    import_snapshot,
    require_system_online,
    system_lock_state,
)
import io
from src.utils.fast_track import check_fast_track
import csv
import hashlib
from reportlab.lib.pagesizes import letter, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet

APP_NAME = CFG.APP_NAME

app = FastAPI(title=APP_NAME, version="2.0")

class HeartbeatPayload(BaseModel):
    payload: str
    signature: str

@app.post("/heartbeat")
async def receive_heartbeat(data: HeartbeatPayload):
    expected_signature = hmac.new(HEARTBEAT_SECRET, data.payload.encode('utf-8'), hashlib.sha256).hexdigest()
    if hmac.compare_digest(expected_signature, data.signature):
        GLOBAL_STATE["last_heartbeat_time"] = time.time()
        return {"status": "ok"}
    raise HTTPException(status_code=403, detail="Invalid heartbeat signature")

@app.middleware("http")
async def sliding_session_middleware(request: Request, call_next):
    # [HARDWARE LOCK CHECK] - Only enforced if running the Secure Delivery package
    if os.environ.get("FASA_REQUIRE_DRM") == "true":
        if request.url.path != "/heartbeat":
            if time.time() - GLOBAL_STATE["last_heartbeat_time"] > 120:
                return Response(
                    content=json.dumps({"detail": "ERROR: HARDWARE LICENSE INVALID"}),
                    status_code=403,
                    media_type="application/json"
                )

    response = await call_next(request)

    # [FIX START] 1. Ignore Background Polling Endpoints
    # We do not want automatic status checks to extend the user's session.
    if request.url.path in ["/sops/ingest/status"]:
        return response
    # [FIX END]
    
    # 1. Check if the request had a valid Authorization header
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token_str = auth_header.split(" ")[1]
        
        try:
            # 2. Decode token (without verifying expiration yet to read claims)
            payload = jwt.decode(token_str, CFG.JWT_SECRET, algorithms=[CFG.ALGORITHM], options={"verify_exp": False})
            exp = payload.get("exp")
            
            if exp:
                # 3. Calculate time remaining
                now = datetime.utcnow()
                exp_time = datetime.utcfromtimestamp(exp)
                time_left = (exp_time - now).total_seconds()
                
                # 4. Get configured timeout (default 30 mins -> 1800 seconds)
                # We fetch this fresh from DB or Config to know the target duration
                # For speed, we'll use a safe default or read from CFG
                session_minutes = 30 
                try:
                    # Quick DB lookup (optional optimization: cache this)
                    from src.auth.database import get_config
                    db_timeout = get_config("session_timeout_minutes")
                    if db_timeout: session_minutes = int(db_timeout)
                except:
                    pass
                
                full_duration = session_minutes * 60
                
                # 5. THE SLIDING LOGIC: 
                # If token is valid but has less than 50% life left, issue a new one.
                # (We don't refresh on *every* call to save performance)
                if 0 < time_left < (full_duration * 0.90):
                    print(">>> 🔄 Sliding Session: Issuing fresh token...")
                    
                    # Create new expiry
                    new_expire = timedelta(minutes=session_minutes)
                    
                    # Re-issue token using your existing function
                    from src.auth.security import create_access_token
                    new_token = create_access_token(
                        data={"sub": payload.get("sub"), "role": payload.get("role")},
                        expires_delta=new_expire
                    )
                    
                    # 6. Attach to Response Header
                    response.headers["X-Renewed-Token"] = new_token
                    
        except Exception as e:
            # If token logic fails, just ignore and let normal auth handle 401s
            pass

    return response

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # In production, set to your frontend domain
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Renewed-Token"]
)

# --- HEALTH CHECK (unauthenticated — used by DR restore polling) ---
@app.get("/health", tags=["System"])
async def health_check():
    """
    Lightweight liveness probe.
    Returns 200 when the server is accepting requests.
    The frontend polls this every 3 s after a restore until the backend
    is back online, then forces a re-login.
    """
    return {"status": "ok", "engine_ready": rag_engine_ref.get("engine") is not None}

# --- GLOBAL STATE ---
rag_engine = None

# Mutable ref passed into the DR importer so it can invalidate the engine
rag_engine_ref: dict = {"engine": None}

@app.on_event("startup")
def startup_event():
    global rag_engine
    print(">>> BOOTING FASA BACKEND...")
    os.makedirs(CFG.DATA_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(CFG.DB_PATH), exist_ok=True) # Guarantees DB folder exists
    # 1. Init DB
    init_db()
    
    # 2. Crash Recovery: Check for interrupted ingestion
    status_file = os.path.join(CFG.DATA_DIR, "ingest_status.json")
    if os.path.exists(status_file):
        try:
            import json
            with open(status_file, "r") as f:
                status_data = json.load(f)
            if status_data.get("state") == "running":
                print("\n⚠️  [WARN] Interrupted ingestion detected. Resetting to failed state.")
                status_data["state"] = "failed"
                status_data["message"] = "Ingestion was interrupted by a backend crash or restart."
                status_data["progress"] = 0
                with open(status_file, "w") as f:
                    json.dump(status_data, f)
        except Exception as e:
            print(f"Failed to check/reset ingest status on boot: {e}")

    # 3. Sync rag_engine_ref with rag_engine
    global rag_engine_ref
    # 4. Load RAG Engine
    try:
        rag_engine = FASAEngine()
        rag_engine_ref["engine"] = rag_engine
    except Exception as e:
        print(f"\n❌ [CRITICAL] Neural Engine is OFFLINE. Proceeding with limited functionality.")
        print(f"   Reason: {e}\n")

# --- Pydantic Models (Data Validation) ---
class LoginRequest(BaseModel):
    username: str
    password: str

class GmpSignatureRequest(BaseModel):
    username: str
    password: str

class UserCreate(BaseModel):
    username: str
    password: str
    role: str
    justification: str

class ChatRequest(BaseModel):
    message: str
    rewrite_query: bool = False
    target_language: str = "English"

class SearchRequest(BaseModel):
    query: str

class ConfigUpdate(BaseModel):
    key: str
    value: str
    justification: str

class IngestRequest(BaseModel):
    incremental: bool = True
    justification: str

class ResetPasswordRequest(BaseModel):
    username: str
    old_password: Optional[str] = None
    new_password: str

class ForceResetRequest(BaseModel):
    justification: str

class AdvancedConfigUpdate(BaseModel):
    main_system_prompt: str
    refine_system_prompt: str
    query_rewrite_prompt: str
    llm_temperature: float
    llm_context_window: int
    retrieval_top_k: int
    rerank_top_n: int
    retrieval_alpha: float
    document_prefixes: str
    version_prefixes: str
    justification: str

# ================= AUTHENTICATION =================

import re

def validate_password_rules(password: str):
    from src.auth.database import get_config
    try:
        min_len = int(get_config("min_password_length") or 5)
    except (TypeError, ValueError):
        min_len = 5
        
    if len(password) < min_len:
        raise HTTPException(status_code=400, detail=f"Password must be at least {min_len} characters long.")
    if len(password) > 128:
        raise HTTPException(status_code=400, detail="Password cannot exceed 128 characters.")
        
    if " " in password:
        raise HTTPException(status_code=400, detail="Password cannot contain spaces.")
    if ">>" in password or "^^" in password:
        raise HTTPException(status_code=400, detail="Password cannot contain the sequences '>>' or '^^'.")
    if not re.match(r'^[\x21-\x7EòàùÒÀÙ]+$', password):
        raise HTTPException(status_code=400, detail="Password contains invalid characters or emojis. Only standard symbols and specific accents (òàùÒÀÙ) are allowed.")

def sanitize_and_validate_username(username: str) -> str:
    cleaned = username.strip().lower()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Username cannot be empty.")
    if len(cleaned) < 5 or len(cleaned) > 30:
        raise HTTPException(status_code=400, detail="Username must be between 5 and 30 characters.")
    if not re.match(r"^[a-z0-9_]+$", cleaned):
        raise HTTPException(status_code=400, detail="Username can only contain letters, numbers, and underscores (no spaces).")
    return cleaned

from datetime import datetime, timedelta

# --- FIRST-LOGIN PASSWORD CHANGE (Super Admin) ---
# The Super Admin (root) is created with a known default password. It must be replaced
# with the user's own password at the first sign-in: until then the login only opens the
# change-password screen and no session is issued. Once changed, it is never forced again.
INITIAL_PASSWORD_CHANGE_REQUIRED = "INITIAL_PASSWORD_CHANGE_REQUIRED"

def _initial_password_change_pending(user) -> bool:
    """
    True if this user is a Super Admin who has not yet replaced the initial password:
    the account is flagged for it (set when root is created), or it still uses the
    default password (e.g. a database restored from an older snapshot).
    """
    if not user or user[2] != "FASA SUPER ADMIN":
        return False
    if len(user) > 8 and user[8] == 1:
        return True
    from src.auth.database import HARDCODED_SUPER_ADMIN_PASSWORD
    try:
        return verify_password(HARDCODED_SUPER_ADMIN_PASSWORD, user[1])
    except Exception:
        return False

def _complete_initial_password_change(request: Request, payload: "ResetPasswordRequest", user):
    """
    Replaces the Super Admin's initial password. The current password must be given
    and is verified here (it is the proof of identity — there is no session yet).
    Clearing the flag (update_password) means later sign-ins are never forced again.
    A locked account stays locked (unlocking is a separate, manual action); while it is
    locked, only the emergency override key is accepted as proof, exactly as at login.
    """
    from src.auth.database import (
        HARDCODED_SUPER_ADMIN_PASSWORD, HARDCODED_SUPER_ADMIN_UNLOCK_KEY,
        update_password, increment_failed_attempts, update_user_lock_status, reset_failed_attempts
    )
    from src.auth.security import hash_password

    ip_address = request.client.host if request.client else None
    device_info = request.headers.get("User-Agent")
    is_locked = len(user) > 5 and user[5] == 1

    if payload.new_password in (HARDCODED_SUPER_ADMIN_PASSWORD, HARDCODED_SUPER_ADMIN_UNLOCK_KEY):
        raise HTTPException(status_code=400, detail="The new password cannot be the default password. Please choose your own password.")

    if is_locked:
        proof_ok = bool(payload.old_password) and payload.old_password == HARDCODED_SUPER_ADMIN_UNLOCK_KEY
    else:
        proof_ok = bool(payload.old_password) and verify_password(payload.old_password, user[1])

    if not proof_ok:
        log_audit_event(
            event_category="AUTH",
            event_action="PASSWORD_CHANGE_FAILED",
            user_id=user[0],
            user_role=user[2],
            ip_address=ip_address,
            device_info=device_info,
            details=json.dumps({"reason": "Invalid current password", "context": "First-login password change"})
        )
        if not is_locked:
            # Same brute-force protection as the login form
            increment_failed_attempts(user[0])
            user_updated = get_user(user[0])
            max_failed_logins = int(get_config("max_failed_logins") or 3)
            if user_updated and user_updated[3] >= max_failed_logins:
                update_user_lock_status(user[0], True, f"Blocked due to {max_failed_logins} failed password change attempts.")
                log_audit_event(
                    event_category="SECURITY",
                    event_action="USER_LOCKED_OUT",
                    user_id=user[0],
                    user_role=user[2],
                    ip_address=ip_address,
                    device_info=device_info,
                    details=json.dumps({"reason": "Max failed attempts exceeded during first-login password change"})
                )
        raise HTTPException(status_code=400, detail="Invalid current password")

    update_password(user[0], hash_password(payload.new_password))  # also clears force_password_reset
    if not is_locked:
        reset_failed_attempts(user[0])

    log_audit_event(
        event_category="AUTH",
        event_action="PASSWORD_CHANGED_INITIAL",
        user_id=user[0],
        user_role=user[2],
        ip_address=ip_address,
        device_info=device_info,
        details=json.dumps({
            "reason": "Mandatory first-login change of the default Super Admin password completed",
            "account_locked": is_locked
        })
    )
    # account_locked: the account is still locked; the Super Admin signs in with the
    # emergency key and unlocks it in User Management (Super Admin self-unlock).
    return {"status": "success", "account_locked": is_locked}

# In backend/main.py

@app.post("/auth/login", response_model=Token)
async def login_for_access_token(request: Request, form_data: LoginRequest):
    form_data.username = form_data.username.strip().lower()
    user = get_user(form_data.username)
    is_emergency_override = False
    
    # --- PERMANENT DEACTIVATION CHECK ---
    if user and len(user) > 9 and user[9] == 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account deactivated. Contact an Administrator."
        )

    # --- PERMANENT LOCKOUT CHECK & OVERRIDE ---
    if user and len(user) > 5 and user[5] == 1: # is_locked
        # Check for Super Admin Emergency Override Key
        from src.auth.database import HARDCODED_SUPER_ADMIN_UNLOCK_KEY
        if user[2] == "FASA SUPER ADMIN" and form_data.password == HARDCODED_SUPER_ADMIN_UNLOCK_KEY:
            is_emergency_override = True
            log_audit_event(
                event_category="SECURITY",
                event_action="EMERGENCY_OVERRIDE_USED",
                user_id=form_data.username,
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent"),
                details=json.dumps({"message": "Super Admin logged in using emergency override key. Account remains locked until manually reset."})
            )
            # The override key does not bypass the first-login password change.
            if _initial_password_change_pending(user):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"type": INITIAL_PASSWORD_CHANGE_REQUIRED, "username": form_data.username}
                )
        else:
            reason = user[6] if len(user) > 6 and user[6] else "Contact an Administrator."
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Account locked. Reason: {reason}"
            )

    # --- REACTIVE PASSWORD CHANGE CHECKS ---
    if user and user[2] != "FASA SUPER ADMIN":
        force_reset = user[8] if len(user) > 8 else 0
        if force_reset == 1:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"type": "ADMIN_RESET_REQUIRED", "username": form_data.username}
            )

    # --- STANDARD PASSWORD CHECK (Skipped if using valid override key) ---
    if not is_emergency_override:
        if not user or not verify_password(form_data.password, user[1]):
            log_audit_event(
                event_category="AUTH",
                event_action="LOGIN_FAILED",
                user_id=form_data.username,
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent")
            )
            
            if user:
                from src.auth.database import increment_failed_attempts, update_user_lock_status
                increment_failed_attempts(form_data.username)
                user_updated = get_user(form_data.username)
                max_failed_logins = int(get_config("max_failed_logins") or 3)
                
                if user_updated[3] >= max_failed_logins:
                    reason_text = f"Blocked due to {max_failed_logins} failed login attempts."
                    update_user_lock_status(form_data.username, True, reason_text)
                    
                    log_audit_event(
                        event_category="SECURITY",
                        event_action="USER_LOCKED_OUT",
                        user_id=form_data.username,
                        ip_address=request.client.host if request.client else None,
                        device_info=request.headers.get("User-Agent"),
                        details=json.dumps({"reason": "Max failed logins exceeded"})
                    )

            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect username or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

        # FIRST-LOGIN PASSWORD CHANGE (Super Admin): correct credentials, but the initial
        # password has not been replaced yet -> no session; open the change-password screen.
        if user[2] == "FASA SUPER ADMIN":
            from src.auth.database import HARDCODED_SUPER_ADMIN_PASSWORD, reset_failed_attempts
            flagged = len(user) > 8 and user[8] == 1
            if flagged or form_data.password == HARDCODED_SUPER_ADMIN_PASSWORD:
                reset_failed_attempts(form_data.username)  # the password itself was correct
                log_audit_event(
                    event_category="AUTH",
                    event_action="INITIAL_PASSWORD_CHANGE_REQUIRED",
                    user_id=user[0],
                    user_role=user[2],
                    ip_address=request.client.host if request.client else None,
                    device_info=request.headers.get("User-Agent"),
                    details=json.dumps({"reason": "First sign-in with the initial Super Admin password. No session issued until it is changed."})
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"type": INITIAL_PASSWORD_CHANGE_REQUIRED, "username": form_data.username}
                )

        # Reactive Password Expiration check (TTL) ONLY if password was valid
        if not is_emergency_override and len(user) > 7 and user[7] and user[2] != "FASA SUPER ADMIN":
            password_last_changed_str = user[7]
            try:
                last_changed = datetime.fromisoformat(password_last_changed_str)
            except ValueError:
                last_changed = datetime.utcnow()
            
            expiration_days = int(get_config("password_expiration_days") or 90)
            if (datetime.utcnow() - last_changed).days >= expiration_days:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"type": "PASSWORD_EXPIRED", "username": form_data.username}
                )

    
    from src.auth.database import reset_failed_attempts
    reset_failed_attempts(form_data.username)
    db_timeout = get_config("session_timeout_minutes")
    try:
        token_expires = int(db_timeout)
    except (TypeError, ValueError):
        token_expires = 30 

    access_token_expires = timedelta(minutes=token_expires)
    
    access_token = create_access_token(
        data={"sub": user[0], "role": user[2]},
        expires_delta=access_token_expires
    )

    log_audit_event(
        event_category="AUTH",
        event_action="LOGIN_SUCCESS",
        user_id=user[0],
        user_role=user[2],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )

    return {"access_token": access_token, "token_type": "bearer", "role": user[2], "username": user[0]}

@app.post("/auth/reset-password")
async def reset_password(request: Request, payload: ResetPasswordRequest):
    validate_password_rules(payload.new_password)
    payload.username = (payload.username or "").strip().lower()
    user = get_user(payload.username)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # FIRST-LOGIN PASSWORD CHANGE (Super Admin): verified with the current password,
    # handled separately (see _complete_initial_password_change).
    if _initial_password_change_pending(user):
        return _complete_initial_password_change(request, payload, user)

    if len(user) > 5 and user[5] == 1:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Account locked. Reason: {user[6] if len(user) > 6 and user[6] else 'Contact an Administrator.'}"
        )

    # =================================================================
    # ADD THIS BLOCK: Prevent reusing the current password
    # =================================================================
    if verify_password(payload.new_password, user[1]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="New password cannot be the same as your current password."
        )
    # =================================================================

    force_reset = user[8] if len(user) > 8 else 0
    from src.auth.database import update_password, increment_failed_attempts, update_user_lock_status
    from src.auth.security import hash_password

    if force_reset == 1:
        new_hashed = hash_password(payload.new_password)
        update_password(payload.username, new_hashed)
        log_audit_event(
            event_category="AUTH",
            event_action="PASSWORD_CHANGED_ADMIN_FORCED",
            user_id=payload.username,
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Admin Forced Password Reset Completed"})
        )
        return {"status": "success"}

    # Expiry TTL check
    password_last_changed_str = user[7] if len(user) > 7 and user[7] else str(datetime.utcnow())
    try:
        last_changed = datetime.fromisoformat(password_last_changed_str)
    except ValueError:
        last_changed = datetime.utcnow()
        
    expiration_days = int(get_config("password_expiration_days") or 90)
    
    if (datetime.utcnow() - last_changed).days >= expiration_days:
        if not payload.old_password or not verify_password(payload.old_password, user[1]):
            # Apply max failed login limits to old_password guess!
            increment_failed_attempts(payload.username)
            user_updated = get_user(payload.username)
            max_failed_logins = int(get_config("max_failed_logins") or 3)
            
            if user_updated[3] >= max_failed_logins:
                reason_text = f"Blocked due to {max_failed_logins} failed old-password reset attempts."
                update_user_lock_status(payload.username, True, reason_text)
                log_audit_event(
                    event_category="SECURITY",
                    event_action="USER_LOCKED_OUT",
                    user_id=payload.username,
                    ip_address=request.client.host if request.client else None,
                    device_info=request.headers.get("User-Agent"),
                    details=json.dumps({"reason": "Max failed logins exceeded during password reset"})
                )
            
            raise HTTPException(status_code=400, detail="Invalid old password")
        
        # Reset failed attempts on success
        from src.auth.database import reset_failed_attempts
        reset_failed_attempts(payload.username)
        
        new_hashed = hash_password(payload.new_password)
        update_password(payload.username, new_hashed)
        log_audit_event(
            event_category="AUTH",
            event_action="PASSWORD_CHANGED_EXPIRED",
            user_id=payload.username,
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Password Expired (TTL) Reset Completed"})
        )
        return {"status": "success"}

    raise HTTPException(status_code=403, detail="No password reset required")

@app.post("/auth/verify-signature")
async def verify_gmp_signature(request: Request, sig: GmpSignatureRequest, current_user: dict = Depends(get_current_user)):
    if sig.username != current_user['username']:
        log_audit_event(
            event_category="AUTH",
            event_action="GMP_SIGNATURE_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Attempted to sign for another user", "target_user": sig.username})
        )
        raise HTTPException(status_code=403, detail="Can only sign for yourself")
    
    user = get_user(sig.username)
    if not user or not verify_password(sig.password, user[1]):
        log_audit_event(
            event_category="AUTH",
            event_action="GMP_SIGNATURE_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Invalid password"})
        )
        raise HTTPException(status_code=400, detail="Invalid signature credentials. Please try again.")
        
    return {"status": "verified"}

@app.post("/auth/logout")
async def logout(request: Request, current_user: dict = Depends(get_current_user)):
    log_audit_event(
        event_category="AUTH",
        event_action="LOGOUT",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )
    return {"status": "logged_out"}

@app.get("/auth/me")
async def read_users_me(current_user: dict = Depends(get_current_user)):
    return current_user

# ================= USER MANAGEMENT =================

@app.get("/users")
async def list_users(current_user: dict = Depends(get_current_user)):
    if "users:manage" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    users = get_all_users()
    # Super Admin accounts (root) are visible only to a Super Admin. Other administrators
    # do not see them in User Management (they could not act on them anyway).
    if current_user['role'] != 'FASA SUPER ADMIN':
        users = [u for u in users if u[1] != 'FASA SUPER ADMIN']
    return [{"username": u[0], "role": u[1], "created_at": u[2], "created_by": u[3], "is_locked": bool(u[4]) if len(u) > 4 else False, "is_active": bool(u[5]) if len(u) > 5 else True} for u in users]

class UserLockStatusUpdate(BaseModel):
    is_locked: bool
    justification: str

class UserActivationStatusUpdate(BaseModel):
    is_active: bool
    justification: str

@app.patch("/users/{username}/activation")
async def change_user_activation_status(username: str, update: UserActivationStatusUpdate, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if "users:manage" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    
    if username == "root":
        raise HTTPException(400, "Cannot deactivate root")
    
    if current_user['username'] == username:
        raise HTTPException(400, "Users cannot change their own activation status")
        
    from src.auth.database import get_user, update_user_activation_status
    target_user = get_user(username)
    if not target_user:
        raise HTTPException(404, "User not found")
        
    old_active = "Active" if (len(target_user) > 9 and target_user[9] == 1) else "Deactivated"
    new_active = "Active" if update.is_active else "Deactivated"

    update_user_activation_status(username, update.is_active)
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_ACTIVATION_CHANGED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        previous_value=old_active,
        new_value=new_active,
        justification=update.justification,
        details=json.dumps({"target_user": username})
    )
    return {"status": "updated", "is_active": update.is_active}

@app.patch("/users/{username}/status")
async def change_user_lock_status(username: str, update: UserLockStatusUpdate, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if current_user['role'] not in ['FASA SUPER ADMIN', 'Admin']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": f"User Lock Status for {username}"})
        )
        raise HTTPException(403, "Access Denied")
    
    from src.auth.database import get_user, update_user_lock_status
    target_user = get_user(username)

    # SUPER ADMIN SELF-UNLOCK: a locked Super Admin can only get in with the emergency
    # override key, and nobody else can unlock a Super Admin. So a Super Admin may UNLOCK
    # their own account (e-signed + justified, audited). Locking oneself, and any self
    # change by other roles, stays forbidden.
    is_self_unlock = (
        current_user['username'] == username
        and current_user['role'] == 'FASA SUPER ADMIN'
        and not update.is_locked
        and target_user is not None
        and len(target_user) > 5 and target_user[5] == 1
    )
    if current_user['username'] == username and not is_self_unlock:
        raise HTTPException(400, "Users cannot change their own lock status")

    if not target_user:
        raise HTTPException(404, "User not found")

    if target_user[2] == 'FASA SUPER ADMIN' and current_user['role'] != 'FASA SUPER ADMIN':
        raise HTTPException(403, "System Protection: Only a FASA SUPER ADMIN can modify another Super Admin's lock status.")
        
    old_locked = "Locked" if (len(target_user) > 5 and target_user[5] == 1) else "Active"
    new_locked = "Locked" if update.is_locked else "Active"

    reason = update.justification if update.is_locked else None
    update_user_lock_status(username, update.is_locked, reason)
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_LOCK_STATUS_CHANGED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        previous_value=old_locked,
        new_value=new_locked,
        justification=update.justification,
        details=json.dumps({"target_user": username, "self_unlock": True} if is_self_unlock else {"target_user": username})
    )
    return {"status": "updated", "is_locked": update.is_locked}

@app.patch("/users/{username}/force-reset")
async def force_user_reset(username: str, update: ForceResetRequest, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if current_user['role'] not in ['FASA SUPER ADMIN', 'Admin']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": f"Force Reset for {username}"})
        )
        raise HTTPException(403, "Access Denied")
    
    if current_user['username'] == username:
        raise HTTPException(400, "Users cannot force reset their own password")
    
    from src.auth.database import get_user, flag_user_for_reset
    target_user = get_user(username)
    if not target_user:
        raise HTTPException(404, "User not found")
        
    if target_user[2] == 'FASA SUPER ADMIN':
        raise HTTPException(403, "Super Admin accounts cannot be forced to reset passwords.")
        
    flag_user_for_reset(username)
    
    log_audit_event(
        event_category="SECURITY",
        event_action="USER_FLAGGED_FOR_PASSWORD_RESET",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        justification=update.justification,
        details=json.dumps({"target_user": username})
    )
    return {"status": "flagged"}

@app.post("/users")
async def add_user(request: Request, user: UserCreate, current_user: dict = Depends(get_current_user)):
    user.username = sanitize_and_validate_username(user.username)
    validate_password_rules(user.password)
    if "users:manage" not in current_user['grants']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "User Management"})
        )
        raise HTTPException(403, "Access Denied")
    success = create_user(user.username, user.password, user.role, current_user['username'])
    if not success:
        log_audit_event(
            event_category="USER_MANAGEMENT",
            event_action="USER_CREATION_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "User already exists", "target_user": user.username})
        )
        raise HTTPException(400, "User already exists")
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_CREATED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        new_value=f"Username: {user.username}, Role: {user.role}",
        justification=user.justification
    )
    
    return {"status": "created"}

@app.delete("/users/{username}")
async def remove_user(username: str, justification: str, request: Request, current_user: dict = Depends(get_current_user)):
    username = username.strip().lower()
    if "users:manage" not in current_user['grants']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "User Management"})
        )
        raise HTTPException(403, "Access Denied")

    if current_user['username'] == username:
        raise HTTPException(400, "Users cannot delete their own accounts")
        
    if current_user['role'] == 'Admin':
        from src.auth.database import get_config
        admin_can_delete = get_config("admin_can_delete_users")
        if admin_can_delete != "true":
            raise HTTPException(403, "Admin deletion rights revoked")
            
    if username == "root":
        log_audit_event(
            event_category="USER_MANAGEMENT",
            event_action="USER_DELETION_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": "Attempted to delete root user"})
        )
        raise HTTPException(400, "Cannot delete root")
    delete_user(username)
    
    log_audit_event(
        event_category="USER_MANAGEMENT",
        event_action="USER_DELETED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        previous_value=username,
        justification=justification
    )
    
    return {"status": "deleted"}

# ================= SOP MANAGEMENT =================

# 👇 UPDATED: Pydantic model for status updates
class SopStatusUpdate(BaseModel):
    filename: str
    active: bool
    justification: str

@app.get("/sops")
async def list_sops(current_user: dict = Depends(get_current_user)):
    """
    Fetches all SOPs from the SQLite Database. 
    Returns sop_id mapped to 'filename' for Frontend compatibility.
    """
    docs = get_all_documents()
    result = []
    
    for doc in docs:
        sop_id, original_filename, doc_number, title, version, status, ingested_at, file_hash = doc
        
        result.append({
            "filename": sop_id, # Frontend expects 'filename' for ID actions (deletes, status toggle)
            "original_filename": original_filename, # New field for UI display
            "title": title if title else original_filename,
            "doc_number": doc_number if doc_number else "---",
            "version": version if version else "---",
            "status": status, 
            "is_indexed": status != "Pending",
            # UTC timestamp (older records: a UTC date only); the UI shows it as a local date
            "ingestion_date": ingested_at if ingested_at else "-"
        })
    return result

@app.patch("/sops/status")
async def update_sop_status(request: Request, update: SopStatusUpdate, current_user: dict = Depends(get_current_user)):
    """
    Toggles an SOP between Active and Inactive without deleting it.
    """
    if "sop:upload" not in current_user['grants']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "SOP Management"})
        )
        raise HTTPException(403, "Access Denied")

    # APPROVAL GATE: only approved documents (Active/Inactive) can be toggled.
    # A 'PendingReview' document becomes Active ONLY through the electronically
    # signed metadata approval (PUT /sops/metadata) — never through this switch.
    from src.auth.database import get_document_by_sop_id
    current_doc = get_document_by_sop_id(update.filename)
    if current_doc and current_doc[5] not in ("Active", "Inactive"):
        if current_doc[5] == "PendingReview":
            raise HTTPException(400, "This document is pending metadata review. It can only be activated by approving its metadata with an electronic signature.")
        raise HTTPException(400, f"Documents with status '{current_doc[5]}' cannot be activated or deactivated.")

    # ONE ACTIVE VERSION PER DOCUMENT: a version cannot be activated by hand while another
    # version of the same document (same verified document number) is Active.
    if update.active and current_doc and current_doc[5] != "Active":
        conflicts = _active_versions_of(current_doc[2], exclude_sop_id=update.filename)
        if conflicts:
            log_audit_event(
                event_category="SOP",
                event_action="SOP_STATUS_CHANGE_REJECTED",
                user_id=current_user['username'],
                user_role=current_user['role'],
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent"),
                previous_value=current_doc[5],
                new_value="Active",
                justification=update.justification,
                details=json.dumps({
                    "sop_id": update.filename,
                    "doc_number": current_doc[2],
                    "version": current_doc[4],
                    "reason": "Only one version of a document can be active",
                    "active_versions": [{"sop_id": c[0], "original_filename": c[1], "version": c[4]} for c in conflicts]
                })
            )
            active_desc = ", ".join(f"version {c[4]} ({c[1]})" for c in conflicts)
            raise HTTPException(409, f"Only one version of a document can be active. {current_doc[2]} {active_desc} is currently active — deactivate it first.")

    if not current_doc:
        raise HTTPException(404, "Document not found.")

    ip_address = request.client.host if request.client else None
    device_info = request.headers.get("User-Agent")
    previous_status = current_doc[5]
    new_status = "Active" if update.active else "Inactive"
    doc_details = {
        "sop_id": current_doc[0],
        "original_filename": current_doc[1],
        "doc_number": current_doc[2],
        "title": current_doc[3],
        "version": current_doc[4]
    }

    def _log_failure(reason: str, extra: dict = None):
        log_audit_event(
            event_category="SOP",
            event_action="SOP_STATUS_CHANGE_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=ip_address,
            device_info=device_info,
            previous_value=previous_status,
            new_value=new_status,
            justification=update.justification,
            details=json.dumps({"reason": reason, "filename": update.filename, **doc_details, **(extra or {})})
        )

    # CONSISTENCY BETWEEN THE TWO STORES (same order as the signed approval):
    #   1. Vector store (Qdrant) FIRST — it is what the AI actually searches.
    #      If it fails, NOTHING is changed (the registry keeps its current status).
    #   2. Registry (SQLite) second. If that fails, the Qdrant change is reverted.
    # So the two stores never disagree after this request, whatever fails.
    # (_qdrant_set_sop_payload also works while the AI engine is offline.)
    if not _qdrant_set_sop_payload(update.filename, {"status": new_status}):
        _log_failure("Vector database could not be updated. No change was made.")
        raise HTTPException(503, "The vector database could not be updated, so nothing was changed. Please try again.")

    try:
        change_document_status(update.filename, new_status)
    except Exception as e:
        reverted = _qdrant_set_sop_payload(update.filename, {"status": previous_status})
        _log_failure(f"Registry update failed: {e}", {"vector_store_reverted": reverted})
        if reverted:
            raise HTTPException(500, "The status could not be saved, so nothing was changed. Please try again.")
        raise HTTPException(500, "The status could not be saved and the vector database could not be restored. Please contact an administrator (see the audit trail).")

    log_audit_event(
        event_category="SOP",
        event_action="SOP_STATUS_CHANGED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=ip_address,
        device_info=device_info,
        previous_value=previous_status,
        new_value=new_status,
        details=json.dumps(doc_details),
        justification=update.justification
    )

    return {"status": "updated", "new_state": new_status}

class MetadataUpdateItem(BaseModel):
    sop_id: str
    doc_number: str
    title: str
    version: str

class MetadataUpdateRequest(BaseModel):
    updates: List[MetadataUpdateItem]
    # Electronic signature of the reviewer (21 CFR Part 11) — always required
    username: str
    password: str
    justification: str

# --- POST-INGESTION METADATA REVIEW HELPERS ---

def _read_ingest_status() -> dict:
    """Returns the current ingestion status JSON, or {} if it is missing/unreadable."""
    try:
        if os.path.exists(STATUS_FILE):
            with open(STATUS_FILE, "r") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
    except Exception as e:
        print(f"Failed to read ingest status: {e}")
    return {}

def _pending_metadata_review_ids(status_data: dict) -> set:
    """
    Returns the sop_ids of the last COMPLETED ingestion batch recorded in the status
    file (the batch whose metadata window must be signed). Empty for any other state.
    """
    if status_data.get("state") != "completed":
        return set()
    docs = status_data.get("ingested_sops") or []
    return {d.get("sop_id") for d in docs if isinstance(d, dict) and d.get("sop_id")}

def _pending_review_documents(status_data: dict) -> list:
    """
    Documents awaiting the electronically signed metadata approval:
      1. every still-existing document of the last completed ingestion batch, and
      2. every document whose status is 'PendingReview' (e.g. left behind by an
         ingestion that was interrupted by a crash/restart), so an unapproved
         document can never be orphaned without a way to approve it.
    Values come from the live registry. Each item has the keys the metadata
    window uses: sop_id, original_filename, document_number, document_title,
    version_number, status.
    """
    docs_now = {d[0]: d for d in get_all_documents()}

    def _as_item(db_doc):
        return {
            "sop_id": db_doc[0],
            "original_filename": db_doc[1],
            "document_number": db_doc[2],
            "document_title": db_doc[3],
            "version_number": db_doc[4],
            "status": db_doc[5],
        }

    result, seen = [], set()
    if status_data.get("state") == "completed":
        for d in status_data.get("ingested_sops") or []:
            sop_id = d.get("sop_id") if isinstance(d, dict) else None
            if not sop_id or sop_id in seen or sop_id not in docs_now:
                continue
            seen.add(sop_id)
            result.append(_as_item(docs_now[sop_id]))
    for sop_id, db_doc in docs_now.items():
        if db_doc[5] == "PendingReview" and sop_id not in seen:
            seen.add(sop_id)
            result.append(_as_item(db_doc))
    return result

def _qdrant_set_sop_payload(sop_id: str, fields: dict) -> bool:
    """
    Sets payload fields (e.g. status, metadata) on every Qdrant point of one SOP.
    Uses the live engine's Qdrant client when available; if the engine is offline,
    connects directly so approvals can still be processed.
    Returns True on success, False on failure (never raises).
    """
    client = None
    own_client = False
    try:
        from qdrant_client.http import models as rest_models
        engine = rag_engine_ref.get("engine")
        db_manager = getattr(engine, "db_manager", None) if engine else None
        client = getattr(db_manager, "client", None) if db_manager is not None else None
        if client is None:
            from qdrant_client import QdrantClient
            client = QdrantClient(url=CFG.QDRANT_URL, timeout=CFG.QDRANT_TIMEOUT)
            own_client = True
        client.set_payload(
            collection_name=CFG.COLLECTION_NAME,
            payload=fields,
            points=rest_models.Filter(
                must=[rest_models.FieldCondition(key="sop_id", match=rest_models.MatchValue(value=sop_id))]
            )
        )
        return True
    except Exception as e:
        print(f"Warning: Failed to update Qdrant payload for {sop_id}: {e}")
        return False
    finally:
        if own_client and client is not None:
            try:
                client.close()
            except Exception:
                pass

# Document numbers that mean "unknown" — such documents are never treated as
# versions of each other during approval.
_UNKNOWN_DOC_NUMBERS = {"", "unknown", "unknown doc", "---", "-", "n/a", "na", "none", "null"}

# --- MANDATORY METADATA FOR APPROVAL ---
# Statuses whose metadata is reviewed/approved in the metadata window (Failed/Rejected are
# only acknowledged there and never activated).
_APPROVABLE_STATUSES = ("PendingReview", "Active", "Inactive")
# Values that mean "not provided" (compared trimmed, case-insensitive).
_PLACEHOLDER_METADATA = {
    "", "unknown", "unknown doc", "unknown document", "unknown title", "unknown sop",
    "untitled", "-", "--", "---", "n/a", "na", "n.a.", "none", "null", "tbd", "?"
}

def _metadata_problems(doc_number: str, title: str, version: str) -> list:
    """
    Returns what is wrong with the metadata of a document to be approved ([] = valid):
      - document number: required, not a placeholder, at least one letter/digit, max 100 chars
      - title: required, not a placeholder or blank/punctuation only, max 300 chars
      - version: required, not a placeholder, must contain a number (version comparison —
        which version is newer — depends on it), max 50 chars
    """
    problems = []
    dn, t, v = (doc_number or "").strip(), (title or "").strip(), (version or "").strip()

    if dn.lower() in _PLACEHOLDER_METADATA or not re.search(r"[A-Za-z0-9]", dn):
        problems.append("document number is missing")
    elif len(dn) > 100:
        problems.append("document number is too long (max 100 characters)")

    if t.lower() in _PLACEHOLDER_METADATA or not re.search(r"\w", t):
        problems.append("document title is missing")
    elif len(t) > 300:
        problems.append("document title is too long (max 300 characters)")

    if v.lower() in _PLACEHOLDER_METADATA:
        problems.append("version is missing")
    elif not re.search(r"\d", v):
        problems.append("version must contain a number (e.g. 1.0, 02, Rev. 3)")
    elif len(v) > 50:
        problems.append("version is too long (max 50 characters)")

    return problems

def _doc_number_key(doc_number) -> str:
    """
    Identity of a document across its versions = its VERIFIED document number
    (trimmed, case-insensitive). Returns "" for unknown/placeholder numbers, which
    are never grouped as versions of each other.
    """
    key = (doc_number or "").strip().lower()
    return "" if key in _UNKNOWN_DOC_NUMBERS else key

def _active_versions_of(doc_number, exclude_sop_id: str = None) -> list:
    """
    Registry rows of the ACTIVE versions of a document (same verified document number),
    optionally excluding one sop_id. Used to enforce: ONE active version per document.
    """
    key = _doc_number_key(doc_number)
    if not key:
        return []
    return [d for d in get_all_documents()
            if d[0] != exclude_sop_id and d[5] == "Active" and _doc_number_key(d[2]) == key]

def _parse_version_number(version) -> tuple:
    """
    Comparable version key from the first number in a version string:
    '2.0' -> (2,), 'Rev. 2.1' -> (2, 1), 'V1.10' -> (1, 10), no number -> ().
    Trailing zero components are dropped so '1' == '1.0' == '1.0.0'.
    """
    m = re.search(r'\d+(?:\.\d+)*', str(version or ""))
    if not m:
        return ()
    parts = [int(p) for p in m.group(0).split(".")]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)

def _plan_approval(sop_id: str, doc_number: str, version: str):
    """
    Decides the status a PendingReview document receives when its metadata is
    approved, using the APPROVED document number + version (same rules the
    ingestion pipeline applied before approval gating existed):
      - a newer approved version (Active/Inactive) of the same document exists -> 'Inactive'
      - otherwise -> 'Active', and older/equal Active versions are superseded.
    Only approved versions take part (PendingReview/Pending/Rejected/Failed are ignored).
    Reads the registry fresh, so several versions approved in one signing resolve correctly.
    Returns (final_status, [registry rows of Active versions to supersede]).
    """
    key = _doc_number_key(doc_number)
    if not key:
        return "Active", []

    current_v = _parse_version_number(version)
    supersede = []
    for sib in get_all_documents():
        # sib: (sop_id, original_filename, doc_number, title, version, status, ingested_at, file_hash)
        if sib[0] == sop_id or _doc_number_key(sib[2]) != key:
            continue
        if sib[5] not in ("Active", "Inactive"):
            continue
        if _parse_version_number(sib[4]) > current_v:
            return "Inactive", []          # a newer approved version already exists
        if sib[5] == "Active":
            supersede.append(sib)
    return "Active", supersede

@app.put("/sops/metadata")
async def update_sops_metadata(request: Request, payload: MetadataUpdateRequest, current_user: dict = Depends(get_current_user)):
    """
    Signed metadata review & APPROVAL (the approval gate).
    Accepting ALWAYS requires the reviewer's electronic signature (username + password,
    verified here on the server) and a justification — even when no field was changed.
    This is the ONLY place where a 'PendingReview' document becomes retrievable:
    ingestion never activates documents.
    """
    if "sop:upload" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")

    ip_address = request.client.host if request.client else None
    device_info = request.headers.get("User-Agent")

    if not payload.updates:
        raise HTTPException(400, "No documents were submitted for metadata review.")

    justification = (payload.justification or "").strip()
    if not justification:
        raise HTTPException(400, "A justification is required to sign the metadata review.")

    # --- 0. MANDATORY METADATA (checked before anything is signed or changed) ---
    # Values are trimmed. A document can only be approved with a real document number,
    # title and version (see _metadata_problems). Already approved documents are checked
    # only if their metadata is being changed. Failed/Rejected documents are only
    # acknowledged here (never activated), so their metadata is neither checked nor changed.
    from src.auth.database import get_all_documents as _get_all_documents
    registry = {d[0]: d for d in _get_all_documents()}
    invalid = []
    for item in payload.updates:
        item.doc_number = (item.doc_number or "").strip()
        item.title = (item.title or "").strip()
        item.version = (item.version or "").strip()
        doc = registry.get(item.sop_id)
        if not doc or doc[5] not in _APPROVABLE_STATUSES:
            continue
        if doc[5] != "PendingReview" and (
            (doc[2] or "") == item.doc_number and (doc[3] or "") == item.title and (doc[4] or "") == item.version
        ):
            continue  # approved document, metadata unchanged
        problems = _metadata_problems(item.doc_number, item.title, item.version)
        if problems:
            invalid.append(f"{doc[1]}: {'; '.join(problems)}")
    if invalid:
        raise HTTPException(400, "Please complete the required metadata before signing. Nothing was approved. " + " | ".join(invalid))

    # --- 1. VERIFY ELECTRONIC SIGNATURE ---
    signer = (payload.username or "").strip().lower()
    if signer != current_user['username']:
        log_audit_event(
            event_category="AUTH",
            event_action="GMP_SIGNATURE_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=ip_address,
            device_info=device_info,
            details=json.dumps({"reason": "Attempted to sign for another user", "target_user": signer, "context": "SOP metadata review"})
        )
        raise HTTPException(status_code=403, detail="Can only sign for yourself")

    signer_record = get_user(signer)
    if not signer_record or not verify_password(payload.password, signer_record[1]):
        log_audit_event(
            event_category="AUTH",
            event_action="GMP_SIGNATURE_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=ip_address,
            device_info=device_info,
            details=json.dumps({"reason": "Invalid password", "context": "SOP metadata review"})
        )
        # 400 (not 401) so the frontend does not treat a wrong password as an expired session
        raise HTTPException(status_code=400, detail="Invalid signature credentials. Please try again.")

    # --- 2. APPLY METADATA ---
    from src.auth.database import get_all_documents, update_document_metadata

    # Get current docs to check what actually changed
    all_docs = get_all_documents()
    docs_map = {doc[0]: doc for doc in all_docs}

    # --- 2a. ONE ACTIVE VERSION PER DOCUMENT — already-Active documents ---
    # Changing the verified document number of a document that is ALREADY Active must
    # not turn it into a second Active version of another document. Checked before ANY
    # change is applied. (PendingReview documents are handled by the approval in step 3,
    # where the newest approved version wins and older ones are superseded.)
    active_keys = {d[0]: _doc_number_key(d[2]) for d in all_docs if d[5] == "Active"}
    renumbered_active = []
    checked_ids = set()
    for item in payload.updates:
        d = docs_map.get(item.sop_id)
        if not d or d[5] != "Active" or item.sop_id in checked_ids:
            continue
        checked_ids.add(item.sop_id)
        new_key = _doc_number_key(item.doc_number)
        active_keys[item.sop_id] = new_key
        if new_key and new_key != _doc_number_key(d[2]):
            renumbered_active.append(item)
    for item in renumbered_active:
        key = _doc_number_key(item.doc_number)
        clash = [sid for sid, k in active_keys.items() if k == key and sid != item.sop_id]
        if clash:
            other = docs_map.get(clash[0])
            other_desc = f"{other[1]} (version {other[4]})" if other else clash[0]
            raise HTTPException(409, f"Document number '{item.doc_number}' is already used by the active document {other_desc}. Only one version of a document can be active — please correct the document number.")

    changed_count = 0
    reviewed_docs = []
    to_approve = []            # documents in 'PendingReview' -> approved in step 3
    vector_sync_failed = []
    processed_ids = set()
    for item in payload.updates:
        doc = docs_map.get(item.sop_id)
        if not doc or item.sop_id in processed_ids:
            continue
        processed_ids.add(item.sop_id)

        old_doc_num = doc[2]
        old_title = doc[3]
        old_version = doc[4]
        status = doc[5]

        if status not in _APPROVABLE_STATUSES:
            # Failed / Rejected: only acknowledged by this signature; metadata stays as stored
            reviewed_docs.append({
                "sop_id": item.sop_id,
                "original_filename": doc[1],
                "doc_number": old_doc_num,
                "title": old_title,
                "version": old_version,
                "status_before": status
            })
            continue

        reviewed_docs.append({
            "sop_id": item.sop_id,
            "original_filename": doc[1],
            "doc_number": item.doc_number,
            "title": item.title,
            "version": item.version,
            "status_before": status
        })

        if status == "PendingReview":
            to_approve.append((item, doc))

        # Check if anything changed
        if (old_doc_num == item.doc_number and
            old_title == item.title and
            old_version == item.version):
            continue

        # Update SQLite (status unchanged here; approval happens in step 3)
        update_document_metadata(item.sop_id, item.doc_number, item.title, item.version, status)

        # Update Qdrant payloads. For documents being approved, the metadata is written
        # together with their new status in step 3; for the others it is synced here
        # (best-effort; chat citations also re-sync metadata from SQLite at query time).
        if status != "PendingReview":
            if not _qdrant_set_sop_payload(item.sop_id, {
                "document_number": item.doc_number,
                "sop_title": item.title,
                "version_number": item.version
            }):
                vector_sync_failed.append(item.sop_id)

        changed_count += 1

        # Log Audit Event
        log_audit_event(
            event_category="SOP",
            event_action="SOP_METADATA_UPDATED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=ip_address,
            device_info=device_info,
            justification=justification,
            details=json.dumps({
                "sop_id": item.sop_id,
                "old": {"doc_num": old_doc_num, "title": old_title, "version": old_version},
                "new": {"doc_num": item.doc_number, "title": item.title, "version": item.version}
            })
        )

    # --- 3. APPROVAL GATE: PendingReview -> Active (or Inactive if a newer approved version exists) ---
    # ONE ACTIVE VERSION PER DOCUMENT is guaranteed by the order of operations:
    #   (a) the previously approved Active version(s) are deactivated FIRST,
    #   (b) only then is the approved document activated,
    #   (c) if (a) or (b) fails, the deactivated versions are restored and the approved
    #       document stays 'PendingReview' — so two versions are never Active together.
    approvals = []
    activation_failed = []
    rollback_failed = []
    for item, doc in to_approve:
        final_status, superseded = _plan_approval(item.sop_id, item.doc_number, item.version)

        # (a) Deactivate the superseded version(s) first (vector store, then registry)
        deactivated = []
        sibling_failed = False
        for sib in superseded:
            if _qdrant_set_sop_payload(sib[0], {"status": "Inactive"}):
                change_document_status(sib[0], "Inactive")
                deactivated.append(sib)
            else:
                sibling_failed = True
                break

        # (b) Vector store first: a document is only recorded as Active once its chunks
        #     are actually retrievable. If this fails, it stays 'PendingReview'.
        activated = (not sibling_failed) and _qdrant_set_sop_payload(item.sop_id, {
            "status": final_status,
            "document_number": item.doc_number,
            "sop_title": item.title,
            "version_number": item.version
        })

        if not activated:
            # (c) Restore the previously approved version(s) so the SOP stays available
            for sib in deactivated:
                if _qdrant_set_sop_payload(sib[0], {"status": "Active"}):
                    change_document_status(sib[0], "Active")
                else:
                    # Stays Inactive in BOTH stores (consistent; never two Active versions).
                    rollback_failed.append(sib[0])
                    log_audit_event(
                        event_category="SOP",
                        event_action="AUTO_VERSION_DEACTIVATION",
                        user_id=current_user['username'],
                        user_role=current_user['role'],
                        ip_address=ip_address,
                        device_info=device_info,
                        previous_value="Active",
                        new_value="Inactive",
                        justification="Approval of a newer version could not be completed and the previous version could not be restored (vector database unavailable).",
                        details=json.dumps({
                            "sop_id": sib[0],
                            "original_filename": sib[1],
                            "version": sib[4],
                            "pending_sop_id": item.sop_id,
                            "action_required": "Re-activate this version or sign the pending approval again once the system is available."
                        })
                    )
            activation_failed.append(item.sop_id)
            continue

        change_document_status(item.sop_id, final_status)

        log_audit_event(
            event_category="SOP",
            event_action="SOP_APPROVED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=ip_address,
            device_info=device_info,
            previous_value="PendingReview",
            new_value=final_status,
            justification=justification,
            details=json.dumps({
                "sop_id": item.sop_id,
                "original_filename": doc[1],
                "doc_number": item.doc_number,
                "title": item.title,
                "version": item.version,
                "approval": "Metadata verified and approved with electronic signature",
                "note": "Inactive because a newer approved version exists" if final_status == "Inactive" else "Available for AI retrieval"
            })
        )

        # Record the versions that this approval superseded (already deactivated in (a))
        superseded_ids = []
        for sib in deactivated:
            superseded_ids.append(sib[0])
            log_audit_event(
                event_category="SOP",
                event_action="AUTO_VERSION_DEACTIVATION",
                user_id=current_user['username'],
                user_role=current_user['role'],
                ip_address=ip_address,
                device_info=device_info,
                previous_value="Active",
                new_value="Inactive",
                justification=f"Superseded by approved version {item.version} of {item.doc_number}.",
                details=json.dumps({
                    "superseded_sop_id": sib[0],
                    "superseded_filename": sib[1],
                    "superseded_version": sib[4],
                    "approved_sop_id": item.sop_id,
                    "approved_version": item.version,
                    "doc_number": item.doc_number,
                    "rule": "Only one version of a document can be active"
                })
            )

        approvals.append({"sop_id": item.sop_id, "status_after": final_status, "superseded": superseded_ids})

    # --- 4. SIGNED APPROVAL RECORD (always written, even if nothing changed) ---
    finalize_details = {
        "signature": "Electronic signature verified (username + password)",
        "signed_by": current_user['username'],
        "documents_reviewed": len(reviewed_docs),
        "documents_changed": changed_count,
        "documents_approved": len(approvals),
        "documents": reviewed_docs,
        "approvals": approvals
    }
    if activation_failed:
        finalize_details["activation_failed"] = activation_failed
    if rollback_failed:
        finalize_details["rollback_failed"] = rollback_failed
    if vector_sync_failed:
        finalize_details["vector_sync_failed"] = vector_sync_failed

    log_audit_event(
        event_category="SOP",
        event_action="SOP_METADATA_FINALIZED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=ip_address,
        device_info=device_info,
        justification=justification,
        details=json.dumps(finalize_details)
    )

    # --- 5. CLEAR THE PENDING REVIEW BATCH ---
    # Only when this signed request covered every (still existing) document of the
    # last ingestion batch, so a stale window can never clear a newer review, and a
    # running ingestion is never overwritten. Documents that could not be activated
    # stay 'PendingReview' and keep the window open on their own.
    status_data = _read_ingest_status()
    if status_data.get("state") == "completed":
        submitted_ids = {item.sop_id for item in payload.updates}
        existing_ids = {d[0] for d in get_all_documents()}
        if (_pending_metadata_review_ids(status_data) & existing_ids).issubset(submitted_ids):
            try:
                with open(STATUS_FILE, "w") as f:
                    json.dump({"state": "idle", "progress": 0, "message": "Ready"}, f)
            except Exception as e:
                print(f"Failed to clear ingest status after metadata finalization: {e}")
                raise HTTPException(500, "Metadata was saved and signed, but the review status could not be cleared. Please sign again.")

    if activation_failed:
        # Nothing was lost: these documents simply remain in PendingReview (not retrievable).
        msg = (f"Metadata was signed, but {len(activation_failed)} document(s) could not be activated because the "
               f"vector database is unavailable. They remain in Pending Review — please sign again once the system is available.")
        if rollback_failed:
            msg += f" Warning: {len(rollback_failed)} previously active version(s) could not be restored and are now Inactive (see the audit trail)."
        else:
            msg += " The previously approved versions remain active."
        raise HTTPException(503, msg)

    return {
        "status": "success",
        "updated_count": changed_count,
        "reviewed_count": len(reviewed_docs),
        "approved_count": len(approvals)
    }

@app.post("/sops/upload")
async def upload_sop(request: Request, files: List[UploadFile] = File(...), current_user: dict = Depends(get_current_user)):
    if "sop:upload" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    
    saved_count = 0
    for file in files:
        content = await file.read()
        file_hash = hashlib.sha256(content).hexdigest()
        
        existing = get_document_by_hash(file_hash)
        if existing:
            log_audit_event(
                event_category="SOP",
                event_action="SOP_UPLOAD_REJECTED",
                user_id=current_user['username'],
                user_role=current_user['role'],
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent"),
                details=json.dumps({"filename": file.filename, "reason": "Duplicate file hash"})
            )
            continue
            
        sop_id = add_pending_document(file.filename, file_hash)
        if not sop_id:
            raise HTTPException(500, f"Failed to register document registry: {file.filename}")
            
        file_path = os.path.join(CFG.DATA_DIR, f"{sop_id}.pdf")
        
        with open(file_path, "wb") as buffer:
            buffer.write(content)
            
        log_audit_event(
            event_category="SOP",
            event_action="SOP_UPLOADED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"original_filename": file.filename, "sop_id": sop_id})
        )
        saved_count += 1
    return {"saved": saved_count}



@app.delete("/sops/{filename}")
async def delete_sop(filename: str, justification: str, request: Request, current_user: dict = Depends(get_current_user)):
    if "sop:upload" not in current_user['grants']:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "SOP Management"})
        )
        raise HTTPException(403, "Access Denied")
    try:
        from src.auth.database import get_document_by_sop_id
        doc = get_document_by_sop_id(filename)
        doc_details = None
        if doc:
            doc_details = {
                "sop_id": doc[0],
                "original_filename": doc[1],
                "doc_number": doc[2],
                "title": doc[3],
                "version": doc[4]
            }

        if delete_sop_workflow(filename, rag_engine_instance=rag_engine_ref["engine"]):
            log_audit_event(
                event_category="SOP",
                event_action="SOP_DELETED",
                user_id=current_user['username'],
                user_role=current_user['role'],
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent"),
                previous_value=filename,
                details=json.dumps(doc_details) if doc_details else None,
                justification=justification
            )
            return {"status": "deleted", "file": filename}
        else:
            log_audit_event(
                event_category="SOP",
                event_action="SOP_DELETION_FAILED",
                user_id=current_user['username'],
                user_role=current_user['role'],
                ip_address=request.client.host if request.client else None,
                device_info=request.headers.get("User-Agent"),
                details=json.dumps({"reason": "Workflow returned false", "filename": filename})
            )
            raise HTTPException(500, "Deletion workflow failed")
    except Exception as e:
        log_audit_event(
            event_category="SOP",
            event_action="SOP_DELETION_FAILED",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"reason": str(e) if "e" in locals() else "Workflow returned false", "filename": filename})
        )
        raise HTTPException(500, f"Deletion failed: {str(e)}")


# Import the new wrapper
from src.ingestion.task_runner import ingestion_worker_wrapper, STATUS_FILE

# ... existing code ...

@app.post("/sops/ingest")
async def trigger_ingest(
    request: Request,
    payload: IngestRequest,
    background_tasks: BackgroundTasks, 
    current_user: dict = Depends(get_current_user)
):
    if "sop:ingest" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")

    # 0. A new ingestion would overwrite the pending metadata review, so the
    #    previous ingestion's metadata must be approved (e-signed) first.
    if _pending_review_documents(_read_ingest_status()):
        raise HTTPException(409, "Metadata review pending: the metadata from the last ingestion must be approved with an electronic signature before a new ingestion can start.")

    # 1. Reset Status File Immediately
    with open(STATUS_FILE, "w") as f:
        json.dump({"state": "running", "message": "Starting...", "progress": 0}, f)

    # 1.5 Extract Audit Info
    audit_context = {
        "user_id": current_user['username'],
        "user_role": current_user['role'],
        "ip_address": request.client.host if request.client else None,
        "device_info": request.headers.get("User-Agent"),
        "justification": payload.justification
    }

    engine = rag_engine_ref.get("engine")

    # 2. Launch Wrapper in Background
    background_tasks.add_task(ingestion_worker_wrapper, CFG.DATA_DIR, payload.incremental, engine, audit_context)
    
    return {"status": "Ingestion started"}


# 👇 NEW ENDPOINT: Frontend polls this to see progress
@app.get("/sops/ingest/status")
async def get_ingest_status(current_user: dict = Depends(get_current_user)):
    if not os.path.exists(STATUS_FILE):
        data = {"state": "idle", "progress": 0, "message": "Ready"}
    else:
        try:
            with open(STATUS_FILE, "r") as f:
                data = json.load(f)
        except:
            data = {"state": "error", "progress": 0, "message": "Failed to read status"}

    # Documents awaiting the e-signed metadata approval (the UI opens the mandatory
    # approval window when this list is not empty). Not computed while ingesting.
    if isinstance(data, dict) and data.get("state") != "running":
        try:
            data["pending_review"] = _pending_review_documents(data)
        except Exception as e:
            print(f"Failed to compute pending metadata reviews: {e}")
    return data

@app.post("/sops/ingest/acknowledge")
async def acknowledge_ingest_status(current_user: dict = Depends(get_current_user)):
    if "sop:ingest" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    # A pending metadata review cannot be dismissed here — it can only be cleared
    # by accepting the metadata with an electronic signature (PUT /sops/metadata).
    if _pending_review_documents(_read_ingest_status()):
        raise HTTPException(409, "Metadata review pending: the extracted metadata must be approved with an electronic signature.")
    with open(STATUS_FILE, "w") as f:
        json.dump({"state": "idle", "progress": 0, "message": "Ready"}, f)
    return {"status": "acknowledged"}

# ================= CHAT =================

active_chat_queries = 0
chat_queue_lock = threading.Lock()

@app.post("/chat")
def chat(
    request: ChatRequest,
    current_user: dict = Depends(get_current_user),
    _lock: None = Depends(require_system_online),
):
    if not rag_engine_ref["engine"]:
        raise HTTPException(503, "Neural Engine not ready")

    global active_chat_queries
    
    max_queue_size = int(get_config("max_chat_queue_size") or 5)
    
    with chat_queue_lock:
        if active_chat_queries >= max_queue_size:
            raise HTTPException(503, "Server Busy")
        active_chat_queries += 1

    try:
        # [FAST-TRACK] Intercept conversational queries to bypass RAG
        fast_response = check_fast_track(request.message)
        if fast_response:
            return fast_response
        # [END FAST-TRACK]
        return rag_engine_ref["engine"].query(request.message, rewrite_query=request.rewrite_query, target_language=request.target_language)
    except Exception as e:
        raise HTTPException(500, str(e))
    finally:
        with chat_queue_lock:
            active_chat_queries -= 1

@app.post("/search")
def search_term(
    request: SearchRequest,
    current_user: dict = Depends(get_current_user),
    _lock: None = Depends(require_system_online),
):
    if not rag_engine_ref["engine"]:
        raise HTTPException(503, "Neural Engine not ready")
    try:
        results = rag_engine_ref["engine"].search(request.query)
        return results
    except Exception as e:
        raise HTTPException(500, str(e))

class ExportAuditRequest(BaseModel):
    export_type: str # "ACTIVE_SOPS", "INGESTION_BATCH"
    format: str # "EXCEL", "CSV"
    details: dict = {}

@app.post("/audit/log-export")
async def log_export_action(request: Request, payload: ExportAuditRequest, current_user: dict = Depends(get_current_user)):
    log_audit_event(
        event_category="AUDIT_ACCESS",
        event_action="METADATA_EXPORTED",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        details=json.dumps({
            "export_type": payload.export_type,
            "format": payload.format,
            **payload.details
        })
    )
    return {"status": "logged"}

# ================= AUDIT TRAIL =================

# ---------------------------------------------------------------------------
# Audit trail time handling
# ---------------------------------------------------------------------------
# Audit records keep their stored UTC timestamp (it is part of the tamper-evident
# hash chain). Filters and exports only CONVERT: the browser sends UTC bounds and
# its own time zone, and the exports show each record in that local time as well.

def _audit_utc_bound(value: Optional[str]) -> Optional[str]:
    """Normalises a date filter bound to the stored format (UTC ISO-8601, +00:00).
    A bound without a zone is taken as UTC (previous behavior). Unparseable values are
    passed through unchanged."""
    if not value:
        return value
    from datetime import timezone as _tz
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz.utc)
    return dt.astimezone(_tz.utc).isoformat(timespec="microseconds")


def _audit_viewer_timezone(tz_name: Optional[str], tz_offset: Optional[str]):
    """The viewer's time zone for exports: the IANA zone (correct for every date,
    including daylight saving), else the browser's current UTC offset, else UTC.
    Returns (tzinfo, label)."""
    from datetime import timezone as _tz
    if tz_name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(tz_name), tz_name
        except Exception:
            pass
    if tz_offset is not None:
        try:
            minutes = int(tz_offset)
            if abs(minutes) <= 14 * 60:
                sign = "+" if minutes >= 0 else "-"
                label = f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
                return _tz(timedelta(minutes=minutes)), label
        except (TypeError, ValueError):
            pass
    return _tz.utc, "UTC"


def _audit_local_time(timestamp_utc, tzinfo) -> str:
    """'YYYY-MM-DD HH:MM:SS UTC+01:00' in the viewer's time zone."""
    from datetime import timezone as _tz
    try:
        dt = datetime.fromisoformat(str(timestamp_utc).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_tz.utc)
        local = dt.astimezone(tzinfo)
        offset = local.utcoffset() or timedelta(0)
        minutes = int(offset.total_seconds() // 60)
        sign = "+" if minutes >= 0 else "-"
        return f"{local.strftime('%Y-%m-%d %H:%M:%S')} UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    except Exception:
        return str(timestamp_utc or "")[:19]


@app.get("/audit/logs")
async def get_audit_logs(
    request: Request,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user_id: Optional[str] = None,
    event_category: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['FASA SUPER ADMIN', 'QA Operator', 'Admin']:
        raise HTTPException(403, "Access Denied")
    user_name = current_user['username']
    
    from src.auth.database import get_connection
    conn = get_connection()
    c = conn.cursor()
    query = "SELECT * FROM audit_logs WHERE 1=1"
    params = []
    
    if date_from:
        query += " AND timestamp_utc >= ?"
        params.append(_audit_utc_bound(date_from))
    if date_to:
        query += " AND timestamp_utc <= ?"
        params.append(_audit_utc_bound(date_to))
    if user_id:
        query += " AND user_id LIKE ?"
        params.append(f"%{user_id}%")
    if event_category:
        query += " AND event_category = ?"
        params.append(event_category)
        
    query += " ORDER BY timestamp_utc DESC"
    
    c.execute(query, params)
    columns = [desc[0] for desc in c.description]
    logs = []
    for row in c.fetchall():
        log_dict = dict(zip(columns, row))
        if log_dict.get('details'):
            try:
                parsed = json.loads(log_dict['details'])
                if isinstance(parsed, str):
                    try:
                        parsed = json.loads(parsed)
                    except:
                        pass
                log_dict['details'] = parsed
            except:
                pass
        logs.append(log_dict)
    conn.close()
    
    return logs

@app.get("/audit/export/csv")
async def export_audit_csv(
    request: Request,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user_id: Optional[str] = None,
    event_category: Optional[str] = None,
    tz: Optional[str] = None,
    tz_offset: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['FASA SUPER ADMIN', 'QA Operator', 'Admin']:
        raise HTTPException(403, "Access Denied")
        
    log_audit_event(
        event_category="AUDIT_ACCESS",
        event_action="EXPORT_CSV",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )
    
    from src.auth.database import get_connection
    conn = get_connection()
    c = conn.cursor()
    query = "SELECT * FROM audit_logs WHERE 1=1"
    params = []
    
    if date_from:
        query += " AND timestamp_utc >= ?"
        params.append(_audit_utc_bound(date_from))
    if date_to:
        query += " AND timestamp_utc <= ?"
        params.append(_audit_utc_bound(date_to))
    if user_id:
        query += " AND user_id LIKE ?"
        params.append(f"%{user_id}%")
    if event_category:
        query += " AND event_category = ?"
        params.append(event_category)
        
    query += " ORDER BY timestamp_utc ASC"
    c.execute(query, params)
    columns = [desc[0] for desc in c.description]
    rows = c.fetchall()
    conn.close()
    
    # Every record keeps its stored UTC timestamp (column "timestamp_utc", part of the
    # record hash); a "timestamp_local" column next to it shows the viewer's local time.
    viewer_tz, viewer_tz_label = _audit_viewer_timezone(tz, tz_offset)
    ts_index = columns.index("timestamp_utc") if "timestamp_utc" in columns else None

    output = io.StringIO()
    writer = csv.writer(output)
    if ts_index is None:
        writer.writerow(columns)
        for row in rows:
            writer.writerow(row)
    else:
        writer.writerow(columns[:ts_index + 1] + ["timestamp_local"] + columns[ts_index + 1:])
        for row in rows:
            row = list(row)
            writer.writerow(row[:ts_index + 1] + [_audit_local_time(row[ts_index], viewer_tz)] + row[ts_index + 1:])

    writer.writerow([])
    writer.writerow(["--- EXPORT METADATA ---"])
    writer.writerow(["Time Zone:", f"timestamp_local = {viewer_tz_label}; timestamp_utc = stored record time (UTC)"])

    filters_applied = []
    if date_from: filters_applied.append(f"Date From (UTC): {_audit_utc_bound(date_from)}")
    if date_to: filters_applied.append(f"Date To (UTC): {_audit_utc_bound(date_to)}")
    if user_id: filters_applied.append(f"User ID: {user_id}")
    if event_category: filters_applied.append(f"Category: {event_category}")

    if not filters_applied:
        writer.writerow(["Filters Applied:", "None (Full Export)"])
    else:
        writer.writerow(["Filters Applied:"])
        for f in filters_applied:
            writer.writerow(["", f])

    output.seek(0)
    
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit_trail.csv"}
    )

@app.get("/audit/export/pdf")
async def export_audit_pdf(
    request: Request, 
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user_id: Optional[str] = None,
    event_category: Optional[str] = None,
    tz: Optional[str] = None,
    tz_offset: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    if current_user['role'] not in ['FASA SUPER ADMIN', 'QA Operator', 'Admin']:
        raise HTTPException(403, "Access Denied")

    log_audit_event(
        event_category="AUDIT_ACCESS",
        event_action="EXPORT_PDF",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent")
    )
    
    from src.auth.database import get_connection
    conn = get_connection()
    c = conn.cursor()
    query = "SELECT timestamp_utc, user_id, user_role, event_category, event_action, justification, record_hash FROM audit_logs WHERE 1=1"
    params = []
    
    if date_from:
        query += " AND timestamp_utc >= ?"
        params.append(_audit_utc_bound(date_from))
    if date_to:
        query += " AND timestamp_utc <= ?"
        params.append(_audit_utc_bound(date_to))
    if user_id:
        query += " AND user_id LIKE ?"
        params.append(f"%{user_id}%")
    if event_category:
        query += " AND event_category = ?"
        params.append(event_category)
        
    query += " ORDER BY timestamp_utc ASC"
    c.execute(query, params)
    rows = c.fetchall()
    conn.close()
    
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(letter))
    elements = []
    
    styles = getSampleStyleSheet()
    normal_style = styles['Normal']
    normal_style.wordWrap = 'CJK'
    
    elements.append(Paragraph("FASA Regulatory Audit Trail", styles['Title']))
    elements.append(Spacer(1, 12))
    
    # Timestamps in the viewer's local time (stored records stay in UTC).
    viewer_tz, viewer_tz_label = _audit_viewer_timezone(tz, tz_offset)
    # Paragraph() parses markup, so stored text must be escaped ("<" or "&" in a
    # justification would otherwise break the export).
    from xml.sax.saxutils import escape as _xml_escape

    def _cell(value):
        return Paragraph(_xml_escape(str(value)), normal_style)

    data = [["Timestamp (Local)", "User ID", "Role", "Category", "Action", "Justification", "Record Hash"]]
    for row in rows:
        data.append([
            _cell(_audit_local_time(row[0], viewer_tz)),
            _cell(row[1] or "SYSTEM"),
            _cell(row[2] or ""),
            _cell(row[3] or ""),
            _cell(row[4] or ""),
            _cell(row[5] or ""),
            _cell(row[6][:12] + "..." if row[6] else "")
        ])
        
    t = Table(data, colWidths=[100, 80, 80, 100, 140, 150, 70])
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.grey),
        ('TEXTCOLOR', (0,0), (-1,0), colors.whitesmoke),
        ('ALIGN', (0,0), (-1,-1), 'LEFT'),
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('FONTNAME', (0,0), (-1,0), 'Helvetica-Bold'),
        ('BOTTOMPADDING', (0,0), (-1,0), 12),
        ('BACKGROUND', (0,1), (-1,-1), colors.beige),
        ('GRID', (0,0), (-1,-1), 1, colors.black),
    ]))
    elements.append(t)
    
    filters_applied = []
    if date_from: filters_applied.append(f"Date From (UTC): {_audit_utc_bound(date_from)}")
    if date_to: filters_applied.append(f"Date To (UTC): {_audit_utc_bound(date_to)}")
    if user_id: filters_applied.append(f"User ID: {user_id}")
    if event_category: filters_applied.append(f"Category: {event_category}")

    metadata_html = (
        f"<b>Time Zone:</b> timestamps shown in local time ({_xml_escape(viewer_tz_label)}); "
        "records are stored in UTC.<br/><br/>"
        "<b>Export Parameters &amp; Filters Applied:</b><br/>"
    )
    if not filters_applied:
        metadata_html += "None (Full Export)"
    else:
        metadata_html += "<br/>".join([f"• {_xml_escape(f)}" for f in filters_applied])
        
    elements.append(Spacer(1, 24))
    elements.append(Paragraph(metadata_html, styles['Normal']))
    
    report_text = json.dumps(rows, default=str)
    report_hash = hashlib.sha256(report_text.encode('utf-8')).hexdigest()
    
    elements.append(Spacer(1, 24))
    elements.append(Paragraph(f"<b>Cryptographic Integrity Seal (SHA-256):</b><br/>{report_hash}", styles['Normal']))
    
    doc.build(elements)
    buffer.seek(0)
    
    return StreamingResponse(
        buffer, 
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=audit_trail.pdf"}
    )

# ================= SYSTEM CONFIG =================
@app.get("/system/config")
async def get_sys_config(current_user: dict = Depends(get_current_user)):
    # Check if the engine is actually loaded in memory
    is_alive = rag_engine_ref.get("engine") is not None
    return {
        "active_model": get_config("active_model"),
        "timeout": get_config("session_timeout_minutes"),
        "max_failed_logins": get_config("max_failed_logins"),
        "password_expiration_days": get_config("password_expiration_days"),
        "min_password_length": get_config("min_password_length"),
        "max_chat_queue_size": get_config("max_chat_queue_size") or "5",
        "query_rewrite_enabled": get_config("query_rewrite_enabled") or "true",
        "debug_save_chunks": get_config("debug_save_chunks") or "true",
        "language_selector_enabled": get_config("language_selector_enabled") or "true",
        "admin_can_delete_users": get_config("admin_can_delete_users") or "false",
        "engine_alive": is_alive
    }

@app.get("/system/feature-flags")
async def get_feature_flags(current_user: dict = Depends(get_current_user)):
    """Lightweight endpoint any authenticated user can call to check feature visibility."""
    return {
        "query_rewrite_enabled": (get_config("query_rewrite_enabled") or "true").lower() == "true",
        "language_selector_enabled": (get_config("language_selector_enabled") or "true").lower() == "true",
        "admin_can_delete_users": (get_config("admin_can_delete_users") or "false").lower() == "true"
    }

@app.post("/system/config")
async def update_sys_config(request: Request, response: Response, conf: ConfigUpdate, current_user: dict = Depends(get_current_user)):
    is_super_admin = "system:root" in current_user['grants']
    is_admin = current_user['role'] == 'Admin'
    super_admin_keys = ["active_model", "query_rewrite_enabled", "debug_save_chunks", "language_selector_enabled", "admin_can_delete_users", "max_chat_queue_size"]

    has_access = False
    if conf.key in super_admin_keys:
        has_access = is_super_admin
    else:
        has_access = is_super_admin or is_admin

    if not has_access:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user['username'],
            user_role=current_user['role'],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "System Config"})
        )
        raise HTTPException(403, "Access Denied")
    
    # 1. SAVE TO DB FIRST (So the engine reads the new value if it has to reboot)
    old_value = get_config(conf.key)
    # --- HOTFIX: PREVENT NULL ROLLBACKS ---
    if old_value is None:
        if conf.key == "active_model":
            old_value = CFG.DEFAULT_LLM_MODEL
        else:
            old_value = "" # Failsafe for other config keys
    update_config(conf.key, conf.value)

    # 2. HOT SWAP & ENGINE RECOVERY
    if conf.key == "active_model":
        engine = rag_engine_ref.get("engine")
        
        if engine:
            # SCENARIO A: Engine is alive, perform a standard Hot-Swap
            try:
                print(f">>> ⚡ HOT-SWAP TRIGGERED: Verifying new switch to {conf.value}...")
                engine.safe_switch_llm(conf.value)
            except Exception as e:
                update_config(conf.key, old_value) # Rollback DB on failure
                print(f">>> ⚠️ Hot-Swap verification failed: {e}")
                log_audit_event(
                    event_category="CONFIG",
                    event_action="CONFIG_UPDATE_FAILED",
                    user_id=current_user['username'],
                    user_role=current_user['role'],
                    ip_address=request.client.host if request.client else None,
                    device_info=request.headers.get("User-Agent"),
                    details=json.dumps({"reason": str(e), "attempted_model": conf.value})
                )
                raise HTTPException(status_code=400, detail=str(e))
        else:
            # SCENARIO B: Engine crashed on startup. Attempt Cold Boot Recovery!
            try:
                print(f">>> ⚡ ENGINE RECOVERY: System booted with dead LLM. Attempting cold boot with {conf.value}...")
                
                # Import here to avoid circular dependencies
                from src.rag import FASAEngine 
                new_engine = FASAEngine()
                
                # Resurrect the global references
                rag_engine_ref["engine"] = new_engine
                
                global rag_engine
                rag_engine = new_engine
                
                print(">>> ✅ ENGINE RECOVERY SUCCESSFUL. System is online.")
            except Exception as e:
                update_config(conf.key, old_value) # Rollback DB on failure
                print(f">>> ❌ ENGINE RECOVERY FAILED: {e}")
                log_audit_event(
                    event_category="CONFIG",
                    event_action="CONFIG_UPDATE_FAILED",
                    user_id=current_user['username'],
                    user_role=current_user['role'],
                    ip_address=request.client.host if request.client else None,
                    device_info=request.headers.get("User-Agent"),
                    details=json.dumps({"reason": str(e), "attempted_model": conf.value})
                )
                raise HTTPException(status_code=400, detail=f"Model failed health check: {str(e)}")

    # 3. INSTANT SESSION REFRESH 
    # If the admin just changed the timeout, instantly issue a new 
    # token so the frontend timer updates immediately.
    if conf.key == "session_timeout_minutes":
        try:
            new_timeout = int(conf.value)
            new_expire = timedelta(minutes=new_timeout)
            new_token = create_access_token(
                data={"sub": current_user['username'], "role": current_user['role']},
                expires_delta=new_expire
            )
            # The frontend Axios interceptor will catch this header and update local storage automatically
            response.headers["X-Renewed-Token"] = new_token
            print(f">>> ⚡ Instant Session Update: New token issued for {new_timeout} mins.")
        except ValueError:
            pass 
            
    # 4. LOG AUDIT TRAIL
    log_audit_event(
        event_category="CONFIG",
        event_action=f"UPDATE_{conf.key.upper()}",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        previous_value=old_value,
        new_value=conf.value,
        justification=conf.justification
    )
    
    return {"status": "success", "message": f"{conf.key} updated"}

@app.get("/system/advanced-config")
async def get_advanced_config(current_user: dict = Depends(get_current_user)):
    if "system:root" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    
    return {
        "main_system_prompt": get_config("main_system_prompt") or "",
        "refine_system_prompt": get_config("refine_system_prompt") or "",
        "query_rewrite_prompt": get_config("query_rewrite_prompt") or "",
        "llm_temperature": float(get_config("llm_temperature") or CFG.LLM_TEMPERATURE),
        "llm_context_window": int(get_config("llm_context_window") or CFG.LLM_CONTEXT_WINDOW),
        "retrieval_top_k": int(get_config("retrieval_top_k") or CFG.RETRIEVAL_TOP_K),
        "rerank_top_n": int(get_config("rerank_top_n") or CFG.RERANK_TOP_N),
        "retrieval_alpha": float(get_config("retrieval_alpha") or CFG.RETRIEVAL_ALPHA),
        "document_prefixes": get_config("document_prefixes") or "PROC-, SUP-, DOC-",
        "version_prefixes": get_config("version_prefixes") or "V, V., Ver, Version, Rev, Rev.",
    }

@app.post("/system/advanced-config")
async def update_advanced_config(request: Request, conf: AdvancedConfigUpdate, current_user: dict = Depends(get_current_user)):
    if "system:root" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    
    # Save values
    update_config("main_system_prompt", conf.main_system_prompt)
    update_config("refine_system_prompt", conf.refine_system_prompt)
    update_config("query_rewrite_prompt", conf.query_rewrite_prompt)
    update_config("llm_temperature", str(conf.llm_temperature))
    update_config("llm_context_window", str(conf.llm_context_window))
    update_config("retrieval_top_k", str(conf.retrieval_top_k))
    update_config("rerank_top_n", str(conf.rerank_top_n))
    update_config("retrieval_alpha", str(conf.retrieval_alpha))
    update_config("document_prefixes", conf.document_prefixes)
    update_config("version_prefixes", conf.version_prefixes)
    
    # Audit log
    log_audit_event(
        event_category="CONFIG",
        event_action="UPDATE_ADVANCED_CONFIG",
        user_id=current_user['username'],
        user_role=current_user['role'],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        justification=conf.justification,
        details=json.dumps({"updates": ["prompts", "hyperparameters"]})
    )
    
    # Hot Reload Engine
    engine = rag_engine_ref.get("engine")
    if engine:
        engine.reload_config()
        
    return {"status": "success", "message": "Advanced configurations updated."}



# @app.post("/system/config")
# async def update_sys_config(request: Request, response: Response, conf: ConfigUpdate, current_user: dict = Depends(get_current_user)):
#     if "system:root" not in current_user['grants']:
#         log_audit_event(
#             event_category="SECURITY",
#             event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
#             user_id=current_user['username'],
#             user_role=current_user['role'],
#             ip_address=request.client.host if request.client else None,
#             device_info=request.headers.get("User-Agent"),
#             details=json.dumps({"endpoint": "System Config"})
#         )
#         raise HTTPException(403, "Access Denied")
    
#     # --- HOT SWAP PRE-VERIFICATION ---
#     engine = rag_engine_ref.get("engine")
#     if conf.key == "active_model" and engine:
#         try:
#             print(f">>> ⚡ HOT-SWAP TRIGGERED: Verifying new switch to {conf.value}...")
#             engine.safe_switch_llm(conf.value)
#         except ValueError as e:
#             print(f">>> ⚠️ Hot-Swap verification failed: {e}")
#             log_audit_event(
#                 event_category="CONFIG",
#                 event_action="CONFIG_UPDATE_FAILED",
#                 user_id=current_user['username'],
#                 user_role=current_user['role'],
#                 ip_address=request.client.host if request.client else None,
#                 device_info=request.headers.get("User-Agent"),
#                 details=json.dumps({"reason": str(e), "attempted_model": conf.value})
#             )
#             raise HTTPException(status_code=400, detail=str(e))
#         except Exception as e:
#             print(f">>> ⚠️ General Hot-Swap failure: {e}")
#             log_audit_event(
#                 event_category="CONFIG",
#                 event_action="CONFIG_UPDATE_FAILED",
#                 user_id=current_user['username'],
#                 user_role=current_user['role'],
#                 ip_address=request.client.host if request.client else None,
#                 device_info=request.headers.get("User-Agent"),
#                 details=json.dumps({"reason": str(e), "attempted_model": conf.value})
#             )
#             raise HTTPException(status_code=500, detail="Internal AI Engine Error during model swap.")

#     # --- SAVE TO DB ---
#     old_value = get_config(conf.key)
#     update_config(conf.key, conf.value)


#     # ================================================================
#     # NEW: INSTANT SESSION REFRESH 
#     # If the admin just changed the timeout, instantly issue a new 
#     # token so the frontend timer updates immediately.
#     # ================================================================
#     if conf.key == "session_timeout_minutes":
#         try:
#             new_timeout = int(conf.value)
#             new_expire = timedelta(minutes=new_timeout)
#             new_token = create_access_token(
#                 data={"sub": current_user['username'], "role": current_user['role']},
#                 expires_delta=new_expire
#             )
#             # The frontend Axios interceptor will catch this header and update local storage automatically
#             response.headers["X-Renewed-Token"] = new_token
#             print(f">>> ⚡ Instant Session Update: New token issued for {new_timeout} mins.")
#         except ValueError:
#             pass # Failsafe in case a non-integer is passed
#     # ================================================================
    
#     # --- LOG AUDIT TRAIL ---
#     log_audit_event(
#         event_category="CONFIG",
#         event_action=f"UPDATE_{conf.key.upper()}",
#         user_id=current_user['username'],
#         user_role=current_user['role'],
#         ip_address=request.client.host if request.client else None,
#         device_info=request.headers.get("User-Agent"),
#         previous_value=old_value,
#         new_value=conf.value,
#         justification=conf.justification
#     )
    
#     return {"status": "success", "message": f"{conf.key} updated"}


# ================= DISASTER RECOVERY =================

@app.get(
    "/disaster/export",
    summary="Export full system snapshot",
    description=(
        "Streams a .tar.gz archive containing all three system pillars: "
        "SQLite DB (hot-cloned), Qdrant vector snapshot, and raw SOP files. "
        "Super Admin only."
    ),
    tags=["Disaster Recovery"],
)
async def disaster_export(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    if current_user["role"] not in ["FASA SUPER ADMIN", "Admin"]:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user["username"],
            user_role=current_user["role"],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "Disaster Recovery Export"}),
        )
        raise HTTPException(403, "Access Denied: Super Admin or Admin required.")

    log_audit_event(
        event_category="DISASTER_RECOVERY",
        event_action="EXPORT_STARTED",
        user_id=current_user["username"],
        user_role=current_user["role"],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
    )

    # Build the audit context to pass into the exporter.
    # EXPORT_COMPLETED is written inside exporter.py after the archive is
    # sealed on disk — the only reliable moment it is real.
    audit_ctx = {
        "user_id":     current_user["username"],
        "user_role":   current_user["role"],
        "ip_address":  request.client.host if request.client else None,
        "device_info": request.headers.get("User-Agent"),
    }

    # Delegate entirely to the exporter — it returns a StreamingResponse
    return await export_snapshot(audit_context=audit_ctx)


@app.post(
    "/disaster/import",
    summary="Import and restore from a system snapshot",
    description=(
        "Accepts a .tar.gz produced by /disaster/export. "
        "Locks the system during restore, validates the archive, "
        "creates rollback backups, then restores all three pillars. "
        "A server restart is required afterward to reload the RAG engine. "
        "Super Admin only."
    ),
    tags=["Disaster Recovery"],
)
async def disaster_import(
    request: Request,
    file: UploadFile = File(..., description="A .tar.gz FASA snapshot archive."),
    justification: str = Form(default="System Restoration"),
    current_user: dict = Depends(get_current_user),
):
    if current_user["role"] not in ["FASA SUPER ADMIN", "Admin"]:
        log_audit_event(
            event_category="SECURITY",
            event_action="UNAUTHORIZED_ACCESS_ATTEMPT",
            user_id=current_user["username"],
            user_role=current_user["role"],
            ip_address=request.client.host if request.client else None,
            device_info=request.headers.get("User-Agent"),
            details=json.dumps({"endpoint": "Disaster Recovery Import"}),
        )
        raise HTTPException(403, "Access Denied: Super Admin or Admin required.")

    log_audit_event(
        event_category="DISASTER_RECOVERY",
        event_action="IMPORT_STARTED",
        user_id=current_user["username"],
        user_role=current_user["role"],
        ip_address=request.client.host if request.client else None,
        device_info=request.headers.get("User-Agent"),
        justification=justification,
        details=json.dumps({"filename": file.filename}),
    )

    # Build the audit context to pass into the importer.
    # IMPORT_COMPLETED is written inside importer.py directly after the
    # atomic SQLite swap — into the **new** database — before the lock
    # releases. IMPORT_FAILED is written in the exception handlers.
    # Neither event is logged here because main.py never has the right timing.
    audit_ctx = {
        "user_id":     current_user["username"],
        "user_role":   current_user["role"],
        "ip_address":  request.client.host if request.client else None,
        "device_info": request.headers.get("User-Agent"),
        "justification": justification,
    }

    # Delegate entirely to the importer
    return await import_snapshot(file=file, rag_engine_ref=rag_engine_ref, audit_context=audit_ctx)
