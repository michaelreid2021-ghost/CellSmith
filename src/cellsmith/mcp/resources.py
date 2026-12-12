# filepath: src/cellsmith/mcp/resources.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Read-only MCP resource providers for CellSmith schemas, changelogs, and workflows."""
# %% [module:init:end]

# %% [imports:start]
from pathlib import Path
from typing import List

import yaml

from cellsmith.constants import CHANGELOG_FILE, SKILL_DOC_MARKDOWN
# %% [imports:end]


# %% [func:get_patch_schema:start]
def get_patch_schema() -> str:
    """Return the canonical CellSmith Markdown schema document."""
    return SKILL_DOC_MARKDOWN
# %% [func:get_patch_schema:end]


# %% [func:get_changelog_resource:start]
def get_changelog_resource(workspace_dir: str | Path, limit: int = 25) -> str:
    """Return up to `limit` trailing entries from `CHANGELOG.cellsmith.jsonl`."""
    path = Path(workspace_dir) / CHANGELOG_FILE
    if not path.is_file():
        return ""
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return "\n".join(lines[-max(limit, 1):]) + ("\n" if lines else "")
# %% [func:get_changelog_resource:end]


# %% [func:get_lexicon_resource:start]
def get_lexicon_resource(workflow_dir: str | Path) -> str:
    """Return the contents of `lexicon.yaml` inside `workflow_dir`, if present."""
    path = Path(workflow_dir) / "lexicon.yaml"
    if path.is_file():
        return path.read_text(encoding="utf-8")
    return "No lexicon.yaml found in the workspace."
# %% [func:get_lexicon_resource:end]


# %% [func:get_dag_summary:start]
def get_dag_summary(workflow_dir: str | Path) -> str:
    """Return an ordered summary of numbered workflow YAML nodes in `workflow_dir`."""
    root = Path(workflow_dir)
    if not root.is_dir():
        return f"Workflow directory not found: {workflow_dir}"

    steps: List[str] = []
    for candidate in sorted(root.iterdir(), key=lambda p: p.name):
        if not candidate.is_file() or candidate.suffix not in (".yaml", ".yml"):
            continue
        if candidate.name == "lexicon.yaml":
            continue
        try:
            doc = yaml.safe_load(candidate.read_text(encoding="utf-8"))
        except Exception:
            doc = None
        node_type = doc.get("type", "unknown") if isinstance(doc, dict) else "unknown"
        steps.append(f"{candidate.stem} ({node_type})")

    return " -> ".join(steps) if steps else "No workflow YAML steps found."
# %% [func:get_dag_summary:end]
