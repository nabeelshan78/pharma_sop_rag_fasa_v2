# ── FASA Backend Dockerfile ──
# Builds the FastAPI backend with Tesseract OCR and CPU-only PyTorch.
#
# Directory layout inside the container mirrors the project structure:
#   /workspace/backend/main.py        ← application entry point
#   /workspace/backend/src/           ← all backend source code
#   /workspace/data/                  ← mounted volume (SOPs, DB, debug)
#
# This preserves config.py's dirname-based path resolution:
#   dirname × 3 from /workspace/backend/src/config.py → /workspace/
#   DB_PATH  → /workspace/data/fasa_system.db
#   DATA_DIR → /workspace/data/raw_sops

FROM python:3.11-slim

# ── 1. System Dependencies ──
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    pkg-config \
    libcairo2-dev \
    # Tesseract OCR + language packs matching the ingestion pipeline
    tesseract-ocr \
    tesseract-ocr-deu \
    tesseract-ocr-ita \
    tesseract-ocr-por \
    tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /workspace/backend

# ── 2. Python Dependencies ──
# Install CPU-only PyTorch first to avoid the ~2GB CUDA variant.
# pip will skip torch when processing requirements.txt since it's already installed.
RUN pip install --default-timeout=1000 --no-cache-dir torch --extra-index-url https://download.pytorch.org/whl/cpu

COPY backend/requirements.txt ./requirements.txt
RUN pip install --default-timeout=1000 --no-cache-dir -r requirements.txt

# ── 3. Application Code ──
COPY backend/main.py ./main.py
COPY backend/src/ ./src/

# ── 4. Runtime Configuration ──
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=120s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
