# backend/src/disaster_recovery/importer.py
"""
FASA Snapshot Importer — staged, verified restore
==================================================
Accepts a .tar.gz produced by the exporter and restores the three pillars
(SQLite registry, PDF files, Qdrant vector index) as ONE consistent dataset.

Principles
──────────
1. Nothing live is touched until the incoming backup has been fully checked:
   - archive structure + SHA-256 checksums (manifest),
   - SQLite file: integrity check, required tables, intact audit hash chain,
   - PDF files: every registered document's file exists and its SHA-256 equals
     the registry's file hash (file identity),
   - vector index: the snapshot is loaded into a separate STAGING collection
     (the live collection is not involved) and verified against the incoming
     registry: every approved / pending-review document has its chunks, the
     vector configuration matches, and a retrieval self-test passes.
2. The previous dataset is preserved (copies of the SQLite file and the PDF
   folder, plus a Qdrant snapshot of the live collection) and fingerprinted,
   BEFORE anything is replaced.
3. After the swap, the live dataset is verified against the incoming backup
   (document identities, revisions, file identities, chunk counts and chunk
   text fingerprints per document, retrieval self-test).
4. Any failure after the swap started restores ALL THREE pillars from the
   preserved copies and verifies them against the pre-restore fingerprint.
5. Queries stay blocked (maintenance lock) until the data is verified. If the
   previous data cannot be restored and verified, the lock STAYS ON (also
   across a restart) and an administrator must restore a valid backup.
6. A journal file records the current step. If the server stops in the middle
   of a restore, the next start finishes the recovery (rollback) before the
   system accepts requests.
7. Every restore writes an evidence file (checks, fingerprints, outcome) to
   data/dr_evidence/ and an audit record with the outcome.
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
from datetime import datetime, timezone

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
RETRIEVAL_SELF_TEST_POINTS = 5      # points used for the retrieval self-test
RECOVERY_WAIT_FOR_QDRANT_SECONDS = 90  # start-up recovery waits this long for the vector database

# Documents that must have chunks in the vector index (they were indexed successfully)
_STATUSES_WITH_CHUNKS = ("Active", "Inactive", "PendingReview")
# Registry rows whose PDF is not required (deletion started but not finished)
_STATUSES_WITHOUT_FILE = ("Deleting",)

LOCKED_AFTER_FAILED_ROLLBACK_REASON = (
    "A system restore failed and the previous data could not be restored and verified. "
    "Queries are blocked to protect data integrity. A FASA administrator must restore a valid backup "
    "(System Configuration > Disaster Recovery)."
)


def _data_root() -> str:
    return os.path.dirname(CFG.DB_PATH)


def _work_dir() -> str:
    """Persistent working folder of a restore (preserved copies + journal). Never exported."""
    return os.path.join(_data_root(), "dr_restore")


def _journal_path() -> str:
    return os.path.join(_work_dir(), "restore_journal.json")


def _evidence_dir() -> str:
    return os.path.join(_data_root(), "dr_evidence")


def _staging_collection() -> str:
    return f"{CFG.COLLECTION_NAME}__restore_staging"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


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


def _reject(detail: str, code: int = status.HTTP_422_UNPROCESSABLE_ENTITY):
    raise HTTPException(status_code=code, detail=detail)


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
    children = [
        c for c in os.listdir(extract_root)
        if os.path.isdir(os.path.join(extract_root, c))
    ]
    if len(children) != 1:
        _reject("Invalid archive structure: expected exactly one top-level directory.")

    bundle_dir = os.path.join(extract_root, children[0])

    # ── Manifest ──
    manifest_path = os.path.join(bundle_dir, "manifest.json")
    if not os.path.isfile(manifest_path):
        _reject("Archive is missing manifest.json — not a valid FASA export.")

    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest: dict = json.load(f)

    if manifest.get("fasa_export_version") != "1.0":
        _reject(f"Unsupported export version: '{manifest.get('fasa_export_version')}'. "
                "This FASA instance only supports version 1.0.")

    # ── SQLite ──
    sqlite_path = os.path.join(bundle_dir, "sqlite", "fasa_system.db")
    if not os.path.isfile(sqlite_path):
        _reject("Archive missing Pillar 1: sqlite/fasa_system.db")

    # ── Qdrant snapshot ──
    qdrant_dir = os.path.join(bundle_dir, "qdrant")
    if not os.path.isdir(qdrant_dir):
        _reject("Archive missing Pillar 2: qdrant/ directory")
    snapshot_files = [f for f in os.listdir(qdrant_dir) if f.endswith(".snapshot")]
    if not snapshot_files:
        _reject("Archive missing Pillar 2: no .snapshot file found in qdrant/ directory.")
    qdrant_snapshot_path = os.path.join(qdrant_dir, snapshot_files[0])

    # ── File state ──
    raw_sops_path = os.path.join(bundle_dir, "files", "raw_sops")
    if not os.path.isdir(raw_sops_path):
        _reject("Archive missing Pillar 3: files/raw_sops/ directory")

    # ── Checksum Verification ──
    expected_checksums = manifest.get("checksums", {})
    if expected_checksums:
        if _sha256_file(sqlite_path) != expected_checksums.get("sqlite_db", _sha256_file(sqlite_path)):
            _reject("Integrity check FAILED: SQLite database checksum mismatch. "
                    "The archive may be corrupted or tampered with.")
        if _sha256_file(qdrant_snapshot_path) != expected_checksums.get("qdrant_snapshot", _sha256_file(qdrant_snapshot_path)):
            _reject("Integrity check FAILED: Qdrant snapshot checksum mismatch. "
                    "The archive may be corrupted or tampered with.")

    print("[DR-IMPORT] Archive validation PASSED ✓")

    return {
        "bundle_dir": bundle_dir,
        "sqlite_path": sqlite_path,
        "qdrant_snapshot_path": qdrant_snapshot_path,
        "raw_sops_path": raw_sops_path,
        "manifest": manifest,
    }


# ---------------------------------------------------------------------------
# Dataset fingerprints (registry + files + vector index)
# ---------------------------------------------------------------------------

def _ro_uri(db_path: str) -> str:
    from pathlib import Path
    return Path(db_path).resolve().as_uri() + "?mode=ro"


def _read_registry(db_path: str) -> dict:
    """{sop_id: {original_filename, file_hash, doc_number, title, version, status}} (read-only)."""
    conn = sqlite3.connect(_ro_uri(db_path), uri=True, timeout=30)
    try:
        rows = conn.execute(
            "SELECT sop_id, original_filename, file_hash, doc_number, title, version, status FROM documents"
        ).fetchall()
    finally:
        conn.close()
    return {
        r[0]: {"original_filename": r[1], "file_hash": r[2], "doc_number": r[3],
               "title": r[4], "version": r[5], "status": r[6]}
        for r in rows
    }


def _check_incoming_sqlite(db_path: str) -> dict:
    """Integrity of the incoming SQLite file. Raises HTTPException(422) on any problem."""
    try:
        conn = sqlite3.connect(_ro_uri(db_path), uri=True, timeout=30)
        try:
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            conn.close()
    except sqlite3.DatabaseError as e:
        _reject(f"The backup's database cannot be read: {e}")
    if result != "ok":
        _reject(f"The backup's database failed the SQLite integrity check: {result}")
    missing = {"documents", "users", "audit_logs", "system_config"} - tables
    if missing:
        _reject(f"The backup's database is missing required tables: {', '.join(sorted(missing))}")

    from src.audit.verify_chain import verify_audit_chain
    chain = verify_audit_chain(db_path)
    if not chain["intact"]:
        _reject(f"The backup's audit trail hash chain is broken (first broken record #{chain['first_broken_id']}). "
                "The backup was not restored.")
    return {"integrity_check": result, "audit_chain_records": chain["total_records"],
            "audit_chain_last_record_id": chain["last_record_id"]}


def _file_fingerprint(registry: dict, files_dir: str) -> dict:
    """{sop_id: sha256 of <files_dir>/<sop_id>.pdf or None if missing} for every registry document."""
    out = {}
    for sop_id in sorted(registry):
        path = os.path.join(files_dir, f"{sop_id}.pdf")
        out[sop_id] = _sha256_file(path) if os.path.isfile(path) else None
    return out


def _check_file_identities(registry: dict, file_hashes: dict) -> list:
    """Problems: a registered PDF is missing or differs from the registry's file hash."""
    problems = []
    for sop_id, doc in registry.items():
        if doc["status"] in _STATUSES_WITHOUT_FILE:
            continue
        actual = file_hashes.get(sop_id)
        if actual is None:
            problems.append(f"PDF of document {sop_id} ({doc['original_filename']}) is missing")
        elif doc["file_hash"] and actual != doc["file_hash"]:
            problems.append(f"PDF of document {sop_id} ({doc['original_filename']}) does not match its registered SHA-256")
    return problems


def _qdrant_client():
    from qdrant_client import QdrantClient
    return QdrantClient(url=CFG.QDRANT_URL, timeout=CFG.QDRANT_TIMEOUT)


def _point_text(payload: dict) -> str:
    raw = payload.get("_node_content")
    if isinstance(raw, str):
        try:
            return json.loads(raw).get("text", "") or ""
        except Exception:
            return raw
    return str(payload.get("text", ""))


def _collection_exists(client, name: str) -> bool:
    try:
        return bool(client.collection_exists(name))
    except Exception:
        return False


def _vector_fingerprint(client, collection: str) -> dict:
    """
    Per document: number of chunks and a SHA-256 over the sorted (point id, chunk text hash) pairs,
    plus the payload statuses. Identical fingerprints = identical indexed content.
    Returns {"exists": False} if the collection does not exist.
    """
    if not _collection_exists(client, collection):
        return {"exists": False}
    per_doc = {}
    total = 0
    offset = None
    while True:
        points, offset = client.scroll(
            collection_name=collection, limit=256, offset=offset,
            with_payload=["sop_id", "status", "_node_content", "text"], with_vectors=False,
        )
        for p in points:
            total += 1
            payload = p.payload or {}
            sop_id = str(payload.get("sop_id") or "")
            d = per_doc.setdefault(sop_id, {"chunks": 0, "items": [], "statuses": set()})
            d["chunks"] += 1
            d["items"].append(f"{p.id}:{hashlib.sha256(_point_text(payload).encode('utf-8')).hexdigest()}")
            d["statuses"].add(str(payload.get("status")))
        if offset is None:
            break
    docs = {}
    for sop_id, d in sorted(per_doc.items()):
        docs[sop_id] = {
            "chunks": d["chunks"],
            "content_sha256": hashlib.sha256("\n".join(sorted(d["items"])).encode("utf-8")).hexdigest(),
            "statuses": sorted(d["statuses"]),
        }
    return {"exists": True, "total_points": total, "documents": docs}


def _vector_config_problems(client, collection: str) -> list:
    try:
        info = client.get_collection(collection)
    except Exception as e:
        return [f"Collection '{collection}' cannot be read: {e}"]
    problems = []
    vectors = info.config.params.vectors
    dense = vectors.get("text-dense") if isinstance(vectors, dict) else None
    if not dense:
        problems.append("Dense vector 'text-dense' is missing")
    elif dense.size != CFG.VECTOR_SIZE:
        problems.append(f"Dense vector size is {dense.size}, expected {CFG.VECTOR_SIZE}")
    sparse = info.config.params.sparse_vectors or {}
    if "text-sparse" not in sparse:
        problems.append("Sparse vector 'text-sparse' is missing")
    return problems


def _retrieval_self_test(client, collection: str) -> dict:
    """
    Retrieval check against a known baseline: a few stored chunks are searched with their own dense
    vector; each must come back as the top result (the index answers queries with the stored content).
    """
    points, _ = client.scroll(collection_name=collection, limit=RETRIEVAL_SELF_TEST_POINTS,
                              with_payload=False, with_vectors=["text-dense"])
    checked, failed = 0, []
    for p in points:
        vec = p.vector.get("text-dense") if isinstance(p.vector, dict) else p.vector
        if not vec:
            continue
        res = client.query_points(collection_name=collection, query=vec, using="text-dense",
                                  limit=5, with_payload=False)
        checked += 1
        hits = res.points or []
        # passes if the chunk itself is found, or the best hit is an identical chunk (same vector)
        if not hits or (p.id not in [h.id for h in hits] and hits[0].score < 0.9999):
            failed.append(str(p.id))
    return {"checked": checked, "failed": failed, "passed": not failed}


def _check_vectors_against_registry(vfp: dict, registry: dict) -> tuple:
    """(problems, warnings) of a vector fingerprint against the registry it must belong to."""
    problems, warnings = [], []
    if not vfp.get("exists"):
        return ["The vector collection does not exist"], warnings
    docs = vfp["documents"]
    for sop_id, doc in registry.items():
        if doc["status"] in _STATUSES_WITH_CHUNKS and docs.get(sop_id, {}).get("chunks", 0) == 0:
            problems.append(f"Document {sop_id} ({doc['original_filename']}, status {doc['status']}) has no chunks in the vector index")
        if doc["status"] == "Active" and sop_id in docs and docs[sop_id]["statuses"] != ["Active"]:
            warnings.append(f"Document {sop_id} is Active in the registry but its chunks have status {docs[sop_id]['statuses']}")
    orphans = sorted(set(docs) - set(registry))
    if orphans:
        warnings.append(f"Chunks without a registry entry (never retrievable): {orphans[:20]}")
    return problems, warnings


# ---------------------------------------------------------------------------
# Qdrant snapshot transfer
# ---------------------------------------------------------------------------

def _upload_snapshot(collection: str, snapshot_path: str) -> None:
    """
    Recovers `collection` from a snapshot file (creates or replaces it). Qdrant only replaces an
    existing collection after it has read the snapshot successfully.
    """
    base_url = CFG.QDRANT_URL.rstrip("/")
    timeout = max(120, int(CFG.QDRANT_TIMEOUT))
    size_mb = os.path.getsize(snapshot_path) / 1024 / 1024
    print(f"[DR-IMPORT] Uploading snapshot to '{collection}' ({size_mb:.2f} MB)...")
    with open(snapshot_path, "rb") as snapshot_file:
        resp = requests.post(
            f"{base_url}/collections/{collection}/snapshots/upload",
            params={"priority": "snapshot", "wait": "true"},
            files={"snapshot": (os.path.basename(snapshot_path), snapshot_file, "application/octet-stream")},
            timeout=timeout,
        )
    if resp.status_code not in (200, 201, 202):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Qdrant rejected the snapshot for '{collection}': HTTP {resp.status_code} — {resp.text[:300]}",
        )
    for attempt in range(QDRANT_RESTORE_MAX_POLLS):
        poll = requests.get(f"{base_url}/collections/{collection}", timeout=15)
        if poll.status_code == 200 and poll.json().get("result", {}).get("status") == "green":
            print(f"[DR-IMPORT] Collection '{collection}' is GREEN ✓")
            return
        time.sleep(QDRANT_RESTORE_POLL_INTERVAL)
    raise HTTPException(
        status_code=status.HTTP_504_GATEWAY_TIMEOUT,
        detail=f"Qdrant collection '{collection}' did not become 'green' within "
               f"{QDRANT_RESTORE_MAX_POLLS * QDRANT_RESTORE_POLL_INTERVAL}s.",
    )


def _download_live_snapshot(dest_dir: str) -> str:
    """Snapshot of the live collection, downloaded to dest_dir. Returns the file path."""
    base_url = CFG.QDRANT_URL.rstrip("/")
    collection = CFG.COLLECTION_NAME
    timeout = max(120, int(CFG.QDRANT_TIMEOUT))
    resp = requests.post(f"{base_url}/collections/{collection}/snapshots", params={"wait": "true"}, timeout=timeout)
    if resp.status_code != 200:
        raise RuntimeError(f"Snapshot of the live collection failed: HTTP {resp.status_code} — {resp.text[:300]}")
    name = resp.json()["result"]["name"]
    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.join(dest_dir, "previous_collection.snapshot")
    try:
        with requests.get(f"{base_url}/collections/{collection}/snapshots/{name}", stream=True, timeout=timeout) as dl:
            if dl.status_code != 200:
                raise RuntimeError(f"Download of the live collection snapshot failed: HTTP {dl.status_code}")
            with open(path, "wb") as f:
                for block in dl.iter_content(chunk_size=1024 * 1024):
                    f.write(block)
    finally:
        try:
            requests.delete(f"{base_url}/collections/{collection}/snapshots/{name}", timeout=30)
        except Exception:
            pass
    return path


def _qdrant_reachable(wait_seconds: int) -> bool:
    deadline = time.time() + wait_seconds
    while True:
        try:
            if requests.get(f"{CFG.QDRANT_URL.rstrip('/')}/collections", timeout=5).status_code == 200:
                return True
        except Exception:
            pass
        if time.time() >= deadline:
            return False
        time.sleep(3)


def _delete_collection(name: str) -> None:
    base_url = CFG.QDRANT_URL.rstrip("/")
    resp = requests.delete(f"{base_url}/collections/{name}", timeout=60)
    if resp.status_code not in (200, 404):
        raise RuntimeError(f"Qdrant collection '{name}' could not be deleted: HTTP {resp.status_code}")


# ---------------------------------------------------------------------------
# Journal (survives a restart)
# ---------------------------------------------------------------------------

def _write_journal(data: dict) -> None:
    os.makedirs(_work_dir(), exist_ok=True)
    data = {**data, "updated_utc": _utc_now()}
    tmp = _journal_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, _journal_path())


def _try_write_journal(data: dict) -> bool:
    try:
        _write_journal(data)
        return True
    except Exception as e:
        print(f"[DR-IMPORT] WARNING: restore journal could not be written: {e}")
        return False


def _read_journal():
    try:
        with open(_journal_path(), "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except Exception as e:
        print(f"[DR-IMPORT] Restore journal unreadable: {e}")
        return {"phase": "unreadable"}


def _remove_restore_files(journal: dict) -> None:
    """Removes this restore's preserved copies and the journal (copies of other restores are kept)."""
    rb_dir = (journal.get("rollback") or {}).get("dir")
    if rb_dir:
        shutil.rmtree(rb_dir, ignore_errors=True)
    try:
        os.remove(_journal_path())
    except FileNotFoundError:
        pass
    try:
        os.rmdir(_work_dir())  # only if empty
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------

class _Evidence:
    def __init__(self, archive_name: str):
        self.data = {
            "restore_id": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
            "archive_filename": archive_name,
            "started_utc": _utc_now(),
            "steps": [],
            "checks": [],
            "outcome": None,
        }

    def step(self, name: str, **info):
        print(f"[DR-IMPORT] Step: {name}")
        self.data["steps"].append({"step": name, "at_utc": _utc_now(), **info})

    def check(self, name: str, passed: bool, detail=None):
        self.data["checks"].append({"check": name, "passed": bool(passed), "detail": detail})
        print(f"[DR-IMPORT] Check {'PASSED' if passed else 'FAILED'}: {name}" + (f" — {detail}" if detail and not passed else ""))

    def finish(self, outcome: str, message: str) -> str:
        self.data["outcome"] = outcome
        self.data["message"] = message
        self.data["finished_utc"] = _utc_now()
        try:
            os.makedirs(_evidence_dir(), exist_ok=True)
            path = os.path.join(_evidence_dir(), f"restore_{self.data['restore_id']}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, default=str)
            return path
        except Exception as e:
            print(f"[DR-IMPORT] WARNING: evidence file could not be written: {e}")
            return ""

    def summary(self) -> dict:
        return {
            "restore_id": self.data["restore_id"],
            "outcome": self.data["outcome"],
            "checks_passed": sum(1 for c in self.data["checks"] if c["passed"]),
            "checks_failed": [c["check"] for c in self.data["checks"] if not c["passed"]],
        }


def _audit(audit_context, action: str, details: dict, justification=None):
    ctx = audit_context or {}
    try:
        log_audit_event(
            event_category="DISASTER_RECOVERY",
            event_action=action,
            user_id=ctx.get("user_id") or "SYSTEM",
            user_role=ctx.get("user_role"),
            ip_address=ctx.get("ip_address"),
            device_info=ctx.get("device_info"),
            justification=justification if justification is not None else ctx.get("justification"),
            details=details,
        )
    except Exception as e:
        print(f"[DR-IMPORT] WARNING: audit record {action} could not be written: {e}")


def _reset_audit_anchor():
    try:
        from src.audit.anchor import reset_anchor_from_db
        reset_anchor_from_db()
    except Exception as e:
        print(f"[DR-IMPORT] WARNING: audit completeness anchor could not be reset: {e}")


# ---------------------------------------------------------------------------
# Live data replacement + rollback
# ---------------------------------------------------------------------------

def _copy_sqlite(src: str, dst: str) -> None:
    """Consistent copy of a SQLite database (online backup API)."""
    src_conn = sqlite3.connect(src, check_same_thread=False)
    dst_conn = sqlite3.connect(dst)
    try:
        src_conn.backup(dst_conn, pages=100)
    finally:
        dst_conn.close()
        src_conn.close()


def _replace_sqlite(sqlite_src: str) -> None:
    """Atomically replaces the live SQLite file (copy to .incoming, then os.replace)."""
    incoming_path = CFG.DB_PATH + ".incoming"
    shutil.copy2(sqlite_src, incoming_path)
    os.replace(incoming_path, CFG.DB_PATH)
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            os.remove(CFG.DB_PATH + suffix)
        except FileNotFoundError:
            pass
    print("[DR-IMPORT] SQLite database replaced ✓")


def _replace_files(raw_sops_src: str) -> None:
    """Replaces the live PDF folder: the new copy is prepared first, then swapped in by renaming."""
    incoming = CFG.DATA_DIR + ".incoming"
    previous = CFG.DATA_DIR + ".previous"
    shutil.rmtree(incoming, ignore_errors=True)
    shutil.rmtree(previous, ignore_errors=True)
    shutil.copytree(raw_sops_src, incoming)
    if os.path.isdir(CFG.DATA_DIR):
        os.replace(CFG.DATA_DIR, previous)
    os.replace(incoming, CFG.DATA_DIR)
    shutil.rmtree(previous, ignore_errors=True)
    print(f"[DR-IMPORT] PDF folder replaced ({len(os.listdir(CFG.DATA_DIR))} items) ✓")


def _live_fingerprint(client) -> dict:
    registry = _read_registry(CFG.DB_PATH) if os.path.isfile(CFG.DB_PATH) else {}
    return {
        "registry": registry,
        "files": _file_fingerprint(registry, CFG.DATA_DIR),
        "vectors": _vector_fingerprint(client, CFG.COLLECTION_NAME),
    }


def _fingerprint_differences(expected: dict, actual: dict) -> list:
    diffs = []
    if expected["registry"] != actual["registry"]:
        e, a = expected["registry"], actual["registry"]
        changed = sorted(k for k in set(e) | set(a) if e.get(k) != a.get(k))
        diffs.append(f"Registry differs for documents {changed[:20]}")
    if expected["files"] != actual["files"]:
        e, a = expected["files"], actual["files"]
        changed = sorted(k for k in set(e) | set(a) if e.get(k) != a.get(k))
        diffs.append(f"PDF files differ for documents {changed[:20]}")
    ev, av = expected["vectors"], actual["vectors"]
    if ev.get("exists") != av.get("exists"):
        diffs.append(f"Vector collection exists: expected {ev.get('exists')}, found {av.get('exists')}")
    elif ev.get("exists"):
        if ev.get("total_points") != av.get("total_points"):
            diffs.append(f"Vector points: expected {ev.get('total_points')}, found {av.get('total_points')}")
        e, a = ev.get("documents", {}), av.get("documents", {})
        changed = sorted(k for k in set(e) | set(a)
                         if (e.get(k) or {}).get("content_sha256") != (a.get(k) or {}).get("content_sha256")
                         or (e.get(k) or {}).get("chunks") != (a.get(k) or {}).get("chunks"))
        if changed:
            diffs.append(f"Indexed chunks differ for documents {changed[:20]}")
    return diffs


def _rollback(journal: dict, evidence: _Evidence) -> bool:
    """
    Restores ALL THREE pillars from the preserved copies and verifies them against the pre-restore
    fingerprint. Returns True only if the previous data is back and verified.
    """
    evidence.step("rollback_started")
    _try_write_journal({**journal, "phase": "rolling_back"})
    rb = journal["rollback"]
    errors = []

    # Vector index
    try:
        if rb.get("qdrant_snapshot"):
            _upload_snapshot(CFG.COLLECTION_NAME, rb["qdrant_snapshot"])
        else:
            _delete_collection(CFG.COLLECTION_NAME)  # there was no collection before the restore
    except Exception as e:
        errors.append(f"vector index: {getattr(e, 'detail', e)}")

    # PDF folder
    try:
        _replace_files(rb["raw_sops"])
    except Exception as e:
        errors.append(f"PDF folder: {e}")

    # Registry
    try:
        if rb.get("sqlite"):
            _replace_sqlite(rb["sqlite"])
        elif os.path.isfile(CFG.DB_PATH):
            os.remove(CFG.DB_PATH)  # there was no database before the restore
    except Exception as e:
        errors.append(f"database: {e}")

    for err in errors:
        evidence.check(f"rollback: {err.split(':')[0]} restored", False, err)

    try:
        client = _qdrant_client()
        try:
            actual = _live_fingerprint(client)
        finally:
            client.close()
        diffs = _fingerprint_differences(journal["baseline"], actual)
    except Exception as e:
        diffs = [f"previous data could not be read back: {e}"]
    evidence.check("rollback: previous registry, PDFs and vector index match the pre-restore fingerprint",
                   not diffs and not errors, diffs or None)
    ok = not diffs and not errors
    evidence.step("rollback_finished", verified=ok)
    return ok


def _fingerprint_for_journal(fp: dict) -> dict:
    return json.loads(json.dumps(fp, default=list))


# ---------------------------------------------------------------------------
# The restore itself (runs in a worker thread; the event loop keeps answering 503)
# ---------------------------------------------------------------------------

def _prepare_restore(paths: dict, archive_name: str, evidence: _Evidence, audit_context, rb_dir: str):
    """Steps A and B. Only reads the live data. Returns (expected, staged_vectors, incoming_registry, journal)."""
    # ---- A. CHECK THE INCOMING DATASET (nothing live is touched) ----
    evidence.step("check_incoming_database")
    db_info = _check_incoming_sqlite(paths["sqlite_path"])
    evidence.check("incoming database: integrity check, required tables, intact audit chain", True, db_info)
    incoming_registry = _read_registry(paths["sqlite_path"])

    evidence.step("check_incoming_files")
    incoming_files = _file_fingerprint(incoming_registry, paths["raw_sops_path"])
    file_problems = _check_file_identities(incoming_registry, incoming_files)
    evidence.check("incoming PDFs: present and identical (SHA-256) to the registry", not file_problems, file_problems or None)
    if file_problems:
        _reject("The backup is inconsistent, nothing was changed: " + "; ".join(file_problems[:5]))

    staging = _staging_collection()
    client = _qdrant_client()
    try:
        evidence.step("stage_vector_index", collection=staging)
        if _collection_exists(client, staging):
            _delete_collection(staging)
        try:
            _upload_snapshot(staging, paths["qdrant_snapshot_path"])
        except HTTPException as e:
            evidence.check("incoming vector snapshot accepted by Qdrant (staging)", False, str(e.detail))
            _reject("Qdrant rejected the backup's vector snapshot. Nothing was changed. " + str(e.detail), e.status_code)
        evidence.check("incoming vector snapshot accepted by Qdrant (staging)", True)

        config_problems = _vector_config_problems(client, staging)
        evidence.check("staged vector index: vector configuration", not config_problems, config_problems or None)
        staged_vectors = _vector_fingerprint(client, staging)
        v_problems, v_warnings = _check_vectors_against_registry(staged_vectors, incoming_registry)
        evidence.check("staged vector index: every approved/pending document has its chunks", not v_problems, v_problems or None)
        if v_warnings:
            evidence.data.setdefault("warnings", []).extend(v_warnings)
        self_test = _retrieval_self_test(client, staging) if staged_vectors.get("total_points") else {"checked": 0, "failed": [], "passed": True}
        evidence.check("staged vector index: retrieval self-test", self_test["passed"], self_test)
        if config_problems or v_problems or not self_test["passed"]:
            problems = config_problems + v_problems
            if not self_test["passed"]:
                problems.append(f"retrieval self-test failed for points {self_test['failed']}")
            _reject("The backup is inconsistent, nothing was changed: " + "; ".join(problems[:5]))

        expected = {"registry": incoming_registry, "files": incoming_files, "vectors": staged_vectors}
        evidence.data["incoming_dataset"] = {
            "documents": len(incoming_registry),
            "vector_points": staged_vectors.get("total_points"),
            "registry": incoming_registry,
            "files_sha256": incoming_files,
            "vectors_per_document": staged_vectors.get("documents"),
        }

        # ---- B. PRESERVE + FINGERPRINT THE CURRENT DATASET ----
        evidence.step("preserve_current_dataset")
        shutil.rmtree(rb_dir, ignore_errors=True)
        os.makedirs(rb_dir, exist_ok=True)
        baseline = _live_fingerprint(client)
        rollback = {"dir": rb_dir, "sqlite": None, "raw_sops": os.path.join(rb_dir, "raw_sops"), "qdrant_snapshot": None}
        if os.path.isfile(CFG.DB_PATH):
            rollback["sqlite"] = os.path.join(rb_dir, "fasa_system.db")
            _copy_sqlite(CFG.DB_PATH, rollback["sqlite"])
        if os.path.isdir(CFG.DATA_DIR):
            shutil.copytree(CFG.DATA_DIR, rollback["raw_sops"])
        else:
            os.makedirs(rollback["raw_sops"], exist_ok=True)
        if baseline["vectors"].get("exists"):
            rollback["qdrant_snapshot"] = _download_live_snapshot(rb_dir)
        evidence.data["previous_dataset"] = {
            "documents": len(baseline["registry"]),
            "vector_points": baseline["vectors"].get("total_points"),
        }
        journal = {
            "phase": "preserved",
            "archive_filename": archive_name,
            "restore_id": evidence.data["restore_id"],
            "rollback": rollback,
            "baseline": _fingerprint_for_journal(baseline),
            "audit_context": {k: v for k, v in (audit_context or {}).items() if k != "justification"},
        }
        _write_journal(journal)
        evidence.check("current dataset preserved (database copy, PDF copy, vector snapshot)", True)
    finally:
        client.close()
    return expected, staged_vectors, incoming_registry, journal


def _run_restore(paths: dict, archive_name: str, archive_sha256: str, evidence: _Evidence, audit_context,
                 was_locked: bool = False) -> dict:
    manifest = paths["manifest"]
    evidence.data["archive_sha256"] = archive_sha256
    evidence.data["manifest"] = manifest
    rb_dir = os.path.join(_work_dir(), f"previous_{evidence.data['restore_id']}")
    try:
        expected, staged_vectors, incoming_registry, journal = _prepare_restore(paths, archive_name, evidence, audit_context, rb_dir)
    except HTTPException:
        _cleanup_staging()
        shutil.rmtree(rb_dir, ignore_errors=True)
        raise
    except Exception as e:
        # e.g. Qdrant unreachable: the live data was not changed
        _cleanup_staging()
        shutil.rmtree(rb_dir, ignore_errors=True)
        evidence.check("restore preparation", False, str(e))
        _reject(f"The restore could not be prepared ({e}). Nothing was changed.", status.HTTP_500_INTERNAL_SERVER_ERROR)
    # A system that was locked before (previous data not verified) stays locked unless THIS restore succeeds,
    # also across a restart.
    journal["baseline_locked"] = bool(was_locked)

    # ---- C. SWAP + VERIFY (any failure: rollback of all three pillars) ----
    try:
        _write_journal({**journal, "phase": "swapping"})
        evidence.step("replace_vector_index")
        _upload_snapshot(CFG.COLLECTION_NAME, paths["qdrant_snapshot_path"])
        evidence.step("replace_pdf_files")
        _replace_files(paths["raw_sops_path"])
        evidence.step("replace_database")
        _replace_sqlite(paths["sqlite_path"])
        _write_journal({**journal, "phase": "verifying"})

        evidence.step("verify_restored_dataset")
        client = _qdrant_client()
        try:
            actual = _live_fingerprint(client)
            diffs = _fingerprint_differences(_fingerprint_for_journal(expected), _fingerprint_for_journal(actual))
            self_test = _retrieval_self_test(client, CFG.COLLECTION_NAME) if actual["vectors"].get("total_points") else {"checked": 0, "failed": [], "passed": True}
        finally:
            client.close()
        evidence.check("restored dataset: document identities, revisions, file identities and indexed chunks match the backup",
                       not diffs, diffs or None)
        evidence.check("restored dataset: retrieval self-test", self_test["passed"], self_test)
        if diffs or not self_test["passed"]:
            raise RuntimeError("Verification of the restored data failed: " + "; ".join(diffs or ["retrieval self-test failed"]))
        # From here on the restored data is verified: a stop now keeps it (no rollback at the next start).
        _write_journal({**journal, "phase": "verified"})
    except BaseException as exc:
        reason = str(getattr(exc, "detail", exc))
        evidence.data["failure_reason"] = reason
        restored = _rollback(journal, evidence)
        _cleanup_staging()
        return _finish_failure(restored, reason, evidence, audit_context, archive_name, journal)

    # ---- D. SUCCESS ----
    _cleanup_staging()
    _reset_audit_anchor()
    message = "System restore completed. The restored database, PDFs and vector index were verified against the backup."
    evidence.step("finished")
    evidence_path = evidence.finish("restored_and_verified", message)
    _audit(audit_context, "IMPORT_COMPLETED", {
        "archive_filename": archive_name,
        "archive_sha256": archive_sha256,
        "restored_from_utc": manifest.get("exported_at_utc", "unknown"),
        "collection_name": manifest.get("collection_name"),
        "source_archive_version": manifest.get("fasa_export_version"),
        "documents": len(incoming_registry),
        "vector_points": staged_vectors.get("total_points"),
        "verification": evidence.summary(),
        "evidence_file": os.path.basename(evidence_path) if evidence_path else None,
    })
    _remove_restore_files(journal)
    return {
        "status": "success",
        "message": message,
        "restored_from": manifest.get("exported_at_utc", "unknown"),
        "collection_name": manifest.get("collection_name", CFG.COLLECTION_NAME),
        "verification": evidence.summary(),
        "evidence_file": os.path.basename(evidence_path) if evidence_path else None,
    }


def _cleanup_staging():
    try:
        _delete_collection(_staging_collection())
    except Exception as e:
        print(f"[DR-IMPORT] WARNING: staging collection not removed: {e}")


def _finish_failure(restored: bool, reason: str, evidence: _Evidence, audit_context, archive_name: str, journal: dict) -> dict:
    """Records the outcome of a failed restore after the rollback. Returns the error payload (never raises)."""
    if restored:
        _reset_audit_anchor()
        message = ("The restore failed and was rolled back. The previous database, PDFs and vector index "
                   f"were restored and verified. Reason: {reason}")
        if journal.get("baseline_locked"):
            message += " The system stays locked because it was locked before this restore; restore a valid backup."
        outcome = "failed_rolled_back_verified"
    else:
        message = ("The restore failed and the previous data could not be restored and verified. "
                   f"The system stays locked. Reason: {reason}")
        outcome = "failed_rollback_not_verified_locked"
    evidence.step("finished")
    evidence_path = evidence.finish(outcome, message)
    _audit(audit_context, "IMPORT_FAILED", {
        "archive_filename": archive_name,
        "failure_reason": reason,
        "rollback_attempted": True,
        "rollback_verified": restored,
        "system_locked": not restored,
        "verification": evidence.summary(),
        "evidence_file": os.path.basename(evidence_path) if evidence_path else None,
    })
    if restored and not journal.get("baseline_locked"):
        _remove_restore_files(journal)
    else:
        _try_write_journal({**journal, "phase": "failed_locked", "failure_reason": reason})
    return {"restored": restored, "message": message, "verification": evidence.summary(),
            "evidence_file": os.path.basename(evidence_path) if evidence_path else None}


def _ingestion_running() -> bool:
    try:
        with open(os.path.join(CFG.DATA_DIR, "ingest_status.json"), "r") as f:
            return json.load(f).get("state") == "running"
    except Exception:
        return False


def _reload_engine(rag_engine_ref):
    if rag_engine_ref is None:
        return
    try:
        from src.rag import FASAEngine
        rag_engine_ref["engine"] = FASAEngine()
        print("[DR-IMPORT] AI Engine reconnected to the verified data.")
    except Exception as engine_err:
        rag_engine_ref["engine"] = None
        print(f"[DR-IMPORT] WARNING: Could not auto-restart engine: {engine_err}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def import_snapshot(
    file: UploadFile,
    rag_engine_ref: dict,
    audit_context: dict | None = None,
) -> dict:
    """
    Accept a FASA .tar.gz backup and restore the full system state (staged and verified).

    Raises
    ------
    HTTPException 409  — Another restore or an ingestion is in progress.
    HTTPException 415  — Not a .tar.gz file.
    HTTPException 422  — The backup failed validation; nothing was changed.
    HTTPException 502  — Qdrant rejected the backup's snapshot; nothing was changed.
    HTTPException 500  — The restore failed after the swap started; all three pillars were rolled
                         back and verified (or, if that was impossible, the system stays locked).
    """
    if system_lock.locked():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="A restore operation is already in progress. Please wait for it to complete.")
    if not file.filename.endswith(".tar.gz"):
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                            detail="Invalid file type. Only .tar.gz archives produced by FASA export are accepted.")
    if _ingestion_running():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="An ingestion is running. Wait until it has finished before restoring a backup.")

    tmp_upload_fd, tmp_upload_path = tempfile.mkstemp(suffix=".tar.gz", prefix="fasa_import_")
    os.close(tmp_upload_fd)
    tmp_extract_dir = tempfile.mkdtemp(prefix="fasa_extract_")
    evidence = _Evidence(file.filename)

    try:
        # ── Step 1: Stream the uploaded file to disk (never fully in RAM) ──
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

        async with system_lock:
            previous_lock = dict(system_lock_state)
            was_locked = bool(previous_lock.get("locked"))
            system_lock_state["locked"] = True
            system_lock_state["reason"] = ("System restore in progress. All requests are temporarily suspended. "
                                           "This usually takes 1–5 minutes.")
            print("[DR-IMPORT] System LOCKED — maintenance mode active.")
            previous_engine = rag_engine_ref.get("engine") if rag_engine_ref is not None else None
            if rag_engine_ref is not None:
                rag_engine_ref["engine"] = None
            # FAIL-SAFE: the outcome starts as "unknown" and the system stays locked unless the
            # outcome is known to leave verified data (or unchanged data).
            outcome = {"state": "unknown"}
            try:
                def _validate_and_restore():
                    # re-checked under the lock: no ingestion may write during a restore
                    if _ingestion_running():
                        _reject("An ingestion is running. Wait until it has finished before restoring a backup.",
                                status.HTTP_409_CONFLICT)
                    try:
                        if not tarfile.is_tarfile(tmp_upload_path):
                            _reject("Uploaded file is not a valid tar archive.")
                        archive_sha256 = _sha256_file(tmp_upload_path)
                        with tarfile.open(tmp_upload_path, "r:gz") as tar:
                            members = [m for m in tar.getmembers()
                                       if not os.path.isabs(m.name) and ".." not in m.name and ":" not in m.name
                                       and not m.issym() and not m.islnk()]
                            try:
                                tar.extractall(path=tmp_extract_dir, members=members, filter="data")
                            except TypeError:  # Python without extraction filters
                                tar.extractall(path=tmp_extract_dir, members=members)
                        evidence.step("archive_extracted")
                        paths = _validate_extracted_archive(tmp_extract_dir)
                    except HTTPException:
                        raise
                    except Exception as e:  # e.g. damaged gzip, unreadable manifest
                        _reject(f"The backup archive cannot be read: {e}")
                    evidence.check("archive structure and manifest checksums", True)
                    return _run_restore(paths, file.filename, archive_sha256, evidence, audit_context, was_locked)

                try:
                    result = await asyncio.to_thread(_validate_and_restore)
                except HTTPException as rejected:
                    # Rejected BEFORE any live data was changed.
                    outcome["state"] = "unchanged"
                    await asyncio.to_thread(_cleanup_staging)
                    message = f"The backup was not restored and nothing was changed. {rejected.detail}"
                    evidence.data["failure_reason"] = str(rejected.detail)
                    evidence_path = evidence.finish("rejected_no_changes", message)
                    _audit(audit_context, "IMPORT_FAILED", {
                        "archive_filename": file.filename,
                        "failure_reason": str(rejected.detail),
                        "rollback_attempted": False,
                        "live_data_changed": False,
                        "verification": evidence.summary(),
                        "evidence_file": os.path.basename(evidence_path) if evidence_path else None,
                    })
                    raise HTTPException(status_code=rejected.status_code, detail=message)
                except Exception as unexpected:
                    # e.g. an error inside the rollback itself: the data cannot be trusted -> stays locked
                    message = ("The restore failed with an unexpected error and the data could not be verified. "
                               f"The system stays locked; restore a valid backup. Reason: {unexpected}")
                    evidence.data["failure_reason"] = str(unexpected)
                    evidence_path = evidence.finish("failed_unexpected_error_locked", message)
                    _audit(audit_context, "IMPORT_FAILED", {
                        "archive_filename": file.filename,
                        "failure_reason": str(unexpected),
                        "system_locked": True,
                        "verification": evidence.summary(),
                        "evidence_file": os.path.basename(evidence_path) if evidence_path else None,
                    })
                    raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=message)

                if result.get("status") == "success":
                    outcome["state"] = "restored"
                    return result
                outcome["state"] = "rolled_back" if result["restored"] else "unknown"
                raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=result["message"])
            finally:
                state = outcome["state"]
                # Previous data restored and verified is only "good" if it was good before the restore.
                if state == "restored" or (state in ("unchanged", "rolled_back") and not was_locked):
                    if state == "unchanged" and rag_engine_ref is not None:
                        rag_engine_ref["engine"] = previous_engine
                    elif rag_engine_ref is not None:
                        await asyncio.to_thread(_reload_engine, rag_engine_ref)
                    system_lock_state["locked"] = False
                    system_lock_state["reason"] = None
                    print("[DR-IMPORT] System UNLOCKED — normal operation resumed.")
                elif state in ("unchanged", "rolled_back") and was_locked:
                    system_lock_state.update(previous_lock)
                    print("[DR-IMPORT] System stays locked (it was locked before this restore).")
                else:
                    system_lock_state["locked"] = True
                    system_lock_state["reason"] = LOCKED_AFTER_FAILED_ROLLBACK_REASON
                    print("[DR-IMPORT] System STAYS LOCKED — the data could not be verified.")
    finally:
        try:
            os.unlink(tmp_upload_path)
        except OSError:
            pass
        shutil.rmtree(tmp_extract_dir, ignore_errors=True)
        print("[DR-IMPORT] Temporary files cleaned up.")


# ---------------------------------------------------------------------------
# Startup recovery (interrupted restore)
# ---------------------------------------------------------------------------

def recover_interrupted_restore() -> None:
    """
    Called at server start BEFORE the database is opened. If a restore journal exists, the previous
    run stopped in the middle of a restore:
      - stopped before the current data was preserved: nothing live was changed -> clean up;
      - stopped after that: all three pillars are rolled back from the preserved copies and verified;
      - previous data could not be verified (now or before): the system stays LOCKED.
    """
    journal = _read_journal()
    if journal is None:
        # leftovers of a restore that never reached the journal
        try:
            _delete_collection(_staging_collection())
        except Exception:
            pass
        return

    phase = journal.get("phase")
    print(f"[DR-RECOVERY] Interrupted restore detected (phase: {phase}).")
    evidence = _Evidence(journal.get("archive_filename", "unknown"))
    evidence.data["recovery_of_restore_id"] = journal.get("restore_id")
    evidence.step("startup_recovery", interrupted_phase=phase)
    audit_ctx = {**(journal.get("audit_context") or {}), "user_id": "SYSTEM"}

    if phase == "failed_locked" or phase == "unreadable" or not journal.get("rollback") or not journal.get("baseline"):
        system_lock_state["locked"] = True
        system_lock_state["reason"] = LOCKED_AFTER_FAILED_ROLLBACK_REASON
        evidence.finish("locked_previous_data_not_verified",
                        "System locked at startup: a previous restore failed and its data could not be verified.")
        print("[DR-RECOVERY] System LOCKED (previous restore could not be verified).")
        return

    if phase == "preserved":
        # The live data was never touched: only the leftovers are removed.
        _cleanup_staging()
        _remove_restore_files(journal)
        message = "A restore was interrupted before any live data was changed. Nothing was changed."
        evidence.finish("interrupted_no_changes", message)
        _audit(audit_ctx, "IMPORT_INTERRUPTED", {"interrupted_phase": phase, "live_data_changed": False,
                                                 "restore_id": journal.get("restore_id")},
               justification="Automatic recovery at server start")
        print(f"[DR-RECOVERY] {message}")
        return

    if phase == "verified":
        # The restored data had been verified when the server stopped: it is kept.
        _cleanup_staging()
        _reset_audit_anchor()
        message = "A restore was interrupted after the restored data had been verified. The restored data is kept."
        evidence.finish("interrupted_after_verification_restored_data_kept", message)
        _audit(audit_ctx, "IMPORT_INTERRUPTED", {"interrupted_phase": phase, "restored_data_verified": True,
                                                 "restore_id": journal.get("restore_id")},
               justification="Automatic recovery at server start")
        _remove_restore_files(journal)
        print(f"[DR-RECOVERY] {message}")
        return

    # The vector database may start after the backend (e.g. Docker starting in parallel): wait for it.
    # If it stays unreachable, the system is locked and the journal is kept, so the next start retries.
    if not _qdrant_reachable(RECOVERY_WAIT_FOR_QDRANT_SECONDS):
        system_lock_state["locked"] = True
        system_lock_state["reason"] = ("A system restore was interrupted. The previous data will be restored at the next "
                                       "start once the vector database is reachable. Queries are blocked until then.")
        evidence.finish("interrupted_waiting_for_vector_database",
                        "Recovery postponed: the vector database is not reachable. The journal is kept for the next start.")
        print("[DR-RECOVERY] Vector database not reachable: recovery postponed, system LOCKED.")
        return

    restored = _rollback(journal, evidence)
    _cleanup_staging()
    if restored and journal.get("baseline_locked"):
        _reset_audit_anchor()
        system_lock_state["locked"] = True
        system_lock_state["reason"] = LOCKED_AFTER_FAILED_ROLLBACK_REASON
        evidence.finish("interrupted_rolled_back_system_was_locked",
                        "A restore was interrupted; the data before it was restored, but the system was locked before "
                        "that restore, so it stays locked.")
        _try_write_journal({**journal, "phase": "failed_locked"})
        _audit(audit_ctx, "IMPORT_INTERRUPTED", {"interrupted_phase": phase, "rollback_verified": True,
                                                 "system_locked": True, "restore_id": journal.get("restore_id")},
               justification="Automatic recovery at server start")
        print("[DR-RECOVERY] System stays LOCKED (it was locked before the interrupted restore).")
    elif restored:
        _reset_audit_anchor()
        message = "A restore was interrupted. The previous database, PDFs and vector index were restored and verified."
        evidence.finish("interrupted_rolled_back_verified", message)
        _audit(audit_ctx, "IMPORT_INTERRUPTED", {"interrupted_phase": phase, "rollback_verified": True,
                                                 "restore_id": journal.get("restore_id"),
                                                 "verification": evidence.summary()},
               justification="Automatic recovery at server start")
        _remove_restore_files(journal)
        print(f"[DR-RECOVERY] {message}")
    else:
        system_lock_state["locked"] = True
        system_lock_state["reason"] = LOCKED_AFTER_FAILED_ROLLBACK_REASON
        evidence.finish("interrupted_rollback_not_verified_locked",
                        "A restore was interrupted and the previous data could not be verified. System locked.")
        _try_write_journal({**journal, "phase": "failed_locked"})
        _audit(audit_ctx, "IMPORT_INTERRUPTED", {"interrupted_phase": phase, "rollback_verified": False,
                                                 "system_locked": True, "restore_id": journal.get("restore_id")},
               justification="Automatic recovery at server start")
        print("[DR-RECOVERY] System LOCKED (previous data could not be verified).")
