# backend/src/api/routes_system.py
# System configuration, AI tuning and disaster recovery endpoints.
# Moved unchanged from backend/main.py (original lines 2279-2673).
# The import block below gives this module the names it used from the rest of main.py.

from src.api.core import (
    require_system_online,
    AdvancedConfigUpdate, CFG, ConfigUpdate, Depends, FASAEngine, File,
    Form, HTTPException, Request, Response, UploadFile, app,
    create_access_token, export_snapshot, get_config, get_current_user, import_snapshot, json,
    log_audit_event, rag_engine, rag_engine_ref, update_config,
)
from src.api.routes_auth import (
    timedelta,
)

# ---------------------------------------------------------------------------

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
    _lock: None = Depends(require_system_online),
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
