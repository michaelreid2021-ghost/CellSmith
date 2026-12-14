# filepath: src/cellsmith/bugreport.py
"""Local bug-report inbox for parser and schema failures.

Reports are one Markdown file each under ``~/.cellsmith/bug_reports`` (or
``--bug-report-dir``). They are never written inside the target repository,
and free-text fields are rejected when they look like pasted source.
"""

from __future__ import annotations

import importlib
import json
import platform
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, Optional, Set, Tuple

from cellsmith import __version__
from cellsmith.languages import LANGUAGE_SPECS, get_language_spec

# %% [module:init:start]
BUG_REPORT_CATEGORIES = (
    "unclaimed_code",
    "read_blind_spot",
    "patch_rejection",
    "grammar_error",
    "schema_friction",
)

_TEXT_FIELDS = ("symptom", "syntactic_shape", "workaround_used")
_CODE_PASTE_RE = re.compile(
    r"```|%%\s*\[|^[ \t]{0,8}(?:def |class |function |export |import |const |let |var "
    r"|public |fn |func |package |#include\b|return )",
    re.MULTILINE,
)
_EXT_RE = re.compile(r"^\.?[A-Za-z0-9][A-Za-z0-9_+-]{0,15}$")
_TOOL_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_TOKEN_RE = re.compile(r"^[a-z0-9_]+$")
_MAX_FIELD_CHARS = 500
_MAX_FIELD_NEWLINES = 6

DedupKey = Tuple[str, str, str]
# %% [module:init:end]


# %% [class:BugReportRejected:start]
class BugReportRejected(ValueError):
    """The report was not written."""
# %% [class:BugReportRejected:end]


# %% [func:default_bug_report_dir:start]
def default_bug_report_dir() -> Path:
    """Per-user inbox. Never the workspace ``.cellsmith`` directory."""
    return Path.home() / ".cellsmith" / "bug_reports"
# %% [func:default_bug_report_dir:end]


# %% [func:_normalize_extension:start]
def _normalize_extension(raw: object) -> str:
    if not isinstance(raw, str) or not _EXT_RE.fullmatch(raw.strip()):
        raise BugReportRejected(
            "file_extension must be a short suffix such as '.ts' or '.py', with no source text."
        )
    text = raw.strip().lower()
    if not text.startswith("."):
        text = f".{text}"
    return text
# %% [func:_normalize_extension:end]


# %% [func:_check_structural_text:start]
def _check_structural_text(field: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BugReportRejected(f"{field} must be a non-empty structural description, not source code.")
    text = value.strip()
    if len(text) > _MAX_FIELD_CHARS or text.count("\n") > _MAX_FIELD_NEWLINES:
        raise BugReportRejected(
            f"{field} is too long. Describe the syntactic shape in a few sentences and do not paste source."
        )
    if _CODE_PASTE_RE.search(text):
        raise BugReportRejected(
            f"{field} looks like pasted source. Describe the construct (for example "
            "'trailing export const object') and do not include code."
        )
    return text
# %% [func:_check_structural_text:end]


# %% [func:_loaded_grammars:start]
def _loaded_grammars() -> list[str]:
    names: list[str] = []
    for spec in LANGUAGE_SPECS:
        if spec.ts_module is None:
            names.append(spec.name)
            continue
        try:
            importlib.import_module(spec.ts_module)
        except ImportError:
            continue
        names.append(spec.name)
    return names
# %% [func:_loaded_grammars:end]


# %% [func:_inside_workspace:start]
def _inside_workspace(directory: Path, workspace: Optional[Path]) -> bool:
    if workspace is None:
        return False
    try:
        directory.resolve().relative_to(workspace.resolve())
    except ValueError:
        return False
    return True
# %% [func:_inside_workspace:end]


# %% [func:_next_sequence:start]
def _next_sequence(directory: Path, day: str) -> int:
    highest = 0
    if directory.is_dir():
        for path in directory.glob(f"{day}-*.md"):
            match = re.match(rf"{day}-(\d+)_", path.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1
# %% [func:_next_sequence:end]


# %% [class:BugReportInbox:start]
class BugReportInbox:
    """Session-scoped writer. Dedup keys live only in memory."""

    def __init__(self, directory: Optional[Path] = None, workspace: Optional[Path] = None) -> None:
        self.directory = (directory if directory is not None else default_bug_report_dir()).expanduser()
        self.workspace = workspace
        self._seen: Set[DedupKey] = set()

    # %% [method:BugReportInbox.log:start]
    def log(self, args: Dict[str, object]) -> Dict[str, str]:
        """Write one report, or suppress a duplicate. Returns the JSON ack body."""
        category = args.get("category")
        if category not in BUG_REPORT_CATEGORIES:
            raise BugReportRejected(
                "category must be one of " + ", ".join(BUG_REPORT_CATEGORIES) + "."
            )
        extension = _normalize_extension(args.get("file_extension"))
        tool = args.get("affected_tool")
        if not isinstance(tool, str) or _TOOL_RE.fullmatch(tool.strip()) is None:
            raise BugReportRejected(
                "affected_tool must be a short tool name such as 'cellsmith_read' or 'cell_list'."
            )
        tool = tool.strip()
        fields = {name: _check_structural_text(name, args.get(name)) for name in _TEXT_FIELDS}

        file_path = args.get("file_path", "")
        if file_path is None:
            file_path = ""
        if not isinstance(file_path, str):
            raise BugReportRejected("file_path must be a string path used only for deduplication.")
        # The path is a dedup key only. It is intentionally absent from the file.
        dedup_path = file_path.strip().replace("\\", "/")
        key: DedupKey = (str(category), extension, dedup_path)
        if key in self._seen:
            return {"logged": "duplicate_suppressed"}

        directory = self.directory.resolve()
        if _inside_workspace(directory, self.workspace):
            raise BugReportRejected(
                "bug reports must not be written inside the target repository. "
                "Use the default ~/.cellsmith/bug_reports directory or a --bug-report-dir outside the workspace."
            )

        now = datetime.now(timezone.utc).replace(microsecond=0)
        day = now.strftime("%Y%m%d")
        directory.mkdir(parents=True, exist_ok=True)
        seq = _next_sequence(directory, day)
        ext_token = extension[1:]
        report_id = f"cs-{day}-{seq:03d}"
        filename = f"{day}-{seq:03d}_{category}_{ext_token}.md"
        destination = directory / filename
        spec = get_language_spec(extension)
        language_spec = spec.name if spec is not None else "unknown"
        frontmatter = _frontmatter(
            report_id=report_id,
            timestamp=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            category=str(category),
            affected_tool=tool,
            file_extension=extension,
            language_spec=language_spec,
            grammars=_loaded_grammars(),
        )
        body = (
            f"{frontmatter}\n"
            f"## Symptom\n{fields['symptom']}\n\n"
            f"## Syntactic Shape\n{fields['syntactic_shape']}\n\n"
            f"## Workaround Used\n{fields['workaround_used']}\n"
        )
        destination.write_text(body, encoding="utf-8")
        self._seen.add(key)
        return {"logged": report_id}
    # %% [method:BugReportInbox.log:end]
# %% [class:BugReportInbox:end]


# %% [func:_frontmatter:start]
def _frontmatter(
    *,
    report_id: str,
    timestamp: str,
    category: str,
    affected_tool: str,
    file_extension: str,
    language_spec: str,
    grammars: Iterable[str],
) -> str:
    grammar_list = ", ".join(name for name in grammars if _TOKEN_RE.fullmatch(name))
    lang = language_spec if _TOKEN_RE.fullmatch(language_spec) else "unknown"
    return (
        "---\n"
        f"id: {report_id}\n"
        f"timestamp: {timestamp}\n"
        f"category: {category}\n"
        f"affected_tool: {affected_tool}\n"
        f"file_extension: {file_extension}\n"
        f"cellsmith_version: {__version__}\n"
        f"python_version: {json.dumps(platform.python_version())}\n"
        f"os: {json.dumps(platform.platform())}\n"
        f"language_spec: {lang}\n"
        f"loaded_grammars: [{grammar_list}]\n"
        "---\n"
    )
# %% [func:_frontmatter:end]
