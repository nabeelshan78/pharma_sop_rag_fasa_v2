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
7. [Accessing FASA from Other Machines (LAN)](#accessing-fasa-from-other-machines-lan)
8. [First-Time Login & Initial Setup](#first-time-login--initial-setup)
9. [User Guide](#user-guide)
10. [User Roles & Permissions](#user-roles--permissions)
11. [Configuration Reference](#configuration-reference)
12. [Daily Operations](#daily-operations)
13. [Disaster Recovery](#disaster-recovery)
14. [Troubleshooting](#troubleshooting)
15. [Complete Uninstallation](#complete-uninstallation)
16. [Security Considerations](#security-considerations)
17. [Technology Stack](#technology-stack)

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
- ✅ Wait for the backend to finish initializing (may take up to 2 minutes on first boot)
- ✅ Display your access URLs

```
 ========================================================
  FASA is ONLINE
 ========================================================

  Local Access:    http://localhost:3000
  Network Access:  http://192.168.1.50:3000

  Default Login:
    Username: root
    Password: password123!
 ========================================================
```

> **First boot** takes longer because Docker needs to download base images and build the containers. Subsequent boots are much faster.

---

## Accessing FASA from Other Machines (LAN)

FASA is designed to be hosted on one powerful machine (PC-A) and accessed by multiple client machines (PC-B, PC-C, etc.) over the local network.

### On the Host Machine (PC-A)
Simply run `fasa_start.bat`. Note the **Network Access** URL displayed in the terminal (e.g., `http://192.168.1.50:3000`).

### On Client Machines (PC-B, PC-C, etc.)
1. Open any modern web browser (Chrome, Edge, Firefox).
2. Navigate to the Network Access URL shown on PC-A, e.g.:
   ```
   http://192.168.1.50:3000
   ```
3. Log in with your credentials.

**That's it.** No software needs to be installed on client machines — just a browser.

### Requirements for LAN Access
- All machines must be on the **same local network** (same WiFi or connected via Ethernet/switch).
- The host machine's **firewall** must allow inbound connections on port **3000** (and optionally **8000**, **6333**).
- If using Windows Firewall, you may need to allow the Docker Desktop application through the firewall.

---

## First-Time Login & Initial Setup

### 1. Open the Application
Navigate to `http://localhost:3000` (or the Network URL from another machine).

### 2. Log In
The system creates a Super Admin account on first boot:

| Field | Value |
|-------|-------|
| **Username** | `root` |
| **Password** | `password123!` |

> ⚠️ **Change this password immediately** in a production environment.

### 3. Upload Your First SOPs
1. Click **SOP Management** in the sidebar.
2. Click **Upload** and select one or more PDF files.
3. Click **Ingest Pending Files** to process and index them.
4. Wait for the progress bar to reach 100%. Click **Check Status** to poll progress.

### 4. Start Chatting
1. Click **Chat** in the sidebar.
2. Type a question about your uploaded SOPs.
3. The AI will respond with an answer and precise citations (document name + page number).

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
- **Activate/Deactivate** SOPs without deleting them — deactivated SOPs are excluded from search results.
- **Delete** SOPs permanently (with GMP e-signature confirmation).
- **Edit Metadata** — manually correct document number, title, or version if auto-extraction was incomplete.
- View ingestion status, document language, and version history.

### Audit Trail
- View a chronological log of every significant action in the system.
- Filter by date range, user, event category, or action type.
- **Export** audit logs as CSV or PDF for regulatory compliance.
- Events include: logins, logouts, SOP uploads, ingestions, deletions, config changes, user management actions.

### User Management (Admin)
- **Create** new user accounts with assigned roles.
- **Lock/Unlock** accounts (e.g., after failed login attempts).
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

## User Roles & Permissions

| Role | Chat | SOP Upload/Ingest | SOP Delete | User Management | System Config | Advanced Config | Audit Trail |
|------|:----:|:-----------------:|:----------:|:---------------:|:-------------:|:---------------:|:-----------:|
| **FASA Super Admin** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| **Admin** | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ | ✅ |
| **QA Operator** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ | ✅ |
| **Operator** | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |

---

## Configuration Reference

### Environment Variables (`.env` in project root)

| Variable | Default | Description |
|----------|---------|-------------|
| `JWT_SECRET` | `supersecret` | Secret key for JWT token signing. **Change in production.** |
| `FASA_FRONTEND_PORT` | `3000` | Port for the web interface. |
| `FASA_BACKEND_PORT` | `8000` | Port for the API backend. |
| `FASA_QDRANT_PORT` | `6333` | Port for the Qdrant vector database. |

### Backend Environment (set automatically by Docker Compose)

| Variable | Docker Value | Description |
|----------|-------------|-------------|
| `QDRANT_URL` | `http://qdrant:6333` | Qdrant connection URL (Docker DNS). |
| `OLLAMA_URL` | `http://host.docker.internal:11434` | Ollama connection URL (bridged to host). |
| `JWT_SECRET` | From root `.env` | Inherited from the root configuration. |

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
# Backend health
curl http://localhost:8000/health

# Qdrant health
curl http://localhost:6333/
```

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
**Normal.** The first startup downloads and loads the reranker model (~300 MB) and connects to Qdrant and Ollama. Subsequent starts are faster as the model is cached in the Docker volume.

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
Another service is using the same port. Edit the `.env` file in the project root to change ports:
```env
FASA_FRONTEND_PORT=3001
FASA_BACKEND_PORT=8001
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
1. Check if port 6333 is in use: `netstat -an | findstr 6333`
2. Check Qdrant logs: `docker logs fasa_qdrant`
3. If the volume is corrupted, remove it (⚠️ deletes vector data):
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
| FASA Web UI | `0.0.0.0:3000` | Any machine on the LAN |
| FASA Backend | `0.0.0.0:8000` | Any machine on the LAN (also proxied through Nginx) |
| Qdrant DB | `0.0.0.0:6333` | Any machine on the LAN |
| Ollama LLM | `0.0.0.0:11434` | Any machine on the LAN (when `OLLAMA_HOST=0.0.0.0`) |

### Recommendations
- **Trusted Networks Only:** Deploy FASA only on trusted local area networks. Do not expose these ports to the public internet.
- **Windows Firewall:** Configure Windows Firewall rules to restrict access to specific IP addresses if your LAN includes untrusted devices.
- **Change Default Credentials:** Immediately change the `root` / `password123!` credentials after first login.
- **Change JWT Secret:** Edit `JWT_SECRET` in the root `.env` file before deploying to production. Use a long random string.
- **HTTP Only:** FASA uses plain HTTP. Do not transmit sensitive credentials over untrusted network segments. For HTTPS, a reverse proxy with TLS termination (e.g., Caddy, Traefik) can be placed in front of the stack.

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

---

## Project Structure

```
pharma_sop_rag_fasa/
│
├── fasa_start.bat              ← One-click startup
├── fasa_stop.bat               ← Graceful shutdown
├── fasa_uninstall.bat          ← Full uninstaller
├── docker-compose.yml          ← Service orchestration (3 containers)
├── .env                        ← Deployment configuration (ports, secrets)
├── .dockerignore               ← Build context exclusions
│
├── data/                       ← Persistent application data (mounted volume)
│   ├── fasa_system.db          ← SQLite database
│   ├── raw_sops/               ← Uploaded PDF files
│   ├── chunked_sops_all/       ← Processed text chunks
│   └── debug_*/                ← Ingestion/retrieval debug output
│
├── backend/                    ← FastAPI Backend
│   ├── Dockerfile              ← Container build recipe
│   ├── requirements.txt        ← Python dependencies
│   ├── main.py                 ← API entry point (all routes)
│   └── src/
│       ├── config.py           ← Central configuration (URLs, paths, model settings)
│       ├── auth/               ← Authentication & user management
│       ├── rag/                ← RAG engine (retriever, generator, prompts)
│       ├── ingestion/          ← PDF loading, chunking, metadata extraction
│       ├── indexing/           ← Vector DB operations, embeddings
│       ├── audit/              ← Audit trail logger
│       ├── disaster_recovery/  ← Export/import snapshots
│       └── utils/              ← Utility functions
│
└── frontend/                   ← React Frontend
    ├── Dockerfile              ← Multi-stage build (Node → Nginx)
    ├── nginx.conf              ← Reverse proxy configuration
    ├── package.json            ← Node dependencies
    └── src/
        ├── App.jsx             ← Router & layout
        ├── services/api.js     ← API client (Axios, all endpoints)
        ├── pages/              ← Login, Chat, SOP Dashboard, Admin, Audit, Config
        └── components/         ← Sidebar, modals, file uploader, etc.
```

---

## Port Reference

| Port | Service | Access |
|------|---------|--------|
| **3000** | Web UI (Nginx) | Primary access point for users |
| **8000** | Backend API (FastAPI) | Proxied through Nginx at `/api/*` |
| **6333** | Qdrant Vector DB | Internal use; dashboard at `/dashboard` |
| **11434** | Ollama LLM Engine | Host-native service (not in Docker) |

All ports are configurable via the `.env` file in the project root.

---

*FASA — Fast AI SOP Assistant • Production Deployment Guide*

---

## 18. Remote Access (Work From Home / External LAN)

FASA is built as a highly secure, offline-first application. By default, it is completely invisible to the public internet and can only be accessed from the physical office building (via the local LAN).

If you want employees to access the system remotely (e.g., from home, a coffee shop, or traveling), you **MUST NOT** use "Port Forwarding" on your office router. Port Forwarding exposes your internal database and AI to hackers worldwide.

Instead, you must use a **Zero-Trust Corporate VPN**. We highly recommend **Tailscale** because it requires zero router configuration, takes 2 minutes to install, and uses military-grade WireGuard encryption.

### How Tailscale Works
Tailscale creates an invisible, encrypted "tunnel" across the internet that directly connects the remote worker's laptop to the Host PC running FASA. It tricks both computers into thinking they are plugged into the exact same physical office network.

### Step-by-Step Setup Guide

**Phase 1: Setting up the Network (The IT Admin)**
1. Go to [tailscale.com](https://tailscale.com/) and create a free corporate account (like Sign-Up with Google).
2. Go to the physical **Host PC** (the computer in the office that runs `fasa_start.bat`).
3. Download and install the Tailscale app for Windows from here "https://tailscale.com/download".
4. Open the app and log in using the corporate account (same account as Step 1).
5. In the Tailscale dashboard at "https://login.tailscale.com/admin/machines", you will see the Host PC is assigned a permanent IP address (usually starting with `100.x.x.x`). **Write this IP address down.**

**Phase 2: Setting up the Remote Worker (The Employee)**
1. The remote employee goes home and turns on their personal laptop or phone.
2. They download the Tailscale app on their device.
3. They log in using the **exact same** corporate account.
4. Their Tailscale app connects to the tunnel.

**Phase 3: Accessing FASA Remotely**
Because FASA's internal architecture (`0.0.0.0` binding) is perfectly pre-configured to accept VPN traffic, you do not need to change a single line of code or Docker configuration.

1. The remote worker opens their web browser.
2. They type in the **Tailscale IP address** of the Host PC, followed by `:3000`.
   - *Example:* `http://100.85.42.12:3000`
3. The browser securely routes the traffic through the encrypted VPN tunnel, bypasses the office firewall, and instantly loads the FASA interface.

**Security Management:** If an employee leaves the company, the IT Admin simply clicks "Remove" next to their device in the Tailscale dashboard online. That laptop will instantly and permanently lose access to the FASA network.

---

## 19. Hardware-Bound Secure Deployment

This section explains how to take the raw, unencrypted source code delivery (`fasa_source_code_delivery.zip`) and mathematically lock the software so it can be securely installed on another PC without exposing the source code.

### The Cryptographic Hardware Lock
FASA includes a built-in military-grade security layer designed to prevent unauthorized copying.
- **Obfuscation:** The entire Python backend is compiled into an unreadable binary format. The raw source code is never exposed to the End User.
- **Hardware Binding:** A specialized launcher is cryptographically locked to the exact physical MAC Address and Hard Drive Serial Number of the target PC.
- **The Heartbeat Bridge:** When the system boots on another PC, the Windows host verifies the physical hardware and continuously sends an encrypted "heartbeat" signal to the Docker backend. If the software is copied to an unauthorized PC, the heartbeat fails, and the entire AI backend permanently locks down with a `403 HARDWARE LICENSE INVALID` error.

### How to Generate a Secure Package for Another PC
You have received the `fasa_source_code_delivery.zip` file. You can use this to generate as many unlimited, hardware-locked secure packages as you want for unlimited End Users.

**Step 1: Unzip the Source Code**
Extract `fasa_source_code_delivery.zip` to a folder on your computer. Your directory will remain perfectly clean no matter how many secure builds you generate.

**Step 2: Obtain the End User's Hardware IDs**
You must get the End User's hardware IDs before you can generate their lock.

1. Send the End User *only* the `hardware_binding/get_machine_id.py` file. Or run it on a seperate PC where you want to install FASA securely.
2. Tell them to open a terminal where they downloaded it and run:
   ```powershell
   python get_machine_id.py
   ```
3. The script will automatically install PyArmor if missing, scan the hardware, and print the exact MAC Address and Disk Serial. They copy these and send them back to you.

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
   - Package everything into a clean, lightweight zip called `FASA_Secure_Delivery_Lightweight.zip`.
   - Clean up all temporary folders so your workspace remains perfectly pristine.

**Step 4: Secured Software**
Take the newly generated `FASA_Secure_Delivery_Lightweight.zip` file and send it to the End User or run on a new PC. You can repeat Steps 2-4 for as many different PCs as you want.

### What the End User Experiences
When the End User receives the lightweight ZIP, their experience is perfectly seamless:
1. They extract the ZIP file onto their authorized PC.
2. They ensure Docker Desktop and Ollama are running (as per the normal prerequisites).
3. They double-click `fasa_start.bat`.
4. The system boots up. The hidden hardware lock activates seamlessly in the background. Because their physical hardware matches the lock you generated, the AI chat and system will work flawlessly!
5. If they ever attempt to copy the extracted folder to an unauthorized PC, System will crash the launcher instantly, and the FastAPI server will become a permanent brick wall.
