import os
from typing import List, Optional

# --- LlamaIndex Imports ---
from llama_index.core import VectorStoreIndex, StorageContext
from llama_index.core.schema import TextNode
from llama_index.vector_stores.qdrant import QdrantVectorStore

# --- Qdrant Native Imports ---
from qdrant_client import QdrantClient, models
from qdrant_client.models import VectorParams, Distance, SparseVectorParams
from qdrant_client.http import models as rest_models  # Needed for Filters
from src.config import CFG
# =================================================================================================

class QdrantManager:
    """
    Manages Qdrant Vector Database interactions.
    """

    def __init__(self, collection_name: str = "fasa_sops"):        
        self.url = CFG.QDRANT_URL
        self.collection_name = CFG.COLLECTION_NAME
        # Nomic-embed-text is 768 dimensions
        self.vector_dim = CFG.VECTOR_SIZE

        try:
            # Initialize Native Client
            self.client = QdrantClient(
                url=self.url, 
                timeout=CFG.QDRANT_TIMEOUT
            )
            
            # Check/Create Collection
            self.ensure_collection_exists()
        except Exception as e:
            print(f"\n❌ [CRITICAL] Qdrant Vector DB is unreachable at {self.url}")
            print(f"💡 FIX: Ensure Docker Desktop is running and the 'fasa_qdrant' container is active on port 6333.\n")
            raise ConnectionError(f"Qdrant Connection Failed: {e}")
        
        # Initialize LlamaIndex Store
        self.vector_store = QdrantVectorStore(
            client=self.client,
            collection_name=self.collection_name,
            batch_size=CFG.EMBED_BATCH_SIZE, # Ollama can handle slightly larger batches locally
            enable_hybrid=True,
            fastembed_sparse_model="Qdrant/bm25",
            dense_vector_name="text-dense",
            sparse_vector_name="text-sparse"
        )
        
        self.storage_context = StorageContext.from_defaults(vector_store=self.vector_store)


    def ensure_collection_exists(self):
        """
        Creates the collection if it doesn't exist.
        """
        if not self.client.collection_exists(self.collection_name):
            print(f"Collection '{self.collection_name}' not found. Creating...")
            try:
                self.client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config={
                        "text-dense": VectorParams(
                            size=self.vector_dim,
                            distance=Distance.COSINE
                        )
                    },
                    sparse_vectors_config={
                        "text-sparse": SparseVectorParams()
                    }
                )
                print(f"Collection '{self.collection_name}' created successfully.")
            except Exception as e:
                print(f"Failed to create collection '{self.collection_name}': {e}")
                raise e
        else:
            # Simple validation to ensure we aren't writing to a mismatching schema
            info = self.client.get_collection(self.collection_name)
            dense_params = info.config.params.vectors.get("text-dense")
            if not dense_params or dense_params.size != self.vector_dim:
                print(f"Collection exists but has wrong dimensions! Expected {self.vector_dim}")
                raise ValueError("Dimension mismatch in Qdrant. Please delete the collection and restart.")


    
    # --- UPDATED: HELPER TO UPDATE STATUS IN DB ---
    def _set_db_status_inactive(self, doc_num: str, title: str, audit_context: dict = None):
        """
        Forcefully updates existing chunks to 'Inactive' based on Doc Number + Title.
        """
        print(f"@@@@@@@@@@@@@@@@@@@@@ Marking older version of '{doc_num} - {title}' as Inactive in DB...")
        
        # We need to match BOTH Document Number AND Title
        self.client.set_payload(
            collection_name=self.collection_name,
            payload={"status": "Inactive"},
            points=rest_models.Filter(
                must=[
                    rest_models.FieldCondition(
                        key="document_number",
                        match=rest_models.MatchValue(value=doc_num)
                    ),
                    rest_models.FieldCondition(
                        key="sop_title",
                        match=rest_models.MatchValue(value=title)
                    )
                ]
            )
        )
    
    def update_sop_metadata(self, sop_id: str, new_doc_num: str, new_title: str, new_version: str):
        """
        Updates the metadata for an existing SOP directly in Qdrant payloads without re-embedding.
        """
        try:
            self.client.set_payload(
                collection_name=self.collection_name,
                payload={
                    "document_number": new_doc_num,
                    "sop_title": new_title,
                    "version_number": new_version
                },
                points=rest_models.Filter(
                    must=[
                        rest_models.FieldCondition(key="sop_id", match=rest_models.MatchValue(value=sop_id))
                    ]
                )
            )
            print(f"✅ Successfully updated Qdrant payload for SOP ID {sop_id}")
            return True
        except Exception as e:
            print(f"❌ Failed to update Qdrant payload for SOP ID {sop_id}: {e}")
            return False
    
    def _safe_float(self, value, default=1.0):
        """
        Helper: Safely converts a value to float. 
        Returns default if value is 'Unknown', None, or invalid.
        """
        try:
            return float(value)
        except (ValueError, TypeError):
            return default
        
    # --- NEW: VERSION LOGIC ---
    # --- UPDATED: VERSION LOGIC ---
    def _resolve_version_status(self, doc_num: str, title: str, incoming_version: float, audit_context: dict = None) -> str:
        """
        Decides if NEW nodes should be 'Active' based on Doc Number + Title comparison.
        """
        # 1. Find currently ACTIVE chunks for this specific DocNum + Title
        scroll_filter = rest_models.Filter(
            must=[
                rest_models.FieldCondition(key="document_number", match=rest_models.MatchValue(value=doc_num)),
                rest_models.FieldCondition(key="sop_title", match=rest_models.MatchValue(value=title)),
                rest_models.FieldCondition(key="status", match=rest_models.MatchValue(value="Active"))
            ]
        )
        
        # Check if an active version exists
        res = self.client.scroll(
            collection_name=self.collection_name,
            scroll_filter=scroll_filter,
            limit=1,
            with_payload=True
        )
        points, _ = res

        # Case 1: No active version exists.
        if not points:
            return "Active"

        # Case 2: Active version found. Compare versions.
        existing_payload = points[0].payload
        existing_version = self._safe_float(existing_payload.get("version_number"), 1.0) # float(existing_payload.get("version_number", 0.0))

        print(f"@@@@@@@@@@@@@@@@@@@@@ Version Clash for {doc_num}: Incoming v{incoming_version} vs Existing v{existing_version}")

        if incoming_version >= existing_version:
            # WINNER: New one is newer. 
            self._set_db_status_inactive(doc_num, title, audit_context)
            
            if audit_context:
                from src.audit.logger import log_audit_event
                import json
                log_audit_event(
                    event_category="SOP",
                    event_action="AUTO_VERSION_DEACTIVATION",
                    user_id=audit_context.get("user_id"),
                    user_role=audit_context.get("user_role"),
                    ip_address=audit_context.get("ip_address"),
                    device_info=audit_context.get("device_info"),
                    justification="Automatic update of SOP detected by FASA Engine during ingestion.",
                    details=json.dumps({
                        "document_number": doc_num, 
                        "title": title, 
                        "old_version": existing_version, 
                        "new_version": incoming_version
                    })
                )
                
            return "Active"
        
        else:
            # LOSER: New one is older.
            print(f"⚠️ Incoming {doc_num} is older (v{incoming_version}) than Active (v{existing_version}). Marking Inactive.")
            return "Inactive"


    # --- UPDATED: INSERT METHOD ---
    def insert_nodes(self, nodes: List[TextNode], audit_context: dict = None) -> Optional[VectorStoreIndex]:
        if not nodes:
            print("QdrantManager received empty node list inside function `insert_nodes`. Skipping insertion.")
            return None

        # 1. Extract Metadata from first node
        first_node = nodes[0]
        
        # --- CHANGED: Get Doc Num and Title instead of Filename ---
        doc_num = first_node.metadata.get("document_number")
        sop_title = first_node.metadata.get("sop_title", "Unknown Title")
        
        incoming_version = self._safe_float(first_node.metadata.get("version_number"), 1.0)

        # 2. DETERMINE STATUS
        # Only run check if we actually have a Document Number to check against
        if doc_num:
            determined_status = self._resolve_version_status(doc_num, sop_title, incoming_version, audit_context)
        else:
            # Fallback if metadata extraction failed (e.g. poor PDF parsing)
            print("⚠️ No Document Number found in metadata. Defaulting to Active.")
            determined_status = "Active"

        # 3. APPLY STATUS TO ALL INCOMING NODES
        for node in nodes:
            node.metadata["status"] = determined_status

        # 4. INSERT
        try:
            print(f"Indexing {len(nodes)} nodes for '{doc_num}: {sop_title}' as '{determined_status}'...")
            index = VectorStoreIndex(
                nodes, 
                storage_context=self.storage_context
            )
            print("Indexing Complete.")
            return index
            
        except Exception as e:
            print(f"Indexing failed: {e}")
            raise e