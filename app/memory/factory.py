from __future__ import annotations

import logging

from ..config import settings
from .base import MemoryStore

log = logging.getLogger(__name__)
_instance: MemoryStore | None = None


def get_memory() -> MemoryStore:
    global _instance
    if _instance is None:
        if settings.memory_backend == "hindsight":
            from .hindsight_store import HindsightMemory

            _instance = HindsightMemory(settings.hindsight_base_url, settings.hindsight_api_key, settings.bank_id)
        else:
            from .local_store import LocalMemory

            _instance = LocalMemory(settings.local_store_path)
        log.info("memory backend: %s", _instance.name)
    return _instance


def set_memory(store: MemoryStore) -> None:
    """Used by tests and the simulator."""
    global _instance
    _instance = store
