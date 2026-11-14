import os
import shutil
from qdrant_client import models as rest_models
from src.config import CFG
from src.auth.database import delete_document_record

def delete_sop_workflow(sop_id: str, rag_engine_instance=None):
    """
    Executes the full deletion workflow:
    1. Deletes from Disk
    2. Deletes from Vector DB (Qdrant)
    3. Removes from SQLite Document Registry
    """
    print(f"🗑️ Starting deletion workflow for: {sop_id}")

    # 1. Remove from Disk
    file_path = os.path.join(CFG.DATA_DIR, f"{sop_id}.pdf")
    if os.path.exists(file_path):
        os.remove(file_path)
        print(f"   ✅ Deleted from Disk: {sop_id}.pdf")
    else:
        print(f"   ⚠️ File not found on disk (skipping): {sop_id}.pdf")

    # 2. Remove from Qdrant
    # We pass the engine instance because initializing a new one is expensive
    if rag_engine_instance:
        try:
            client = rag_engine_instance.index.vector_store.client
            client.delete(
                collection_name="fasa_sops",
                points_selector=rest_models.FilterSelector(
                    filter=rest_models.Filter(
                        must=[rest_models.FieldCondition(key="sop_id", match=rest_models.MatchValue(value=sop_id))]
                    )
                )
            )
            print(f"   ✅ Deleted from Vector Database: {sop_id}")
        except Exception as e:
            print(f"   ❌ Vector delete error: {e}")

    # 3. Update SQLite Database
    try:
        delete_document_record(sop_id)
        print(f"   ✅ Removed from Database: {sop_id}")
    except Exception as e:
        print(f"   ⚠️ Database relation update failed: {e}")
        
    return True