# filepath: src/cellsmith/__init__.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""CellSmith — AST-based cell-aware code patcher for LLM-driven Python edits.

CellSmith annotates Python source with stable AST-derived cell markers so language
models can return compact JSON patches targeting individual functions, methods, classes,
or module sections instead of regenerating entire files.

It parses the AST, injects non-destructive Jupyter-style markers, validates patches,
manages versioned backups, and supports one-command rollback.
"""

__version__ = "0.1.3"
# %% [module:init:end]

# %% [imports:start]
from cellsmith.annotator import CellAnnotator, annotate_file, plan_insertions
from cellsmith.adapters.base import (
    BaseWorkflowAdapter,
    DagNode,
    DagGraph,
    Metadata,
)
from cellsmith.adapters.logic_app import (
    LogicAppAdapter,
    unpack_playbook,
    pack_playbook,
)
from cellsmith.constants import (
    CHANGELOG_FILE,
    FULL_SCHEMA_HEADER,
    POINTER_HEADER,
    SKILL_DOC_FILENAME,
    SKILL_DOC_MARKDOWN,
    VALID_CHANGE_TYPES,
)
from cellsmith.files import create_backup, iter_target_files, strip_file, strip_lines
from cellsmith.patcher import (
    AmbiguousMarkerError,
    apply_revisions,
    reannotate_file,
    rollback_revisions,
    write_skill_doc,
)
from cellsmith.reader import build_graph
from cellsmith.survey import (
    cell_list_report,
    file_contents_report,
    start_cell_report,
    tree_report,
)
from cellsmith.telemetry import (
    AGENTS_DIR,
    ensure_runtime,
    finalize_tree,
    instrument_file,
    log_path,
)
from cellsmith.workspace import filed_patches, find_patch_file

from cellsmith.registry import load_all_adapters
# %% [imports:end]

# %% [module:init:2:start]
__all__ = [
    # Core
    "__version__",
    "CellAnnotator",
    "annotate_file",
    "plan_insertions",
    "apply_revisions",
    "reannotate_file",
    "rollback_revisions",
    "write_skill_doc",
    "create_backup",
    "iter_target_files",
    "strip_file",
    "strip_lines",
    # Protocol
    "BaseWorkflowAdapter",
    "DagNode",
    "DagGraph",
    "Metadata",
    # Adapters
    "LogicAppAdapter",
    "unpack_playbook",
    "pack_playbook",
    # Discovery
    "load_all_adapters",
    # Constants & utilities
    "CHANGELOG_FILE",
    "FULL_SCHEMA_HEADER",
    "POINTER_HEADER",
    "SKILL_DOC_FILENAME",
    "SKILL_DOC_MARKDOWN",
    "VALID_CHANGE_TYPES",
]
# %% [module:init:2:end]
