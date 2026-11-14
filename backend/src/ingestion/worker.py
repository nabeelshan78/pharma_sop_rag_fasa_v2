import sys
import os
import json
import time

# Add project root to system path so we can import src modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from src.ingestion import IngestionPipeline
from src.indexing import IndexingPipeline
from src.indexing.vector_db import QdrantManager
from src.config import CFG
from src.auth.database import get_all_documents, get_document_by_sop_id, update_document_metadata, change_document_status

# Status file to communicate with the UI
STATUS_FILE = os.path.join(CFG.DATA_DIR, "ingest_status.json")

def update_status(state, progress=0, message="", total=0, current=0):
    """Writes status to a JSON file."""
    data = {
        "state": state,      # 'running', 'completed', 'failed'
        "progress": progress,
        "message": message,
        "total": total,
        "current": current,
        "timestamp": time.time()
    }
    with open(STATUS_FILE, "w") as f:
        json.dump(data, f)

def main(incremental=True, shared_engine=None):
    try:
        update_status("running", 0, "Initializing Pipelines...", 0, 0)
        
        # 1. SETUP PIPELINES
        ingest_pipe = IngestionPipeline()
        
        if shared_engine:
            print(">>> WORKER: Reusing shared RAG Engine!")
            index_pipe = IndexingPipeline(rag_engine=shared_engine)
            db_manager = shared_engine.db_manager
        else:
            print(">>> WORKER: No engine provided. Initializing new one...")
            db_manager = QdrantManager()
            index_pipe = IndexingPipeline()

        # 2. DISASTER RECOVERY (Wipe)
        if not incremental:
            update_status("running", 0, "⚠️ Wiping Database...", 0, 0)
            try:
                db_manager.client.delete_collection(CFG.COLLECTION_NAME)
                db_manager.ensure_collection_exists()
                # Reset all documents to Pending in SQLite
                docs = get_all_documents()
                for doc in docs:
                    change_document_status(doc[0], "Pending")
            except Exception as e:
                print(f"Wipe error: {e}")
            time.sleep(1)

        # 3. Determine Scope from SQLite Database
        all_docs = get_all_documents()
        if incremental:
            # doc tuple: (sop_id, original_filename, doc_number, title, version, status, ingested_at, file_hash)
            files_to_process = [f"{doc[0]}.pdf" for doc in all_docs if doc[5] == "Pending"]
        else:
            files_to_process = [f"{doc[0]}.pdf" for doc in all_docs]

        total_files = len(files_to_process)
        
        if total_files == 0:
            update_status("completed", 100, "System is up to date.", 0, 0)
            return

        # 4. Processing Loop
        for i, filename in enumerate(files_to_process):
            percent = int((i / total_files) * 100)
            sop_id = filename.replace(".pdf", "")
            doc_info = get_document_by_sop_id(sop_id)
            display_name = doc_info[1] if doc_info else filename
            update_status("running", percent, f"Processing ({i+1}/{total_files}): {display_name}...", total_files, i + 1)
            
            file_path = os.path.join(CFG.DATA_DIR, filename)
            try:
                nodes = ingest_pipe.run(file_path)
                if nodes:
                    original_filename = doc_info[1] if doc_info else filename
                    for node in nodes:
                        node.metadata["sop_id"] = sop_id
                        node.metadata["original_filename"] = original_filename
                        node.metadata["file_name"] = filename
                    
                    index_pipe.run(nodes)
                    
                    extracted_doc_num = nodes[0].metadata.get("document_number", "Unknown Doc")
                    extracted_version = nodes[0].metadata.get("version_number", "v1.0")
                    extracted_title = nodes[0].metadata.get("sop_title", "Unknown Title")
                    # Approval gate: never activate on ingestion; activation only via signed metadata approval
                    update_document_metadata(sop_id, extracted_doc_num, extracted_title, extracted_version, "PendingReview")
                    
            except Exception as e:
                print(f"Failed {filename}: {e}")
                change_document_status(sop_id, "Failed")
        
        update_status("completed", 100, f"Ingestion Complete! Processed {total_files} files.", total_files, total_files)

    except Exception as e:
        update_status("failed", 0, f"Critical Error: {str(e)}", 0, 0)


if __name__ == "__main__":
    is_incremental = "--full" not in sys.argv
    main(incremental=is_incremental)