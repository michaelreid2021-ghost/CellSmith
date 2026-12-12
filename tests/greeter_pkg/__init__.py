# filepath: tests/greeter_pkg/__init__.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Re-exports for Greeter package to test __init__.py graph resolution."""
# %% [module:init:end]

# %% [imports:start]
from greeter_pkg.engine import Greeter, GreetingConfig, resolve_theme
# %% [imports:end]

# %% [module:init:2:start]
__all__ = ["Greeter", "GreetingConfig", "resolve_theme"]
# %% [module:init:2:end]
