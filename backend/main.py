# backend/main.py
import os
import sys
import threading
import warnings

# =======================================================================
# THE NUCLEAR OPTION: SILENCE ALL AI LIBRARY NOISE & BARS
# MUST BE THE ABSOLUTE FIRST LINES OF CODE EXECUTED
# =======================================================================

# 1. OS-Level Silencers
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
os.environ["HF_HUB_DISABLE_EXPERIMENTAL_WARNING"] = "1"
os.environ["TRANSFORMERS_VERBOSITY"] = "error"
os.environ["TRANSFORMERS_NO_ADVISORY_WARNINGS"] = "1"
os.environ["HF_HUB_VERBOSITY"] = "error"  # <-- Kills the unauthenticated warning
os.environ["TQDM_DISABLE"] = "1"          # <-- Kills the "Loading weights" progress bars

# 2. Python Warnings Silencer (Catches the unauthenticated string specifically)
warnings.filterwarnings("ignore", message=".*unauthenticated requests.*")
warnings.filterwarnings("ignore")

# =======================================================================
# THE NUCLEAR OPTION: SILENCE ROGUE HUGGING FACE THREAD CRASHES
# =======================================================================
# Hugging Face spawns a background thread called 'Thread-auto_conversion' 
# that crashes and bypasses standard logging. This intercepts and kills it.
def quiet_thread_excepthook(args):
    if args.thread and args.thread.name == "Thread-auto_conversion":
        return  # Silently discard the error
    # For all other legitimate thread crashes, print normally
    sys.__excepthook__(args.exc_type, args.exc_value, args.exc_traceback)

threading.excepthook = quiet_thread_excepthook

import transformers
import logging
transformers.logging.set_verbosity_error()
logging.getLogger("fastembed").setLevel(logging.ERROR)
# =======================================================================

import warnings
warnings.filterwarnings("ignore")
# =======================================================================


# =======================================================================
# THE APPLICATION
# The endpoints live in src/api/ (moved unchanged from this file, which had grown
# too large for PyArmor's encryption). The modules are imported in the original
# order, so every route, middleware and startup handler is registered exactly as
# before. Start command is unchanged:  uvicorn main:app
# =======================================================================
from src.api.core import app  # noqa: E402,F401
from src.api import routes_auth  # noqa: E402,F401
from src.api import routes_sops_review  # noqa: E402,F401
from src.api import routes_sops_files  # noqa: E402,F401
from src.api import routes_chat_audit  # noqa: E402,F401
from src.api import routes_system  # noqa: E402,F401
