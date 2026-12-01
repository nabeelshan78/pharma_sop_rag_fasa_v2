# backend/src/api/routes_sops_review.py
# SOP list, Active/Inactive switch and the signed metadata review/approval (approval gate, version rules).
# Moved unchanged from backend/main.py (original lines 967-1688).
# The import block below gives this module the names it used from the rest of main.py.

import os
from src.api.core import (
    BaseModel, CFG, Depends, HTTPException, List, Request,
    STATUS_FILE, app, change_document_status, get_all_documents, get_current_user, get_document_by_sop_id,
    get_user, json, log_audit_event, rag_engine_ref, re, status,
    verify_password,
)

# ---------------------------------------------------------------------------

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
      - version: required, free text (letters, numbers, dots, dashes… e.g. 0.4, 0-6, Rev. B),
        not a placeholder, at least one letter/digit, max 50 chars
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

    if v.lower() in _PLACEHOLDER_METADATA or not re.search(r"[^\W_]", v):
        problems.append("version is missing")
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

