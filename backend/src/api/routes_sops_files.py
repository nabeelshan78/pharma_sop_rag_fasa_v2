# backend/src/api/routes_sops_files.py
# SOP upload, delete and ingestion endpoints.
# Moved unchanged from backend/main.py (original lines 1689-1871).
# The import block below gives this module the names it used from the rest of main.py.

import os
from src.api.core import (
    BackgroundTasks, CFG, Depends, File, HTTPException, IngestRequest,
    List, Request, UploadFile, add_pending_document, app, delete_sop_workflow,
    get_current_user, get_document_by_hash, get_document_by_sop_id, hashlib, json, log_audit_event,
    rag_engine_ref, require_system_online,
)
from src.api.routes_sops_review import (
    _pending_review_documents, _read_ingest_status,
)

# ---------------------------------------------------------------------------

@app.post("/sops/upload")
async def upload_sop(request: Request, files: List[UploadFile] = File(...), current_user: dict = Depends(get_current_user),
                     _lock: None = Depends(require_system_online)):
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
async def delete_sop(filename: str, justification: str, request: Request, current_user: dict = Depends(get_current_user),
                     _lock: None = Depends(require_system_online)):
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
    current_user: dict = Depends(get_current_user),
    _lock: None = Depends(require_system_online),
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



# Original PDF of a document, shown inline in the browser so a reviewer can compare the
# excerpts listed by the content integrity check with the PDF (metadata review window).
@app.get("/sops/{sop_id}/pdf")
async def view_sop_pdf(sop_id: str, current_user: dict = Depends(get_current_user)):
    if "sop:upload" not in current_user['grants']:
        raise HTTPException(403, "Access Denied")
    import re as _re
    from fastapi.responses import FileResponse
    if not _re.fullmatch(r"\d{1,20}", sop_id or ""):
        raise HTTPException(400, "Invalid document id.")
    path = os.path.join(CFG.DATA_DIR, f"{sop_id}.pdf")
    if not get_document_by_sop_id(sop_id) or not os.path.isfile(path):
        raise HTTPException(404, "Document not found.")
    return FileResponse(path, media_type="application/pdf",
                        headers={"Content-Disposition": f'inline; filename="{sop_id}.pdf"'})
