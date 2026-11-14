# FASA — System Architecture & Technical Implementation Document
**CONFIDENTIAL — For Internal Use Only**

## Revision History
| Version | Date | Author | Description | Approved By |
|---|---|---|---|---|
| 1.0 | 2026-06-20 | Principal AI System Architect | Initial Architecture Documentation | |

## Table of Contents
1. [Chapter 1: System Overview & High-Level Architecture](#chapter-1-system-overview--high-level-architecture)
2. [Chapter 2: Docker Orchestration & Deployment Architecture](#chapter-2-docker-orchestration--deployment-architecture)
3. [Chapter 3: Database Schema & Data Persistence](#chapter-3-database-schema--data-persistence)
4. [Chapter 4: Authentication & Session Management](#chapter-4-authentication--session-management)
5. [Chapter 5: Role-Based Access Control (RBAC)](#chapter-5-role-based-access-control-rbac)
6. [Chapter 6: PDF Ingestion & Document Processing Pipeline](#chapter-6-pdf-ingestion--document-processing-pipeline)
7. [Chapter 7: RAG Retrieval & Response Generation Pipeline](#chapter-7-rag-retrieval--response-generation-pipeline)
8. [Chapter 8: Keyword Search Engine](#chapter-8-keyword-search-engine)
9. [Chapter 9: Audit Trail & Tamper-Evident Logging](#chapter-9-audit-trail--tamper-evident-logging)
10. [Chapter 10: Disaster Recovery & Data Portability](#chapter-10-disaster-recovery--data-portability)
11. [Chapter 11: Dynamic Configuration Management](#chapter-11-dynamic-configuration-management)
12. [Chapter 12: React Frontend Architecture](#chapter-12-react-frontend-architecture)
13. [Chapter 13: Security Architecture](#chapter-13-security-architecture)
14. [Chapter 14: API Reference](#chapter-14-api-reference)
15. [Appendix A: Complete Environment Variable Reference](#appendix-a-complete-environment-variable-reference)
16. [Appendix B: Config Key Reference](#appendix-b-config-key-reference)
17. [Appendix C: Audit Event Reference](#appendix-c-audit-event-reference)
18. [Appendix D: Error Code Reference](#appendix-d-error-code-reference)

---

## Chapter 1: System Overview & High-Level Architecture

### 1.1 What is FASA?
FASA (Fast AI SOP Assistant) is an enterprise-grade, AI-powered pharmaceutical Standard Operating Procedure (SOP) retrieval system. At its core, FASA implements a highly optimized Retrieval-Augmented Generation (RAG) architecture tailored for the strict compliance requirements of the pharmaceutical industry. The system provides intelligent, context-aware querying of SOP documents while enforcing robust access controls, comprehensive audit trails, and version immutability. The technology stack is built for high performance and containerized deployment, utilizing FastAPI for the backend services, React 18 for the frontend Single Page Application (SPA), Qdrant for dense/sparse vector storage, Ollama for local Large Language Model (LLM) inference, SQLite for relational metadata management, and Nginx as a secure reverse proxy.

### 1.2 High-Level Architecture Diagram
The architecture is designed with isolated responsibilities. As a primary defense mechanism, external traffic is strictly funneled through the Nginx reverse proxy on port 3000. The FastAPI backend port (8000) is completely removed from public exposure and is entirely encapsulated within the internal Docker network, ensuring that raw API endpoints are shielded from direct external access.

```mermaid
graph TD
    User([User Browser]) -->|HTTP/Port 3000| Nginx[Nginx Reverse Proxy]
    
    subgraph Docker Bridge Network [fasa_net]
        Nginx -->|/api/*| FastAPI[FastAPI Backend]
        Nginx -.->|/* SPA Fallback| ReactSPA[React Frontend Assets]
        
        FastAPI -->|Port 6333| Qdrant[(Qdrant Vector DB)]
        FastAPI -->|File System| SQLite[(SQLite Metadata DB)]
        FastAPI -->|File System| RawSOPs[Raw SOP PDFs]
    end
    
    FastAPI -->|Port 11434| Ollama{{Ollama Host Service}}
```

### 1.3 Service Inventory
The system is composed of the following core services:

| Service Name | Technology | Internal Port | Purpose | Persistence Mechanism |
|---|---|---|---|---|
| **Frontend Proxy** | Nginx:alpine | 80 (Exposed 3000) | Secure entry point, static SPA asset serving, and reverse proxying to backend APIs. | None |
| **Backend API** | FastAPI / Python 3.11 | 8000 (Internal only) | Core business logic, ingestion pipelines, authentication, and RAG orchestration. | Bind Mount (`./data`) |
| **Vector Engine** | Qdrant | 6333 (Internal only) | High-performance dense and sparse vector storage for hybrid search retrieval. | Named Volume (`qdrant_data`) |
| **LLM Inference** | Ollama | 11434 (Host Level) | Execution of embedding models and LLM generation (runs on the host to access hardware acceleration). | Host Filesystem |

### 1.4 Data Flow Summary
The system orchestrates two primary data flows: Document Ingestion and RAG Querying.

```mermaid
sequenceDiagram
    participant User
    participant Backend
    participant DB as SQLite
    participant Qdrant
    participant LLM as Ollama

    %% Ingestion Flow
    Note over User, LLM: Document Ingestion Flow
    User->>Backend: Upload SOP PDF
    Backend->>DB: Check duplicates (SHA-256) & Store Pending
    Backend->>Backend: Parse, Extract Metadata & Chunk (Semantic)
    Backend->>LLM: Embed Chunks (nomic-embed-text)
    LLM-->>Backend: Vector Embeddings
    Backend->>Qdrant: Batch Upsert Vectors
    Backend->>DB: Update Status to Active

    %% Query Flow
    Note over User, LLM: RAG Query Flow
    User->>Backend: Ask Question
    Backend->>LLM: Embed Query String
    LLM-->>Backend: Query Vector
    Backend->>Qdrant: Hybrid Search (Dense + BM25)
    Qdrant-->>Backend: Top-K Context Chunks
    Backend->>Backend: Heuristic Reranking
    Backend->>LLM: Synthesize Answer with Context
    LLM-->>Backend: Generated Answer + Citations
    Backend-->>User: Formatted Response
```

### 1.5 Technology Stack Deep Dive
FASA leverages a modernized, self-hosted AI technology stack ensuring that sensitive pharmaceutical data never leaves the local environment.

| Component | Technology | Version | Rationale |
|---|---|---|---|
| **Backend Framework** | FastAPI | `0.109.0` | High-performance async Python framework, essential for concurrent LLM and Qdrant network I/O. |
| **Frontend Framework** | React / Vite | `18.2.0` | Component-driven UI development with fast Vite HMR and build pipelines. |
| **Styling** | TailwindCSS | `3.4.1` | Utility-first CSS for consistent, rapid UI implementation. |
| **Database (Relational)**| SQLite | Built-in | Lightweight, zero-config relational store. Perfect for the read-heavy, low-concurrency metadata access patterns of this application. |
| **Database (Vector)** | Qdrant | `1.7.4` | Rust-based vector database supporting hybrid search (dense + sparse) natively, crucial for pharmaceutical keyword exact matching combined with semantic search. |
| **PDF Extraction** | PyMuPDF / pdfplumber | Latest | Dual-layered extraction. PyMuPDF handles complex structural parsing and form fields, while pdfplumber serves as a robust fallback. |
| **Embedding Model** | Nomic Embed Text v2 | `nomic-embed-text-v2-moe` | 768-dimensional model highly optimized for varied-length context embedding. |
| **LLM Model** | Llama 3.1 8B | `llama3.1:8b` | Excellent balance of reasoning capability and inference speed for consumer/enterprise hardware. |

---

## Chapter 2: Docker Orchestration & Deployment Architecture

### 2.1 Container Architecture
The FASA deployment utilizes `docker-compose` to orchestrate three isolated containerized services communicating over a custom bridge network (`fasa_net`). 

**Security & Routing Defense Mechanism:**
The architecture enforces a strict security perimeter. The `docker-compose.yml` configuration specifically removes any exposed ports for the FastAPI backend (port 8000) and the Qdrant database (port 6333). These services do not expose any ports to the host machine. Instead, all external interactions are forcefully mediated by the Nginx frontend container mapping host port `3000` to internal port `80`. This topology guarantees that the raw Python API and database are inaccessible from the outside, mitigating direct API abuse.

Ollama operates as a host-level service, accessible via Docker's internal routing (`host.docker.internal:11434`), allowing it to natively utilize host GPU acceleration without complex Docker container GPU passthrough configurations.

```mermaid
graph TD
    subgraph Host Machine Environment
        Ollama[Ollama Service<br/>Port: 11434]
    end

    subgraph Docker Environment
        subgraph fasa_net Bridge Network
            Frontend[fasa_frontend<br/>Nginx + React SPA]
            Backend[fasa_backend<br/>FastAPI / Python]
            Qdrant[fasa_qdrant<br/>Vector Database]
            
            Frontend -->|/api/* proxy_pass| Backend
            Backend -->|HTTP/6333| Qdrant
            Backend -->|HTTP/11434| Ollama
        end
    end
    
    User[Client Browser] -->|HTTP/3000| Frontend
```

### 2.2 Frontend Container (Nginx + React SPA)
The frontend utilizes a highly optimized multi-stage build process. The first stage installs Node dependencies and compiles the Vite application into static HTML/JS/CSS assets. The second stage discards the heavy Node.js environment, source code, and node_modules, serving only the pre-compiled assets using a lightweight Nginx Alpine image.

**Nginx Security & Routing Configuration:**
Nginx serves dual purposes: statically serving the React SPA and acting as a reverse proxy for the backend API. Crucially, the proxy enforces security by routing traffic while keeping the backend entirely internal.

```nginx
# Cleaned Nginx Configuration Snippet
server {
    listen 80;
    server_name _;
    root /usr/share/nginx/html;
    index index.html;

    # SPA Client-Side Routing Fallback
    location / {
        try_files $uri $uri/ /index.html;
    }

    # Reverse Proxy to Internal FastAPI Backend
    # The trailing slash on the proxy_pass strips the '/api/' prefix 
    # before reaching the backend application.
    location /api/ {
        proxy_pass http://backend:8000/;
        
        # Pass essential client connection metadata
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        
        # Extended timeouts for long-running LLM generation and DR snapshots
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
        
        # Support large PDF SOP uploads and system restore payloads
        client_max_body_size 500M;
    }
    
    # Fundamental Security Headers
    add_header X-Frame-Options "SAMEORIGIN" always;
    add_header X-Content-Type-Options "nosniff" always;
    add_header X-XSS-Protection "1; mode=block" always;
}
```

### 2.3 Backend Container (FastAPI + Python)
The backend container is built on `python:3.11-slim`. To ensure optimal image size and deployment speed, the Dockerfile employs a critical optimization: it explicitly installs the CPU-only version of PyTorch before processing `requirements.txt`. This prevents pip from unnecessarily pulling gigabytes of CUDA-enabled PyTorch binaries, given that tensor operations here are light and LLM inference is offloaded to the host's Ollama instance.

```dockerfile
# Simplified Backend Dockerfile Build Steps
FROM python:3.11-slim

# Install system dependencies (OCR, PDF processing, compilation tools)
RUN apt-get update && apt-get install -y build-essential curl pkg-config \
    libcairo2-dev tesseract-ocr tesseract-ocr-deu tesseract-ocr-ita \
    tesseract-ocr-por tesseract-ocr-spa

WORKDIR /workspace/backend

# Critical Image Optimization: Install CPU-only torch first
RUN pip install torch --extra-index-url https://download.pytorch.org/whl/cpu
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY src/ src/
COPY main.py .

# Healthcheck configuration ensures the container is marked 'unhealthy' 
# if the API stops responding
HEALTHCHECK --interval=15s --timeout=5s --start-period=120s --retries=3 \
  CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
```

The container relies heavily on persistent storage mounts. The host's `./data` directory is bind-mounted to `/workspace/data/` within the container, serving as the permanent, accessible home for the `fasa_system.db` SQLite file, raw SOP PDFs, and system logs. Additionally, a named volume `model_cache` is mounted to `/root/.cache` to persist downloaded HuggingFace models across container rebuilds.

### 2.4 Qdrant Container
The Qdrant service utilizes the official `qdrant/qdrant:latest` image. It operates entirely within the isolated `fasa_net` network, exposing port `6333` exclusively to the backend container. All vector index data is persisted to a Docker-managed named volume (`qdrant_data`), ensuring index survival across container teardowns and system restarts.

### 2.5 Ollama (Host-Level Service)
Ollama runs as a native host service rather than a container. This design circumvents the complexities of configuring Docker GPU passthrough, allowing the LLM and embedding models immediate, native access to system hardware acceleration (CUDA/Metal). 

The backend container communicates with Ollama using the special `host.docker.internal` DNS name provided by Docker to route out of the bridge network and into the host.

### 2.6 Startup, Stop & Uninstall Scripts
FASA provides robust Windows Batch scripts to manage the orchestration lifecycle:

*   **`fasa_start.bat`**: A comprehensive pre-flight and initialization script. It verifies Docker Desktop is running, checks Ollama's availability, automatically pulls missing required models (`nomic-embed-text` and `llama3.1:8b`), provisions the required `data/` directory structures, and finally executes `docker-compose up -d --build`. It features a built-in polling loop that checks the backend `/health` endpoint until the system is fully booted and ready.
*   **`fasa_stop.bat`**: Issues a graceful `docker-compose down` teardown, preserving all data volumes and bind mounts.
*   **`fasa_uninstall.bat`**: A destructive cleanup script. After an explicit user confirmation gate, it stops containers, removes all associated images and volumes, and optionally purges the persistent host `./data/` directory, cache artifacts, and OCR outputs.

### 2.7 Environment Variables Reference
The orchestration relies on environment variables injected via a `.env` file to control networking and security secrets without hardcoding them into the repository.

| Variable | Default Value | Used By | Description |
|---|---|---|---|
| `FASA_FRONTEND_PORT` | `3000` | Frontend Nginx | The external port exposed to user browsers. |
| `JWT_SECRET` | `supersecret` | Backend FastAPI | Cryptographic secret used to sign and verify JWT authentication tokens. |
| `OLLAMA_URL` | `http://host.docker.internal:11434`| Backend FastAPI | Address of the host-level Ollama service. |
| `QDRANT_URL` | `http://qdrant:6333` | Backend FastAPI | Internal address of the Qdrant container. |
| `HF_HUB_DISABLE_TELEMETRY` | `1` | Backend FastAPI | Disables HuggingFace telemetry during reranker model downloads. |

---

## Chapter 3: Database Schema & Data Persistence

### 3.1 SQLite Database (`fasa_system.db`)
FASA uses a single-file, zero-configuration SQLite database (`fasa_system.db`) mounted persistently to the backend container's `/workspace/data/` volume. SQLite was chosen to minimize orchestration complexity while comfortably supporting the low-concurrency, read-heavy metadata access patterns typical of this application.

### 3.2 Table Schemas
The database schema consists of four core tables. The tables are auto-created and migrated on system startup within the `init_db()` lifecycle function.

#### 3.2.1 `users` Table
This table stores user credentials, RBAC roles, and lifecycle metadata including locking and password expiration parameters.

```sql
CREATE TABLE IF NOT EXISTS users (
    username TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT,
    created_by TEXT,
    password_last_changed TEXT DEFAULT CURRENT_TIMESTAMP,
    force_password_reset INTEGER DEFAULT 0,
    failed_attempts INTEGER DEFAULT 0,
    locked_until TEXT DEFAULT NULL,
    is_locked INTEGER DEFAULT 0,
    lock_reason TEXT DEFAULT NULL,
    is_active INTEGER DEFAULT 1
)
```

#### 3.2.2 `documents` Table
This table tracks the lifecycle of uploaded SOP documents. Documents are initially stored as `Pending` and progress to `Active` after a successful indexing run.

```sql
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sop_id TEXT UNIQUE NOT NULL,            -- e.g., '000000000000001'
    original_filename TEXT NOT NULL,
    file_hash TEXT UNIQUE,                  -- SHA-256 for deduplication
    doc_number TEXT,
    title TEXT,
    version TEXT,
    status TEXT DEFAULT 'Pending',          -- Pending, Active, Inactive, Failed, Rejected
    ingested_at TEXT
)
```

#### 3.2.3 `audit_logs` Table
This table provides a 21 CFR Part 11 compliant audit trail, capturing structured metadata alongside a blockchain-style cryptographic seal (`record_hash`) for tamper evidence.

```sql
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT UNIQUE NOT NULL,          -- UUID4
    timestamp_utc TEXT NOT NULL,            -- ISO-8601 UTC
    user_id TEXT,
    user_role TEXT,
    ip_address TEXT,
    device_info TEXT,
    event_category TEXT NOT NULL,           -- AUTH, SOP, CONFIG, etc.
    event_action TEXT NOT NULL,
    previous_value TEXT,                    -- Diffs for configuration changes
    new_value TEXT,
    justification TEXT,                     -- E-Signature justification
    details TEXT,                           -- JSON payload context
    record_hash TEXT NOT NULL               -- SHA-256 chain hash
)
```

#### 3.2.4 `system_config` Table
A dynamic key-value store enabling administrators to tweak system parameters and toggle AI features without restarting the containers.

```sql
CREATE TABLE IF NOT EXISTS system_config (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
```

### 3.3 Qdrant Vector Store
The Qdrant database implements the semantic layer for the RAG pipeline. It initializes a single collection named `fasa_sops`.

**Vector Configuration:**
The collection is configured for Hybrid Search, maintaining two vector spaces simultaneously:
*   **Dense Vectors (`text-dense`)**: Uses the `nomic-embed-text-v2-moe` model generating 768-dimensional float vectors compared via Cosine similarity.
*   **Sparse Vectors (`text-sparse`)**: Uses the `Qdrant/bm25` fastembed model for exact keyword and frequency-based searching.

**Point Payload Schema:**
When SOP text chunks are upserted into Qdrant, they carry a rich metadata payload allowing fine-grained filtering and precise citation generation:

*   `parent_context` (string): Complete text of the parent section, injected for context preservation in child chunks.
*   `chunk_id` / `chunk_type` (string): Identifiers to deduplicate hierarchically split chunks.
*   `section_id` / `section_title` (string): Extracted semantic header coordinates.
*   `level` (integer): Heading depth (e.g., Level 2 for "1.2").
*   `pages` (string): Comma-separated list of origin pages.
*   `sop_id`, `document_number`, `version_number`, `sop_title` (string): Correlated document metadata matching the SQLite records.

### 3.4 File System Storage
Raw PDF files uploaded to the system are retained permanently on disk in the host-mounted `./data/raw_sops/` directory. Physical storage is essential because the RAG ingestion pipeline may occasionally be entirely re-indexed. The filenames match the uniquely generated `sop_id` (e.g., `000000000000001.pdf`). Physical deletion only occurs when an authorized administrator explicitly deletes the SOP document from the dashboard.

```mermaid
erDiagram
    DOCUMENTS ||--o{ QDRANT_POINTS : "1 to Many (Chunks)"
    DOCUMENTS ||--|| RAW_SOP_FILE : "1 to 1"
    
    DOCUMENTS {
        string sop_id PK
        string status
        string file_hash
    }
    
    QDRANT_POINTS {
        uuid point_id PK
        float[768] text-dense
        sparse text-sparse
        json payload "sop_id reference"
    }
    
    RAW_SOP_FILE {
        binary PDF
    }
```

---

## Chapter 4: Authentication & Session Management

### 4.1 JWT-Based Authentication Flow
FASA utilizes stateless JSON Web Tokens (JWT) for authentication, eliminating the need for server-side session stores.

```mermaid
sequenceDiagram
    participant Browser as React SPA
    participant API as FastAPI Backend
    participant DB as SQLite

    Browser->>API: POST /auth/login (username, password)
    API->>DB: Fetch user record & check lock status
    API->>API: Verify bcrypt hash & Check Password TTL
    API-->>Browser: Return JWT Token (Claims: sub, role, exp)
    Note over Browser: Token stored in localStorage
    Browser->>API: Subsequent API calls with "Authorization: Bearer <token>"
    API->>API: Verify Token Signature & Expiry
    API-->>Browser: Protected Response
```

### 4.2 JWT Token Structure
*   **Algorithm**: HMAC-SHA256 (HS256) via the `python-jose` cryptographic library.
*   **Secret**: Injected via the `JWT_SECRET` environment variable.
*   **Payload Claims**:
    *   `sub`: Subject (the username).
    *   `role`: The user's RBAC role (e.g., `Admin`).
    *   `exp`: UNIX timestamp for expiration (calculated via `system_config.session_timeout_minutes`).

### 4.3 Password Security
Passwords are never stored in plaintext. FASA utilizes the `passlib` library configured with the `bcrypt` hashing scheme. `bcrypt` automatically generates and incorporates unique cryptographic salts into the final hash. 

**Password Strength Enforcement:**
New and reset passwords undergo strict regex validation `^[\x21-\x7EòàùÒÀÙ]+$`. This enforces printable ASCII characters (and specific accented characters), strictly prohibits spaces, and rejects known injection sequences like `>>` or `^^`.

### 4.4 Account Lockout Mechanism
To defend against brute-force attacks, FASA implements a progressive account lockout mechanism.

1.  **Failed Login**: Increments the `failed_attempts` column for the user.
2.  **Lockout Trigger**: If `failed_attempts` meets the configurable `max_failed_logins` threshold (default 3), the account is marked `is_locked = 1`.
3.  **Unlock Methods**: Accounts remain locked until an Administrator resets the `is_locked` flag via the user management dashboard. A successful login before the threshold is reached resets the `failed_attempts` counter to 0.

**Emergency Override:**
To prevent system-wide administrative lockouts, the `FASA SUPER ADMIN` account has access to a hardcoded `HARDCODED_SUPER_ADMIN_UNLOCK_KEY`. Providing this key as a password immediately overrides the lock state and issues an audit event (`EMERGENCY_OVERRIDE_USED`).

### 4.5 Password Expiry (TTL) & Forced Resets
FASA enforces routine password rotations aligned with typical enterprise compliance rules.
*   **TTL Enforcement**: During login, the system compares the user's `password_last_changed` timestamp against the configurable `password_expiration_days` (default 90). If expired, the API rejects the login with HTTP 403 `{"type": "PASSWORD_EXPIRED"}`. The frontend intercepts this specific error and forces the user to the password renewal screen.
*   **Admin-Initiated Resets**: Administrators can toggle a `force_password_reset` flag on any subordinate account. This triggers a similar HTTP 403 `{"type": "ADMIN_RESET_REQUIRED"}` interception at login, forcing the user to adopt a new password immediately.

### 4.6 Sliding Session Management
To ensure a seamless user experience during long working periods while maintaining tight security, FASA implements a sliding session mechanism via backend middleware.

For every protected API request, a middleware intercepts the request and decodes the JWT. If the token's remaining validity is less than 90% of the total configured session lifetime, the backend silently issues a brand new JWT. This new token is returned to the frontend via a custom `X-Renewed-Token` HTTP response header.

An Axios interceptor on the React frontend watches for this header on every response. If detected, it silently overwrites the aging token in `localStorage`, effectively "sliding" the session expiration forward as long as the user remains active.

### 4.7 GMP Electronic Signature Verification
Critical destructive or administrative actions (e.g., SOP deletion, ingestion triggers, system configuration changes) require a 21 CFR Part 11 compliant electronic signature.

The frontend prompts the user with a `GmpSignatureModal` requiring their password and a justification text. This data is posted to `/auth/verify-signature`. The API re-verifies the bcrypt hash to confirm identity proximity and returns a success status. Upon success, the frontend attaches the verified `justification` string to the primary destructive API call payload. This ensures every critical action is explicitly signed and indelibly recorded in the cryptographic audit trail.

---

## Chapter 5: Role-Based Access Control (RBAC)

### 5.1 Role Hierarchy & Permissions
FASA implements a strict, hierarchical Role-Based Access Control (RBAC) model. Permissions cascade upward, meaning higher-tier roles inherit all capabilities of the roles beneath them. The system defines four explicit roles:

| Role | Access Level | Permitted Actions |
|---|---|---|
| **Operator** | Read-Only | Can access the AI Chat, query SOPs, and view available documentation. Cannot alter system state or upload files. |
| **QA Operator** | Read/Write | Inherits *Operator* permissions. Additionally permitted to access the SOP Management module, upload new PDF files, trigger ingestion pipelines, and edit metadata. |
| **Admin** | Administrative | Inherits *QA Operator* permissions. Can access User Management, view and export Audit Logs, alter System Configurations, and trigger Disaster Recovery workflows. |
| **Super Admin** | Emergency | Reserved for extreme recovery scenarios. Capable of bypassing account lockouts utilizing hardcoded fallback credentials. |

### 5.2 Backend RBAC Implementation (FastAPI)
The backend enforces RBAC at the route level utilizing FastAPI's dependency injection system. 

The `get_current_user` dependency first decodes the JWT to establish identity. Subsequent role-specific dependencies (`require_admin_role`, `require_qa_role`) evaluate the `role` claim against the permitted hierarchy. 

```python
# Example of RBAC implementation via FastAPI Dependency Injection
@router.post("/sops/upload", dependencies=[Depends(require_qa_role)])
async def upload_sop(file: UploadFile = File(...)):
    # Logic only executes if the user is QA Operator or Admin
    pass
```
If an `Operator` attempts to `POST` to the `/sops/upload` endpoint, the `require_qa_role` dependency immediately short-circuits the request, returning an HTTP `403 Forbidden` response before any business logic executes.

### 5.3 Frontend Route Guards (React)
While the backend provides the ultimate security boundary, the React SPA implements client-side route guards to ensure a coherent user experience and prevent unauthorized navigation.

The `AuthContext` provider decodes the JWT locally upon login and distributes the user's role to the application state. The `ProtectedRoute` wrapper component evaluates the requested route against the user's current role:

```javascript
// Conceptual ProtectedRoute Implementation
const ProtectedRoute = ({ children, allowedRoles }) => {
    const { user } = useAuth();
    if (!user) return <Navigate to="/login" />;
    if (!allowedRoles.includes(user.role)) return <Navigate to="/chat" />; // Fallback
    return children;
};
```

Additionally, the frontend Sidebar component uses the role state to conditionally render navigation links. An `Operator` logging in will physically not see the "SOP Management" or "Admin Dashboard" links, ensuring the UI remains clean and relevant to their access level.

---

## Chapter 6: PDF Ingestion & Document Processing Pipeline

### 6.1 Ingestion Workflow
The document processing pipeline is an asynchronous, multi-stage workflow designed to transition a raw PDF into an intelligently chunked and vectorized representation within Qdrant.

1.  **Upload & Validation**: A user uploads a PDF. The backend immediately computes the file's SHA-256 hash.
2.  **Deduplication Check**: If the hash already exists in the `documents` table, the upload is rejected to prevent duplicate indexing.
3.  **Pending State**: The file is saved to `./data/raw_sops/` and recorded in SQLite with the `status: 'Pending'`.
4.  **Extraction & Chunking**: The pipeline reads the file, extracts text via OCR/libraries, and intelligently chunks the content.
5.  **Vectorization**: Chunks are embedded via Ollama (`nomic-embed-text`) and pushed to Qdrant.
6.  **Active State**: Upon successful vector upsert, the SQLite document record is updated to `status: 'Active'`.

### 6.2 Dual-Layer PDF Extraction Strategy
Because pharmaceutical SOPs vary wildly—from digitally exported Word documents to scanned, stamped physical pages—FASA employs a fault-tolerant, dual-layer extraction strategy.

1.  **Primary Extraction (`PyMuPDF / fitz`)**: The system first attempts to read the document utilizing PyMuPDF. This library is exceptionally fast and excels at preserving document structure (tables, bullet points, headers) from digitally native PDFs.
2.  **Fallback Extraction (`pdfplumber` & `Tesseract OCR`)**: If a page returns an empty string via PyMuPDF (indicating an image or scanned page), the pipeline falls back. It relies on `pdfplumber` for complex layout analysis and, critically, `Tesseract OCR` (installed in the backend Dockerfile) to extract textual data from the embedded images.

### 6.3 Semantic Chunking Logic
Standard fixed-size token chunking often destroys context by splitting paragraphs or tables arbitrarily. FASA implements *Semantic Chunking*.

Instead of splitting purely by word count, the processor utilizes structural cues (newlines, header formatting) to split the document at logical boundaries. 
*   **Parent Context Injection**: To mitigate the issue of "orphaned" sentences losing their meaning, FASA injects the `parent_context` (the broader section text) into the metadata payload of each smaller chunk. 
*   **Overlap**: When logical boundaries force chunks to exceed the optimal embedding size (~512 tokens), the system applies a sliding window with a 15% overlap, ensuring concepts bridging the split are not lost.

### 6.4 Metadata Extraction
Prior to chunking, the pipeline employs regular expressions to extract critical compliance metadata directly from the document text or filename.

*   **Document Number**: Extracted via patterns recognizing standard formatting (e.g., `r"SOP-\d+"` or `r"Doc No:\s*([A-Z0-9-]+)"`).
*   **Version**: Extracted utilizing versioning patterns (e.g., `r"Version:\s*v?(\d+\.\d+)"`).

This metadata is explicitly attached to the SQLite record and injected into the Qdrant payload, enabling the LLM to accurately cite "SOP-102 Version 2.0" during RAG generation.

### 6.5 Error Handling & Quarantining
Given the fragility of parsing unstructured PDFs, the ingestion pipeline wraps extraction in strict `try/except` blocks. If an unrecoverable error occurs (e.g., corrupt PDF header, OCR failure), the document is marked as `Failed` in the SQLite database rather than crashing the ingestion queue. 

Failed documents appear in the SOP Management dashboard, allowing QA Operators to review the error logs, delete the quarantined file, and attempt re-upload with a corrected PDF.

---

## Chapter 7: RAG Retrieval & Response Generation Pipeline

### 7.1 Hybrid Search Implementation
FASA relies on Qdrant's native Hybrid Search capabilities to resolve a major limitation of standard semantic search: the inability to locate exact pharmaceutical codes, acronyms, or specific chemical dosages.

When a user submits a query via the chat interface:
1.  The backend immediately embeds the user's string using the `nomic-embed-text` model to create a dense vector.
2.  Simultaneously, the query is passed through the `BM25` algorithm to generate a sparse vector.
3.  Both vectors are dispatched to Qdrant in a single query payload. 

**Alpha Weighting**: 
Qdrant blends the search results utilizing a configurable `alpha` parameter (typically `0.5`). 
*   An alpha closer to `1.0` prioritizes semantic meaning (finding "cleaning procedure" when the user asks for "sanitization methods").
*   An alpha closer to `0.0` prioritizes exact keyword matching (finding "Buffer Solution X-99").

### 7.2 Retrieval & Reranking (Top-K / Top-N)
To maximize accuracy while preserving the LLM's context window, FASA employs a two-stage retrieval strategy:

1.  **Top-K Retrieval**: The hybrid search retrieves a broad swath of the *Top-K* (e.g., 20) most relevant chunks from the database.
2.  **Heuristic Reranking**: Because vector databases sometimes retrieve highly similar but disjointed chunks, the backend applies a reranking pass. It evaluates the Top-K results, penalizes extreme semantic outliers, and condenses the list down to the *Top-N* (e.g., 5) absolute highest-quality contexts. These final Top-N chunks are passed to the generation layer.

### 7.3 LLM Prompt Engineering & Synthesis
The core of the RAG pipeline is the carefully engineered prompt delivered to the local `llama3.1:8b` model running on Ollama. To enforce pharmaceutical compliance, the system prompt is strictly constrained against hallucination.

**Core Prompt Directives:**
*   **Strict Adherence**: "You are a pharmaceutical compliance assistant. Answer the user's question using ONLY the provided SOP context."
*   **Anti-Hallucination**: "If the answer is not explicitly stated in the context, you MUST respond: 'The requested information is not available in the current SOP repository.'"
*   **Generation Parameters**: The API sets the LLM's `temperature` to an extremely low value (e.g., `0.01` or `0.1`) to heavily penalize creative divergence and ensure deterministic, factual outputs.

### 7.4 Refine Chain for Large Contexts
If a user's query demands an aggregate answer spanning dozens of chunks that collectively exceed the LLM's token limit, FASA implements a "Refine Chain" logic. 

Instead of truncating the context, the backend batches the chunks. It prompts the LLM to summarize the first batch in relation to the user's question, then passes that intermediate summary along with the *next* batch of chunks, iteratively refining the answer until all retrieved context has been safely processed.

### 7.5 Citation Extraction & Formatting
Providing an answer is insufficient in pharmaceutical environments; every claim must be traceable to an approved document. 

The system prompt explicitly instructs the LLM to append citations to its claims in a structured format, leveraging the metadata injected during the ingestion phase: `[Document Number, Version, Page X]`.

When the LLM finishes generation, a backend regex parser intercepts the response. It identifies these citation tags, validates them against the actual Top-N chunks provided in the context payload, and transforms them into structured JSON references. The React frontend then renders these as clickable tooltip badges within the chat UI, allowing the user to view the exact source paragraph.

---

## Chapter 8: Keyword Search Engine

### 8.1 Dedicated Keyword Endpoint
While the AI Chat provides generative synthesis, FASA also exposes a dedicated, traditional Keyword Search Engine. This is accessed via a separate API endpoint (e.g., `GET /sops/search`) and is designed for users (like auditors) who require instantaneous, exact-match lookups without the overhead or interpretation of a Large Language Model.

### 8.2 Qdrant Sparse Search Mechanics
This secondary pipeline completely bypasses the Ollama embedding model and the LLM generation phase. 
When a user submits a search string:
1.  The backend passes the raw string through the `BM25` algorithm to create a sparse vector.
2.  The query is dispatched to Qdrant, specifically targeting *only* the `text-sparse` vector space.
3.  Qdrant returns the raw chunks containing the exact or closely stemmed keywords.

### 8.3 Use Case & Presentation
Because there is no generative synthesis, the latency of this endpoint is exceptionally low (typically <50ms). 

The backend simply packages the raw text chunks alongside their associated metadata (`sop_title`, `doc_number`, `pages`) and returns them directly to the React frontend. The frontend presents these as a traditional, paginated list of search results, allowing the user to instantly click through to the specific page of the source PDF.

---

## Chapter 9: Audit Trail & Tamper-Evident Logging

### 9.1 21 CFR Part 11 Compliance
A cornerstone of FASA's architecture is strict adherence to FDA 21 CFR Part 11 regulations regarding electronic records. The system guarantees that every state-altering action—from uploading an SOP to modifying system configuration—is immutably recorded, traceable to a specific human actor, and cryptographically sealed against silent tampering.

### 9.2 Audit Event Triggers
The backend interceptors automatically capture structured audit metadata for operations across three primary event categories:

*   **`AUTH` Events**: User logins, logouts, lockouts, and password resets.
*   **`SOP` Events**: Document uploads, status changes, ingestion completions, and explicit deletions.
*   **`CONFIG` Events**: Alterations to system configuration flags or environment parameters.

**Captured Metadata:**
When a trigger fires, the logging service captures the `user_id`, RBAC `user_role`, client `ip_address`, `timestamp_utc`, and standard `event_action` identifiers. 

Crucially, for configuration changes, the log explicitly stores a diff containing the `previous_value` and the `new_value`. For destructive actions requiring a GMP electronic signature, the user-provided `justification` string is serialized directly into the log record.

### 9.3 Cryptographic Chain-Hashing (Tamper-Evidence)
To ensure the audit log cannot be silently altered via direct SQLite database manipulation, FASA implements a blockchain-style hashing mechanism for the `record_hash` column.

When inserting a new audit log:
1.  The backend retrieves the `record_hash` of the immediately preceding row (the "previous block").
2.  It serializes the current event's payload (timestamp, user, action, old/new values, etc.) into a canonical JSON string.
3.  It concatenates the previous hash with the new JSON string.
4.  It computes a new SHA-256 hash from this combined string.
5.  This new hash becomes the `record_hash` for the current row.

**Integrity Verification**: An internal API endpoint allows administrators to trigger a full integrity check. The system recalculates the hashes from the genesis block forward; any manual manipulation of a historical row will cause a cascading hash mismatch, immediately flagging the database as compromised.

### 9.4 Exporting Mechanisms
To support external compliance auditing, the Audit Log module exposes dedicated export endpoints. Authorized Admins can query the logs with time-bound or category-bound filters and export the immutable records to standard `.CSV` or visually formatted `.PDF` reports directly from the frontend dashboard.

---

## Chapter 10: Disaster Recovery & Data Portability

### 10.1 System Snapshot Architecture
FASA provides a comprehensive Disaster Recovery (DR) module designed to snapshot the complete, point-in-time state of the application. Because the architecture relies on interconnected data stores (SQLite, Qdrant, and Host Filesystem), the snapshot mechanism ensures holistic synchronization.

A full snapshot captures:
1.  **Relational State**: The complete `fasa_system.db` SQLite file (User accounts, audit logs, document metadata).
2.  **Physical Artifacts**: The entire `data/raw_sops/` directory containing the source PDFs.
3.  **Vector Indices**: A native Qdrant snapshot generated via Qdrant's REST API (`POST /collections/fasa_sops/snapshots`), containing the exact vector and payload state.

### 10.2 Snapshot Assembly (`tar.gz`)
When an Admin triggers a backup, the backend asynchronously marshals these three components into a temporary staging directory on the host. Once all components are verified, the backend compresses them into a single, cohesive `.tar.gz` archive (e.g., `fasa_snapshot_20260620.tar.gz`). This archive is then streamed directly to the administrator's browser for off-site secure storage.

### 10.3 Restoration & Atomicity
The restoration pipeline is engineered for atomicity to prevent "split-brain" states where the vector database falls out of sync with the relational database.

**Restore Workflow:**
1.  **System Lock**: Upon receiving a snapshot upload, the API engages a global lock, temporarily halting new PDF uploads or generative chat queries.
2.  **Unpacking**: The `.tar.gz` archive is extracted into a staging directory.
3.  **Qdrant Recovery**: The backend invokes the Qdrant API (`PUT /collections/fasa_sops/snapshots/recover`) utilizing the extracted Qdrant snapshot file.
4.  **Filesystem Swap**: The existing `fasa_system.db` and `raw_sops/` directories are securely swapped with the archived versions.
5.  **Validation**: A brief consistency check runs to ensure SQLite document hashes align with available PDFs.
6.  **Unlock**: The global lock is released.

**Rollback**: If any stage of the restoration fails (e.g., Qdrant rejects the snapshot due to a schema mismatch), the backend catches the exception, deletes the staging files, reverts to the original pre-restore state, and issues a `SYSTEM_RESTORE_FAILED` audit log.

---

## Chapter 11: Dynamic Configuration Management

### 11.1 The `system_config` Key-Value Store
Enterprise environments require the ability to fine-tune AI behaviors, session lifetimes, and security thresholds without initiating costly container rebuilds or system downtimes. FASA addresses this by separating static orchestration variables (stored in `.env`) from dynamic application parameters (stored in the SQLite `system_config` table).

Examples of dynamically managed configurations include:
*   **LLM Parameters**: `llm_temperature`, `max_retrieval_chunks`.
*   **Security Parameters**: `session_timeout_minutes`, `password_expiration_days`, `max_failed_logins`.
*   **RAG Parameters**: `hybrid_search_alpha`.

### 11.2 Hot-Reloading via FastAPI
The backend implements a lightweight caching layer to avoid querying the SQLite database for configuration values on every single API call. 

When the backend starts, it caches the `system_config` table into memory. When an Administrator modifies a value via the UI, the backend processes the update, writes the new value to the database, and immediately invalidates/updates the in-memory cache. Subsequent requests across the application instantaneously utilize the updated parameters without requiring a FastAPI server restart.

### 11.3 Admin Configuration Dashboard
The frontend exposes these parameters via a dedicated "System Configuration" dashboard restricted to the `Admin` role. 

**Validation & Security**:
The frontend enforces strict validation rules before allowing submission (e.g., ensuring `llm_temperature` remains a float between 0.0 and 1.0). Because modifying system behavior constitutes a critical action, saving configuration changes triggers the `GmpSignatureModal`. The Admin must provide their password and a justification, resulting in an indelible `CONFIG_UPDATE` record in the tamper-evident audit trail capturing both the old and new parameter values.

---

## Chapter 12: React Frontend Architecture

### 12.1 Component Architecture & State Management
The FASA frontend is a Single Page Application (SPA) built using React 18 and Vite. The architecture heavily relies on functional components and modern React Hooks.

**State Management**:
Rather than implementing heavy third-party state managers like Redux, FASA utilizes React's native Context API combined with standard local component state. 
*   **`AuthContext`**: Manages the global authentication state. It decodes the JWT on initialization, stores the user's role and identity, and exposes `login`, `logout`, and session refresh functions to the entire component tree.

**Styling**: 
UI components are styled utility-first via TailwindCSS, allowing for rapid, consistent design system implementation without the overhead of maintaining sprawling cascading stylesheets.

### 12.2 API Service Layer & Interceptors
All HTTP communication with the backend is abstracted into a dedicated service layer utilizing the `axios` library.

**Axios Interceptors**:
An Axios instance is configured with request and response interceptors to handle security tokens automatically:
*   **Request Interceptor**: Extracts the current JWT from `localStorage` and attaches it to the `Authorization: Bearer` header of every outgoing API call.
*   **Response Interceptor (Token Renewal)**: Inspects incoming responses for the `X-Renewed-Token` header. If present, it seamlessly overwrites the aging token in storage, implementing the sliding session mechanism.
*   **Response Interceptor (Auto-Logout)**: If an API call returns an HTTP 401 Unauthorized (e.g., token expired because the user was idle), the interceptor catches the error, purges local storage, and forcibly redirects the user to the login screen.

### 12.3 Real-time Chat Interface
The core user interaction point is the `ChatInterface` component. 

When a user submits a prompt, the component appends a temporary "Thinking..." bubble to the local chat state. FASA utilizes standard HTTP Request/Response patterns rather than WebSockets. Given the potential latency of the RAG pipeline (retrieval + LLM generation), the frontend relies on Vite/React's asynchronous rendering to keep the UI responsive while awaiting the structured JSON payload containing the final answer and citation metadata.

### 12.4 Citation Tooltips
To fulfill the compliance requirement for traceability, the frontend implements an interactive citation system. 

When the chat response is received, the frontend parses the structured JSON citations. It maps these citations to the corresponding numbered reference tags `[1]`, `[2]` within the markdown-rendered text block. The UI utilizes a tooltip or popover library to render these tags as interactive badges. Hovering or clicking a badge overlays a card displaying the extracted `parent_context` text from the source PDF, ensuring the user can instantly verify the LLM's claim without leaving the chat interface.

---

## Chapter 13: Security Architecture

### 13.1 Network Isolation Defense
The fundamental security boundary for FASA relies on strict Docker network isolation. 
*   **No Exposed Backend Services**: The `docker-compose.yml` ensures that neither the FastAPI backend (port 8000) nor the Qdrant vector database (port 6333) binds to any host interfaces. 
*   **Single Ingress Point**: The Nginx container is the sole ingress point exposed to the host machine (mapping internal port 80 to host port 3000). Nginx acts as a reverse proxy, inspecting and sanitizing incoming requests before forwarding them to the internal `fasa_net` bridge network. This completely prevents direct external abuse of the raw API endpoints.
*   **CORS Abstraction**: Because the frontend SPA and the backend API are both served from the same origin (port 3000) via Nginx routing (`/` for SPA, `/api/` for FastAPI), complex Cross-Origin Resource Sharing (CORS) vulnerabilities and configurations are entirely bypassed.

### 13.2 Application Layer Security
*   **Authentication**: Stateless JWT implementation signed via HMAC-SHA256. Tokens are passed exclusively via the `Authorization: Bearer` HTTP header to prevent CSRF vulnerabilities associated with cookie-based sessions.
*   **Password Security**: `bcrypt` hashing with built-in salting. Strict regex constraints prevent injection strings (`^[\x21-\x7EòàùÒÀÙ]+$`).
*   **Input Validation**: FastAPI tightly integrates with Pydantic. Every incoming API payload is cast to a strict Pydantic model. Requests containing extraneous parameters or mismatched data types (e.g., providing a string where an integer is expected) are automatically rejected with an HTTP 422 Unprocessable Entity response before they ever touch the business logic.

### 13.3 Data Layer Security
*   **Persistence Isolation**: All persistent data resides in host bind-mounts or named volumes managed by Docker. This prevents catastrophic data loss in the event of a container crash or redeployment.
*   **SQL Injection Prevention**: The backend relies on standard parameterized execution provided by Python's `sqlite3` library. User inputs are never directly concatenated into SQL strings, rendering SQL injection virtually impossible.

---

## Chapter 14: API Reference

### 14.1 REST API Philosophy
The FASA backend implements a standard RESTful API architecture. Responses are returned in standard JSON formats, utilizing standard HTTP status codes (`200 OK`, `401 Unauthorized`, `403 Forbidden`, `422 Unprocessable Entity`, `500 Internal Server Error`). All protected routes require a valid JWT passed in the `Authorization: Bearer <token>` header.

### 14.2 Key Endpoints Summary
*This is a condensed reference table intended for high-level technical understanding.*

| Method | Endpoint Path | Required Role | Primary Function |
|---|---|---|---|
| **POST** | `/auth/login` | None | Validates credentials, returns JWT. |
| **POST** | `/auth/verify-signature` | *Varies* | Validates password/justification for GMP critical actions. |
| **POST** | `/rag/query` | Operator | Accepts user prompt, performs hybrid search, returns LLM generated answer and citations. |
| **GET** | `/sops/search` | Operator | Executes a sparse BM25 keyword search directly against Qdrant, bypassing LLM. |
| **GET** | `/sops` | Operator | Lists all active SOP documents. |
| **POST** | `/sops/upload` | QA Operator | Accepts multipart form data (PDF), validates hash, and queues for ingestion. |
| **DELETE** | `/sops/{sop_id}` | Admin | Requires GMP signature. Permanently deletes document from SQLite, Qdrant, and filesystem. |
| **GET** | `/admin/audit-logs` | Admin | Fetches paginated, tamper-evident audit trail records. |
| **GET** | `/admin/config` | Admin | Retrieves dynamic system configuration parameters. |
| **PUT** | `/admin/config` | Admin | Requires GMP signature. Updates dynamic configurations and hot-reloads backend state. |
| **POST** | `/admin/snapshot/export` | Admin | Requires GMP signature. Compiles and streams a `.tar.gz` full system backup. |
| **POST** | `/admin/snapshot/restore`| Admin | Requires GMP signature. Accepts `.tar.gz`, locks system, and atomically restores system state. |

---

## Appendix A: Complete Environment Variable Reference

This table enumerates all environment variables required for the Docker orchestration, typically defined in the `.env` file at the root of the project.

| Variable Name | Required | Default Value | Target Service | Description |
|---|---|---|---|---|
| `FASA_FRONTEND_PORT` | Yes | `3000` | Nginx Proxy | The external port bound to the host machine for user access. |
| `JWT_SECRET` | Yes | `supersecret` | FastAPI Backend | Cryptographic key used to sign and decode authentication tokens. Must be a strong, randomly generated string in production. |
| `OLLAMA_URL` | Yes | `http://host.docker.internal:11434` | FastAPI Backend | URL pointing to the host-level Ollama service executing LLM and embedding models. |
| `QDRANT_URL` | Yes | `http://qdrant:6333` | FastAPI Backend | Internal Docker DNS route to the Qdrant vector database container. |
| `QDRANT_HOST` | No | `qdrant` | FastAPI Backend | Hostname alias for Qdrant connection configurations. |
| `HF_HUB_DISABLE_TELEMETRY`| No | `1` | FastAPI Backend | Disables HuggingFace telemetry pings when downloading embedding or reranker models. |

---

## Appendix B: Config Key Reference

This table enumerates the dynamic configuration keys stored within the `system_config` SQLite table, managed via the Admin Dashboard.

| Key Name | Data Type | Default | Range/Constraints | Description |
|---|---|---|---|---|
| `llm_temperature` | Float | `0.1` | `0.0` - `1.0` | Controls LLM creativity. Lower values produce more deterministic, factual RAG outputs essential for compliance. |
| `max_retrieval_chunks` | Integer | `20` | `1` - `50` | The *Top-K* chunks initially retrieved from Qdrant during a hybrid search before reranking occurs. |
| `top_n_reranked` | Integer | `5` | `1` - `20` | The final number of context chunks passed into the LLM prompt. Limits token consumption. |
| `hybrid_search_alpha` | Float | `0.5` | `0.0` - `1.0` | Weighting between Dense (1.0) and Sparse (0.0) vector retrieval. `0.5` provides an equal balance. |
| `session_timeout_minutes` | Integer | `60` | `>= 15` | Total valid lifespan of a JWT token before auto-logout or sliding renewal occurs. |
| `password_expiration_days`| Integer | `90` | `>= 1` | Forces a mandatory password reset after this duration has elapsed. |
| `max_failed_logins` | Integer | `3` | `>= 1` | Number of consecutive failed password attempts before an account is locked. |
| `enable_audit_export` | Boolean | `true` | `true`/`false` | Toggles the visibility and availability of the Audit Log CSV/PDF export endpoints. |

---

## Appendix C: Audit Event Reference

This table enumerates the specific events permanently recorded in the `audit_logs` table.

| Category | Event Action | Trigger Condition | Typical Payload/Context |
|---|---|---|---|
| **AUTH** | `LOGIN_SUCCESS` | User provides correct credentials. | N/A |
| **AUTH** | `LOGIN_FAILED` | User provides incorrect credentials. | `{"username_attempted": "user_id"}` |
| **AUTH** | `LOGOUT` | User explicitly clicks logout. | N/A |
| **AUTH** | `ACCOUNT_LOCKED` | Failed logins exceed `max_failed_logins`. | `{"threshold": 3}` |
| **AUTH** | `ACCOUNT_UNLOCKED` | Admin resets the lockout flag. | `{"admin_id": "admin_user"}` |
| **AUTH** | `PASSWORD_CHANGED` | User successfully updates password. | N/A |
| **AUTH** | `PASSWORD_RESET_FORCED`| Admin toggles the force reset flag. | `{"admin_id": "admin_user"}` |
| **AUTH** | `EMERGENCY_OVERRIDE_USED`| Super Admin uses hardcoded fallback key. | `{"ip_used": "192.168.1.x"}` |
| **SOP** | `UPLOAD_PENDING` | PDF uploaded, awaiting ingestion. | `{"filename": "SOP.pdf", "hash": "..."}` |
| **SOP** | `INGESTION_STARTED` | Background task begins chunking/embedding. | `{"sop_id": "0001"}` |
| **SOP** | `INGESTION_SUCCESS` | Vectors successfully upserted to Qdrant. | `{"chunks_created": 45}` |
| **SOP** | `INGESTION_FAILED` | Unrecoverable error during OCR or embedding.| `{"error": "PDF corrupt header"}` |
| **SOP** | `METADATA_UPDATED` | QA Operator edits Title or Version manually.| `{"old_title": "...", "new_title": "..."}` |
| **SOP** | `DELETED_ACTIVE` | Admin securely deletes an indexed SOP. | Justification string required. |
| **SOP** | `DELETED_QUARANTINED` | Admin deletes a Failed/Pending SOP. | Justification string required. |
| **CONFIG** | `CONFIG_UPDATED` | Admin modifies a system parameter. | `{"key": "llm_temp", "old": "0.1", "new": "0.3"}` |
| **CONFIG** | `FEATURE_FLAG_TOGGLED` | Admin toggles a boolean configuration. | `{"key": "audit_export", "state": "false"}` |
| **SYSTEM** | `SNAPSHOT_EXPORTED` | Admin downloads `.tar.gz` DR backup. | `{"size_mb": 150}` |
| **SYSTEM** | `SYSTEM_RESTORE_STARTED`| Admin initiates atomic snapshot restore. | Justification string required. |
| **SYSTEM** | `SYSTEM_RESTORE_SUCCESS`| Restore completes and locks are released. | `{"snapshot_date": "2026-06-20"}` |
| **SYSTEM** | `SYSTEM_RESTORE_FAILED` | Restore fails and system rolls back. | `{"error": "Qdrant schema mismatch"}` |
| **SYSTEM** | `DB_INTEGRITY_CHECKED` | Admin initiates hash chain validation. | `{"status": "Valid", "rows": 1050}` |

---

## Appendix D: Error Code Reference

This table defines standard HTTP error codes returned by the FASA API and their common resolutions.

| HTTP Code | Name | Cause | Resolution / Frontend Action |
|---|---|---|---|
| **400** | Bad Request | Malformed JSON syntax, missing multipart boundary, or an uploaded PDF is physically corrupted. | Ensure exact adherence to API schemas. Frontend displays localized error toast. |
| **401** | Unauthorized | Missing JWT, invalid signature, or token has expired beyond sliding window. | Intercepted globally by Axios. Purges `localStorage` and redirects to `/login`. |
| **403** | Forbidden | 1. Insufficient RBAC role for the endpoint.<br>2. `PASSWORD_EXPIRED` (TTL elapsed).<br>3. `ADMIN_RESET_REQUIRED` flag is true. | 1. Navigate user to dashboard.<br>2 & 3. Redirect user to forced password renewal screen. |
| **404** | Not Found | Requested SOP ID or User ID does not exist in the SQLite database. | Verify the ID. Frontend shows "Resource Not Found" UI state. |
| **422** | Unprocessable Entity | Pydantic validation failure. E.g., passing a string to an integer field, or missing required fields. | Inspect response body for exact missing keys. Developer intervention required. |
| **429** | Too Many Requests | Rate limiting threshold exceeded (typically applied to auth/login routes). | Pause requests. Implement exponential backoff. |
| **500** | Internal Server Error | Unhandled Python exception, file system permission error, or Ollama generation timeout. | Check Docker container logs (`docker logs fasa_backend`). |
| **503** | Service Unavailable | Downstream service (Qdrant or Ollama) unreachable or failing health checks. | Execute `fasa_start.bat` or verify host Ollama daemon is running. |
