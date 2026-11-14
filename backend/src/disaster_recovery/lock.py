# backend/src/disaster_recovery/lock.py
"""
Global System Lock — Maintenance Mode Controller
=================================================
A single asyncio.Event is used as the "system is online" signal.

- When set   → system is ONLINE  (normal operation)
- When clear → system is LOCKED  (restore in progress)

All non-DR endpoints are protected by `require_system_online`, which
raises HTTP 503 the moment restore begins and releases when it ends.

Usage in main.py:
    from src.disaster_recovery import require_system_online
    @app.get("/chat")
    async def chat(..., _: None = Depends(require_system_online)):
        ...
"""

import asyncio
from fastapi import HTTPException, status


# ---------------------------------------------------------------------------
# State container (simple dict so the reference is stable across imports)
# ---------------------------------------------------------------------------
system_lock_state: dict = {
    "locked": False,
    "reason": None,   # human-readable message shown to callers
}

# asyncio.Lock used internally by the importer to guarantee single-writer.
system_lock = asyncio.Lock()


# ---------------------------------------------------------------------------
# FastAPI Dependency
# ---------------------------------------------------------------------------
async def require_system_online() -> None:
    """
    Inject as a FastAPI dependency on any endpoint that must be blocked
    while a restore operation is in progress.

    Raises HTTP 503 with a descriptive message so the frontend can show
    a maintenance banner instead of a generic error.
    """
    if system_lock_state["locked"]:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error": "SYSTEM_MAINTENANCE",
                "message": system_lock_state["reason"]
                or "System is in maintenance mode. A restore operation is in progress. "
                   "Please wait and try again shortly.",
            },
        )
