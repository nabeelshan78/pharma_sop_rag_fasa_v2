# FASA — Fast AI SOP Assistant

**Production Deployment & Operations Guide**

FASA is a secure, fully local Retrieval-Augmented Generation (RAG) system built for the pharmaceutical industry. It ingests Standard Operating Procedures (SOPs), indexes them into a vector database, and provides high-accuracy semantic Q&A using local LLMs. **No data ever leaves your network.**

---

## Table of Contents

1. [Key Features](#key-features)
2. [System Architecture](#system-architecture)
3. [Hardware Requirements](#hardware-requirements)
4. [Prerequisites](#prerequisites)
5. [AI Model Setup](#ai-model-setup)
6. [Quick Start — One-Click Deployment](#quick-start--one-click-deployment)
7. [First-Time Login & Initial Setup](#first-time-login--initial-setup)
8. [User Guide](#user-guide)
9. [User Roles & Permissions](#user-roles--permissions)
10. [Configuration Reference](#configuration-reference)
11. [Daily Operations](#daily-operations)
12. [Disaster Recovery](#disaster-recovery)
13. [Troubleshooting](#troubleshooting)
14. [Complete Uninstallation](#complete-uninstallation)
15. [Security Considerations](#security-considerations)
16. [Technology Stack](#technology-stack)
17. [Project Structure](#project-structure)
18. [Port Reference](#port-reference)
19. [Hardware-Bound Secure Deployment](#hardware-bound-secure-deployment)

---

## Key Features

| Feature | Description |
|---------|-------------|
| **100% Local & Private** | All AI inference runs on-premise via Ollama. All data stays on your machine. No cloud dependencies. |
| **Multi-Language Support** | Automatically detects and processes SOPs in English, German, Italian, Portuguese, and Spanish. |
| **Semantic AI Chat** | Ask questions in natural language. The system retrieves relevant SOP content and generates cited answers. |
| **Citation Engine** | Every AI-generated answer includes precise citations — source document + page number. |
| **Hybrid Search** | Combines semantic vector search with keyword-based retrieval for maximum accuracy. |
| **Smart Ingestion** | Deduplicates content, handles version conflicts (v1.0 vs v2.0), cleans PDF noise (headers/footers/stamps). |
| **OCR Processing** | Automatically extracts text from scanned/image-based PDFs using Tesseract OCR. |
| **Role-Based Access (RBAC)** | Granular permissions for Super Admins, Admins, QA Operators, and Operators. |
| **Full Audit Trail** | Every action is logged with user, timestamp, IP address, and device info. Exportable to CSV/PDF. |
| **GMP e-Signatures** | Password-verified digital signatures for critical operations (ingestion, config changes). |
| **Disaster Recovery** | Full system export/import as compressed snapshots (database + vector store + files). |
| **Sliding Sessions** | JWT-based authentication with automatic session extension on activity. |
| **Account Security** | Failed login lockout, password expiration policies, forced password resets, account deactivation. |
| **Single-Command Deployment** | One double-click of `fasa_start.bat` boots the entire system. |
| **LAN Access** | Host on one machine, access from any browser on the local network. |
| **Hardware-Bound Encryption** | PyArmor-based code obfuscation and hardware DRM for secure distribution to End Users. |

---

## System Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        HOST MACHINE (PC-A)                          │
│                                                                     │
│  ┌───────────────────── Docker Compose ──────────────────────────┐  │
│  │                                                               │  │
│  │   ┌──────────┐     ┌──────────────┐     ┌────────────────┐   │  │
│  │   │  Nginx   │────▶│   FastAPI     │────▶│    Qdrant      │   │  │
│  │   │  :3000   │     │   Backend     │     │  Vector DB     │   │  │
│  │   │          │     │   :8000       │     │  :6333         │   │  │
│  │   │ (React   │     │              │     │                │   │  │
│  │   │  SPA)    │     │  ┌─────────┐ │     │  ┌──────────┐  │   │  │
│  │   └──────────┘     │  │Tesseract│ │     │  │qdrant_data│  │   │  │
│  │                    │  │  OCR    │ │     │  │ (volume)  │  │   │  │
│  │                    │  └─────────┘ │     │  └──────────┘  │   │  │
│  │                    └──────┬───────┘     └────────────────┘   │  │
│  │                           │                                   │  │
│  └───────────────────────────┼───────────────────────────────────┘  │
│                              │ host.docker.internal                  │
│                    ┌─────────▼─────────┐                            │
│                    │    Ollama (GPU)    │                            │
│                    │    :11434          │                            │
│                    │  ┌──────────────┐ │                            │
│                    │  │ llama3.1:8b  │ │                            │
│                    │  │ nomic-embed  │ │                            │
│                    │  └──────────────┘ │                            │
│                    └───────────────────┘                            │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
        ▲               ▲               ▲
        │               │               │
   ┌────┴────┐    ┌─────┴────┐    ┌─────┴────┐
   │  PC-A   │    │  PC-B    │    │  PC-C    │
   │ Browser │    │ Browser  │    │ Browser  │
   │localhost│    │ LAN IP   │    │ LAN IP   │
   └─────────┘    └──────────┘    └──────────┘
```

**Data Flow:**
1. User opens browser → hits Nginx (port 3000)
2. Nginx serves the React SPA and reverse-proxies `/api/*` → FastAPI backend
3. Backend queries Qdrant for relevant SOP chunks (vector similarity)
4. Backend sends the query + retrieved context to Ollama (on-host GPU)
5. Ollama generates a cited answer → flows back to the browser

> **Important:** Port 3000 (Nginx) is the **only** port exposed to users. The FastAPI backend (port 8000) and Qdrant (port 6333) run exclusively inside the Docker internal network and are not directly accessible from the host machine. All API traffic is securely routed through the Nginx reverse proxy.

---

## Hardware Requirements

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| **CPU** | 4 cores | 8+ cores |
| **RAM** | 16 GB | 32 GB |
| **GPU** | — | NVIDIA GPU with 8+ GB VRAM (for faster LLM inference) |
| **Storage** | 20 GB free | 50+ GB free (models + SOPs + vector DB) |
| **OS** | Windows 10/11 (64-bit) | Windows 11 |
| **Network** | Ethernet/WiFi LAN | Ethernet (for multi-machine access) |

> **Note:** FASA works without a GPU — Ollama will use CPU inference, but responses will be significantly slower.

---

## Prerequisites

Install the following **on the host machine** (the PC that will run FASA):

### 1. Docker Desktop
- **Download:** [https://www.docker.com/products/docker-desktop/](https://www.docker.com/products/docker-desktop/)
- Install and **ensure it is running** (look for the Docker icon in the system tray).
- **Crucial Setup Step:** Building the AI environment requires significant memory. To prevent crashes, you must increase Docker's memory limit:
  1. Open your Windows File Explorer and go to your User folder (e.g., `C:\Users\YourName`). Or press `Win + R`, type `%userprofile%`, and press Enter.
  2. Copy the `.wslconfig` file provided in this FASA folder and paste it directly into your User folder.
  3. Restart your computer, or quit Docker Desktop → run `wsl --shutdown` in a terminal → relaunch Docker Desktop.
- **Verify:** Open a terminal and run:
  ```
  docker --version
  ```

### 2. Ollama (AI Engine)
- **Download:** [https://ollama.com/download](https://ollama.com/download)
- Install and let it run as a background service (system tray icon).
- **Verify:** Open a terminal and run:
  ```
  ollama --version
  ```

### 3. Configure Ollama for Network Access
By default, Ollama only listens on `localhost`. Since the FASA backend runs inside a Docker container, it needs to reach Ollama via the Docker network bridge. You must tell Ollama to listen on all interfaces:

1. Open a terminal and run:
   ```
   setx OLLAMA_HOST "0.0.0.0"
   ```
2. **Restart Ollama** — right-click the Ollama icon in the system tray → **Quit**, then relaunch it.

> ⚠️ **Security Note:** This allows any machine on your local network to access Ollama. See the [Security Considerations](#security-considerations) section for details.

> **Note:** The system also uses **Tesseract OCR** for reading scanned PDFs, but this is installed **automatically** inside the Docker container. No manual installation is required.

### 4. Python (3.10+) — Required Only for Secure Builds
- **Download:** [https://www.python.org/downloads/](https://www.python.org/downloads/)
- **Verify:** `python --version`
- **When is this needed?** Python is required **only** if you want to generate hardware-encrypted secure delivery packages using `build_secure_delivery.py`. You do **not** need Python to run the raw source code (Docker handles everything).

### 5. Node.js (v18+) — Required Only for Secure Builds
- **Download:** [https://nodejs.org/](https://nodejs.org/)
- **Verify:** `node -v` and `npm -v`
- **When is this needed?** Node.js is required **only** during the secure packaging process, because `build_secure_delivery.py` compiles the React frontend locally before packaging it. You do **not** need Node.js to run the raw source code (Docker handles everything).

---

## AI Model Setup

FASA requires two AI models. Open your terminal and download them:

```bash
# 1. Chat/Reasoning Model (~4.7 GB)
ollama pull llama3.1:8b

# 2. Embedding Model — for semantic search (~670 MB)
ollama pull nomic-embed-text-v2-moe
```

**Verify both models are installed:**

```bash
ollama list
```

You should see both `llama3.1:8b` and `nomic-embed-text-v2-moe` in the output.

---

## Quick Start — One-Click Deployment

Once all prerequisites are installed:

1. **Open Docker Desktop** and wait for it to fully start.
2. **Ensure Ollama is running** (system tray icon should be visible).
3. **Double-click `fasa_start.bat`** in the project root folder.

The startup script will:
- ✅ Verify Docker is running
- ✅ Check Ollama connectivity and model availability
- ✅ Auto-detect your machine's LAN IP address
- ✅ Build and start all Docker containers (Tesseract OCR is installed automatically)
- ✅ Wait for the backend to finish initializing (may take minutes on first boot)
- ✅ Display your access URLs

```
 ========================================================
  FASA has started successfully!
 ========================================================

  Local Access:    http://localhost:3000
  Network Access:  http://192.168.1.50:3000

  Useful Commands:
    View logs:     docker logs fasa_backend -f
    Stop FASA:     fasa_stop.bat
    Uninstall:     fasa_uninstall.bat

  [INFO] To shut down the system cleanly and prevent background 
  processes from running, always use fasa_stop.bat.

 ========================================================
```

> **First boot** takes longer because Docker needs to download base images, build the containers, and download the neural embedding model (~670 MB). Subsequent boots are much faster as everything is cached in Docker volumes.

> **Tip:** If the startup appears stuck for an unusually long time (e.g., the download freezes), close the terminal, run `fasa_stop.bat`, and then run `fasa_start.bat` again. This will resume the download from where it left off.

---

## First-Time Login & Initial Setup

### 1. Open the Application
Navigate to `http://localhost:3000` (or the Network URL from another machine on the same LAN).

### 2. Log In
The system creates a Super Admin account on first boot:

| Field | Value |
|-------|-------|
| **Username** | `` |
| **Password** | `` |

> **Mandatory password change at first login:** the Super Admin account is created with this initial password only. The first sign-in with it opens a **Set Your Password** screen instead of the application — the Super Admin cannot be used until you choose your own password. Then sign in with the new password. This is required only once: later sign-ins are not forced to change the password again. (An existing installation whose Super Admin still uses the initial password also asks for the change at its next sign-in.)

> **Super Admin emergency key (created at the first start):** each installation generates its own emergency key for a *locked* Super Admin account. It is stored only as a one-way hash and shown once, in the file `data\FASA_EMERGENCY_KEY.txt` in the FASA folder (`fasa_start.bat` points to it). **Store the key in a safe, controlled place, then delete the file.** If the Super Admin account is ever locked, sign in as the Super Admin with this key instead of the password, then unlock the account in User Management (every use is recorded in the audit trail). If the key is lost, anyone with access to the FASA server can create a new one (the old key stops working; the new key is written to the same file): `docker exec fasa_backend python -m src.auth.emergency_key --regenerate`

### 3. Upload Your First SOPs
1. Click **SOP Management** in the sidebar.
2. Click **Upload** and select one or more PDF files.
3. Click **Ingest Pending Files** to process and index them.
4. Wait for the progress bar to reach 100%.

### 4. Start Chatting
1. Click **Chat** in the sidebar.
2. Type a question about your uploaded SOPs.
3. The AI will respond with an answer and precise citations.

---

## User Guide

### Chat Interface
- Type natural language questions about your SOPs.
- Toggle **Query Rewriting** to let the AI reformulate your question for better retrieval accuracy.
- Select a **Target Language** to receive answers in a specific language.
- Every answer includes clickable **citations** linking to source documents and pages.
- Chat history is preserved during your session.

### SOP Management Dashboard
- **Upload** PDF files (single or batch).
- **Ingest** pending files to process and index them into the vector database.
- **Activate/Deactivate** approved SOPs without deleting them — deactivated SOPs are excluded from search results. Documents in *Pending Review* cannot be activated with this switch. **Only one version of a document can be active** (versions are identified by their verified document number): a version cannot be activated while another version of the same document is active — deactivate the active version first.
- **Delete** SOPs permanently (with GMP e-signature confirmation).
- **Approval gate — Verify Metadata (mandatory e-signature)** — ingestion and approval are two separate steps. Ingestion never activates a document: every newly ingested document is placed in **Pending Review**, and the AI cannot retrieve it (Chat and Key Terms only search *Active* documents). A *Verify Extracted Metadata* window then opens so you can correct the document number, title, or version. It cannot be skipped or closed: the metadata must be approved with an electronic signature (User ID + password + justification). Document number, title and version are mandatory: placeholder values such as "Unknown" or "N/A" and blank fields are refused (the version is free text, e.g. 0.4, 0-6 or Rev. B, but must be filled in), and nothing is approved until every document to be approved has valid metadata. Only that signed approval makes the documents **Active**; if a newer approved version of the same document already exists, the approved document becomes *Inactive*, and an approved newer version automatically supersedes older ones. Until it is signed, the window re-opens whenever SOP Management is opened, and a new ingestion cannot be started.
- View ingestion status, document language, and version history.

### Audit Trail
- View a chronological log of every significant action in the system.
- Filter by date range, user, event category, or action type.
- **Time zone:** times are shown in the local time zone of the PC viewing the page (the zone is shown above the table). Every record is stored in UTC, which is part of its tamper-evident record hash; the CSV export contains both the stored UTC time and the local time, and the PDF export shows local time and names the time zone.
- **Export** audit logs as CSV or PDF for regulatory compliance.
- Events include: logins, logouts, SOP uploads, ingestions, deletions, config changes, user management actions.

### User Management (Admin)
- The **Super Admin** account (`root`) is listed only for the Super Admin. Other administrators do not see it in User Management and cannot change it.
- **Create** new user accounts with assigned roles.
- **Lock/Unlock** accounts (e.g., after failed login attempts). Users cannot lock or unlock their own account — with one exception: a locked **Super Admin**, after signing in with the installation's emergency key (see *First-Time Login*), can **unlock their own account** here (e-signature + justification, recorded in the audit trail). Afterwards the normal password works again.
- **Activate/Deactivate** accounts permanently.
- **Force Password Reset** — flag an account to require a new password on next login.
- **Delete** users (with justification).

### System Configuration
- **Session Timeout** — how long before inactive users are logged out.
- **Max Failed Logins** — lockout threshold for brute-force protection.
- **Password Expiration** — force periodic password changes (days).
- **Min Password Length** — enforce strong passwords.
- **Admin Deletion Rights** — toggle whether Admins can delete users.
- **Feature Flags** — enable/disable system features.

### Advanced Configuration (Super Admin)
- Edit the **LLM System Prompt** — customize how the AI reasons about SOPs.
- Adjust **Retrieval Parameters** — top-K results, reranking depth, hybrid search alpha.
- Configure **Document/Version Prefixes** — adapt metadata extraction for your SOP naming conventions.
- Modify **LLM Temperature** and **Context Window** settings.

### Disaster Recovery
- **Export** — download a complete system snapshot (SQLite database + Qdrant vectors + raw SOPs) as a compressed `.tar.gz` file.
- **Import** — restore from a previously exported snapshot. The system locks during import, restarts automatically, and forces all users to re-authenticate.

---

### Logo & Version
- The FASA logo is shown in the sidebar, on the login page, on the Chat start screen and as the browser tab icon. The version (**v1.0**) is shown next to the name in the sidebar and on the login page.
- **To use your own logo:** replace `frontend/public/branding/logo.svg` with your SVG file (same name), **or** copy a PNG image to `frontend/public/branding/logo.png` (a `logo.png` is used instead of `logo.svg` when present). Any size or shape works — the image is scaled to fit without distortion; a square image looks best. Then restart FASA with `fasa_start.bat` (it rebuilds the interface). The browser tab icon always uses `logo.svg`. In the encrypted secure delivery package (built with `build_secure_delivery.py`) the interface is already built: replace the logo in `frontend/dist/branding/` instead, then restart with `fasa_start.bat`.

---

## User Roles & Permissions

| Role | Chat | SOP Upload/Ingest | SOP Delete | User Management | System Config | Advanced Config | Audit Trail |
|------|:----:|:-----------------:|:----------:|:---------------:|:-------------:|:---------------:|:-----------:|
| **FASA Super Admin** | YES | YES | YES | YES | YES | YES | YES |
| **Admin** | YES | YES | YES | YES | YES | NO | YES |
| **QA Operator** | YES | YES | YES | NO | NO | NO | YES |
| **Operator** | YES | NO | NO | NO | NO | NO | NO |

---

## Configuration Reference

### Environment Variables (`.env` in project root)

| Variable | Default | Description |
|----------|---------|-------------|
| `FASA_FRONTEND_PORT` | `3000` | Port for the web interface (the only port exposed to users). |
| `FASA_QDRANT_PORT` | `6333` | Port for the Qdrant vector database (internal Docker use only). |

### Backend Environment (set automatically by Docker Compose)

| Variable | Docker Value | Description |
|----------|-------------|-------------|
| `QDRANT_URL` | `http://qdrant:6333` | Qdrant connection URL (Docker internal DNS). |
| `OLLAMA_URL` | `http://host.docker.internal:11434` | Ollama connection URL (bridged to host). |
| `JWT_SECRET` | From root `.env` | Inherited from the root configuration. |
| `FASA_REQUIRE_DRM` | `true` (secure builds only) | Activates the hardware heartbeat lock. Not set in raw source code mode. |

### Key Backend Settings (configurable via System Config UI)

| Setting | Default | Description |
|---------|---------|-------------|
| `session_timeout_minutes` | `30` | Minutes of inactivity before session expires. |
| `max_failed_logins` | `3` | Failed login attempts before account lockout. |
| `password_expiration_days` | `90` | Days before a password must be changed. |
| `min_password_length` | `5` | Minimum character count for passwords. |

---

## Daily Operations

### Starting FASA
```
Double-click: fasa_start.bat
```
Or from a terminal in the project root:
```bash
fasa_start.bat
```

### Stopping FASA
- **Option A:** Press any key in the `fasa_start.bat` terminal window.
- **Option B:** Double-click `fasa_stop.bat`.
- **Option C:** Run from terminal:
  ```bash
  docker compose down
  ```

All data is preserved across restarts.

### Restarting FASA
Stop and start again. Data and configuration persist in the Docker volumes and mounted `data/` folder.

### Viewing Logs
```bash
# Backend logs (API, RAG engine, ingestion pipeline)
docker logs fasa_backend -f

# Frontend logs (Nginx access/error)
docker logs fasa_frontend -f

# Qdrant logs (vector database)
docker logs fasa_qdrant -f
```

### Checking Service Health
```bash
# Check health through the Nginx proxy (from the host machine)
curl http://localhost:3000/api/health

# Check Qdrant health (if Qdrant port is exposed)
curl http://localhost:6333/
```

> **Note:** The backend API (port 8000) is not directly accessible from your Windows host. All health checks and API calls should go through the Nginx proxy on port 3000 using the `/api/` prefix.

---

## Disaster Recovery

### Creating a Backup
1. Log in as a **Super Admin** or **Admin**.
2. Go to **System Configuration** in the sidebar.
3. Click **Export Snapshot**.
4. A `.tar.gz` file will be downloaded containing:
   - SQLite database (users, config, audit logs, document registry)
   - Qdrant vector database snapshot
   - All uploaded raw SOP files

### Restoring from a Backup
1. Log in as a **Super Admin** or **Admin**.
2. Go to **System Configuration** in the sidebar.
3. Click **Import Snapshot** and select your `.tar.gz` backup file.
4. Provide a justification for the restore action.
5. The system will:
   - Lock all operations during the restore
   - Replace the current database, vectors, and files with the backup
   - Automatically restart the backend
   - Force all users to re-authenticate

> ⚠️ **Warning:** Importing a snapshot is destructive — it replaces all current data with the backup's data.

---

## Troubleshooting

### Backend takes a long time to start
**Normal.** The first startup downloads and loads the neural embedding model (~670 MB) and connects to Qdrant and Ollama. Subsequent starts are faster as the model is cached in a persistent Docker volume.

> **Tip:** If the startup progress appears stuck (the elapsed time keeps increasing but the cache size stays the same), it may be a frozen download. Close the terminal, run `fasa_stop.bat`, then run `fasa_start.bat` again to resume.

### "Connection refused" when accessing from another machine
1. Verify both machines are on the same network.
2. Check Windows Firewall:
   - Open **Windows Defender Firewall** → **Allow an app through firewall**
   - Ensure **Docker Desktop** is allowed for **Private** networks.
3. Verify FASA is running: on the host machine, open `http://localhost:3000`.

### Chat returns "Neural Engine is OFFLINE"
1. Check if Ollama is running (system tray icon).
2. Verify Ollama is accessible: `curl http://localhost:11434/api/tags`
3. Verify `OLLAMA_HOST` is set to `0.0.0.0`:
   ```bash
   echo %OLLAMA_HOST%
   ```
   If empty or `127.0.0.1`, run `setx OLLAMA_HOST "0.0.0.0"` and restart Ollama.
4. Check backend logs: `docker logs fasa_backend`

### Ingestion fails or produces no results
1. Check the backend logs for errors: `docker logs fasa_backend`
2. Try uploading a simple text-based PDF first to rule out OCR issues.
3. If OCR-specific errors appear, verify Tesseract is working inside the container:
   ```bash
   docker exec fasa_backend tesseract --version
   ```

### "Port already in use" error
Another service is using the same port. Edit the `.env` file in the project root to change the frontend port:
```env
FASA_FRONTEND_PORT=3001
```
Then restart FASA.

### Docker build fails
1. Ensure Docker Desktop is running and has enough disk space.
2. Try clearing Docker's build cache:
   ```bash
   docker builder prune -f
   ```
3. Re-run `fasa_start.bat`.

### Qdrant container fails to start
1. Check Qdrant logs: `docker logs fasa_qdrant`
2. If the volume is corrupted, remove it (⚠️ deletes vector data):
   ```bash
   docker compose down -v
   ```

---

## Complete Uninstallation

### Safe Uninstall (Keep Your Data)
Run `fasa_uninstall.bat` and choose **Y** when asked to keep data. This removes:
- Docker containers, volumes, and images
- `node_modules/` and `dist/` folders
- Python `venv/` and `__pycache__/` folders

Your SOPs, database, and audit logs in the `data/` folder are **preserved**.

### Full Uninstall (Delete Everything)
Run `fasa_uninstall.bat` and choose **N** when asked to keep data. This removes everything above **plus**:
- `data/fasa_system.db` (users, config, audit logs)
- `data/raw_sops/` (uploaded PDF files)
- All processed and debug data

### Manual Cleanup (Optional)
The uninstaller does **not** remove Ollama AI models. To free that disk space:
```bash
ollama rm llama3.1:8b
ollama rm nomic-embed-text-v2-moe
```

To fully remove the project, delete the project folder after running the uninstaller.

---

## Security Considerations

### Network Exposure
| Component | Binding | Who Can Access |
|-----------|---------|---------------|
| FASA Web UI (Nginx) | `0.0.0.0:3000` | Any machine on the LAN |
| FASA Backend (FastAPI) | Docker internal only | Only accessible via Nginx reverse proxy (`/api/*`) |
| Qdrant DB | Docker internal only | Only accessible by the backend container |
| Ollama LLM | `0.0.0.0:11434` | Any machine on the LAN (when `OLLAMA_HOST=0.0.0.0`) |

---

## Technology Stack

| Layer | Technology | Purpose |
|-------|-----------|---------| 
| **Frontend** | React 18, Vite 5, Tailwind CSS 3 | Single-Page Application |
| **UI Serving** | Nginx (Alpine) | Static file server + API reverse proxy |
| **Backend** | Python 3.11, FastAPI, Uvicorn | REST API, business logic, auth |
| **Vector Database** | Qdrant | Semantic similarity search over SOP embeddings |
| **LLM Engine** | Ollama | Local GPU-accelerated inference |
| **Chat Model** | Llama 3.1 8B | Question answering and reasoning |
| **Embedding Model** | Nomic Embed Text v2 MoE | Semantic vector generation |
| **Reranker** | BAAI bge-reranker-base | Cross-encoder re-ranking of search results |
| **OCR** | Tesseract 5 + PyTesseract | Image/scan-based PDF text extraction |
| **PDF Processing** | pdfplumber, PyMuPDF (fitz) | Native PDF text and table extraction |
| **Auth** | JWT (python-jose), bcrypt | Stateless token authentication |
| **Database** | SQLite | User accounts, config, audit logs, document registry |
| **Orchestration** | Docker Compose | Single-command multi-service deployment |
| **Search Framework** | LlamaIndex | RAG pipeline orchestration |
| **Code Protection** | PyArmor 9 | Backend obfuscation + hardware-bound DRM |

---

## Project Structure

```
pharma_sop_rag_fasa/
│
├── fasa_start.bat                  ← One-click startup
├── fasa_stop.bat                   ← Graceful shutdown
├── fasa_uninstall.bat              ← Full uninstaller
├── docker-compose.yml              ← Service orchestration (Developer Mode — no DRM)
├── docker-compose.secure.yml       ← Service orchestration (Secure Mode — DRM enabled)
├── build_secure_delivery.py        ← Generates hardware-locked encrypted ZIP for End Users
├── README.md
├── .env                            ← Deployment configuration
├── .wslconfig                      ← Docker memory configuration (copy to user folder)
├── .dockerignore                   ← Build context exclusions
│
├── data/                           ← Persistent application data (mounted volume)
│   ├── fasa_system.db              ← SQLite database
│   ├── raw_sops/                   ← Uploaded PDF files
│
├── hardware_binding/               ← Hardware DRM tools
│   ├── get_machine_id.py           ← Extracts target PC's native MAC + Disk Serial via PyArmor
│   └── fasa_launcher.py            ← Heartbeat launcher (encrypted by build_secure_delivery.py)
│
├── backend/                        ← FastAPI Backend
│   ├── Dockerfile                  ← Container build recipe (Developer Mode)
│   ├── Dockerfile.secure           ← Container build recipe (Secure Mode — used by build script)
│   ├── requirements.txt            ← Python dependencies
│   ├── main.py                     ← API entry point (all routes)
│   └── src/
│       ├── config.py               ← Central configuration (URLs, paths, model settings)
│       ├── auth/                   ← Authentication & user management
│       ├── rag/                    ← RAG engine (retriever, generator, prompts)
│       ├── ingestion/              ← PDF loading, chunking, metadata extraction
│       ├── indexing/               ← Vector DB operations, embeddings
│       ├── audit/                  ← Audit trail logger
│       ├── disaster_recovery/      ← Export/import snapshots
│       └── utils/                  ← Utility functions
│
└── frontend/                       ← React Frontend
    ├── Dockerfile                  ← Multi-stage build: Node → Nginx (Developer Mode)
    ├── Dockerfile.secure           ← Nginx-only build: pre-compiled dist (Secure Mode)
    ├── nginx.conf                  ← Reverse proxy configuration
    ├── package.json                ← Node dependencies
    └── src/
        ├── App.jsx                 ← Router & layout
        ├── services/api.js         ← API client (Axios, all endpoints)
        ├── pages/                  ← Login, Chat, SOP Dashboard, Admin, Audit, Config
        └── components/             ← Sidebar, modals, file uploader, etc.
```

---

## Port Reference

| Port | Service | Accessible From Host? | Notes |
|------|---------|:---------------------:|-------|
| **3000** | Web UI (Nginx) | ✅ Yes | Primary access point for all users and API calls |
| **8000** | Backend API (FastAPI) | ❌ No | Internal Docker network only; proxied through Nginx at `/api/*` |
| **6333** | Qdrant Vector DB | ❌ No | Internal Docker network only; used by backend |
| **11434** | Ollama LLM Engine | ✅ Yes | Host-native service (not in Docker) |

The frontend port is configurable via the `FASA_FRONTEND_PORT` variable in the `.env` file.

---

## Hardware-Bound Secure Deployment

This section explains how to take the raw, unencrypted source code and mathematically lock the software so it can be securely installed on another PC without exposing the source code.

### Two Ways to Run FASA

| Mode | How to Launch | DRM Active? | Source Code Visible? |
|------|--------------|:-----------:|:--------------------:|
| **Developer Mode** | Run `fasa_start.bat` from the raw source code folder | ❌ No | ✅ Yes — full readable Python & React |
| **Secure Mode** | Run `fasa_start.bat` from the encrypted `FASA_Secure_Delivery_Lightweight` folder | ✅ Yes | ❌ No — fully obfuscated |

**Developer Mode** uses `docker-compose.yml` and does **not** set `FASA_REQUIRE_DRM`, so the backend allows all requests freely without any hardware checks.

**Secure Mode** uses `docker-compose.secure.yml` (renamed to `docker-compose.yml` inside the ZIP) which sets `FASA_REQUIRE_DRM=true`, activating the hardware heartbeat lock.

### The Cryptographic Hardware Lock
FASA includes a built-in security layer designed to prevent unauthorized copying:
- **Obfuscation:** The entire Python backend is compiled into an unreadable binary format using PyArmor 9. The raw source code is never exposed to the End User.
- **Hardware Binding:** A specialized launcher is cryptographically locked to the exact physical MAC Address and Hard Drive Serial Number of the target PC, using PyArmor's native hardware detection engine.
- **The Heartbeat Bridge:** When the system boots on the authorized PC, the Windows host verifies the physical hardware and continuously sends an "heartbeat" signal to the Docker backend. If the software is copied to an unauthorized PC, PyArmor instantly crashes the launcher, the heartbeat stops, and the entire AI backend permanently locks down with a `403 HARDWARE LICENSE INVALID` error.

### How to Generate a Secure Package for Another PC

You can use the raw source code to generate as many unlimited, hardware-locked secure packages as you want.

**Step 1: Unzip the Source Code**
Extract `fasa_source_code_delivery.zip` to a folder on your computer. Your directory will remain perfectly clean no matter how many secure builds you generate.

**Step 2: Obtain the End User's Hardware IDs**
You must get the End User's hardware IDs before you can generate their lock.

1. Send the End User *only* the `hardware_binding/get_machine_id.py` file. Or run it on a separate PC where you want to install FASA securely.
2. Tell them to open a terminal where they downloaded it and run:
   ```powershell
   `python get_machine_id.py` or `python hardware_binding/get_machine_id.py`
   ```
3. The script will automatically install PyArmor if missing, scan the hardware using PyArmor's native engine, and print the exact MAC Address and Disk Serial. They copy these and send them back to you.

> ⚠️ **Critical:** The End User must use the `get_machine_id.py` script to extract their hardware IDs. Do **not** use manual Windows commands like `getmac` or `wmic`, because PyArmor's internal hardware detection engine may select a different network adapter than Windows reports by default, causing the lock to fail.

**Step 3: Generate the Secure ZIP**
1. Open a terminal inside your extracted raw source code folder.
2. Run the secure packaging script:
   ```powershell
   python build_secure_delivery.py
   ```
3. The script will pause and interactively ask you to enter the **MAC Address** and the **Disk Serial**. Paste the exact numbers provided by the End User.
4. The system will automatically:
   - Detect your Python version and configure Docker to match it perfectly.
   - Encrypt the backend using PyArmor so it is completely unreadable.
   - Generate the mathematically locked `fasa_launcher.py`.
   - Compile the React frontend into optimized static files.
   - Package everything into a clean, lightweight zip called `FASA_Secure_Delivery_Lightweight.zip`.
   - Clean up all temporary folders so your workspace remains perfectly pristine.

**Step 4: Deliver the Secured Software**
Take the newly generated `FASA_Secure_Delivery_Lightweight.zip` file and run on the target PC. You can repeat Steps 2-4 for as many different PCs as you want.

### What the End User Experiences
When the End User receives the lightweight ZIP, their experience is perfectly seamless:
1. They extract the ZIP file onto their authorized PC.
2. They ensure Docker Desktop and Ollama are running (as per the normal prerequisites above).
3. They double-click `fasa_start.bat`.
4. The system boots up. The hidden hardware lock activates seamlessly in the background. Because their physical hardware matches the lock you generated, the AI chat and system will work flawlessly!
5. If they ever attempt to copy the extracted folder to an unauthorized PC, PyArmor will crash the launcher instantly, and the FastAPI server will become a permanent brick wall returning `403 HARDWARE LICENSE INVALID` on every request.

---

*FASA — Fast AI SOP Assistant • Production Deployment & Operations Guide*