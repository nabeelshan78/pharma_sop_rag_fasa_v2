# backend/src/disaster_recovery/__init__.py
"""
FASA Disaster Recovery & Data Portability Module.

Exposes:
    - export_snapshot()   → streams a .tar.gz archive of all three pillars
    - import_snapshot()   → accepts a .tar.gz upload, validates, and restores
    - system_lock        → global asyncio.Lock controlling maintenance mode
    - require_system_online → FastAPI dependency that blocks requests during restore
"""
from .lock import system_lock, system_lock_state, require_system_online
from .exporter import export_snapshot
from .importer import import_snapshot

__all__ = [
    "system_lock",
    "system_lock_state",
    "require_system_online",
    "export_snapshot",
    "import_snapshot",
]
