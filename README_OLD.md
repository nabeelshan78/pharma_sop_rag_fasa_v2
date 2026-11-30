# This guide assumes you are starting from a fresh machine with the source code downloaded.


## Prerequisites: Tesseract OCR Setup

The FASA ingestion engine requires Tesseract OCR to extract text from images embedded inside PDFs. You must install the underlying Tesseract on your host machine.

### 1. Install the Tesseract Engine

* **Windows:**
    1. Download the latest installer from the [UB-Mannheim Tesseract](https://github.com/tesseract-ocr/tesseract/releases/download/5.5.0/tesseract-ocr-w64-setup-5.5.0.20241111.exe).
    2. Execute the installer. **Important:** Leave the installation path as the default (`C:\Program Files\Tesseract-OCR`), as the backend is hardcoded to look for the executable at this exact location.

### 2. Install Required Language Packs
The system is configured to process English, German, Italian, Portuguese, and Spanish. You must install the corresponding training data for OCR to work accurately.

* **Windows:** During the GUI installation, expand the "Additional language data (download)" section and explicitly check German, Italian, Portuguese, and Spanish.

### 3. Locate the folder where Tesseract is installed. By default, it is usually C:\Program Files\Tesseract-OCR.
- Open Environment Variables: Search for "Edit the system environment variables" in the Windows Start menu.
- Edit Path:
    - Click the Environment Variables button.
    - Under System variables, select Path and click Edit.
    - Click New and paste the full path to your Tesseract-OCR folder (e.g., C:\Program Files\Tesseract-OCR).
    - Save and Restart CMD: Click OK on all windows. Important: You must close your current Command Prompt and open a new one for the changes to take effect.

### 4. Verification
To verify the installation, open a new terminal and run:
```
tesseract --version
tesseract --list-langs
```





## Phase 1: Prerequisites & System Prep
Before running any code, ensure these three core tools are installed.
1. Install Docker Desktop:
- Download and install from docker.com.
- Action: Start Docker Desktop and ensure it is running in the background.
2. Install Python (3.11+):
- Download from python.org.
- Action: Verify by running ```python --version``` in your terminal.
3. Install Node.js (v18+):
- Download from nodejs.org [https://nodejs.org/dist/v22.22.0/node-v22.22.0-x64.msi].
- Action: Verify by running node -v and npm -v.
4. Install Ollama (The AI Engine):
- Download from ollama.com.
- Action: Install it and ensure the Ollama icon is in your taskbar (it runs as a background service).

## Phase 2: AI Model Setup
You must download the specific "Brains" the system uses. Open your Terminal (Command Prompt or PowerShell) and run:
- Pull the Chat Model (Llama 3.1):
`ollama pull llama3.1:8b`
- Pull the Embedding Model (Nomic):
`ollama pull nomic-embed-text-v2-moe`
- Verify Models:
`ollama list`
Make sure both models appear in the list.

## Phase 3: Database Infrastructure (Docker)
We need to start the Vector Database (Qdrant) using Docker.
Open your terminal in the project root folder (where docker-compose.yml is).
- Start Qdrant:
`docker-compose up --build -d`
`docker-compose up qdrant -d`
- Verify: Go to your browser: http://localhost:6333/dashboard. If you see the Qdrant dashboard, the database is live.

## Phase 4: Backend Setup (Python/FastAPI)
Now we set up the brain of the application.
Navigate to the Backend folder:
`cd backend`
- Create a Virtual Environment:
`python -m venv venv`
- Activate the Environment:
`.\venv\Scripts\activate`
(You should see (venv) appear at the start of your command line).

- Install Dependencies:
`pip install -r requirements.txt`

- Start the Backend Server:
`uvicorn main:app --reload --host 0.0.0.0 --port 8000`
Wait, Ignore Warnings and some errors. Success Indicator: You will see logs saying Application startup complete.
Keep this terminal window open.


## Phase 5: Frontend Setup (React/Vite)
Now we set up the user interface.
Open a NEW Terminal window (Do not close the backend one).
- Navigate to the Frontend folder:
`cd frontend`
- Install Node Dependencies:
`npm install` if getting errors then run `npm install --legacy-peer-deps`
- Start the Frontend:
`npm run dev`
Application will run on: http://localhost:3000.

<!-- frontend > npm install react-hot-toast -->

## Phase 6: First-Time Login & Usage
- Open Browser: Go to http://localhost:3000.
1. Login:
- The database automatically creates a Super Admin on first run.
- Username: root
- Password: password123! (Found in backend/src/config.py)

2. Configure System (First Steps):
- Go to SOP Management (Sidebar).
- Upload a PDF file.
- Click "Ingest Pending Files".
- Wait for the progress bar to hit 100% (Click Check Status).

3. Chat:
- Go to the Chat tab.
- Ask a question about the PDF you just uploaded.



----------------------------------------------------------------------------------------------------------


## Complete System Uninstallation (A to Z)

**CRITICAL WARNING:** This process is 100% irreversible. Proceeding with these steps will permanently delete:
* The Qdrant Vector Database and all embedded SOP knowledge.
* The local SQLite database (User accounts, passwords, audit logs, system configurations).
* All downloaded Local LLM / Embedding model weights.
* All uploaded raw PDF files.
* The Python environment and application codebase.

*Note: Always keep a separate zipped copy of the original project folder (the delivery file) if you plan to reinstall later.*

### Step 0: Stop Active Servers
Before uninstalling, you must terminate the running application to free up system ports:
1. Go to the terminal window running the **Frontend** and press `Ctrl + C` to stop it.
2. Go to the terminal window running the **Backend** and press `Ctrl + C` to stop it.
3. Type `deactivate` in the backend terminal to exit the Python virtual environment.

### Step 1: Delete the Containers
This stops the AI database and removes the active processes.
1. Open **Docker Desktop**.
2. Click on the **Containers** tab on the left sidebar.
3. Look for the group of containers named after this project.
4. Click the **Trash Can icon (Delete)** next to the group to stop and remove all associated containers.

### Step 2: Destroy the Data Volumes (Crucial)
1. Click on the **Volumes** tab on the left sidebar.
2. Search for any volumes associated with the project (they will usually start with the project folder name, like `pharma_sop_rag_fasa_qdrant_data`).
3. Check the box next to them and click **Delete** at the top right.

### Step 3: Purge the Docker Images
This frees up hard drive space by deleting the downloaded software blueprints.
1. Click on the **Images** tab on the left sidebar.
2. Select the images associated with the AI (e.g., `qdrant/qdrant` and any local project images).
3. Click the **Delete** button.

### Step 4: Remove Local LLM & Embedding Models
To recover hard drive space, you must delete the downloaded AI model weights.
* **Ollama:** Open your terminal and run `ollama rm <insert_model_name>` (e.g., `ollama rm llama3.1:8b` and `ollama rm nomic-embed-text-v2-moe`).

### Step 5: Delete the Application Files
1. Close Docker Desktop.
2. Open your File Explorer.
3. Locate the main AI project folder on your computer and **Delete** it.
4. Empty your system's Recycle Bin / Trash.

The AI SOP Assistant is now completely uninstalled from your machine.

---------------------------------------------------------------------------------------------------------

## How to Pause and Resume the System (Temporary Stop)

If you simply want to turn the AI off for the day and come back to it later, **DO NOT** follow the uninstallation steps above. Use this standard shutdown/startup sequence:

### To Stop the System:
1. **Stop Frontend:** Go to the terminal running the frontend website and press `Ctrl + C`.
2. **Stop Backend:** Go to the terminal running the backend API and press `Ctrl + C`.
3. **Deactivate Environment:** In the backend terminal, type `deactivate` and press Enter.
4. You can now safely close your terminal windows and exit Docker Desktop.

### To Resume the System Later:
1. **Start the Database:** Open Docker Desktop and wait for it to fully load. Go to the **Containers** tab and ensure the database container is running (click the "Play" button if the status is stopped).
2. **Start the Backend:** Open a terminal, navigate to the `backend` folder by running `cd backend`, activate your virtual environment by running `venv\Scripts\activate` and then run `uvicorn main:app --reload --host 0.0.0.0 --port 8000`. **Wait until the terminal confirms the server is fully running and connected to the database.**
3. **Start the Frontend:** Open a second terminal, navigate to the `frontend` folder by running `cd frontend`, and start the frontend development server by running `npm run dev`, if getting errors then run `npm install --legacy-peer-deps`. You can now access the UI in your browser at `http://localhost:3000`.



------------------------------------------------------------------------------------------------------















# FASA - Pharmaceutical SOP Regulatory Assistant
FASA (Fast AI SOP Assistant) is a secure, local Retrieval-Augmented Generation (RAG) system designed specifically for the Pharmaceutical industry. It allows users to upload Standard Operating Procedures (SOPs), index them into a vector database, and perform high-accuracy semantic searches and Q&A using local LLMs.

# 🚀 Key Features

100% Local Privacy: Uses local LLMs (Ollama) and local Vector DB (Qdrant). No data leaves the server.

## Multi-Language Support: 
Automatically detects and processes English, German, Italian, Portuguese, and Spanish SOPs.
## Role-Based Access Control (RBAC): 
Granular permissions for Super Admins, Admins, QA Operators, and Operators.
## Smart Ingestion: 
Deduplicates content, handles version conflicts (v1.0 vs v2.0), and cleans PDF noise (headers/footers).
## Hybrid Search: 
Combines semantic vector search with keyword-based retrieval for maximum accuracy.
## Citation Engine: 
Every answer includes precise citations (Source File + Page Number).

## System Prerequisites
Before installation, ensure the host machine has the following:
- Docker Desktop (Required for the database and application containers).
- Ollama (Required for the AI Engine).

# Installation & Setup
### Step 1: 
Install & Configure AI Engine (Ollama) FASA relies on Ollama running on the host machine. Download and install Ollama. Open your terminal/command prompt and pull the required models:
#### 1. Pull the Embedding Model (Required for searching)
`ollama pull nomic-embed-text-v2-moe`

#### 2. Pull the Chat Model (Required for answering)
`ollama pull llama3.1:8b`


### Step 2: Configure Environment
Open your terminal in the project root folder and run:
`docker-compose up --build -d`
Wait for the containers to start. You will see logs:








Prerequisite Checklist
Docker Desktop is installed and running.
Python 3.11+ is installed.
Node.js (v18 or higher) is installed.


1. `docker compose up --build -d`
2. Change Folder
`cd backend`
`python -m venv venv`
`.\venv\Scripts\activate`
`pip install -r requirements.txt`
`uvicorn main:app --reload --port 8000`

# Start the React interface.
Open a NEW terminal window. Donot Close previous terminal.
Navigate to Frontend:
`cd frontend`
`npm install`
`npm run dev`


Local URL, usually http://localhost:3000 or http://localhost:5173. Open it to open your app.



ollama pull llama3.1:8b
ollama pull llama3.1:70b
ollama pull qwen2.5:32b
ollama pull gemma2:27b


















<!-- Based on the code structure we have built together, here is the exact map of where to put your code and how the entire system connects.

1. Where do I define backend actions?
To add any new "action" (like a button click or a data fetch), you must touch 3 specific files in a specific order. This is the "Full Stack Flow":

Step A: The Logic (The "Brain")
File: backend/src/... (Pick a relevant folder)

If it is database logic: backend/src/auth/database.py

If it is AI/RAG logic: backend/src/rag/engine.py

Example: You want to add a "Delete All Files" feature. You write the Python function to actually delete the files here.

Step B: The Endpoint (The "Door")
File: backend/main.py

This is where you expose that logic to the world. You create a URL (route) that the frontend can call.

Example:

Python
@app.delete("/sops/delete-all")
async def delete_all_sops():
    # Call the logic from Step A
    return {"status": "All deleted"}
Step C: The Bridge (The "Messenger")
File: frontend/src/services/api.js

The frontend cannot talk to main.py directly. It uses this file to send the message.

Example:

JavaScript
export const deleteAllSops = async () => (await api.delete('/sops/delete-all')).data;
2. The FASA Architecture (React + FastAPI)
Here is the high-level blueprint of your application. It follows a standard Client-Server architecture.

A. The Frontend (The Client)
Technology: React (Vite) + Tailwind CSS

Role: Handles what the user sees. It is "dumb"—it does not know how to verify passwords or search vectors. It just displays data given to it.

Key Files:

src/App.jsx: The Router. Decides which page to show (/login, /chat). It protects pages so unauthorized users get kicked out.

src/services/api.js: The Phone Line. This is the only file that talks to the backend. If this file is missing or wrong, the frontend is cut off.

src/pages/*: The Views. DashboardPage, ChatPage. These hold the state (e.g., messages, files) and update the screen when data changes.

B. The Backend (The Server)
Technology: FastAPI (Python) + Uvicorn

Role: Handles logic and security. It verifies tokens, talks to databases, runs the AI, and manages files.

Key Files:

main.py: The Controller. It receives requests from the Frontend, checks if the user is allowed (Security), and passes the work to the right internal tool.

src/auth/: The Bouncer. Handles security.py (hashing passwords) and database.py (storing users in SQLite).

src/rag/: The Brain. Connects to Ollama (LLM) and Qdrant (Vector DB) to answer questions.

C. The Data Layer (Storage)
SQLite (data/fasa_system.db): Stores structured data: Users, Passwords, Configuration.

Qdrant (Vector DB): Stores the "meaning" of your PDFs (vectors). This allows the AI to search by concept, not just keywords.

File System (data/raw_sops/): Stores the actual PDF files so users can download or view them.

Summary of the Workflow
When a user types a message in the Chat:

React (ChatPage.jsx) captures the text.

It calls chatQuery in api.js.

api.js sends a POST request to http://localhost:8000/chat.

FastAPI (main.py) receives it.

It checks the JWT Token (is this user allowed?).

It passes the text to rag/engine.py.

The Engine searches Qdrant, asks Ollama, and generates an answer.

The answer travels all the way back up the chain to the user's screen.




D:\Fvr\Orders\Dotter\pharma_sop_rag_fasa
│
├── docker-compose.yml           <-- Orchestrates Backend, Frontend, Qdrant, Ollama
├── .gitignore
├── README.md
│
├── 📂 data                      <-- Shared Storage (Mounted to Backend Container)
│   ├── fasa_system.db           <-- Moved DB here for safety
│   ├── ingestion_history.json
│   ├── archive/
│   ├── lang_sops/
│   └── raw_sops/
│
├── 📂 backend                   <-- THE BRAIN (Python / FastAPI)
│   ├── Dockerfile               <-- Recipe to build Python container
│   ├── requirements.txt         <-- Python libs (fastapi, uvicorn, qdrant-client, etc.)
│   ├── main.py                  <-- NEW: API Entry point (Replaces app.py)
│   │
│   └── 📂 src                   <-- Your Core Logic (Moved from root)
│       ├── config.py
│       ├── __init__.py
│       │
│       ├── 📂 auth              <-- Adapted for API (JWT Tokens)
│       │   ├── database.py
│       │   ├── security.py
│       │   └── ...
│       │
│       ├── 📂 indexing          <-- Unchanged
│       │   ├── vector_db.py
│       │   └── ...
│       │
│       ├── 📂 ingestion         <-- Unchanged
│       │   ├── pipeline.py
│       │   ├── worker.py        <-- Now runs as a BackgroundTask in FastAPI
│       │   └── ...
│       │
│       └── 📂 rag               <-- Unchanged
│           ├── generator.py
│           └── ...
│       │
│       └── ❌ ui                <-- DELETED (Streamlit code is gone)
│
└── 📂 frontend                  <-- THE FACE (React + Vite)
    ├── Dockerfile               <-- Recipe to build React container
    ├── package.json             <-- Node dependencies (React, Tailwind, Axios)
    ├── vite.config.js           <-- Build configuration
    │
    ├── 📂 public                <-- Static assets (favicon, images)
    │
    └── 📂 src                   <-- React Source Code
        ├── App.jsx              <-- Main App Component
        ├── main.jsx             <-- Entry point
        │
        ├── 📂 components        <-- Reusable UI parts
        │   ├── Sidebar.jsx
        │   ├── ChatInterface.jsx
        │   ├── FileUploader.jsx
        │   └── StatusPanel.jsx
        │
        ├── 📂 pages             <-- Main Pages (Routing)
        │   ├── LoginPage.jsx
        │   ├── DashboardPage.jsx
        │   ├── ChatPage.jsx
        │   └── AdminPage.jsx
        │
        └── 📂 services          <-- API Connectors
            └── api.js           <-- Function to talk to Backend (Axios)




# Pharmaceutical SOP RAG System Setup (FASA)

ollama run qwen2.5:32b
# ollama pull nomic-embed-text-v2-moe / nomic-embed-text

This is a local Retrieval-Augmented Generation (RAG) system designed for Pharmaceutical Regulatory assistance. It ingests Standard Operating Procedures (SOPs), indexes them into a vector database, and uses a local Large Language Model (LLM) to answer questions without data leaving your machine.

## System Architecture
- **Language:** Python 3.11
- **Interface:** Streamlit
- **Vector Database:** Qdrant (Dockerized)
- **LLM Engine:** Ollama (Local)
- **Models:** 
  - LLM: `llama3.1:8b`
  - Embeddings: `nomic-embed-text-v2-moe`

---

## Prerequisites

Before starting, ensure you have the following installed:

1.  **Python (3.11 or higher)
2.  **Docker Desktop:** Required to run the database.
3.  **Ollama:** Required to run the AI models locally. [Download Ollama](https://ollama.com/download)

---


## Step 0: AI Model Setup (Ollama)

The code is specifically configured to use specific models. You must download these versions for the system to work.

1. Download and run the executable installer from this link `https://ollama.com/download`

2. Verification: Once installed, open your terminal and run: `ollama --version`
If the version number appears, the engine is ready. The server runs automatically in the background on port 11434.

3. Pull the required AI models:
   - Run this in terminal
     ```bash
     pip install sentence-transformers
     ```

   - Embedding model (for vector search):
     ```bash
     ollama pull nomic-embed-text-v2-moe
     ```

   - Language model (for answering questions):
     ```bash
     ollama pull llama3.1:8b
     ```

4. # Quick check after pulling
Run in CMD `ollama list`

---


## Step 1: Project Installation

1.  Open your terminal (Command Prompt, PowerShell, or Terminal).
2.  Navigate to the project folder.
3.  Create a virtual environment to keep dependencies isolated:
    ```bash
    python -m venv venv
    ```
4.  Activate the virtual environment:
    *   **Windows:**
        ```bash
        .\venv\Scripts\activate
        ```
    *   **Mac/Linux:**
        ```bash
        source venv/bin/activate
        ```
5.  Install the required Python libraries:
    ```bash
    pip install -r requirements.txt
    ```

---

## Step 2: Infrastructure Setup (Qdrant)

We use Qdrant to store the mathematical representations (vectors) of your SOPs.

1.  Ensure Docker Desktop is running.
2.  In your terminal (at the project root), start the database:
    ```bash
    docker-compose up -d
    ```
3.  Verify it is running by visiting [http://localhost:6333/dashboard](http://localhost:6333/dashboard) in your browser. You should see the Qdrant dashboard.

---

## Step 3: Configuration

Ensure your `.env` file exists in the root directory and contains the following settings:

```bash
QDRANT_URL=http://localhost:6333
OLLAMA_BASE_URL=http://localhost:11434
HYBRID_ALPHA=0.8
```

## Step 4: Data Ingestion
Run the bulk ingestion script from the project root: `python .\scripts\bulk_ingest.py`

## Step 5: Running the Application
Run the Streamlit app: `streamlit run .\app\app.py`

A browser window will automatically open (usually at http://localhost:8501).
Wait for the "Booting FASA Neural Core..." message to finish.

Type your query into the chat box. -->














===


I created FIXES_LOG.md in the project root with Fix 1 written up in full. It stays out of git (it's in .gitignore), and I also added it to the skip list in zip_project.py, so it won't go to the client. I checked both. From now on I'll add an entry there after every fix.

How to run it again

Open Docker Desktop first and wait for "Engine running". Then use 3 terminals:

Terminal 1: Qdrant (project root)
cd C:\Users\nabee\old_laptop_D\Fvr\Orders\Dotter\pharma_sop_rag_fasa
docker compose up qdrant -d
The $env:Path += ... line is only needed if docker isn't recognised. That happens when VS Code was open before Docker was installed; restarting VS Code fixes it for good. Your data stays in the Docker volume between runs.

Terminal 2: Backend
cd C:\Users\nabee\old_laptop_D\Fvr\Orders\Dotter\pharma_sop_rag_fasa\backend
.\venv\Scripts\Activate.ps1
uvicorn main:app --reload --host 0.0.0.0 --port 8000
Make sure your RunPod pod is running first, then wait for "FASA Engine is ONLINE & READY".

Terminal 3: Frontend
cd C:\Users\nabee\old_laptop_D\Fvr\Orders\Dotter\pharma_sop_rag_fasa\frontend
npm run dev
Then open http://localhost:3000.

To stop: press Ctrl+C in terminals 2 and 3, then run docker compose stop qdrant (as you did).






==

No, deleting only the database file isn't enough. Three things hold data:

1. SQLite database (users, documents, audit trail): delete data\fasa_system.db. Stop the backend first with Ctrl+C.
2. Uploaded PDFs: delete everything inside data\raw_sops\, including ingest_status.json.
3. Qdrant vectors: in the project root, run:
docker compose down -v
docker compose up qdrant -d
   This deletes the Qdrant data volume and starts a fresh, empty Qdrant. You don't need to remove anything in Docker Desktop by hand.

Then start the backend again. It creates a new database and a new root / password123! account, with the forced password change at first login.

Leave alone: backend\venv, frontend\node_modules, and the reranker cache in C:\Users\nabee\.cache\huggingface. Those are installs, not data.