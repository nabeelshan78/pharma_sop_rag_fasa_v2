import json
import os
import traceback
import hashlib
from src.config import CFG
from src.ingestion.pipeline import run_ingestion_pipeline
from src.audit.logger import log_audit_event
from src.auth.database import get_config, get_all_documents

STATUS_FILE = os.path.join(CFG.DATA_DIR, "ingest_status.json")

def write_status(state: str, message: str, progress: int = 0, ingested_sops: list = None):
    """Helper to write status to disk safely."""
    data = {
        "state": state,      # "running", "completed", "failed", "idle"
        "message": message,
        "progress": progress
    }
    if ingested_sops is not None:
        data["ingested_sops"] = ingested_sops
        
    try:
        with open(STATUS_FILE, "w") as f:
            json.dump(data, f)
    except Exception as e:
        print(f"Failed to write status file: {e}")

def ingestion_worker_wrapper(data_dir: str, incremental: bool, rag_engine_instance=None, audit_context: dict = None):
    """
    Wraps the actual pipeline to track success/failure and log audits.
    """
    print(f"🚀 Worker started. Incremental: {incremental}")
    
    # 1. Start
    write_status("running", "Initializing Pipeline...", 10)
    
    if audit_context:
        try:
            log_audit_event(
                event_category="INGESTION",
                event_action="INGESTION_STARTED",
                user_id=audit_context.get("user_id"),
                user_role=audit_context.get("user_role"),
                ip_address=audit_context.get("ip_address"),
                device_info=audit_context.get("device_info"),
                justification=audit_context.get("justification")
            )
        except Exception as e:
            print(f"Audit log start failed: {e}")

    # Compute hashes of ONLY the newly pending PDF files (from DB)
    file_hashes = {}
    try:
        all_docs = get_all_documents()
        if incremental:
            files_to_process = [f"{doc[0]}.pdf" for doc in all_docs if doc[5] == "Pending"]
        else:
            files_to_process = [f"{doc[0]}.pdf" for doc in all_docs if doc[5] != "Deleting"]
        
        for f in files_to_process:
            filepath = os.path.join(data_dir, f)
            if os.path.exists(filepath):
                with open(filepath, "rb") as file_to_hash:
                    file_hashes[f] = hashlib.sha256(file_to_hash.read()).hexdigest()
    except Exception as e:
        print(f"Failed to compute file hashes: {e}")
    try:
        # 2. Run the Heavy Logic
        run_ingestion_pipeline(data_dir, incremental, rag_engine_instance, audit_context)

        # Extract additional engine details for the audit log
        # 1. Get the LLM (Chat Model) from the database
        llm_name = get_config("active_model") or CFG.DEFAULT_LLM_MODEL
        # 2. Get the Embedding Model from your config file
        embed_name = CFG.EMBED_MODEL_NAME 
        
        # 3. Fetch freshly updated documents from the database to get latest titles/versions
        updated_docs = get_all_documents()
        ingested_documents = []
        for doc in updated_docs:
            f_name = f"{doc[0]}.pdf"
            if f_name in files_to_process:
                ingested_documents.append({
                    "sop_id": doc[0],
                    "original_filename": doc[1],
                    "document_number": doc[2],
                    "document_title": doc[3],
                    "version_number": doc[4],
                    "sha256_hash": file_hashes.get(f_name)
                })
            
        details = {
            "llm_version_active": llm_name,
            "embedding_model_used": embed_name,
            "collection_name": CFG.COLLECTION_NAME,
            "file_hashes": file_hashes,
            "ingested_documents": ingested_documents
        }
        
        if audit_context:
            try:
                log_audit_event(
                    event_category="INGESTION",
                    event_action="INGESTION_COMPLETED",
                    user_id=audit_context.get("user_id"),
                    user_role=audit_context.get("user_role"),
                    ip_address=audit_context.get("ip_address"),
                    device_info=audit_context.get("device_info"),
                    details=details
                )
            except Exception as e:
                print(f"Audit log completion failed: {e}")
        
        # 3. Success
        write_status("completed", "Ingestion Finished Successfully", 100, ingested_documents)
        print("✅ Worker finished successfully.")
        
    except Exception as e:
        # 4. Failure
        error_msg = str(e)
        print(f"❌ Worker Failed: {error_msg}")
        traceback.print_exc()
        
        if audit_context:
            try:
                log_audit_event(
                    event_category="INGESTION",
                    event_action="INGESTION_FAILED",
                    user_id=audit_context.get("user_id"),
                    user_role=audit_context.get("user_role"),
                    ip_address=audit_context.get("ip_address"),
                    device_info=audit_context.get("device_info"),
                    details={"error": error_msg, "file_hashes": file_hashes}
                )
            except Exception as audit_e:
                print(f"Audit log failure reporting failed: {audit_e}")
                
        write_status("failed", f"Error: {error_msg}", 0)