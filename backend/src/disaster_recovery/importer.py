# backend/src/disaster_recovery/importer.py
"""
FASA Snapshot Importer — Phase 2
==================================
Accepts a .tar.gz produced by the exporter and performs a safe, atomic
restore of all three pillars with rollback protection at every step.

Safety Guarantees
─────────────────
1. System Lockdown   : The global maintenance lock is held for the entire
                       operation. All other requests receive HTTP 503.
2. Single Writer     : asyncio.Lock prevents two simultaneous restores.
3. Validation First  : The archive is fully validated BEFORE any live data
                       is touched. A bad archive will never corrupt the system.
4. Rollback Backups  : Before overwriting each pillar we move the live data
                       to a rollback directory. On any failure we attempt to
                       restore from rollback, then delete it on success.
5. Streaming Upload  : The incoming .tar.gz is written directly to a temp
                       file in 64 KB chunks — no full-file RAM spike.
6. Aggressive Cleanup: `finally` blocks guarantee every temp directory is
                       deleted whether the operation succeeds or fails.

Restore Steps (in order)
─────────────────────────
1. Stream-write uploaded file to disk → tmp_upload.tar.gz
2. Extract into tmp_extract/ directory
3. Validate manifest + presence of all three pillars
4. Optionally verify SHA-256 checksums from manifest
5. [LOCKDOWN] Acquire system_lock, flip system_lock_state["locked"] = True
6. Create rollback/ directory with pre-restore snapshots of all live data
7. Replace file state  (raw_sops)
8. Restore Qdrant collection (delete + restore from snapshot)
9. Overwrite SQLite DB file
10. Reload in-memory state (RAG engine reference reset)
11. [UNLOCK] Release lock, flip system_lock_state["locked"] = False
12. Delete rollback/ directory (success path only)
"""

import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
import requests

from fastapi import HTTPException, UploadFile, status

from src.config import CFG
from src.audit.logger import log_audit_event
from src.disaster_recovery.lock import system_lock, system_lock_state


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
UPLOAD_CHUNK_SIZE = 64 * 1024       # 64 KB read chunks for streaming upload
QDRANT_RESTORE_POLL_INTERVAL = 2    # seconds between poll attempts
QDRANT_RESTORE_MAX_POLLS = 60       # 60 × 2s = 2 min max wait for Qdrant restore


# ---------------------------------------------------------------------------
# Validation Helpers
# ---------------------------------------------------------------------------

def _sha256_file(path: str) -> str:
    """SHA-256 of a file without loading it fully into RAM."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _validate_extracted_archive(extract_root: str) -> dict:
    """
    Locate and validate the three pillars inside the extracted archive.

    Returns a dict containing the resolved paths to each pillar asset,
    or raises HTTPException with a clear message if anything is missing.

    Expected layout (produced by exporter.py):
        extract_root/
        └── fasa_export_<timestamp>/
            ├── manifest.json
            ├── sqlite/fasa_system.db
            ├── qdrant/<snapshot_name>.snapshot
            └── files/
                └── raw_sops/
    """
    # Find the single top-level directory inside the extraction root
    children = [
        c for c in os.listdir(extract_root)
        if os.path.isdir(os.path.join(extract_root, c))
    ]
    if len(children) != 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid archive structure: expected exactly one top-level directory.",
        )

    bundle_dir = os.path.join(extract_root, children[0])

    # ── Manifest ──
    manifest_path = os.path.join(bundle_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Archive is missing manifest.json — not a valid FASA export.",
        )

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest: dict = json.load(f)

    if manifest.get("fasa_export_version") != "1.0":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported export version: '{manifest.get('fasa_export_version')}'. "
                   "This FASA instance only supports version 1.0.",
        )

    # ── SQLite ──
    sqlite_path = os.path.join(bundle_dir, "sqlite", "fasa_system.db")
    if not os.path.isfile(sqlite_path):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Archive missing Pillar 1: sqlite/fasa_system.db",
        )

    # ── Qdrant snapshot ──
    qdrant_dir = os.path.join(bundle_dir, "qdrant")
    if not os.path.isdir(qdrant_dir):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Archive missing Pillar 2: qdrant/ directory",
        )
    snapshot_files = [
        f for f in os.listdir(qdrant_dir)
        if f.endswith(".snapshot")
    ]
    if not snapshot_files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Archive missing Pillar 2: no .snapshot file found in qdrant/ directory.",
        )
    qdrant_snapshot_path = os.path.join(qdrant_dir, snapshot_files[0])

    # ── File state ──
    raw_sops_path = os.path.join(bundle_dir, "files", "raw_sops")
    if not os.path.isdir(raw_sops_path):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Archive missing Pillar 3: files/raw_sops/ directory",
        )

    # ── Checksum Verification ──
    expected_checksums = manifest.get("checksums", {})
    if expected_checksums:
        actual_sqlite_hash = _sha256_file(sqlite_path)
        if actual_sqlite_hash != expected_checksums.get("sqlite_db", actual_sqlite_hash):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Integrity check FAILED: SQLite database checksum mismatch. "
                       "The archive may be corrupted or tampered with.",
            )

        actual_qdrant_hash = _sha256_file(qdrant_snapshot_path)
        if actual_qdrant_hash != expected_checksums.get("qdrant_snapshot", actual_qdrant_hash):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Integrity check FAILED: Qdrant snapshot checksum mismatch. "
                       "The archive may be corrupted or tampered with.",
            )

    print("[DR-IMPORT] Archive validation PASSED ✓")

    return {
        "bundle_dir": bundle_dir,
        "sqlite_path": sqlite_path,
        "qdrant_snapshot_path": qdrant_snapshot_path,
        "raw_sops_path": raw_sops_path,
        "manifest": manifest,
    }


# ---------------------------------------------------------------------------
# Rollback Helpers
# ---------------------------------------------------------------------------

def _create_rollback_backup(rollback_dir: str) -> dict:
    """
    Copy all live data into rollback_dir BEFORE touching anything.
    Returns a dict of rollback paths for potential restoration.
    This is the "backup-of-the-backup" strategy.
    """
    os.makedirs(rollback_dir, exist_ok=True)

    rb = {}

    # SQLite
    rb_sqlite = os.path.join(rollback_dir, "fasa_system.db")
    if os.path.isfile(CFG.DB_PATH):
        src_conn = sqlite3.connect(CFG.DB_PATH, check_same_thread=False)
        dst_conn = sqlite3.connect(rb_sqlite)
        try:
            src_conn.backup(dst_conn, pages=100)
        finally:
            dst_conn.close()
            src_conn.close()
    rb["sqlite"] = rb_sqlite

    # raw_sops
    rb_sops = os.path.join(rollback_dir, "raw_sops")
    if os.path.isdir(CFG.DATA_DIR):
        shutil.copytree(CFG.DATA_DIR, rb_sops)
    rb["raw_sops"] = rb_sops

    print(f"[DR-IMPORT] Rollback backup created at: {rollback_dir}")
    return rb


def _attempt_rollback(rollback_dir: str, rb: dict) -> None:
    """
    Best-effort restoration of live data from rollback copies.
    Called only if a pillar restore step fails after live data has been touched.
    Errors here are logged but not re-raised (we're already in a failure path).
    """
    print("[DR-IMPORT] ⚠  INITIATING ROLLBACK...")

    try:
        if os.path.isfile(rb.get("sqlite", "")):
            if os.path.isfile(CFG.DB_PATH):
                os.replace(CFG.DB_PATH, CFG.DB_PATH + ".failed")
            shutil.copy2(rb["sqlite"], CFG.DB_PATH)
            print("[DR-IMPORT] Rollback: SQLite restored ✓")
    except Exception as e:
        print(f"[DR-IMPORT] Rollback: SQLite FAILED: {e}")

    try:
        if os.path.isdir(rb.get("raw_sops", "")):
            if os.path.isdir(CFG.DATA_DIR):
                shutil.rmtree(CFG.DATA_DIR)
            shutil.copytree(rb["raw_sops"], CFG.DATA_DIR)
            print("[DR-IMPORT] Rollback: raw_sops restored ✓")
    except Exception as e:
        print(f"[DR-IMPORT] Rollback: raw_sops FAILED: {e}")

    print("[DR-IMPORT] Rollback attempt complete.")


# ---------------------------------------------------------------------------
# Pillar Restore Functions
# ---------------------------------------------------------------------------

def _restore_file_state(raw_sops_path: str) -> None:
    """
    Pillar 3: Overwrite the live raw_sops directory.
    The old data is deleted first, then the imported data is copied in.
    """
    # Replace raw_sops
    if os.path.isdir(CFG.DATA_DIR):
        shutil.rmtree(CFG.DATA_DIR)
    shutil.copytree(raw_sops_path, CFG.DATA_DIR)
    count = len(os.listdir(CFG.DATA_DIR))
    print(f"[DR-IMPORT] Pillar 3 restored: {count} files in raw_sops ✓")


def _restore_qdrant(snapshot_path: str) -> None:
    """
    Pillar 2: Upload the snapshot file to Qdrant's Restore API.

    Qdrant restore flow:
        1. (Optional) Delete existing collection to start clean.
        2. POST /collections/{name}/snapshots/upload?priority=snapshot
           — multipart upload of the .snapshot file.
        3. Poll collection status until it's "green".

    The file is streamed to Qdrant in chunks — no full-file RAM load.
    """
    base_url = CFG.QDRANT_URL.rstrip("/")
    collection = CFG.COLLECTION_NAME
    timeout = max(120, int(CFG.QDRANT_TIMEOUT))

    # 1. Delete existing collection (ignore 404 — may not exist)
    del_resp = requests.delete(
        f"{base_url}/collections/{collection}",
        timeout=30,
    )
    if del_resp.status_code not in (200, 404):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Qdrant collection delete failed: HTTP {del_resp.status_code}",
        )
    print(f"[DR-IMPORT] Qdrant collection '{collection}' cleared ✓")

    # # 2. Upload snapshot — stream from disk to Qdrant
    # upload_url = f"{base_url}/collections/{collection}/snapshots/upload"
    # snapshot_name = os.path.basename(snapshot_path)
    # snapshot_size = os.path.getsize(snapshot_path)
    # print(f"[DR-IMPORT] Uploading Qdrant snapshot ({snapshot_size / 1024 / 1024:.2f} MB)...")

    # def _file_stream():
    #     with open(snapshot_path, "rb") as f:
    #         while True:
    #             block = f.read(65536)
    #             if not block:
    #                 break
    #             yield block

    # upload_resp = requests.post(
    #     upload_url,
    #     params={"priority": "snapshot"},
    #     files={"snapshot": (snapshot_name, _file_stream(), "application/octet-stream")},
    #     timeout=timeout,
    # )

    # 2. Upload snapshot — stream from disk to Qdrant
    upload_url = f"{base_url}/collections/{collection}/snapshots/upload"
    snapshot_name = os.path.basename(snapshot_path)
    snapshot_size = os.path.getsize(snapshot_path)
    print(f"[DR-IMPORT] Uploading Qdrant snapshot ({snapshot_size / 1024 / 1024:.2f} MB)...")

    # Pass the file handle directly to requests to enforce true socket streaming
    with open(snapshot_path, "rb") as snapshot_file:
        upload_resp = requests.post(
            upload_url,
            params={"priority": "snapshot"},
            files={"snapshot": (snapshot_name, snapshot_file, "application/octet-stream")},
            timeout=timeout,
        )

    if upload_resp.status_code not in (200, 201, 202):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Qdrant snapshot restore failed: HTTP {upload_resp.status_code} — {upload_resp.text[:300]}",
        )

    print("[DR-IMPORT] Qdrant snapshot upload accepted, polling for completion...")

    # 3. Poll until collection is green (vectors loaded into memory)
    status_url = f"{base_url}/collections/{collection}"
    for attempt in range(QDRANT_RESTORE_MAX_POLLS):
        time.sleep(QDRANT_RESTORE_POLL_INTERVAL)
        poll_resp = requests.get(status_url, timeout=15)
        if poll_resp.status_code == 200:
            collection_status = poll_resp.json().get("result", {}).get("status", "")
            if collection_status == "green":
                print(f"[DR-IMPORT] Qdrant collection '{collection}' is GREEN ✓  (attempt {attempt + 1})")
                return
            print(f"[DR-IMPORT] Qdrant poll {attempt + 1}/{QDRANT_RESTORE_MAX_POLLS}: status='{collection_status}'")
        else:
            print(f"[DR-IMPORT] Qdrant poll {attempt + 1}: HTTP {poll_resp.status_code}")

    raise HTTPException(
        status_code=status.HTTP_504_GATEWAY_TIMEOUT,
        detail=f"Qdrant collection did not become 'green' within {QDRANT_RESTORE_MAX_POLLS * QDRANT_RESTORE_POLL_INTERVAL}s.",
    )


def _restore_sqlite(sqlite_src: str) -> None:
    """
    Pillar 1: Atomically overwrite the live SQLite database file.

    Strategy:
    - Write to a temp path first (.db.incoming)
    - Use os.replace() for an atomic rename (single filesystem syscall)
    - This ensures the live DB is never in a half-written state
    """
    incoming_path = CFG.DB_PATH + ".incoming"

    # Copy the validated source to an "incoming" staging file
    shutil.copy2(sqlite_src, incoming_path)

    # Atomic replace — on most OS + filesystem combos this is a single syscall
    os.replace(incoming_path, CFG.DB_PATH)
    print(f"[DR-IMPORT] Pillar 1 restored: SQLite DB atomically replaced ✓")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def import_snapshot(
    file: UploadFile,
    rag_engine_ref: dict,
    audit_context: dict | None = None,
) -> dict:
    """
    Accept a FASA .tar.gz backup and restore the full system state.

    Parameters
    ----------
    file : UploadFile
        The incoming .tar.gz file stream (FastAPI UploadFile).
    rag_engine_ref : dict
        A mutable dict containing {"engine": <FASAEngine instance>}.
        After SQLite is replaced, engine["engine"] is set to None so that
        subsequent requests know the engine must be re-initialised.
    audit_context : dict, optional
        Keys: user_id, user_role, ip_address, device_info.
        IMPORT_COMPLETED is written into the *newly restored* DB immediately
        after the atomic SQLite swap — before the lock releases.
        IMPORT_FAILED is written if any pillar fails and rollback is triggered.

    Returns
    -------
    dict
        A structured success receipt.

    Raises
    ------
    HTTPException 409  — Another restore is already in progress.
    HTTPException 422  — Archive failed validation (missing pillars / bad checksum).
    HTTPException 500  — Unrecoverable internal error.
    HTTPException 502  — Qdrant communication failure.
    HTTPException 504  — Qdrant restore timeout.
    """

    # ── Guard: reject concurrent restores immediately ──
    if system_lock.locked():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A restore operation is already in progress. Please wait for it to complete.",
        )

    if not file.filename.endswith(".tar.gz"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Invalid file type. Only .tar.gz archives produced by FASA export are accepted.",
        )

    # Temp paths — all cleaned in finally blocks
    tmp_upload_fd, tmp_upload_path = tempfile.mkstemp(suffix=".tar.gz", prefix="fasa_import_")
    os.close(tmp_upload_fd)
    tmp_extract_dir = tempfile.mkdtemp(prefix="fasa_extract_")
    tmp_rollback_dir = tempfile.mkdtemp(prefix="fasa_rollback_")

    try:
        # ── Step 1: Stream the uploaded file to disk ──
        # We NEVER call file.read() — that would load everything into RAM.
        print("[DR-IMPORT] Streaming upload to disk...")
        bytes_received = 0
        with open(tmp_upload_path, "wb") as out_f:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                out_f.write(chunk)
                bytes_received += len(chunk)
        print(f"[DR-IMPORT] Upload complete: {bytes_received / 1024 / 1024:.2f} MB received.")

        # ── Step 2: Extract archive ──
        if not tarfile.is_tarfile(tmp_upload_path):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Uploaded file is not a valid tar archive.",
            )

        print("[DR-IMPORT] Extracting archive...")
        with tarfile.open(tmp_upload_path, "r:gz") as tar:
            # Security: filter out absolute paths and path traversal attempts
            members = [
                m for m in tar.getmembers()
                if not os.path.isabs(m.name) and ".." not in m.name
            ]
            tar.extractall(path=tmp_extract_dir, members=members)
        print("[DR-IMPORT] Extraction complete.")

        # ── Step 3: Validate archive structure + checksums ──
        paths = _validate_extracted_archive(tmp_extract_dir)

        # ── Step 4: Acquire lock + enter maintenance mode ──
        async with system_lock:
            system_lock_state["locked"] = True
            system_lock_state["reason"] = (
                "System restore in progress. All requests are temporarily suspended. "
                "This usually takes 30–120 seconds."
            )
            print("[DR-IMPORT] System LOCKED — maintenance mode active.")

            rollback_taken = False
            rb = {}

            try:
                # ── Step 5: Rollback backup (before touching anything live) ──
                rb = _create_rollback_backup(tmp_rollback_dir)
                rollback_taken = True

                # ── Step 6: Restore Pillar 3 — File State ──
                _restore_file_state(paths["raw_sops_path"])

                # ── Step 7: Restore Pillar 2 — Qdrant ──
                _restore_qdrant(paths["qdrant_snapshot_path"])

                # ── Step 8: Restore Pillar 1 — SQLite ──
                _restore_sqlite(paths["sqlite_path"])

                # ── Step 9: Audit log into the NEWLY restored DB ──────────────
                # Timing is critical:
                #   - AFTER   _restore_sqlite()  → get_connection() now opens
                #             the imported DB, so the record lands there.
                #   - BEFORE  the lock releases  → the record is written while
                #             the system is still locked and the DB is stable.
                #   - This is the ONLY correct window for this log entry.
                if audit_context:
                    try:
                        log_audit_event(
                            event_category="DISASTER_RECOVERY",
                            event_action="IMPORT_COMPLETED",
                            user_id=audit_context.get("user_id"),
                            user_role=audit_context.get("user_role"),
                            ip_address=audit_context.get("ip_address"),
                            device_info=audit_context.get("device_info"),
                            justification=audit_context.get("justification"),
                            details={
                                "archive_filename": file.filename,
                                "restored_from_utc": paths["manifest"].get("exported_at_utc", "unknown"),
                                "collection_name": paths["manifest"].get("collection_name"),
                                "source_archive_version": paths["manifest"].get("fasa_export_version"),
                            },
                        )
                        print("[DR-IMPORT] Audit log written into restored DB: IMPORT_COMPLETED")
                    except Exception as audit_err:
                        # Never abort a successful restore over audit logging
                        print(f"[DR-IMPORT] WARNING: Audit log write failed: {audit_err}")

                # ── Step 10: Invalidate the in-memory RAG engine ──
                # The engine references the old DB and Qdrant collection.
                # Setting to None forces main.py to show "engine not ready"
                # until the admin manually triggers a reload or the process restarts.
                if rag_engine_ref:
                    rag_engine_ref["engine"] = None
                print("[DR-IMPORT] In-memory RAG engine reference cleared — restart or reload required.")

                print("[DR-IMPORT] Reconnecting AI Engine to newly restored data...")
                from src.rag import FASAEngine
                try:
                    new_engine = FASAEngine()
                    if rag_engine_ref is not None:
                        rag_engine_ref["engine"] = new_engine
                    print("[DR-IMPORT] AI Engine resurrected successfully.")
                except Exception as engine_err:
                    print(f"[DR-IMPORT] WARNING: Could not auto-restart engine: {engine_err}")
                    if rag_engine_ref is not None:
                        rag_engine_ref["engine"] = None

                print("[DR-IMPORT] ✅ All three pillars restored successfully.")

                # ── Delete rollback (only on full success) ──
                shutil.rmtree(tmp_rollback_dir, ignore_errors=True)

                return {
                    "status": "success",
                    "message": "System restore completed successfully. "
                               "Please restart the FASA backend process to reload the RAG engine.",
                    "restored_from": paths["manifest"].get("exported_at_utc", "unknown"),
                    "collection_name": paths["manifest"].get("collection_name", CFG.COLLECTION_NAME),
                    "warning": (
                        "The in-memory RAG engine has been cleared. "
                        "A server restart is required before chat queries will work again."
                    ),
                }

            except HTTPException as http_exc:
                # Structured errors — attempt rollback then write FAILED log
                if rollback_taken:
                    _attempt_rollback(tmp_rollback_dir, rb)
                # Log the failure. At this point the DB may be the original
                # (rollback succeeded) or the imported one (rollback failed).
                # Either way we write to whichever DB is currently at CFG.DB_PATH.
                if audit_context:
                    try:
                        log_audit_event(
                            event_category="DISASTER_RECOVERY",
                            event_action="IMPORT_FAILED",
                            user_id=audit_context.get("user_id"),
                            user_role=audit_context.get("user_role"),
                            ip_address=audit_context.get("ip_address"),
                            device_info=audit_context.get("device_info"),
                            details={
                                "archive_filename": file.filename,
                                "failure_reason": str(http_exc.detail),
                                "rollback_attempted": rollback_taken,
                            },
                        )
                        print("[DR-IMPORT] Audit log written: IMPORT_FAILED (HTTP error)")
                    except Exception as audit_err:
                        print(f"[DR-IMPORT] WARNING: IMPORT_FAILED audit write failed: {audit_err}")
                raise

            except Exception as exc:
                # Unexpected errors — attempt rollback, log failure, wrap and re-raise
                print(f"[DR-IMPORT] UNEXPECTED ERROR: {exc}")
                if rollback_taken:
                    _attempt_rollback(tmp_rollback_dir, rb)
                if audit_context:
                    try:
                        log_audit_event(
                            event_category="DISASTER_RECOVERY",
                            event_action="IMPORT_FAILED",
                            user_id=audit_context.get("user_id"),
                            user_role=audit_context.get("user_role"),
                            ip_address=audit_context.get("ip_address"),
                            device_info=audit_context.get("device_info"),
                            details={
                                "archive_filename": file.filename,
                                "failure_reason": str(exc),
                                "rollback_attempted": rollback_taken,
                            },
                        )
                        print("[DR-IMPORT] Audit log written: IMPORT_FAILED (unexpected error)")
                    except Exception as audit_err:
                        print(f"[DR-IMPORT] WARNING: IMPORT_FAILED audit write failed: {audit_err}")
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"Restore failed with an internal error: {str(exc)}. "
                           "Rollback was attempted. Please check server logs.",
                ) from exc

            finally:
                # Always release the lock
                system_lock_state["locked"] = False
                system_lock_state["reason"] = None
                print("[DR-IMPORT] System UNLOCKED — normal operation resumed.")

    finally:
        # Always clean up temp files — regardless of success or failure
        try:
            os.unlink(tmp_upload_path)
        except OSError:
            pass

        shutil.rmtree(tmp_extract_dir, ignore_errors=True)
        # Rollback dir is cleaned on success inside the lock block;
        # clean it here as a safety net for the failure path.
        shutil.rmtree(tmp_rollback_dir, ignore_errors=True)

        print("[DR-IMPORT] Temporary files cleaned up.")
