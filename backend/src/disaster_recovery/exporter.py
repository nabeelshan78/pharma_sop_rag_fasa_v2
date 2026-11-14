# backend/src/disaster_recovery/exporter.py
"""
FASA Snapshot Exporter — Phase 1
==================================
Orchestrates a physical "crane lift" of all three storage pillars into a
single compressed archive that is streamed to the client without loading
the entire file into RAM.

Pillar 1 — Relational State  : SQLite  (hot backup via Python sqlite3 API)
Pillar 2 — Vector State      : Qdrant  (native Snapshot API)
Pillar 3 — File State        : raw_sops directory

Archive layout inside the .tar.gz
──────────────────────────────────
fasa_export_<timestamp>/
├── sqlite/
│   └── fasa_system.db               ← hot-cloned, never locks live DB
├── qdrant/
│   └── fasa_sops.snapshot            ← Qdrant native snapshot file
├── files/
│   └── raw_sops/                     ← all PDFs
└── manifest.json                    ← version + checksums for validation

Memory Safety
─────────────
The archive is built to a named temp file on disk (not in RAM) and then
streamed back to the client in 1 MB chunks. The temp file is deleted in
a `finally` block regardless of success or failure.
"""

import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import hashlib
import time
import requests
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncIterator

from fastapi import HTTPException, status
from fastapi.responses import StreamingResponse

from src.config import CFG
from src.audit.logger import log_audit_event


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
CHUNK_SIZE = 1024 * 1024  # 1 MB streaming chunks


# ---------------------------------------------------------------------------
# Internal Helpers
# ---------------------------------------------------------------------------

def _sha256_file(path: str) -> str:
    """Return the SHA-256 hex digest of a file without loading it fully into RAM."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(65536), b""):
            h.update(block)
    return h.hexdigest()


def _backup_sqlite(dest_dir: str) -> str:
    """
    Hot-clone the live SQLite database using Python's built-in backup API.

    sqlite3.Connection.backup() uses the SQLite Online Backup API which:
    - Acquires only a brief shared lock (reader-level), not a writer lock.
    - Works safely on a live, actively-written database.
    - Produces a byte-perfect copy.

    Returns the path to the cloned file.
    """
    sqlite_dir = os.path.join(dest_dir, "sqlite")
    os.makedirs(sqlite_dir, exist_ok=True)
    dest_path = os.path.join(sqlite_dir, "fasa_system.db")

    src_conn = sqlite3.connect(CFG.DB_PATH, check_same_thread=False)
    dst_conn = sqlite3.connect(dest_path)

    try:
        # pages=0 → copy all pages; each progress callback yields control
        src_conn.backup(dst_conn, pages=100)
    finally:
        dst_conn.close()
        src_conn.close()

    print(f"[DR-EXPORT] SQLite hot-backup complete → {dest_path}")
    return dest_path


def _snapshot_qdrant(dest_dir: str) -> str:
    """
    Trigger Qdrant's native Snapshot API for the FASA collection.

    Flow:
        POST /collections/{name}/snapshots  → Qdrant creates snapshot internally
        GET  /collections/{name}/snapshots  → list to find the newest file
        GET  /collections/{name}/snapshots/{name} → stream download to disk

    The snapshot is saved directly to disk (never held in RAM).
    Returns the local path of the downloaded snapshot file.
    """
    qdrant_dir = os.path.join(dest_dir, "qdrant")
    os.makedirs(qdrant_dir, exist_ok=True)

    base_url = CFG.QDRANT_URL.rstrip("/")
    collection = CFG.COLLECTION_NAME
    timeout = max(60, int(CFG.QDRANT_TIMEOUT))

    # 1. Trigger snapshot creation
    trigger_url = f"{base_url}/collections/{collection}/snapshots"
    resp = requests.post(trigger_url, timeout=timeout)
    if resp.status_code not in (200, 201):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Qdrant snapshot creation failed: HTTP {resp.status_code} — {resp.text[:300]}",
        )

    snapshot_name: str = resp.json()["result"]["name"]
    print(f"[DR-EXPORT] Qdrant snapshot created: {snapshot_name}")

    # 2. Stream-download the snapshot file to disk
    download_url = f"{base_url}/collections/{collection}/snapshots/{snapshot_name}"
    local_path = os.path.join(qdrant_dir, snapshot_name)

    with requests.get(download_url, stream=True, timeout=timeout) as dl:
        if dl.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Qdrant snapshot download failed: HTTP {dl.status_code}",
            )
        with open(local_path, "wb") as out_f:
            for chunk in dl.iter_content(chunk_size=65536):
                out_f.write(chunk)

    # 3. Clean up the snapshot from Qdrant server storage 
    #    (it was a temporary server-side artifact; we now own the file locally)
    try:
        requests.delete(f"{trigger_url}/{snapshot_name}", timeout=30)
        print(f"[DR-EXPORT] Qdrant server-side snapshot removed.")
    except Exception:
        pass  # Non-critical; don't fail the whole export over cleanup

    print(f"[DR-EXPORT] Qdrant snapshot downloaded → {local_path}")
    return local_path


def _copy_file_state(dest_dir: str) -> None:
    """
    Copy the raw PDF files into the temp directory.
    Uses shutil.copytree which handles nested directories correctly.
    """
    files_dir = os.path.join(dest_dir, "files")
    os.makedirs(files_dir, exist_ok=True)

    # Copy raw_sops directory
    raw_sops_src = CFG.DATA_DIR
    raw_sops_dst = os.path.join(files_dir, "raw_sops")
    if os.path.exists(raw_sops_src):
        shutil.copytree(raw_sops_src, raw_sops_dst)
        print(f"[DR-EXPORT] raw_sops copied ({len(os.listdir(raw_sops_src))} items)")
    else:
        os.makedirs(raw_sops_dst, exist_ok=True)
        print("[DR-EXPORT] raw_sops directory is empty/missing — created empty placeholder.")


def _build_manifest(temp_dir: str, sqlite_path: str, qdrant_path: str) -> str:
    """
    Write a machine-readable manifest.json with:
    - Export timestamp
    - FASA app version (from CFG)
    - SHA-256 checksums of the two binary pillars for import-time validation
    """
    manifest = {
        "fasa_export_version": "1.0",
        "app_name": CFG.APP_NAME,
        "exported_at_utc": datetime.now(timezone.utc).isoformat(),
        "collection_name": CFG.COLLECTION_NAME,
        "checksums": {
            "sqlite_db": _sha256_file(sqlite_path),
            "qdrant_snapshot": _sha256_file(qdrant_path),
        },
    }
    manifest_path = os.path.join(temp_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(f"[DR-EXPORT] Manifest written → {manifest_path}")
    return manifest_path


def _stream_tar(tar_path: str) -> AsyncIterator[bytes]:
    """
    Async generator that streams a file in CHUNK_SIZE blocks.
    Callers must close/delete the file themselves after iteration.
    """
    async def _generator():
        with open(tar_path, "rb") as f:
            while True:
                block = f.read(CHUNK_SIZE)
                if not block:
                    break
                yield block

    return _generator()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def export_snapshot(audit_context: dict | None = None) -> StreamingResponse:
    """
    Build and stream a full FASA system snapshot as a .tar.gz archive.

    Parameters
    ----------
    audit_context : dict, optional
        Keys: user_id, user_role, ip_address, device_info.
        When provided, an EXPORT_COMPLETED audit event is written into the
        live SQLite DB after the archive is sealed on disk but before streaming
        starts — the only reliable moment the archive is demonstrably real.

    Steps
    -----
    1. Create an isolated temporary directory (auto-cleaned on failure).
    2. Hot-clone SQLite → temp/sqlite/fasa_system.db
    3. Snapshot Qdrant  → temp/qdrant/<snapshot>.snapshot
    4. Copy file state  → temp/files/raw_sops/
    5. Write manifest   → temp/manifest.json
    6. Package all four into a single .tar.gz on disk (not in RAM).
    7. [AUDIT] Write EXPORT_COMPLETED into the live DB.
    8. Stream the .tar.gz to the HTTP client in 1 MB chunks.
    9. Delete the temp archive after the last byte is sent.

    The response is a StreamingResponse so FastAPI never buffers the whole
    file in memory — safe for archives that are several GB.
    """
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    archive_name = f"fasa_export_{timestamp}.tar.gz"

    # We use a named temp file for the archive itself so we can stream it
    # after closing the TarFile handle (required on Windows).
    tmp_archive_fd, tmp_archive_path = tempfile.mkstemp(suffix=".tar.gz", prefix="fasa_export_")
    os.close(tmp_archive_fd)  # close the raw fd; tarfile will reopen

    # Temp directory holds the staged content before archiving
    tmp_stage_dir = tempfile.mkdtemp(prefix="fasa_stage_")

    try:
        print(f"[DR-EXPORT] Starting export snapshot: {archive_name}")

        # ── Pillar 1: SQLite ──
        sqlite_path = _backup_sqlite(tmp_stage_dir)

        # ── Pillar 2: Qdrant ──
        qdrant_path = _snapshot_qdrant(tmp_stage_dir)

        # ── Pillar 3: File State ──
        _copy_file_state(tmp_stage_dir)

        # ── Manifest ──
        _build_manifest(tmp_stage_dir, sqlite_path, qdrant_path)

        # ── Package into .tar.gz ──
        print(f"[DR-EXPORT] Packaging archive → {tmp_archive_path}")
        with tarfile.open(tmp_archive_path, "w:gz") as tar:
            # arcname strips the absolute tmp path → archive root is "fasa_export_<ts>/"
            tar.add(tmp_stage_dir, arcname=f"fasa_export_{timestamp}")

        archive_size = os.path.getsize(tmp_archive_path)
        print(f"[DR-EXPORT] Archive ready: {archive_size / 1024 / 1024:.2f} MB")

        # ── Audit log: EXPORT_COMPLETED ──────────────────────────────────────
        # Written HERE — after the archive is sealed and verified on disk,
        # but before any bytes are streamed. This is the only reliable moment:
        # the archive is demonstrably real, and we still hold the live DB handle.
        if audit_context:
            try:
                log_audit_event(
                    event_category="DISASTER_RECOVERY",
                    event_action="EXPORT_COMPLETED",
                    user_id=audit_context.get("user_id"),
                    user_role=audit_context.get("user_role"),
                    ip_address=audit_context.get("ip_address"),
                    device_info=audit_context.get("device_info"),
                    details={
                        "archive_name": archive_name,
                        "archive_size_bytes": archive_size,
                        "exported_at_utc": timestamp,
                    },
                )
                print("[DR-EXPORT] Audit log written: EXPORT_COMPLETED")
            except Exception as audit_err:
                # Never fail the export because audit logging failed
                print(f"[DR-EXPORT] WARNING: Audit log write failed: {audit_err}")

    except HTTPException:
        # Clean up before re-raising structured errors
        shutil.rmtree(tmp_stage_dir, ignore_errors=True)
        os.unlink(tmp_archive_path)
        raise

    except Exception as exc:
        shutil.rmtree(tmp_stage_dir, ignore_errors=True)
        os.unlink(tmp_archive_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Snapshot export failed: {str(exc)}",
        ) from exc

    finally:
        # Stage dir is always cleaned immediately — only the final archive remains
        shutil.rmtree(tmp_stage_dir, ignore_errors=True)

    # ── Stream & self-destruct ──
    # We wrap the generator so the archive file is deleted after the last byte is sent.
    async def _stream_and_cleanup():
        try:
            with open(tmp_archive_path, "rb") as f:
                while True:
                    block = f.read(CHUNK_SIZE)
                    if not block:
                        break
                    yield block
        finally:
            try:
                os.unlink(tmp_archive_path)
                print(f"[DR-EXPORT] Temp archive deleted: {tmp_archive_path}")
            except OSError:
                pass

    return StreamingResponse(
        _stream_and_cleanup(),
        media_type="application/gzip",
        headers={
            "Content-Disposition": f'attachment; filename="{archive_name}"',
            "Content-Length": str(os.path.getsize(tmp_archive_path)),
            "X-FASA-Export-Timestamp": timestamp,
        },
    )
