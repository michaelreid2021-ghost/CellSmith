# filepath: src/cellsmith/registry.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Runtime adapter registry — discovers and loads adapters via importlib.metadata.

Every adapter must register itself under the entry-point group name
``cellsmith.adapters``:

    [project.entry-points."cellsmith.adapters"]
        logic_app = "cellsmith.adapters.logic_app:LogicAppAdapter"

The registry collects all registered adapters and provides a simple lookup API.
It never writes to disk or manages external packages — it only *discovers*
already-installed adapters.

"""
# %% [module:init:end]

# %% [imports:start]
from __future__ import annotations

import logging
import threading
from typing import Dict, List

from cellsmith.adapters.base import BaseWorkflowAdapter
# %% [imports:end]

# %% [module:init:2:start]
logger = logging.getLogger(__name__)
# %% [module:init:2:end]


# %% [class:AdaptorRegistry:start]
# %% [class_header:AdaptorRegistry:start]
class AdaptorRegistry:
    """Thread-safe registry of discovered workflow adapters.

    Usage
    -----
    >>> from cellsmith.registry import load_all_adapters, get_adapter
    >>> adapters = load_all_adapters()       # returns list[BaseWorkflowAdapter]
    >>> adapter = get_adapter("logic_app")     # lookup by canonical slug
    """

    _instance: AdaptorRegistry | None = None
    _initialized: bool = False
    _lock: threading.Lock = threading.Lock()

# %% [class_header:AdaptorRegistry:end]
    # %% [method:AdaptorRegistry.__new__:start]
    def __new__(cls) -> AdaptorRegistry:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    inst = super().__new__(cls)
                    inst._adaptors = {}
                    cls._instance = inst
        return cls._instance
    # %% [method:AdaptorRegistry.__new__:end]

    # %% [method:AdaptorRegistry.__init__:start]
    def __init__(self) -> None:
        if not hasattr(self, "_adaptors"):
            self._adaptors: Dict[str, BaseWorkflowAdapter] = {}
    # %% [method:AdaptorRegistry.__init__:end]

    # %% [method:AdaptorRegistry.discover:start]
    def discover(self) -> List[BaseWorkflowAdapter]:
        """Scan entry points and lazy-instantiate all registered adapters.

        Returns
        -------
        list[BaseWorkflowAdapter]
            List of adapter instances (order is insertion order).
        """
        if AdaptorRegistry._initialized:
            return list(self._adaptors.values())

        with self._lock:
            if AdaptorRegistry._initialized:
                return list(self._adaptors.values())

            import importlib.metadata

            for ep in importlib.metadata.entry_points(group="cellsmith.adapters"):
                try:
                    adapter_cls = ep.load()
                    instance: BaseWorkflowAdapter = adapter_cls()
                    ep_key = ep.name

                    if ep_key in self._adaptors:
                        logger.warning(
                            "Adapter '%s' is registered twice (by %s and %s). Keeping first.",
                            ep_key,
                            self._adaptors[ep_key].name,
                            instance.name,
                        )
                    else:
                        self._adaptors[ep_key] = instance
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to load adapter '%s': %s", ep.name, exc)

            AdaptorRegistry._initialized = True
        return list(self._adaptors.values())
    # %% [method:AdaptorRegistry.discover:end]

    # %% [method:AdaptorRegistry.get:start]
    def get(self, key: str) -> BaseWorkflowAdapter | None:
        """Retrieve an adapter by its canonical entry-point key."""
        return self._adaptors.get(key)
    # %% [method:AdaptorRegistry.get:end]

    # %% [method:AdaptorRegistry.list_names:start]
    def list_names(self) -> List[str]:
        """Return all registered adapter canonical keys."""
        return list(self._adaptors.keys())
    # %% [method:AdaptorRegistry.list_names:end]
# %% [class:AdaptorRegistry:end]


# ---------------------------------------------------------------------------
# Public convenience functions
# ---------------------------------------------------------------------------

# %% [func:load_all_adapters:start]
def load_all_adapters() -> List[BaseWorkflowAdapter]:
    """Return every registered adapter as a list of instances.

    Uses the module-level singleton to avoid per-call discovery overhead.
    """
    return AdaptorRegistry().discover()
# %% [func:load_all_adapters:end]


# %% [func:get_adapter:start]
def get_adapter(key: str) -> BaseWorkflowAdapter | None:
    """Return a single adapter by its canonical entry-point key."""
    return AdaptorRegistry().get(key)
# %% [func:get_adapter:end]
