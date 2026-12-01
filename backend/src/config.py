# backend/src/config.py
import os
import shutil
from dotenv import load_dotenv
load_dotenv()

class CFG:
    APP_NAME = "FASA - Fast AI SOP Assistant"
    DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "fasa_system.db")
    DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "data", "raw_sops")
    DEBUG_SAVE_CHUNKS = False
    INGESTION_DEBUG_DIR = os.path.join(os.path.dirname(DATA_DIR), "debug_ingested_chunks")
    RETRIEVAL_DEBUG_DIR = os.path.join(os.path.dirname(DATA_DIR), "debug_retrieved_chunks")
    
    OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
    # OLLAMA_URL = os.getenv("OLLAMA_URL", "http://213.173.110.196:32336")
    # OLLAMA_URL = os.getenv("OLLAMA_URL", "https://4hiiy2dzb43inv-11434.proxy.runpod.net")
    QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
    # QDRANT_URL = "http://localhost:6333" 
    # OLLAMA_URL = "http://157.157.221.29:22222"
    # OLLAMA_URL = "https://purple-candies-rush.loca.lt"
    COLLECTION_NAME = "fasa_sops"
    VECTOR_SIZE = 768
    LLM_TEMPERATURE = 0
    LLM_REQUEST_TIMEOUT = 300
    RETRIEVAL_TOP_K = 15
    RETRIEVAL_TOP_K_KeyTerms = 50   
    RETRIEVAL_ALPHA = 0.8
    RETRIEVAL_ALPHA_KeyTerms = 0.5
    RERANK_TOP_N = 5
    RERANK_MODEL = "BAAI/bge-reranker-base"
    EMBED_MODEL_NAME = "nomic-embed-text-v2-moe"
    EMBED_BATCH_SIZE = 8
    DISTANCE_METRIC = "Cosine"
    QDRANT_TIMEOUT = 120.0
    LLM_CONTEXT_WINDOW = 8192 # 4096
    JWT_SECRET = os.getenv("JWT_SECRET", "supersecret")
    ACCESS_TOKEN_EXPIRE_MINUTES = 60
    ALGORITHM = "HS256"
    
    DEFAULT_LLM_MODEL = "llama3.1:8b"
    DEFAULT_SESSION_TIMEOUT = "30"

    @staticmethod
    def resolve_tesseract_cmd() -> str:
        """
        Centralized Tesseract OCR path discovery.
        Priority:
          1. TESSERACT_CMD environment variable (explicit override)
          2. System PATH lookup via shutil.which
          3. Windows default install path (fallback)
        Returns empty string if Tesseract is not found.
        """
        # 1. Explicit override
        env_cmd = os.getenv("TESSERACT_CMD")
        if env_cmd and os.path.isfile(env_cmd):
            return env_cmd

        # 2. System PATH (works natively in Docker where apt-get installs to /usr/bin/)
        path_cmd = shutil.which("tesseract")
        if path_cmd:
            return path_cmd

        # 3. Windows default fallback
        win_default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        if os.path.isfile(win_default):
            return win_default

        return ""