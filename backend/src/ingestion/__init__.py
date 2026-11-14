import os
from typing import List
from pathlib import Path
from llama_index.core.schema import TextNode
from .loader import PDFLoader_and_Chunker

class IngestionPipeline:
    """
    FASA Ingestion Pipeline.
    """
    def __init__(self):
        print("Initializing FASA Ingestion Pipeline...")
        self.loader_chunker = PDFLoader_and_Chunker()
        print(">>>>>>>>>>>>>>>>>      FASA Ingestion Pipeline initialized successfully.")

    def run(self, file_path: str) -> List[TextNode]:
        """
        Executes the full end-to-end pipeline for a single file.
        """
        try:
            file_name = os.path.basename(file_path)
            # print(f"---------------------- Starting Ingestion Pipeline for: {file_name}")
            print(f"---------------------- Starting Ingestion Pipeline for: {file_name}", flush=True)
            chunk_nodes = self.loader_chunker.load_chunk_pdf(file_path)
            if not chunk_nodes:
                print(f"No valid chunks extracted for {file_name}.")
                return []
            print(f"---------------------- Finished Ingestion: Generated {len(chunk_nodes)} chunks nodes.")
            return chunk_nodes
        except Exception as e:
            print(f"################## PIPELINE CRASHED for {file_path}: {str(e)}")
            return []

__all__ = ["IngestionPipeline", "PDFLoader_and_Chunker"]