import logging
from typing import List, Optional

from llama_index.core.schema import TextNode
from llama_index.core import VectorStoreIndex

# Absolute imports
from src.indexing.embeddings import EmbeddingManager
from src.indexing.vector_db import QdrantManager

# =========================================================================================

class IndexingPipeline:
    """
    FASA Indexing Orchestrator (Ollama Edition).
    """
    
    def __init__(self, rag_engine=None):
        print("Initializing FASA Indexing Pipeline...")
        
        # 1. Force-configure Global Embeddings (Ollama)
        # This ensures all subsequent LlamaIndex operations use 'nomic-embed-text'
        EmbeddingManager.configure_global_settings()
        
        # 2. Initialize connection to Qdrant
        if rag_engine:
            self.db_manager = rag_engine.db_manager
        else:
            self.db_manager = QdrantManager()
        
        print(">>>>>>>>>>>>>>>>>>>>>>>>> FASA Indexing Pipeline initialized successfully.")

    def run(self, nodes: List[TextNode], audit_context=None) -> Optional[VectorStoreIndex]:
        if not nodes:
            print("Indexing Pipeline received empty node list. Skipping.")
            return None
        return self.db_manager.insert_nodes(nodes, audit_context)