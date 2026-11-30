import os
import shutil
from qdrant_client import models as rest_models
from src.config import CFG
from src.auth.database import delete_document_record

def delete_sop_workflow(sop_id: str, rag_engine_instance=None):
    """
    Executes the full deletion workflow, in an order that never leaves a deleted
    document retrievable by the AI:
    1. Deletes its chunks from the Vector DB (Qdrant) FIRST. If this fails, the
       deletion is aborted and NOTHING is removed (raises RuntimeError), so the
       document stays complete and visible instead of becoming invisible-but-searchable.
       Works while the AI engine is offline (connects to Qdrant directly).
    2. Removes it from the SQLite Document Registry
    3. Deletes the PDF from Disk
    """
    print(f"🗑️ Starting deletion workflow for: {sop_id}")

    # 1. Remove from Qdrant (use the live engine's client when available)
    client = None
    own_client = False
    try:
        if rag_engine_instance is not None:
            client = rag_engine_instance.index.vector_store.client
        else:
            from qdrant_client import QdrantClient
            client = QdrantClient(url=CFG.QDRANT_URL, timeout=CFG.QDRANT_TIMEOUT)
            own_client = True
        client.delete(
            collection_name=CFG.COLLECTION_NAME,
            points_selector=rest_models.FilterSelector(
                filter=rest_models.Filter(
                    must=[rest_models.FieldCondition(key="sop_id", match=rest_models.MatchValue(value=sop_id))]
                )
            )
        )
        print(f"   ✅ Deleted from Vector Database: {sop_id}")
    except Exception as e:
        print(f"   ❌ Vector delete error: {e} -> deletion aborted, nothing was removed.")
        raise RuntimeError("The vector database could not be updated, so the document was not deleted. Please try again.") from e
    finally:
        if own_client and client is not None:
            try:
                client.close()
            except Exception:
                pass

    # 2. Remove from the SQLite Document Registry
    delete_document_record(sop_id)
    print(f"   ✅ Removed from Database: {sop_id}")

    # 3. Remove from Disk (a leftover file is harmless: it is no longer registered or indexed)
    file_path = os.path.join(CFG.DATA_DIR, f"{sop_id}.pdf")
    try:
        if os.path.exists(file_path):
            os.remove(file_path)
            print(f"   ✅ Deleted from Disk: {sop_id}.pdf")
        else:
            print(f"   ⚠️ File not found on disk (skipping): {sop_id}.pdf")
    except Exception as e:
        print(f"   ⚠️ Could not delete file {sop_id}.pdf: {e}")

    return True
