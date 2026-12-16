import os
import shutil
from qdrant_client import models as rest_models
from src.config import CFG
from src.auth.database import delete_document_record, get_document_by_sop_id, change_document_status

# Registry status of a document whose deletion has started but is not finished.
# It is never retrievable (only 'Active' documents reach the AI) and stays listed, so the
# deletion can simply be run again.
DELETING_STATUS = "Deleting"

def delete_sop_workflow(sop_id: str, rag_engine_instance=None):
    """
    Executes the full deletion workflow, in an order that never leaves a deleted
    document retrievable by the AI and never leaves the two stores silently inconsistent:
    1. Registry (SQLite) status -> 'Deleting': the document is withdrawn from the AI at once
       and stays listed. If this fails, nothing is changed (raises RuntimeError).
    2. Deletes its chunks from the Vector DB (Qdrant). If this fails, the previous status is
       restored, so NOTHING is removed (raises RuntimeError).
       Works while the AI engine is offline (connects to Qdrant directly).
    3. Removes it from the SQLite Document Registry. If this fails, the document stays
       listed as 'Deleting' (no chunks, not retrievable); running the deletion again
       finishes it (raises RuntimeError).
    4. Deletes the PDF from Disk
    """
    print(f"🗑️ Starting deletion workflow for: {sop_id}")

    # 1. Withdraw the document in the registry first
    doc = get_document_by_sop_id(sop_id)
    previous_status = doc[5] if doc else None
    marked = False
    if doc and previous_status != DELETING_STATUS:
        try:
            change_document_status(sop_id, DELETING_STATUS)
            marked = True
        except Exception as e:
            print(f"   ❌ Registry error: {e} -> deletion aborted, nothing was removed.")
            raise RuntimeError("The document registry could not be updated, so the document was not deleted. Please try again.") from e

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
        if marked:
            try:
                change_document_status(sop_id, previous_status)
            except Exception as restore_error:
                # Stays 'Deleting': withdrawn from the AI, chunks intact; deleting again finishes it.
                print(f"   ❌ Could not restore status '{previous_status}': {restore_error}")
                raise RuntimeError("The vector database could not be updated and the document's previous status could not be restored. "
                                   "It is withdrawn from the AI and shown as 'Deleting' - please delete it again.") from e
        raise RuntimeError("The vector database could not be updated, so the document was not deleted. Please try again.") from e
    finally:
        if own_client and client is not None:
            try:
                client.close()
            except Exception:
                pass

    # 3. Remove from the SQLite Document Registry
    try:
        delete_document_record(sop_id)
    except Exception as e:
        print(f"   ❌ Registry delete error: {e} -> document stays listed as '{DELETING_STATUS}'.")
        raise RuntimeError("The document was removed from the vector database, but its registry entry could not be removed. "
                           "It is no longer available to the AI and is shown as 'Deleting' - please delete it again to finish.") from e
    print(f"   ✅ Removed from Database: {sop_id}")

    # 4. Remove from Disk (a leftover file is harmless: it is no longer registered or indexed)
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
