# filepath: src/cellsmith/files.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Filesystem utilities: backups, marker stripping, and target discovery."""
# %% [module:init:end]

# %% [imports:start]
import logging
import re
import shutil
from pathlib import Path
from typing import FrozenSet, List, Optional, Tuple

from cellsmith.constants import FULL_SCHEMA_HEADER, POINTER_HEADER, SUPPORTED_SUFFIXES
from cellsmith.languages import COMMENT_PREFIXES
from cellsmith.workspace import backup_path, support_root
# %% [imports:end]

# %% [func:_compute_schema_trailers:start]
def _compute_schema_trailers() -> FrozenSet[str]:
    """Exact trailing comment lines appearing after `[ai_schema:end]` in templates."""
    trailers = set()
    for hdr in (FULL_SCHEMA_HEADER, POINTER_HEADER):
        after_end = False
        for ln in hdr.splitlines():
            s = ln.strip()
            if s == "# %% [ai_schema:end]":
                after_end = True
                continue
            if after_end and s:
                trailers.add(s)
    return frozenset(trailers)
# %% [func:_compute_schema_trailers:end]


# %% [module:init:2:start]
_SCHEMA_TRAILER_LINES = _compute_schema_trailers()
# %% [module:init:2:end]

# %% [func:parse_marker:start]
def parse_marker(line: str) -> Optional[Tuple[str, Optional[str], str]]:
    """Parse a CellSmith marker line into `(cell_id, comment_text, indent)`.

    Supports all registered `LanguageSpec` comment prefixes (e.g. `# %% [...]`,
    `// %% [...]`) and optional `[comment:<escaped>]` metadata.
    Returns None if `line` is not a CellSmith marker.
    """
    stripped = line.strip()
    matched_prefix: Optional[str] = None
    for prefix in COMMENT_PREFIXES:
        lead = f"{prefix} %% ["
        if stripped.startswith(lead):
            matched_prefix = prefix
            break
    if matched_prefix is None:
        return None
    body = stripped[len(f"{matched_prefix} %% [") :]
    if body.endswith("*/"):
        body = body[:-2].rstrip()
    if not body.endswith("]"):
        return None
    indent = line[: len(line) - len(line.lstrip())]
    inner = body[:-1]
    if "][comment:" in inner:
        cell_id, raw_comment = inner.split("][comment:", 1)
        comment = re.sub(
            r"\\([n\]\\])",
            lambda m: "\n" if m.group(1) == "n" else m.group(1),
            raw_comment,
        )
        return cell_id, comment, indent
    return inner, None, indent
# %% [func:parse_marker:end]


# %% [func:extract_marker_id:start]
def extract_marker_id(line: str) -> Optional[str]:
    """Return the bare `cell_id` from a marker line (ignoring `[comment:...]`)."""
    parsed = parse_marker(line)
    return parsed[0] if parsed is not None else None
# %% [func:extract_marker_id:end]


# %% [func:encode_marker_comment:start]
def encode_marker_comment(comment: str) -> str:
    """Encode a multi-line comment string into `[comment:...]` marker syntax."""
    escaped = (
        comment.replace("\\", "\\\\")
        .replace("]", "\\]")
        .replace("\n", "\\n")
    )
    return f"[comment:{escaped}]"
# %% [func:encode_marker_comment:end]


# %% [func:create_backup:start]
def create_backup(filepath: Path, root: Optional[Path] = None) -> Optional[Path]:
    """Copy `filepath` into the project's backup store, rotating older copies.

    Backups live under `.cellsmith/backups/`, mirroring the file's path
    relative to `root`, rather than as `.bak` siblings of the source. Returns
    the path written, or None when there was nothing to back up.
    """
    if not filepath.exists():
        return None

    root = root if root is not None else filepath.parent

    backup_idx = 1
    while backup_path(filepath, root, backup_idx).exists():
        backup_idx += 1

    for i in range(backup_idx - 1, 0, -1):
        shutil.move(str(backup_path(filepath, root, i)), str(backup_path(filepath, root, i + 1)))

    current = backup_path(filepath, root)
    current.parent.mkdir(parents=True, exist_ok=True)
    if current.exists():
        shutil.move(str(current), str(backup_path(filepath, root, 1)))

    shutil.copy2(filepath, current)
    logging.info(f"Created versioned backup: {current}")
    return current
# %% [func:create_backup:end]


# %% [func:strip_lines:start]
def strip_lines(
    lines: List[str],
    *,
    strip_prompt: bool = True,
    strip_markers: bool = True,
) -> List[str]:
    """Return `lines` without the AI schema header and/or cell markers.

    Recognizes markers in every registered `LanguageSpec` comment syntax
    (`# %% [...]`, `// %% [...]`, etc.). `[knobs:...]` markers are always
    preserved, and `[comment:...]` metadata unpacks back into native comments.
    """
    out: List[str] = []
    skipping_schema = False
    schema_just_ended = False
    filepath_prefixes = tuple(f"{p} filepath:" for p in COMMENT_PREFIXES)

    for line in lines:
        stripped = line.strip()
        parsed = parse_marker(line)
        cid = parsed[0] if parsed is not None else None

        if strip_prompt:
            if not out and stripped.startswith(filepath_prefixes):
                continue
            if cid in ("ai_schema:instructions", "ai_schema:pointer"):
                skipping_schema = True
                continue
            if skipping_schema:
                if cid == "ai_schema:end":
                    skipping_schema = False
                    schema_just_ended = True
                continue
            if schema_just_ended:
                if stripped == "" or stripped in _SCHEMA_TRAILER_LINES:
                    continue
                schema_just_ended = False

        if strip_markers and parsed is not None:
            cell_id, comment, indent = parsed
            if cell_id.startswith("knobs:"):
                out.append(line)
                continue
            if comment is not None:
                c_prefix = "#"
                for prefix in COMMENT_PREFIXES:
                    if stripped.startswith(f"{prefix} %% ["):
                        c_prefix = prefix
                        break
                for c_line in comment.split("\n"):
                    if c_line.strip():
                        out.append(f"{indent}{c_prefix} {c_line}\n")
                    else:
                        out.append(f"{indent}{c_prefix}\n")
            continue

        out.append(line)

    return out
# %% [func:strip_lines:end]


# %% [func:strip_file:start]
def strip_file(
    filepath: Path,
    *,
    strip_prompt: bool = True,
    strip_markers: bool = True,
) -> int:
    """Remove the AI schema header and/or `# %% [...]` cell markers from a file."""
    if not filepath.exists():
        logging.warning("strip: file not found: %s", filepath)
        return 0
    with open(filepath, "r", encoding="utf-8") as f:
        lines = f.readlines()

    out = strip_lines(lines, strip_prompt=strip_prompt, strip_markers=strip_markers)
    if out == lines:
        return 0

    with open(filepath, "w", encoding="utf-8") as f:
        f.writelines(out)
    return max(len(lines) - len(out), 1)
# %% [func:strip_file:end]


# %% [func:build_ignore_spec:start]
def build_ignore_spec(lines: List[str]):
    """Compile gitignore pattern lines into a pathspec.PathSpec, or None."""
    if not lines:
        return None
    try:
        import pathspec
    except ImportError:
        logging.warning("pathspec not installed; skipping ignore filtering")
        return None
    items = list(lines)
    try:
        return pathspec.PathSpec.from_lines("gitignore", items)
    except (KeyError, ValueError):
        return pathspec.PathSpec.from_lines("gitwildmatch", items)
# %% [func:build_ignore_spec:end]


# %% [func:load_ignore_spec:start]
def load_ignore_spec(directory: Path, names: Tuple[str, ...] = (".gitignore", ".ignore")):
    """Return a pathspec.PathSpec built from the named ignore files in `directory`, or None."""
    lines: List[str] = []
    for name in names:
        candidate = directory / name
        if candidate.is_file():
            try:
                with open(candidate, "r", encoding="utf-8") as f:
                    lines.extend(f.readlines())
            except (OSError, UnicodeDecodeError):
                continue
    return build_ignore_spec(lines)
# %% [func:load_ignore_spec:end]


# %% [func:_load_gitignore:start]
def _load_gitignore(root: Path):
    """Return a pathspec.PathSpec built from <root>/.gitignore, or None."""
    return load_ignore_spec(root, names=(".gitignore",))
# %% [func:_load_gitignore:end]


# %% [func:iter_target_files:start]
def iter_target_files(
    target: Path,
    *,
    use_gitignore: bool = True,
    include_hidden: bool = False,
) -> List[Path]:
    """Walk `target`, yielding `LanguageSpec`-supported files to annotate/index.

    Skips dotted dirs/files (.git, .venv, ...), dunder dirs (__pycache__, ...),
    common build/vendor directories (node_modules, target, dist, build), and
    CellSmith's own `.cellsmith/` support tree by default, honoring `.gitignore`.
    """
    if target.is_file():
        return [target] if target.suffix.lower() in SUPPORTED_SUFFIXES else []

    spec = _load_gitignore(target) if use_gitignore else None
    support = support_root(target).resolve()
    vendor_dirs = frozenset({"node_modules", "target", "dist", "build"})
    results: List[Path] = []

    for path in target.rglob("*"):
        if path.is_dir():
            continue
        rel = path.relative_to(target)
        parts = rel.parts

        if not include_hidden and any(p.startswith(".") for p in parts):
            continue
        if any(p.startswith("__") and p.endswith("__") for p in parts[:-1]):
            continue
        if any(p in vendor_dirs for p in parts[:-1]):
            continue
        if support in path.resolve().parents:
            continue
        if path.suffix.lower() not in SUPPORTED_SUFFIXES:
            continue
        if spec is not None and spec.match_file(rel.as_posix()):
            continue

        results.append(path)
    return sorted(results)
# %% [func:iter_target_files:end]
