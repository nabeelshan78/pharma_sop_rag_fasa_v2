# backend/src/api/core.py
# FastAPI app object, hardware heartbeat + session middleware, CORS, health check, startup, request models, input validators.
# Moved unchanged from backend/main.py (original lines 48-330).
# The import block below gives this module the names it used from the rest of main.py.

import os

# ---------------------------------------------------------------------------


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

# --- RESTORE GUARD: while a backup restore is RUNNING, every other request (except the
# health probe) is answered with 503, so nothing is read from or written to the data being
# replaced (e.g. audit records of a sign-in). After a failed restore that left the system
# locked, sign-in and the restore page stay available; queries and data changes are refused
# by require_system_online.
from fastapi.responses import JSONResponse as _JSONResponse
from src.disaster_recovery.lock import system_lock as _restore_lock

@app.middleware("http")
async def restore_in_progress_guard(request: Request, call_next):
    if _restore_lock.locked() and request.url.path not in ("/health", "/api/health"):
        return _JSONResponse(status_code=503, content={"detail": {
            "error": "SYSTEM_MAINTENANCE",
            "message": system_lock_state.get("reason") or "A system restore is in progress. Please wait and try again shortly.",
        }})
    return await call_next(request)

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
    return {"status": "ok", "engine_ready": rag_engine_ref.get("engine") is not None,
            "maintenance": bool(system_lock_state.get("locked")),
            "maintenance_reason": system_lock_state.get("reason")}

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
    # 0. Disaster recovery: a restore that was interrupted (server stopped in the middle) is
    #    rolled back and verified BEFORE the database is used; if that is impossible the
    #    system stays locked (queries refused) until a valid backup is restored.
    try:
        from src.disaster_recovery.importer import recover_interrupted_restore
        recover_interrupted_restore()
    except Exception as e:
        system_lock_state["locked"] = True
        system_lock_state["reason"] = f"Recovery of an interrupted system restore failed ({e}). Queries are blocked; restore a valid backup."
        print(f"❌ [CRITICAL] Interrupted-restore recovery failed: {e}")
    # 1. Init DB
    init_db()
    # 1b. Audit trail completeness anchor (latest expected record, kept outside the database)
    try:
        from src.audit.anchor import ensure_anchor
        ensure_anchor()
    except Exception as e:
        print(f"[WARN] Audit completeness anchor could not be checked: {e}")
    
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
