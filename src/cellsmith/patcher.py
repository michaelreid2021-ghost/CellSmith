# filepath: src/cellsmith/patcher.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""The patch engine: changelog gate, fail-closed validation, transactional revisions, and rollback.

`apply_revisions` snapshots each referenced file at most once before any disk
writes and records a transaction manifest so `rollback_revisions` can restore
all or selected `--targets` idempotently.
"""
# %% [module:init:end]

# %% [imports:start]
import ast
import json
import logging
import re
import shutil
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from cellsmith.annotator import annotate_file, plan_insertions
from cellsmith.constants import (
    CHANGELOG_FILE,
    FULL_SCHEMA_HEADER,
    POINTER_HEADER,
    SKILL_DOC_FILENAME,
    SKILL_DOC_MARKDOWN,
    SUPPORTED_SUFFIXES,
    VALID_CHANGE_TYPES,
)
from cellsmith.files import (
    create_backup,
    encode_marker_comment,
    extract_marker_id,
    parse_marker,
    strip_lines,
)
from cellsmith.languages import (
    get_language_spec,
    is_any_marker_line,
    validate_syntax_for_language,
)
from cellsmith.reader.schema import ReadRequest
from cellsmith.smoke import run_post_patch_smoke
from cellsmith.telemetry import ensure_runtime, instrument_file
from cellsmith.workspace import (
    archive_path,
    backup_path,
    baseline_snapshot_path,
    capture_baseline_snapshot,
    ensure_support_dirs,
    legacy_backup_path,
    load_transaction,
    resolve_tx_id,
    restore_from_archive,
    save_transaction,
    store_in_archive,
    store_patch_file,
)
# %% [imports:end]


# %% [class:AmbiguousMarkerError:start]
# %% [class_header:AmbiguousMarkerError:start]
class AmbiguousMarkerError(ValueError):
    """A payload targeted a `cell_id` that matches more than one marker."""

# %% [class_header:AmbiguousMarkerError:end]
    # %% [method:AmbiguousMarkerError.__init__:start]
    def __init__(self, report: str):
        super().__init__("ambiguous destination")
        self.report = report
    # %% [method:AmbiguousMarkerError.__init__:end]
# %% [class:AmbiguousMarkerError:end]


# %% [func:_marker_hits:start]
def _marker_hits(lines: List[str], marker_text: str) -> List[int]:
    """0-based indices of every line whose marker id equals `marker_text`'s id."""
    target_id = extract_marker_id(marker_text)
    if target_id is None:
        return [i for i, line in enumerate(lines) if line.strip() == marker_text.strip()]
    return [i for i, line in enumerate(lines) if extract_marker_id(line) == target_id]
# %% [func:_marker_hits:end]


# %% [func:_resolve_append_after:start]
def _resolve_append_after(
    lines: List[str], anchor: str
) -> Tuple[str, Optional[int], Optional[str], List[Tuple[int, str]]]:
    """Resolve `CELL_CREATE` `append_after` to a target marker line.

    Assumes `:end` when omitted and falls back to unique suffix/substring
    matching against `:end` markers while failing closed on ambiguity.
    """
    markers: List[Tuple[int, str]] = []
    for i, line in enumerate(lines):
        cid = extract_marker_id(line)
        if cid is not None:
            markers.append((i, cid))

    # %% [func:_resolve_append_after._pair_to_end:start]
    def _pair_to_end(idx: int, cid: str) -> Tuple[int, str]:
        if cid.endswith(":start"):
            end_id = cid[: -len(":start")] + ":end"
            for m_idx, m_cid in markers:
                if m_idx > idx and m_cid == end_id:
                    return m_idx, m_cid
        return idx, cid
    # %% [func:_resolve_append_after._pair_to_end:end]

    exact_hits = [(i, cid) for i, cid in markers if cid == anchor]
    if len(exact_hits) == 1:
        end_idx, end_id = _pair_to_end(exact_hits[0][0], exact_hits[0][1])
        return "exact", end_idx, end_id, exact_hits
    if len(exact_hits) > 1:
        return "ambiguous_exact", None, None, exact_hits

    if not anchor.endswith((":start", ":end")):
        assumed_id = f"{anchor}:end"
        assumed_hits = [(i, cid) for i, cid in markers if cid == assumed_id]
        if len(assumed_hits) == 1:
            return "assumed_end", assumed_hits[0][0], assumed_hits[0][1], assumed_hits
        if len(assumed_hits) > 1:
            return "ambiguous_exact", None, None, assumed_hits

    needle = anchor
    for suffix in (":start", ":end"):
        if needle.endswith(suffix):
            needle = needle[: -len(suffix)]
            break
    needle = needle.strip()
    if not needle:
        return "not_found", None, None, []

    end_markers = [
        (i, cid)
        for i, cid in markers
        if cid.endswith(":end") and not cid.startswith("ai_schema:")
    ]

    # %% [func:_resolve_append_after._base:start]
    def _base(cid: str) -> str:
        return cid[: -len(":end")]
    # %% [func:_resolve_append_after._base:end]

    suffix_hits = [
        (i, cid)
        for i, cid in end_markers
        if _base(cid) == needle
        or _base(cid).endswith(f":{needle}")
        or _base(cid).endswith(f".{needle}")
    ]
    if len(suffix_hits) == 1:
        return "fuzzy", suffix_hits[0][0], suffix_hits[0][1], suffix_hits
    if len(suffix_hits) > 1:
        return "ambiguous_fuzzy", None, None, suffix_hits

    sub_hits = [(i, cid) for i, cid in end_markers if needle in _base(cid)]
    if not sub_hits:
        needle_low = needle.lower()
        sub_hits = [(i, cid) for i, cid in end_markers if needle_low in _base(cid).lower()]

    if len(sub_hits) == 1:
        return "fuzzy", sub_hits[0][0], sub_hits[0][1], sub_hits
    if len(sub_hits) > 1:
        return "ambiguous_fuzzy", None, None, sub_hits

    return "not_found", None, None, []
# %% [func:_resolve_append_after:end]


# %% [func:_format_marker_for_file:start]
def _format_marker_for_file(
    filepath: Path, cell_id: str, comment_tag: str = "", indent: str = ""
) -> str:
    """Render a marker line using the file's `LanguageSpec` comment prefix."""
    spec = get_language_spec(filepath)
    if spec is not None:
        return spec.format_marker(cell_id, comment_tag=comment_tag, indent=indent)
    return f"{indent}# %% [{cell_id}]{comment_tag}\n"
# %% [func:_format_marker_for_file:end]


# %% [func:_cell_preview:start]
def _cell_preview(lines: List[str], start_idx: int, limit: int = 3) -> List[str]:
    out = []
    for line in lines[start_idx + 1 :]:
        if extract_marker_id(line) is not None:
            break
        if not line.strip():
            continue
        out.append(line.rstrip("\n"))
        if len(out) >= limit:
            break
    return out
# %% [func:_cell_preview:end]


# %% [func:_clean_cells:start]
def _clean_cells(lines: List[str], suffix: str) -> List[Tuple[str, List[str]]]:
    src = strip_lines(lines, strip_prompt=True, strip_markers=True)
    try:
        insertions = plan_insertions(src, suffix)
    except (SyntaxError, RuntimeError):
        return []

    starts, ends, order = {}, {}, []
    for lineno, marker in insertions:
        cid = extract_marker_id(marker)
        if not cid:
            continue
        if cid.endswith(":start"):
            cell_id = cid[: -len(":start")]
            starts[cell_id] = lineno
            order.append(cell_id)
        elif cid.endswith(":end"):
            ends[cid[: -len(":end")]] = lineno

    cells = []
    for cell_id in order:
        start = starts[cell_id]
        end = ends.get(cell_id, start + 1)
        cells.append((cell_id, [l.rstrip("\n") for l in src[start - 1 : end - 1]]))
    return cells
# %% [func:_clean_cells:end]


# %% [func:_clean_home:start]
def _clean_home(cells: List[Tuple[str, List[str]]], code_line: str) -> str:
    needle = code_line.strip()
    for cell_id, body in cells:
        if any(line.strip() == needle for line in body):
            return cell_id
    return "(unknown)"
# %% [func:_clean_home:end]


# %% [func:_format_ambiguity:start]
def _format_ambiguity(
    filename: str,
    field: str,
    cell_id: str,
    hits: List[int],
    lines: List[str],
    suffix: str,
) -> str:
    clean = _clean_cells(lines, suffix)
    line_nos = ", ".join(str(i + 1) for i in hits)
    out = [
        f"  {filename}: {field} `{cell_id}` matches {len(hits)} markers "
        f"(lines {line_nos})."
    ]
    for n, idx in enumerate(hits, 1):
        preview = _cell_preview(lines, idx)
        home = _clean_home(clean, preview[0]) if preview else "(unknown)"
        out.append(f"    [{n}] line {idx + 1}  ->  after re-annotate: {home}")
        for line in preview:
            out.append(f"           {line}")
        if not preview:
            out.append("           (empty cell)")
    return "\n".join(out)
# %% [func:_format_ambiguity:end]


# %% [func:_check_ambiguity:start]
def _check_ambiguity(data: dict, target_dir: Path) -> None:
    """Reject a payload whose targets don't resolve to exactly one marker."""
    problems: List[str] = []

    for rev in data.get("revisions", []):
        rev_type = rev.get("revision_type")
        if rev_type not in ("CELL_PATCH", "CELL_CREATE"):
            continue
        filename = rev.get("filename")
        if not filename:
            continue
        target_file = target_dir / filename
        if not target_file.exists():
            continue

        rel = _norm_rel(target_file, target_dir)
        lines = target_file.read_text(encoding="utf-8").splitlines(keepends=True)
        suffix = target_file.suffix

        if rev_type == "CELL_CREATE":
            anchor = _normalize_cell_id(rev.get("append_after"), filename, rel)
            if not anchor:
                continue
            match_status, _, _, matched_candidates = _resolve_append_after(lines, anchor)
            if match_status == "ambiguous_exact":
                hits = [m_idx for m_idx, _ in matched_candidates]
                problems.append(
                    _format_ambiguity(filename, "append_after", anchor, hits, lines, suffix)
                )
            elif match_status == "ambiguous_fuzzy":
                cand_lines = "\n".join(
                    f"    [{idx}] line {m_idx + 1}: [{cid}]"
                    for idx, (m_idx, cid) in enumerate(matched_candidates, 1)
                )
                problems.append(
                    f"  {filename}: append_after `{anchor}` matches {len(matched_candidates)} "
                    f"markers:\n{cand_lines}"
                )
            continue

        cell_id = _normalize_cell_id(rev.get("cell_id"), filename, rel)
        if not cell_id:
            continue

        if cell_id.endswith(":start") or cell_id.endswith(":end"):
            start_text = f"# %% [{cell_id}]"
            hits = _marker_hits(lines, start_text)
        else:
            start_text = f"# %% [{cell_id}:start]"
            hits = _marker_hits(lines, start_text) + _marker_hits(lines, f"# %% [{cell_id}]")
            hits = sorted(set(hits))

        if len(hits) > 1:
            problems.append(
                _format_ambiguity(filename, "cell_id", cell_id, hits, lines, suffix)
            )
            continue

        if len(hits) == 1 and start_text.endswith(":start]"):
            end_text = start_text.replace(":start]", ":end]")
            end_hits = [i for i in _marker_hits(lines, end_text) if i > hits[0]]
            if len(end_hits) > 1:
                problems.append(
                    _format_ambiguity(
                        filename, "cell_id", cell_id, [hits[0]] + end_hits, lines, suffix
                    )
                )

    if not problems:
        return

    raise AmbiguousMarkerError(
        "Patch NOT applied - ambiguous destination.\n\n"
        "These markers appear more than once or match multiple targets, so the destination is undecidable:\n\n"
        + "\n\n".join(problems)
        + "\n\nNothing was written. Specify an exact marker ID or regenerate markers with:\n\n"
        "    cellsmith reannotate <file>\n"
    )
# %% [func:_check_ambiguity:end]


# %% [func:_norm_rel:start]
def _norm_rel(path_like: str | Path, root: Path) -> str:
    candidate = Path(path_like)
    full = candidate if candidate.is_absolute() else (root / candidate)
    try:
        return full.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return Path(str(path_like).replace("\\", "/")).as_posix().lstrip("./")
# %% [func:_norm_rel:end]


# %% [func:_normalize_cell_id:start]
def _normalize_cell_id(
    raw_id: Optional[str], filename: str, rel: Optional[str] = None
) -> Optional[str]:
    """Strip accidental filename prefixes (e.g. `app.py:func:x:start`) or marker wrappers."""
    if not raw_id:
        return raw_id
    cid = raw_id.strip()
    extracted = extract_marker_id(cid)
    if extracted is not None:
        cid = extracted.strip()

    probe = cid[2:] if cid.startswith("./") else cid
    probe_posix = probe.replace("\\", "/")

    raw_posix = filename.replace("\\", "/").strip()
    candidates = {
        raw_posix,
        raw_posix.lstrip("./"),
        Path(raw_posix).name,
    }
    if rel:
        rel_posix = rel.replace("\\", "/").strip()
        candidates.add(rel_posix)
        candidates.add(rel_posix.lstrip("./"))
        candidates.add(Path(rel_posix).name)

    for prefix in sorted((c for c in candidates if c), key=len, reverse=True):
        lead = f"{prefix}:"
        if probe_posix.startswith(lead) and len(probe_posix) > len(lead):
            return probe[len(lead) :]
    return cid
# %% [func:_normalize_cell_id:end]


# %% [func:_validate_candidate_syntax:start]
def _validate_candidate_syntax(filepath: Path, content: str) -> Optional[str]:
    """Return an error string if `content` fails syntax validation, else None."""
    try:
        return validate_syntax_for_language(filepath, content)
    except RuntimeError as err:
        return str(err)
# %% [func:_validate_candidate_syntax:end]


# %% [func:_enclosing_class_at:start]
def _enclosing_class_at(lines: List[str], insert_idx: int) -> Optional[str]:
    """Return the enclosing class name if `insert_idx` sits inside `[class:...:start/end]`."""
    stack: List[str] = []
    for i in range(min(insert_idx, len(lines))):
        cid = extract_marker_id(lines[i])
        if not cid:
            continue
        if cid.startswith("class:") and cid.endswith(":start"):
            stack.append(cid[len("class:") : -len(":start")])
        elif cid.startswith("class:") and cid.endswith(":end") and stack:
            stack.pop()
    return stack[-1] if stack else None
# %% [func:_enclosing_class_at:end]


# %% [func:_check_cell_create_duplicates:start]
def _check_cell_create_duplicates(
    existing_lines: List[str], snippet: str, enclosing_class: Optional[str]
) -> Tuple[str, Optional[str]]:
    """Inspect Python `CELL_CREATE` snippet for duplicate defs in target scope.

    Returns `("ok", None)`, `("idempotent", symbol_name)`, or `("conflict", message)`.
    """
    try:
        snippet_tree = ast.parse(textwrap.dedent(snippet))
        clean_src = "".join(strip_lines(existing_lines, strip_prompt=True, strip_markers=True))
        file_tree = ast.parse(clean_src)
    except SyntaxError:
        return ("ok", None)

    DEF_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    new_defs = [n for n in snippet_tree.body if isinstance(n, DEF_TYPES)]
    if not new_defs:
        return ("ok", None)

    scope_body: List[ast.stmt] = list(file_tree.body)
    if enclosing_class:
        parts = enclosing_class.split(".")
        cur_body = scope_body
        for part in parts:
            found_cls = next(
                (n for n in cur_body if isinstance(n, ast.ClassDef) and n.name == part),
                None,
            )
            if found_cls is None:
                return ("ok", None)
            cur_body = list(found_cls.body)
        scope_body = cur_body

    existing_map = {
        n.name: n for n in scope_body if isinstance(n, DEF_TYPES) and not _decorator_is_accessor(n)
    }
    all_identical = True
    matched_names: List[str] = []
    for nd in new_defs:
        if _decorator_is_accessor(nd):
            all_identical = False
            continue
        ex = existing_map.get(nd.name)
        if ex is None:
            all_identical = False
            continue
        matched_names.append(nd.name)
        if ast.dump(ex) != ast.dump(nd):
            target_cid = (
                f"method:{enclosing_class}.{nd.name}"
                if enclosing_class
                else (f"class:{nd.name}" if isinstance(nd, ast.ClassDef) else f"func:{nd.name}")
            )
            return (
                "conflict",
                f"`{nd.name}` already exists in this scope; use CELL_PATCH on "
                f"`{target_cid}:start` instead of CELL_CREATE to avoid duplicate definitions.",
            )

    if matched_names and all_identical and len(matched_names) == len(new_defs):
        return ("idempotent", ", ".join(matched_names))
    return ("ok", None)
# %% [func:_check_cell_create_duplicates:end]


# %% [func:_decorator_is_accessor:start]
def _decorator_is_accessor(node: ast.AST) -> bool:
    for dec in getattr(node, "decorator_list", []):
        if isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter", "overload"):
            return True
        if isinstance(dec, ast.Name) and dec.id == "overload":
            return True
    return False
# %% [func:_decorator_is_accessor:end]


# %% [func:_check_class_header_leak:start]
def _check_class_header_leak(
    lines: List[str], end_idx: int, class_name: str, code: str
) -> Optional[str]:
    """Prevent `class_header` CELL_PATCH from duplicating methods below it."""
    class_end_id = f"class:{class_name}:end"
    existing_methods: Set[str] = set()
    prefix = f"method:{class_name}."
    for line in lines[end_idx:]:
        cid = extract_marker_id(line)
        if not cid:
            continue
        if cid == class_end_id:
            break
        if cid.startswith(prefix) and cid.endswith(":start"):
            tail = cid[len(prefix) : -len(":start")]
            if "." not in tail:
                existing_methods.add(tail)
    if not existing_methods:
        return None

    clean_patch = "".join(strip_lines(code.splitlines(keepends=True), strip_prompt=False, strip_markers=True))
    try:
        tree = ast.parse(textwrap.dedent(clean_patch))
    except SyntaxError:
        return None
    leaked: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in existing_methods:
            leaked.append(node.name)
    if leaked:
        names = ", ".join(sorted(set(leaked)))
        return (
            f"class_header:{class_name} patch includes existing method(s) ({names}) "
            f"that live in separate method cells; patch `method:{class_name}.<name>:start` "
            f"or `class:{class_name}:start` instead."
        )
    return None
# %% [func:_check_class_header_leak:end]


# %% [func:_instrument_patched:start]
def _instrument_patched(
    touched_files: dict, patched_cells: dict, target_dir: Path, results: list
) -> None:
    python_files = [f for f in touched_files if f.suffix == ".py" and f.exists()]
    if not python_files:
        return
    ensure_runtime(target_dir)
    for filepath in python_files:
        cells = patched_cells.get(filepath)
        wrapped = instrument_file(filepath, cells if cells else None)
        if wrapped:
            results.append(
                (True, f"Telemetry [{filepath.name}] OK - instrumented {wrapped} cell(s)")
            )
# %% [func:_instrument_patched:end]


# %% [func:_run_post_patch_read:start]
def _run_post_patch_read(request: "ReadRequest", target_dir: Path) -> None:
    from cellsmith.reader import build_graph
    from cellsmith.reader.compiler import compile_read

    try:
        graph = build_graph(target_dir)
        print("\n# ===== POST-PATCH READ =====")
        print(compile_read(graph, request))
    except KeyError as e:
        logging.warning(f"post_patch_read skipped: {e}")
# %% [func:_run_post_patch_read:end]


# %% [func:reannotate_file:start]
def reannotate_file(
    filepath: Path,
    target_dir: Path,
    header: str = None,
    *,
    promote_docstrings: bool = False,
    force: bool = True,
) -> None:
    if header is None:
        header = _detect_header(filepath, target_dir)
    annotate_file(
        filepath,
        header=header,
        promote_docstrings=promote_docstrings,
        force=force,
    )
# %% [func:reannotate_file:end]


# %% [func:_validate_changelog:start]
def _validate_changelog(entries: list) -> list:
    if not isinstance(entries, list) or not entries:
        raise ValueError(
            "patch payload missing required `changelog` array (must contain at "
            "least one entry with change_type + summary)."
        )

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    normalized = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ValueError(f"changelog[{i}] is not an object")
        change_type = entry.get("change_type")
        summary = entry.get("summary")
        if change_type not in VALID_CHANGE_TYPES:
            raise ValueError(
                f"changelog[{i}].change_type must be one of "
                f"{sorted(VALID_CHANGE_TYPES)}; got {change_type!r}"
            )
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError(f"changelog[{i}].summary must be a non-empty string")
        normalized.append({
            "timestamp": entry.get("timestamp") or now,
            "author": entry.get("author"),
            "change_type": change_type,
            "summary": summary.strip(),
            "details": entry.get("details") or [],
        })
    return normalized
# %% [func:_validate_changelog:end]


# %% [module:init:append_after_re:start]
# One anchor token. Commas and whitespace are the local-model copy loop.
_APPEND_AFTER_RE = re.compile(r"^[^\s,]+$")
# %% [module:init:append_after_re:end]


# %% [func:append_after_is_well_formed:start]
def append_after_is_well_formed(value: object) -> bool:
    """True when `append_after` is a single marker token with no comma or whitespace."""
    return isinstance(value, str) and _APPEND_AFTER_RE.fullmatch(value) is not None
# %% [func:append_after_is_well_formed:end]


# %% [func:_validate_revisions_preflight:start]
def _validate_revisions_preflight(data: dict) -> None:
    """Fail closed before any disk write when code-bearing revisions lack valid content."""
    revisions = data.get("revisions")
    artifacts = data.get("artifacts")

    if revisions is not None and not isinstance(revisions, list):
        raise ValueError("`revisions` must be a list.")
    if artifacts is not None and not isinstance(artifacts, list):
        raise ValueError("`artifacts` must be a list.")

    rev_list = revisions or []
    art_list = artifacts or []
    if not rev_list and not art_list:
        raise ValueError("Patch payload contains no `revisions` or `artifacts`.")

    allowed_empty_files = frozenset({"__init__.py", ".gitkeep", "py.typed"})
    code_ops = frozenset({"CELL_PATCH", "CELL_CREATE", "REPLACE", "FILE_CREATE"})
    alias_keys = ("content", "code", "new_code", "body")

    for idx, rev in enumerate(rev_list, 1):
        if not isinstance(rev, dict):
            raise ValueError(f"Revision [{idx}] must be an object.")
        rev_type = rev.get("revision_type")
        filename = rev.get("filename") or "<missing filename>"
        if "append_after" in rev and rev.get("append_after") not in (None, ""):
            anchor = rev.get("append_after")
            if not append_after_is_well_formed(anchor):
                raise ValueError(
                    f"Revision [{idx}] ({rev_type} on {filename!r}) field 'append_after' "
                    "must be a single marker id with no spaces or commas "
                    f"(got {anchor!r}). Nothing written."
                )
        if rev_type not in code_ops:
            continue

        if "code_content" not in rev or rev["code_content"] is None:
            found_aliases = [k for k in alias_keys if k in rev]
            hint = f" (found unsupported key(s): {', '.join(found_aliases)})" if found_aliases else ""
            raise ValueError(
                f"Revision [{idx}] ({rev_type} on {filename!r}) is missing required field "
                f"'code_content'{hint}. Nothing written."
            )

        code = rev["code_content"]
        if not isinstance(code, str):
            raise ValueError(
                f"Revision [{idx}] ({rev_type} on {filename!r}) field 'code_content' must be a string. "
                "Nothing written."
            )

        stripped = code.strip()
        if not stripped:
            if not (rev_type == "FILE_CREATE" and Path(str(filename)).name in allowed_empty_files):
                raise ValueError(
                    f"Revision [{idx}] ({rev_type} on {filename!r}) has empty 'code_content'. "
                    "Refusing destructive empty write; use FILE_DELETE or ARCHIVE to remove files."
                )
        elif rev_type == "CELL_PATCH":
            non_marker_lines = [
                ln for ln in stripped.splitlines()
                if ln.strip() and not is_any_marker_line(ln)
            ]
            if not non_marker_lines:
                raise ValueError(
                    f"Revision [{idx}] (CELL_PATCH on {filename!r}) 'code_content' contains only "
                    "cell markers and no code. Refusing destructive empty cell replacement."
                )
# %% [func:_validate_revisions_preflight:end]


# %% [func:write_skill_doc:start]
def write_skill_doc(project_root: Path) -> Path:
    project_root.mkdir(parents=True, exist_ok=True)
    path = project_root / SKILL_DOC_FILENAME
    path.write_text(SKILL_DOC_MARKDOWN, encoding="utf-8")
    return path
# %% [func:write_skill_doc:end]


# %% [func:_write_changelog:start]
def _write_changelog(entries: list, target_dir: Path) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / CHANGELOG_FILE
    with open(path, "a", encoding="utf-8") as f:
        for entry in entries:
            f.write(json.dumps(entry) + "\n")
    logging.info(f"Recorded {len(entries)} changelog entry(s) in {path}")
# %% [func:_write_changelog:end]


# %% [func:_detect_header:start]
def _detect_header(filepath: Path, target_dir: Path) -> str:
    spec = get_language_spec(filepath)
    if spec is not None and spec.comment_prefix != "#":
        return spec.format_pointer_header()
    if filepath.suffix.lower() in (".yaml", ".yml"):
        return POINTER_HEADER

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for _ in range(20):
                line = f.readline()
                if not line:
                    break
                if "[ai_schema:pointer]" in line:
                    return POINTER_HEADER
                if "[ai_schema:instructions]" in line:
                    return FULL_SCHEMA_HEADER
    except OSError:
        pass
    if (target_dir / SKILL_DOC_FILENAME).exists():
        return POINTER_HEADER
    return FULL_SCHEMA_HEADER
# %% [func:_detect_header:end]


# %% [func:apply_revisions:start]
def apply_revisions(
    data: dict,
    target_dir: Path,
    *,
    trace: bool = False,
    json_file: Optional[Path] = None,
    auto_smoke_help: bool = True,
    smoke_test_cmd: Optional[str] = None,
) -> bool:
    """Apply a patch payload transactionally per file.

    Captures at most one baseline backup per existing file prior to mutation.
    Applies operations per file up to any breaking error on that file while
    allowing independent files to complete idempotently.
    """
    changelog_entries = _validate_changelog(data.get("changelog"))
    _validate_revisions_preflight(data)
    _check_ambiguity(data, target_dir)
    post_read = data.get("post_patch_read")
    read_request = ReadRequest.from_dict(post_read) if post_read else None
    telemetry = bool(data.get("telemetry", False)) or trace

    tx_id = resolve_tx_id(json_file, data.get("patch_name"))
    tx_files: Dict[str, dict] = {}
    splice_ledger: List[dict] = []
    halted_files: Set[str] = set()
    results: List[Tuple[bool, str]] = []
    touched_files: Dict[Path, str] = {}
    patched_cells: Dict[Path, Set[str]] = {}
    rollback_token = "__CELLSMITH_ROLLBACK_PATCH_NAME__"

    # %% [func:apply_revisions._snapshot_once:start]
    def _snapshot_once(filepath: Path) -> str:
        rel = _norm_rel(filepath, target_dir)
        if rel not in tx_files:
            existed = filepath.exists()
            baseline_rel = None
            if existed and filepath.is_file():
                ensure_support_dirs(target_dir)
                baseline_rel = capture_baseline_snapshot(filepath, target_dir, tx_id)
                create_backup(filepath, target_dir)
            tx_files[rel] = {
                "existed": existed,
                "baseline": baseline_rel,
                "archived": False,
                "moved_to": None,
                "moved_from": None,
            }
        return rel
    # %% [func:apply_revisions._snapshot_once:end]

    # %% [func:apply_revisions._ok:start]
    def _ok(label: str, message: str) -> None:
        results.append((True, f"{label} OK - {message}"))
    # %% [func:apply_revisions._ok:end]

    # %% [func:apply_revisions._fail:start]
    def _fail(label: str, message: str, halt_rel: Optional[str] = None) -> None:
        if halt_rel:
            halted_files.add(halt_rel)
        results.append((False, f"{label} FAILED - {message}"))
    # %% [func:apply_revisions._fail:end]

    # %% [func:apply_revisions._touch:start]
    def _touch(filepath: Path) -> None:
        if filepath.suffix.lower() in SUPPORTED_SUFFIXES and filepath not in touched_files:
            touched_files[filepath] = _detect_header(filepath, target_dir)
    # %% [func:apply_revisions._touch:end]

    # %% [func:apply_revisions._note_cell:start]
    def _note_cell(filepath: Path, cell_id: str) -> None:
        patched_cells.setdefault(filepath, set()).add(cell_id)
    # %% [func:apply_revisions._note_cell:end]

    # %% [func:apply_revisions._apply_splice_node:start]
    def _apply_splice_node(
        rev: dict, root_dir: Path
    ) -> Tuple[bool, str, Optional[Path], List[Path]]:
        from cellsmith.adapters.dag import DAGValidationError, splice_node

        rel_filename = rev.get("filename", ".")
        workflow_dir = (root_dir / rel_filename).resolve()
        after_id = rev.get("after_id")
        new_id = rev.get("new_id")
        node_type = rev.get("node_type", "step")
        code_content = rev.get("code_content")
        statuses = rev.get("statuses", ["Succeeded"])

        if not new_id:
            return False, "SPLICE_NODE requires 'new_id' to be specified.", None, []
        try:
            created_path, modified_paths = splice_node(
                target_dir=workflow_dir,
                after_id=after_id,
                new_id=new_id,
                node_type=node_type,
                raw_content=code_content,
                statuses=statuses,
            )
            splice_ledger.append({
                "filename": rel_filename,
                "new_id": new_id,
                "after_id": after_id,
            })
            return (
                True,
                f"spliced {new_id} into {workflow_dir.name} -> {created_path.name}",
                created_path,
                modified_paths,
            )
        except (ValueError, FileNotFoundError, DAGValidationError) as err:
            return False, str(err), None, []
    # %% [func:apply_revisions._apply_splice_node:end]

    for n, artifact in enumerate(data.get("artifacts", []), 1):
        label = f"Artifact [{n}]"
        filename = artifact.get("filename")
        code = artifact.get("code_content")
        if not filename or code is None:
            _fail(label, "artifact entries require `filename` and `code_content`.")
            continue
        target_file = target_dir / filename
        rel = _snapshot_once(target_file)
        syn_err = _validate_candidate_syntax(target_file, code)
        if syn_err:
            _fail(label, f"artifact {filename} has invalid syntax ({syn_err}).", rel)
            continue
        _touch(target_file)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(code, encoding="utf-8")
        _ok(label, f"created {filename}")

    LABELS = {
        "CELL_PATCH": "Cell Patch",
        "REPLACE": "Replace",
        "FILE_CREATE": "File Create",
        "CELL_CREATE": "Cell Create",
        "FILE_MOVE": "File Move",
        "ARCHIVE": "Archive",
        "FILE_DELETE": "File Delete",
        "SPLICE_NODE": "Splice Node",
    }

    for n, rev in enumerate(data.get("revisions", []), 1):
        rev_type = rev.get("revision_type")
        label = f"{LABELS.get(rev_type, 'Revision')} [{n}]"
        filename = rev.get("filename")
        code = rev.get("code_content")

        if rev_type not in LABELS:
            _fail(label, f"unknown revision_type {rev_type!r}; use one of {sorted(LABELS)}.")
            continue
        if not filename:
            _fail(label, "missing `filename`.")
            continue

        target_file = target_dir / filename
        rel = _norm_rel(target_file, target_dir)
        if rel in halted_files:
            _fail(
                label,
                f"skipped on {filename} because an earlier revision on this file failed; "
                "prior valid revisions on this file were preserved.",
                rel,
            )
            continue

        if rev_type in ("ARCHIVE", "FILE_DELETE"):
            verb = "archived" if rev_type == "ARCHIVE" else "deleted"
            if not target_file.exists():
                if archive_path(target_file, target_dir).exists():
                    _ok(label, f"{filename} already {verb} (idempotent)")
                else:
                    _fail(label, f"cannot {verb[:-1]} {filename}: file does not exist.", rel)
                continue
            _snapshot_once(target_file)
            ensure_support_dirs(target_dir)
            destination = store_in_archive(target_file, target_dir)
            tx_files[rel]["archived"] = True
            _ok(label, f"{verb} {filename} (recoverable at {destination})")
            continue

        if rev_type == "FILE_MOVE":
            new_filename = rev.get("new_filename")
            if not new_filename:
                _fail(
                    label,
                    "FILE_MOVE requires a `new_filename` field with the destination path.",
                    rel,
                )
                continue
            new_target = target_dir / new_filename
            new_rel = _norm_rel(new_target, target_dir)
            if not target_file.exists():
                if new_target.exists():
                    _ok(label, f"{filename} already moved to {new_filename} (idempotent)")
                else:
                    _fail(
                        label,
                        f"cannot move {filename}: file does not exist. Check project tree.",
                        rel,
                    )
                continue
            try:
                moved_text = target_file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as err:
                _fail(
                    label,
                    f"cannot move {filename} to {new_filename}: source is not valid UTF-8 ({err}). "
                    "Filesystem left unchanged.",
                    rel,
                )
                continue
            syn_err = _validate_candidate_syntax(new_target, moved_text)
            if syn_err:
                _fail(
                    label,
                    f"FILE_MOVE of {filename} to {new_filename} failed syntax check for "
                    f"{new_target.suffix or 'the destination'} ({syn_err}); filesystem left unchanged.",
                    rel,
                )
                continue
            _snapshot_once(target_file)
            _snapshot_once(new_target)
            new_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target_file), str(new_target))
            tx_files[rel]["moved_to"] = new_rel
            tx_files[new_rel]["moved_from"] = rel
            _ok(label, f"moved {filename} to {new_filename}")
            continue

        if rev_type == "SPLICE_NODE":
            ok, msg, created_path, modified_paths = _apply_splice_node(rev, target_dir)
            if ok:
                if created_path:
                    _touch(created_path)
                for p in modified_paths:
                    if p.is_file():
                        _touch(p)
                _ok(label, msg)
            else:
                _fail(label, msg)
            continue

        if not isinstance(code, str):
            _fail(
                label,
                f"{rev_type} on {filename} requires string `code_content`.",
                rel,
            )
            continue

        is_new_file = not target_file.exists()
        if is_new_file and rev_type not in ("REPLACE", "FILE_CREATE"):
            _fail(
                label,
                f"target file {filename} does not exist. Use FILE_CREATE to create new files.",
                rel,
            )
            continue

        if rev_type in ("REPLACE", "FILE_CREATE"):
            _snapshot_once(target_file)
            syn_err = _validate_candidate_syntax(target_file, code)
            if syn_err:
                _fail(
                    label,
                    f"replacement for {filename} failed syntax check ({syn_err}); "
                    "file left at previous valid state.",
                    rel,
                )
                continue
            _touch(target_file)
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(code, encoding="utf-8")
            _ok(label, f"{'created' if is_new_file else 'replaced'} {filename}")

        elif rev_type == "CELL_PATCH":
            cell_id = _normalize_cell_id(rev.get("cell_id"), filename, rel)
            if not cell_id:
                _fail(
                    label,
                    "CELL_PATCH requires `cell_id` matching an existing marker.",
                    rel,
                )
                continue

            lines = target_file.read_text(encoding="utf-8").splitlines(keepends=True)
            if cell_id.endswith(":start") or cell_id.endswith(":end"):
                wanted_start_id = cell_id
                bare_id = cell_id
            else:
                wanted_start_id = f"{cell_id}:start"
                bare_id = cell_id

            start_idx = -1
            is_paired = False
            matched_id = wanted_start_id
            for i, line in enumerate(lines):
                cid = extract_marker_id(line)
                if cid is None:
                    continue
                if cid == wanted_start_id:
                    start_idx = i
                    is_paired = cid.endswith(":start")
                    matched_id = cid
                    break
                if cid == bare_id:
                    start_idx = i
                    is_paired = False
                    matched_id = cid
                    break

            if start_idx == -1:
                _fail(
                    label,
                    f"marker `[{wanted_start_id}]` not found in {filename}. "
                    "Re-read the file cell list if unsure.",
                    rel,
                )
                continue

            orig_parsed = parse_marker(lines[start_idx])
            orig_comment = orig_parsed[1] if orig_parsed else None
            orig_indent = orig_parsed[2] if orig_parsed else ""

            if not is_paired and start_idx > 0:
                rewind_idx = start_idx - 1
                while rewind_idx >= 0:
                    prev = lines[rewind_idx].strip()
                    if extract_marker_id(lines[rewind_idx]) is not None:
                        break
                    if prev.startswith("import ") or prev.startswith("from "):
                        start_idx = rewind_idx
                    rewind_idx -= 1

            expected_end_id = (
                matched_id[: -len(":start")] + ":end" if is_paired else None
            )
            end_idx = -1
            for i in range(start_idx + 1, len(lines)):
                cid = extract_marker_id(lines[i])
                if is_paired:
                    if cid == expected_end_id:
                        end_idx = i + 1
                        break
                elif cid is not None:
                    end_idx = i
                    break
            if end_idx == -1:
                end_idx = len(lines)

            if (
                target_file.suffix.lower() == ".py"
                and matched_id.startswith("class_header:")
                and matched_id.endswith(":start")
            ):
                cls_name = matched_id[len("class_header:") : -len(":start")]
                leak_err = _check_class_header_leak(lines, end_idx, cls_name, code)
                if leak_err:
                    _fail(label, leak_err, rel)
                    continue

            if not code.endswith("\n"):
                code += "\n"
            patch_lines = code.splitlines(keepends=True)

            for idx_p, raw_p in enumerate(patch_lines):
                parsed_p = parse_marker(raw_p)
                if parsed_p is not None:
                    p_cid, p_comment, p_indent = parsed_p
                    c_tag = encode_marker_comment(p_comment) if p_comment else ""
                    patch_lines[idx_p] = _format_marker_for_file(
                        target_file, p_cid, comment_tag=c_tag, indent=p_indent
                    )

            if is_paired and patch_lines:
                first_nonblank = next((i for i, l in enumerate(patch_lines) if l.strip()), None)
                if first_nonblank is None or extract_marker_id(patch_lines[first_nonblank]) != matched_id:
                    comment_tag = encode_marker_comment(orig_comment) if orig_comment else ""
                    patch_lines.insert(
                        0,
                        _format_marker_for_file(
                            target_file, matched_id, comment_tag=comment_tag, indent=orig_indent
                        ),
                    )
                elif orig_comment:
                    p_first = parse_marker(patch_lines[first_nonblank])
                    if p_first and p_first[1] is None:
                        patch_lines[first_nonblank] = _format_marker_for_file(
                            target_file,
                            matched_id,
                            comment_tag=encode_marker_comment(orig_comment),
                            indent=p_first[2],
                        )
                last_nonblank = next(
                    (i for i in range(len(patch_lines) - 1, -1, -1) if patch_lines[i].strip()),
                    None,
                )
                if (
                    expected_end_id
                    and (
                        last_nonblank is None
                        or extract_marker_id(patch_lines[last_nonblank]) != expected_end_id
                    )
                ):
                    patch_lines.append(
                        _format_marker_for_file(target_file, expected_end_id, indent=orig_indent)
                    )

            new_lines = lines[:start_idx] + patch_lines + lines[end_idx:]
            candidate = "".join(new_lines)
            syn_err = _validate_candidate_syntax(target_file, candidate)
            if syn_err:
                _fail(
                    label,
                    f"patched {cell_id} in {filename} produced invalid syntax ({syn_err}); "
                    "preserved file state up to prior valid revision.",
                    rel,
                )
                continue

            _snapshot_once(target_file)
            _touch(target_file)
            target_file.write_text(candidate, encoding="utf-8")
            _note_cell(target_file, matched_id)
            _ok(label, f"patched {cell_id} in {filename}")

        elif rev_type == "CELL_CREATE":
            lines = target_file.read_text(encoding="utf-8").splitlines(keepends=True)
            insert_idx = len(lines)
            placement = "at end of file"
            inferred_anchor_note = ""
            append_after = _normalize_cell_id(rev.get("append_after"), filename, rel)
            if append_after:
                match_status, matched_idx, resolved_id, matched_candidates = (
                    _resolve_append_after(lines, append_after)
                )
                if match_status == "not_found":
                    _fail(
                        label,
                        f"`append_after` marker `[{append_after}]` not found in {filename}.",
                        rel,
                    )
                    continue
                if match_status in ("ambiguous_exact", "ambiguous_fuzzy"):
                    cand_str = ", ".join(
                        f"[{cid}] (line {m_idx + 1})"
                        for m_idx, cid in matched_candidates
                    )
                    _fail(
                        label,
                        f"`append_after` `{append_after}` is ambiguous in {filename}; "
                        f"matches: {cand_str}. Specify the exact `:end` marker.",
                        rel,
                    )
                    continue
                insert_idx = matched_idx + 1
                placement = f"after [{resolved_id}]"
                if match_status in ("assumed_end", "fuzzy"):
                    inferred_anchor_note = (
                        f" — inferred from append_after={append_after!r}; if incorrect, "
                        f"execute cellsmith_rollback(patch_name='{rollback_token}', "
                        f"targets=['{rel}']) and resend with the exact append_after marker"
                    )
            else:
                for i, line in enumerate(lines):
                    if extract_marker_id(line) in ("module:main_guard", "module:main_guard:start"):
                        insert_idx = i
                        placement = "before module:main_guard"
                        break

            if target_file.suffix.lower() == ".py":
                enclosing_cls = _enclosing_class_at(lines, insert_idx)
                dup_status, dup_info = _check_cell_create_duplicates(lines, code, enclosing_cls)
                if dup_status == "idempotent":
                    _ok(label, f"{dup_info} already present in {filename} (idempotent)")
                    continue
                if dup_status == "conflict":
                    _fail(label, dup_info or "duplicate symbol conflict", rel)
                    continue

            if not code.endswith("\n"):
                code += "\n"
            new_lines = lines[:insert_idx] + ["\n" + code] + lines[insert_idx:]
            candidate = "".join(new_lines)
            syn_err = _validate_candidate_syntax(target_file, candidate)
            if syn_err:
                _fail(
                    label,
                    f"CELL_CREATE in {filename} produced invalid syntax ({syn_err}); "
                    "preserved file state up to prior valid revision.",
                    rel,
                )
                continue

            _snapshot_once(target_file)
            _touch(target_file)
            target_file.write_text(candidate, encoding="utf-8")
            _ok(label, f"inserted new cell in {filename} ({placement}){inferred_anchor_note}")

    for filepath, header in touched_files.items():
        if not filepath.exists():
            continue
        syn_err = _validate_candidate_syntax(filepath, filepath.read_text(encoding="utf-8"))
        if syn_err:
            _fail(
                f"Post-check [{filepath.name}]",
                f"patched file no longer parses ({syn_err}).",
            )
            continue
        reannotate_file(filepath, target_dir, header=header, force=True)

    if telemetry:
        _instrument_patched(touched_files, patched_cells, target_dir, results)

    if all(ok for ok, _ in results) and (auto_smoke_help or smoke_test_cmd):
        smoke_results = run_post_patch_smoke(
            touched_files.keys(),
            target_dir,
            auto_help=auto_smoke_help,
            smoke_cmd=smoke_test_cmd,
        )
        results.extend(smoke_results)

    any_success = any(ok for ok, _ in results)
    all_ok = all(ok for ok, _ in results)
    if any_success or not results:
        _write_changelog(changelog_entries, target_dir)
    else:
        logging.warning("No operations applied; changelog not recorded.")

    filed_path: Optional[Path] = None
    if any_success and json_file is not None:
        filed_path = store_patch_file(json_file, target_dir, data.get("patch_name"))

    rollback_ref = (
        filed_path.name
        if filed_path is not None
        else (data.get("patch_name") or tx_id)
    )
    for _, line in results:
        print(line.replace(rollback_token, rollback_ref))

    if any_success and (tx_files or splice_ledger):
        ensure_support_dirs(target_dir)
        manifest = {
            "tx_id": tx_id,
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "original_file": json_file.name if json_file is not None else None,
            "filed_file": filed_path.name if filed_path is not None else None,
            "files": tx_files,
            "splice_ops": splice_ledger,
        }
        save_transaction(target_dir, tx_id, manifest)

    if all_ok and read_request is not None:
        _run_post_patch_read(read_request, target_dir)
    return all_ok
# %% [func:apply_revisions:end]


# %% [func:_normalize_target_filter:start]
def _normalize_target_filter(
    targets: Optional[Iterable[str]], target_dir: Path
) -> Optional[Set[str]]:
    """Return normalized relative POSIX target set, or None when rolling back all."""
    if targets is None:
        return None
    tokens: List[str] = []
    for raw in targets:
        for part in str(raw).split(","):
            cleaned = part.strip()
            if cleaned:
                tokens.append(cleaned)
    if not tokens or any(t.lower() == "all" for t in tokens):
        return None
    return {_norm_rel(t, target_dir) for t in tokens}
# %% [func:_normalize_target_filter:end]


# %% [func:rollback_revisions:start]
def rollback_revisions(
    data: dict,
    target_dir: Path,
    *,
    targets: Optional[Iterable[str]] = None,
    json_file: Optional[Path] = None,
) -> None:
    """Idempotently revert all or selected `--targets` from a patch payload."""
    target_filter = _normalize_target_filter(targets, target_dir)

    # %% [func:rollback_revisions._matches:start]
    def _matches(rel_path: str, partner: Optional[str] = None) -> bool:
        if target_filter is None:
            return True
        if rel_path in target_filter:
            return True
        if partner and partner in target_filter:
            return True
        return False
    # %% [func:rollback_revisions._matches:end]

    manifest = load_transaction(target_dir, json_file, data.get("patch_name"))
    if manifest is not None:
        tx_id = manifest.get("tx_id", "")
        files_map: Dict[str, dict] = manifest.get("files", {})

        for sp in reversed(manifest.get("splice_ops", [])):
            rel_fn = _norm_rel(sp.get("filename", "."), target_dir)
            if not _matches(rel_fn):
                continue
            from cellsmith.adapters.dag import unsplice_node

            workflow_dir = (target_dir / sp.get("filename", ".")).resolve()
            new_id = sp.get("new_id")
            if workflow_dir.exists() and new_id:
                try:
                    unsplice_node(workflow_dir, new_id=new_id, after_id=sp.get("after_id"))
                    logging.info(f"Rolled back SPLICE_NODE: removed {new_id}")
                except Exception as e:
                    logging.warning(f"Failed to rollback SPLICE_NODE for {new_id}: {e}")

        for rel_path, info in files_map.items():
            partner = info.get("moved_from") or info.get("moved_to")
            if not _matches(rel_path, partner):
                continue
            if not info.get("existed", False):
                dest = target_dir / rel_path
                if dest.exists() and dest.is_file():
                    dest.unlink()
                    logging.info(f"Removed created file (rollback): {dest}")

        for rel_path, info in files_map.items():
            partner = info.get("moved_from") or info.get("moved_to")
            if not _matches(rel_path, partner):
                continue
            if not info.get("existed", False):
                continue
            dest = target_dir / rel_path
            snap = baseline_snapshot_path(dest, target_dir, tx_id)
            if snap.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(snap, dest)
                logging.info(f"Restored baseline snapshot (rollback): {dest}")
            elif info.get("archived") and restore_from_archive(dest, target_dir):
                logging.info(f"Restored from archive (rollback): {dest}")
        return

    revisions = list(reversed(data.get("revisions", [])))
    restored_paths: Set[Path] = set()

    # %% [func:rollback_revisions._restore_from_backup_once:start]
    def _restore_from_backup_once(target_file: Path) -> bool:
        resolved = target_file.resolve()
        if resolved in restored_paths:
            return True
        current = backup_path(target_file, target_dir)
        legacy = False
        if not current.exists():
            current = legacy_backup_path(target_file)
            legacy = True
        if not current.exists():
            return False

        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(current, target_file)
        current.unlink()
        restored_paths.add(resolved)
        logging.info(f"Restored file from backup (rollback): {target_file}")

        # %% [func:rollback_revisions._restore_from_backup_once._at:start]
        def _at(index: int) -> Path:
            return (
                legacy_backup_path(target_file, index)
                if legacy
                else backup_path(target_file, target_dir, index)
            )
        # %% [func:rollback_revisions._restore_from_backup_once._at:end]

        idx = 1
        while _at(idx).exists():
            shutil.move(str(_at(idx)), str(_at(idx - 1)))
            idx += 1
        return True
    # %% [func:rollback_revisions._restore_from_backup_once:end]

    for rev in revisions:
        rev_type = rev.get("revision_type")
        filename = rev.get("filename", "")
        rel = _norm_rel(filename, target_dir) if filename else ""
        if rev_type in ("ARCHIVE", "FILE_DELETE"):
            if not _matches(rel):
                continue
            original = target_dir / filename
            if restore_from_archive(original, target_dir):
                restored_paths.add(original.resolve())
                logging.info(f"Restored from archive (rollback): {original}")
        elif rev_type == "FILE_MOVE":
            new_fn = rev.get("new_filename", "")
            new_rel = _norm_rel(new_fn, target_dir) if new_fn else ""
            if not _matches(rel, new_rel):
                continue
            old_file = target_dir / filename
            new_file = target_dir / new_fn
            if new_file.exists():
                old_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(new_file), str(old_file))
                logging.info(f"Reverted FILE_MOVE: {new_file} -> {old_file}")
            _restore_from_backup_once(old_file)
        elif rev_type == "SPLICE_NODE":
            if not _matches(rel):
                continue
            from cellsmith.adapters.dag import unsplice_node

            workflow_dir = (target_dir / (filename or ".")).resolve()
            new_id = rev.get("new_id")
            if workflow_dir.exists() and new_id:
                try:
                    unsplice_node(workflow_dir, new_id=new_id, after_id=rev.get("after_id"))
                    logging.info(f"Rolled back SPLICE_NODE: removed {new_id}")
                except Exception as e:
                    logging.warning(f"Failed to rollback SPLICE_NODE for {new_id}: {e}")
        elif filename:
            if not _matches(rel):
                continue
            target_file = target_dir / filename
            if _restore_from_backup_once(target_file):
                continue
            if rev_type in ("FILE_CREATE", "REPLACE") and target_file.exists():
                target_file.unlink()
                restored_paths.add(target_file.resolve())
                logging.info(f"Removed created file (rollback): {target_file}")

    for artifact in reversed(data.get("artifacts", [])):
        filename = artifact.get("filename", "")
        if not filename or not _matches(_norm_rel(filename, target_dir)):
            continue
        target_file = target_dir / filename
        if _restore_from_backup_once(target_file):
            continue
        if target_file.exists():
            target_file.unlink()
            restored_paths.add(target_file.resolve())
            logging.info(f"Removed created artifact (rollback): {target_file}")
# %% [func:rollback_revisions:end]
