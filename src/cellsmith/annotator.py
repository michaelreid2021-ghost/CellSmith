# filepath: src/cellsmith/annotator.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""AST/YAML traversal: turn a source file into cell-delimited regions.

`CellAnnotator` walks a Python AST and records hierarchical scope markers
(classes, class headers, methods, functions, and nested lexical scopes);
`plan_insertions` wraps that (plus YAML and `knobs:` protection) as a pure
function; `annotate_file` packs leading comments into `[comment:...]` anchors
(with opt-in docstring promotion) and writes markers.
"""
# %% [module:init:end]

# %% [imports:start]
import ast
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from cellsmith.constants import FULL_SCHEMA_HEADER, POINTER_HEADER, SUPPORTED_SUFFIXES
from cellsmith.files import encode_marker_comment, extract_marker_id, strip_lines
from cellsmith.languages import get_language_spec, plan_treesitter_insertions
# %% [imports:end]

# %% [module:init:2:start]
_DIRECTIVE_PREFIXES = (
    "!",
    "-*-",
    "coding:",
    "coding=",
    "type:",
    "noqa",
    "pragma:",
    "pylint:",
    "fmt:",
    "pyright:",
    "ruff:",
    "mypy:",
    "filepath:",
    "%% [",
)
# %% [module:init:2:end]


# %% [func:is_main_guard:start]
def is_main_guard(stmt: ast.stmt) -> bool:
    """True for a top-level `if __name__ == '__main__':` guard."""
    return (
        isinstance(stmt, ast.If)
        and isinstance(stmt.test, ast.Compare)
        and isinstance(stmt.test.left, ast.Name)
        and stmt.test.left.id == "__name__"
        and any(isinstance(op, ast.Eq) for op in stmt.test.ops)
    )
# %% [func:is_main_guard:end]


# %% [func:_def_start_line:start]
def _def_start_line(node: ast.AST, lines: Optional[List[str]] = None) -> int:
    """1-based start line of `node`, including decorators except `@focal_trace`."""
    lineno = getattr(node, "lineno", 1)
    for dec in getattr(node, "decorator_list", []):
        if lines and 1 <= dec.lineno <= len(lines):
            if lines[dec.lineno - 1].lstrip().startswith("@focal_trace"):
                continue
        lineno = min(lineno, dec.lineno)
    return lineno
# %% [func:_def_start_line:end]


# %% [func:_decorator_disambiguator:start]
def _decorator_disambiguator(node: ast.AST) -> str:
    """Return `.setter` or `.deleter` when `node` is a property accessor."""
    for dec in getattr(node, "decorator_list", []):
        if isinstance(dec, ast.Attribute) and dec.attr in ("setter", "deleter"):
            return ".%s" % dec.attr
    return ""
# %% [func:_decorator_disambiguator:end]


# %% [class:CellAnnotator:start]
# %% [class_header:CellAnnotator:start]
class CellAnnotator(ast.NodeVisitor):
    """Collect `(lineno, group, seq, marker)` tuples in strict nesting order."""

# %% [class_header:CellAnnotator:end]
    # %% [method:CellAnnotator.__init__:start]
    def __init__(self, lines: Optional[List[str]] = None):
        self.lines: Optional[List[str]] = lines
        self._events: List[Tuple[int, int, int, str]] = []
        self._seq: int = 0
        self.scope_stack: List[Tuple[str, str]] = []
        self._seen_ids: Dict[str, int] = {}
    # %% [method:CellAnnotator.__init__:end]

    # %% [method:CellAnnotator.insertions:start]
    @property
    def insertions(self) -> List[Tuple[int, str]]:
        ordered = sorted(self._events, key=lambda e: (e[0], e[1], e[2]))
        return [(lineno, marker) for lineno, _, _, marker in ordered]
    # %% [method:CellAnnotator.insertions:end]

    # %% [method:CellAnnotator._emit_start:start]
    def _emit_start(self, lineno: int, cell_id: str, indent: str = "") -> None:
        self._seq += 1
        marker = "%s# %%%% [%s:start]\n" % (indent, cell_id)
        self._events.append((lineno, 1, self._seq, marker))
    # %% [method:CellAnnotator._emit_start:end]

    # %% [method:CellAnnotator._emit_end:start]
    def _emit_end(self, lineno: int, cell_id: str, indent: str = "") -> None:
        self._seq += 1
        marker = "%s# %%%% [%s:end]\n" % (indent, cell_id)
        self._events.append((lineno, 0, self._seq, marker))
    # %% [method:CellAnnotator._emit_end:end]

    # %% [method:CellAnnotator._unique_id:start]
    def _unique_id(self, raw_id: str) -> str:
        count = self._seen_ids.get(raw_id, 0) + 1
        self._seen_ids[raw_id] = count
        return raw_id if count == 1 else ("%s:%d" % (raw_id, count))
    # %% [method:CellAnnotator._unique_id:end]

    # %% [method:CellAnnotator.visit_ClassDef:start]
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qual = ".".join(nm for _, nm in self.scope_stack + [("class", node.name)])
        base_id = self._unique_id("class:%s" % qual)
        header_id = base_id.replace("class:", "class_header:", 1)
        indent = " " * node.col_offset
        start_line = _def_start_line(node, self.lines)
        end_line = (getattr(node, "end_lineno", None) or node.lineno) + 1

        self._emit_start(start_line, base_id, indent)
        self._emit_start(start_line, header_id, indent)

        func_or_cls = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        first_member_idx = None
        for idx, stmt in enumerate(node.body):
            if isinstance(stmt, func_or_cls):
                first_member_idx = idx
                break

        self.scope_stack.append(("class", node.name))
        if first_member_idx is not None:
            for stmt in node.body[:first_member_idx]:
                self.visit(stmt)
            member_start = _def_start_line(node.body[first_member_idx], self.lines)
            self._emit_end(member_start, header_id, indent)
            for stmt in node.body[first_member_idx:]:
                self.visit(stmt)
        else:
            for stmt in node.body:
                self.visit(stmt)
            self._emit_end(end_line, header_id, indent)
        self.scope_stack.pop()

        self._emit_end(end_line, base_id, indent)
    # %% [method:CellAnnotator.visit_ClassDef:end]

    # %% [method:CellAnnotator.visit_FunctionDef:start]
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        suffix = _decorator_disambiguator(node)
        fn_label = "%s%s" % (node.name, suffix)
        has_class = any(k == "class" for k, _ in self.scope_stack)
        qual = ".".join(nm for _, nm in self.scope_stack + [("func", fn_label)])
        kind_tag = "method" if has_class else "func"
        base_id = self._unique_id("%s:%s" % (kind_tag, qual))
        indent = " " * node.col_offset
        start_line = _def_start_line(node, self.lines)
        end_line = (getattr(node, "end_lineno", None) or node.lineno) + 1

        self._emit_start(start_line, base_id, indent)
        self.scope_stack.append(("func", node.name))
        for stmt in node.body:
            self.visit(stmt)
        self.scope_stack.pop()
        self._emit_end(end_line, base_id, indent)
    # %% [method:CellAnnotator.visit_FunctionDef:end]

    # %% [method:CellAnnotator.visit_AsyncFunctionDef:start]
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)
    # %% [method:CellAnnotator.visit_AsyncFunctionDef:end]

    # %% [method:CellAnnotator.visit_Module:start]
    def visit_Module(self, node: ast.Module) -> None:
        """Mark top-level statements into paired, contiguous cells in order."""
        func_or_cls = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        import_nodes = (ast.Import, ast.ImportFrom)

        current_kind: Optional[str] = None
        group_stmts: List[ast.stmt] = []
        import_count = 0
        init_count = 0

        # %% [method:CellAnnotator.visit_Module._flush_group:start]
        def _flush_group() -> None:
            nonlocal current_kind, group_stmts, import_count, init_count
            if current_kind is None or not group_stmts:
                return
            if current_kind == "import":
                import_count += 1
                cell_id = "imports" if import_count == 1 else ("imports:%d" % import_count)
            elif current_kind == "main_guard":
                cell_id = "module:main_guard"
            else:
                init_count += 1
                cell_id = "module:init" if init_count == 1 else ("module:init:%d" % init_count)

            start_line = group_stmts[0].lineno
            end_line = (getattr(group_stmts[-1], "end_lineno", start_line) or start_line) + 1
            self._emit_start(start_line, cell_id)
            for st in group_stmts:
                self.visit(st)
            self._emit_end(end_line, cell_id)
            current_kind = None
            group_stmts = []
        # %% [method:CellAnnotator.visit_Module._flush_group:end]

        for stmt in node.body:
            if isinstance(stmt, func_or_cls):
                _flush_group()
                self.visit(stmt)
                continue

            if is_main_guard(stmt):
                _flush_group()
                current_kind = "main_guard"
                group_stmts = [stmt]
                _flush_group()
                continue

            kind = "import" if isinstance(stmt, import_nodes) else "init"
            if current_kind != kind:
                _flush_group()
                current_kind = kind
            group_stmts.append(stmt)

        _flush_group()
    # %% [method:CellAnnotator.visit_Module:end]
# %% [class:CellAnnotator:end]


# %% [func:_knob_ranges:start]
def _knob_ranges(lines: List[str]) -> List[Tuple[int, int]]:
    """1-based line ranges of user-authored `# %% [knobs:...]` blocks."""
    ranges = []
    in_knob = False
    start_line = -1
    for i, line in enumerate(lines):
        cid = extract_marker_id(line)
        if cid and cid.startswith("knobs:") and cid.endswith(":start"):
            in_knob = True
            start_line = i + 1
        elif in_knob and cid and cid.startswith("knobs:") and cid.endswith(":end"):
            ranges.append((start_line, i + 1))
            in_knob = False
    return ranges
# %% [func:_knob_ranges:end]


# %% [func:_is_ignorable_comment:start]
def _is_ignorable_comment(comment_body: str) -> bool:
    t = comment_body.strip()
    if not t:
        return False
    if any(t.startswith(p) for p in _DIRECTIVE_PREFIXES):
        return True
    if len(t) >= 3 and not any(ch.isalnum() for ch in t):
        return True
    return False
# %% [func:_is_ignorable_comment:end]


# %% [func:_collect_preceding_comments:start]
def _collect_preceding_comments(
    lines: List[str], target_lineno: int, expected_indent: Optional[int] = None
) -> Optional[Tuple[int, int, List[str]]]:
    """Return `(lo_idx, hi_idx_exclusive, texts)` of contiguous `#` lines above `target_lineno`."""
    hi = target_lineno - 1
    if hi <= 0:
        return None
    idx = hi - 1
    collected: List[str] = []
    while idx >= 0:
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped.startswith("#") or extract_marker_id(raw) is not None:
            break
        lead = len(raw) - len(raw.lstrip())
        if expected_indent is not None and lead != expected_indent:
            break
        body = stripped[1:].lstrip(" ") if len(stripped) > 1 else ""
        if _is_ignorable_comment(body):
            break
        collected.append(body)
        idx -= 1

    while collected and not collected[-1].strip():
        collected.pop()
        idx += 1
    while collected and not collected[0].strip():
        collected.pop(0)
        hi -= 1

    if not collected or hi != target_lineno - 1:
        return None
    collected.reverse()
    return (idx + 1, hi, collected)
# %% [func:_collect_preceding_comments:end]


# %% [func:_promote_comments_to_docstrings:start]
def _promote_comments_to_docstrings(lines: List[str]) -> List[str]:
    """Fold multi-line `#` comments directly above docstring-less defs/classes into docstrings."""
    source = "".join(lines)
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return lines

    knobs = _knob_ranges(lines)
    candidates: List[Tuple[int, int, int, str, List[str]]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if ast.get_docstring(node, clean=False) is not None or not node.body:
            continue
        first_stmt = node.body[0]
        if first_stmt.lineno <= node.lineno:
            continue
        def_start = _def_start_line(node, lines)
        if any(lo <= def_start <= hi for lo, hi in knobs):
            continue
        got = _collect_preceding_comments(lines, def_start, expected_indent=node.col_offset)
        if got is None or len(got[2]) < 2:
            continue
        c_lo, c_hi, texts = got
        body_indent = " " * getattr(first_stmt, "col_offset", node.col_offset + 4)
        candidates.append((c_lo, c_hi, first_stmt.lineno - 1, body_indent, texts))

    if not candidates:
        return lines

    candidates.sort(key=lambda item: item[2], reverse=True)
    updated = list(lines)
    used_ranges: Set[int] = set()
    triple = '"""'
    for c_lo, c_hi, body_idx, body_indent, texts in candidates:
        if any(i in used_ranges for i in range(c_lo, c_hi)):
            continue
        used_ranges.update(range(c_lo, c_hi))
        escaped = [t.replace("\\", "\\\\").replace(triple, '\\"\\"\\"') for t in texts]
        if len(escaped) == 1:
            doc_block = ["%s%s%s%s\n" % (body_indent, triple, escaped[0], triple)]
        else:
            doc_block = ["%s%s%s\n" % (body_indent, triple, escaped[0])]
            for mid in escaped[1:]:
                doc_block.append(("%s%s\n" % (body_indent, mid)) if mid else "\n")
            doc_block.append("%s%s\n" % (body_indent, triple))
        updated[body_idx:body_idx] = doc_block
        del updated[c_lo:c_hi]

    try:
        ast.parse("".join(updated))
        return updated
    except SyntaxError:
        return lines
# %% [func:_promote_comments_to_docstrings:end]


# %% [func:_extract_marker_comments:start]
def _extract_marker_comments(
    lines: List[str], suffix: str
) -> Tuple[List[str], Dict[str, str]]:
    """Fold standalone `#` comments immediately preceding `:start` cells into `[comment:...]`."""
    if suffix.lower() not in (".py", ".yaml", ".yml"):
        return lines, {}

    preview = plan_insertions(lines, suffix)
    if not preview:
        return lines, {}

    knobs = _knob_ranges(lines)
    outer_starts: Dict[int, str] = {}
    for lineno, marker in preview:
        cid = extract_marker_id(marker)
        if cid and cid.endswith(":start") and lineno not in outer_starts:
            outer_starts[lineno] = cid[: -len(":start")]

    removals: List[Tuple[int, int]] = []
    comments: Dict[str, str] = {}
    claimed: Set[int] = set()
    for lineno in sorted(outer_starts):
        if any(lo <= lineno <= hi for lo, hi in knobs):
            continue
        code_line = lines[lineno - 1] if 1 <= lineno <= len(lines) else ""
        indent_len = len(code_line) - len(code_line.lstrip())
        got = _collect_preceding_comments(lines, lineno, expected_indent=indent_len)
        if got is None:
            continue
        c_lo, c_hi, texts = got
        if any(i in claimed for i in range(c_lo, c_hi)):
            continue
        claimed.update(range(c_lo, c_hi))
        removals.append((c_lo, c_hi))
        comments[outer_starts[lineno]] = "\n".join(texts)

    if not removals:
        return lines, {}

    trimmed = list(lines)
    for c_lo, c_hi in sorted(removals, reverse=True):
        del trimmed[c_lo:c_hi]
    return trimmed, comments
# %% [func:_extract_marker_comments:end]


# %% [func:plan_insertions:start]
def plan_insertions(lines: List[str], suffix: str) -> List[Tuple[int, str]]:
    """Return `(lineno, marker)` pairs in top-to-bottom nesting order."""
    ext = suffix.lower()
    source = "".join(lines)
    knob_ranges = _knob_ranges(lines)

    if ext == ".py":
        tree = ast.parse(source)
        annotator = CellAnnotator(lines=lines)
        annotator.visit(tree)
        raw_insertions = annotator.insertions
    elif ext in (".yaml", ".yml"):
        raw_insertions = []
        current_key = None
        key_re = re.compile(r"^([a-zA-Z0-9_.-]+|'[^']+'|\"[^\"]+\")\s*:")
        for i, line in enumerate(lines):
            if line.startswith("#") or not line.strip():
                continue
            m = key_re.match(line)
            if m:
                new_key = m.group(1).strip("'\"")
                if current_key:
                    raw_insertions.append((i + 1, "# %%%% [top:%s:end]\n" % current_key))
                current_key = new_key
                raw_insertions.append((i + 1, "# %%%% [top:%s:start]\n" % current_key))
        if current_key:
            raw_insertions.append((len(lines) + 1, "# %%%% [top:%s:end]\n" % current_key))
    else:
        spec = get_language_spec(ext)
        if spec is None or not spec.ts_module:
            return []
        raw_insertions = plan_treesitter_insertions(lines, ext)

    return [
        (lineno, marker)
        for lineno, marker in raw_insertions
        if not any(start <= lineno <= end for start, end in knob_ranges)
    ]
# %% [func:plan_insertions:end]


# %% [func:annotate_file:start]
def annotate_file(
    filepath: Path,
    header: str = FULL_SCHEMA_HEADER,
    *,
    promote_docstrings: bool = False,
    force: bool = False,
) -> None:
    """Regenerate `filepath`'s cell markers and schema header from its AST."""
    if not filepath.exists():
        logging.error("File not found: %s", filepath)
        return

    ext = filepath.suffix.lower()
    if ext not in SUPPORTED_SUFFIXES:
        return

    spec = get_language_spec(filepath)
    if ext in (".yaml", ".yml"):
        header = POINTER_HEADER
    elif spec is not None and spec.comment_prefix != "#":
        header = spec.format_pointer_header()

    with open(filepath, "r", encoding="utf-8") as f:
        original = f.read()

    lines = strip_lines(
        original.splitlines(keepends=True), strip_prompt=True, strip_markers=True
    )

    if ext == ".py" and promote_docstrings:
        lines = _promote_comments_to_docstrings(lines)

    try:
        lines, comment_map = _extract_marker_comments(lines, ext)
        insertions = plan_insertions(lines, ext)
    except (SyntaxError, RuntimeError) as err:
        logging.error("Annotation error in %s: %s", filepath, err)
        return

    for lineno, marker in reversed(insertions):
        cid = extract_marker_id(marker)
        if cid and cid.endswith(":start"):
            base = cid[: -len(":start")]
            if base in comment_map:
                encoded = encode_marker_comment(comment_map[base])
                marker = marker.rstrip("\n") + encoded + "\n"
        lines.insert(lineno - 1, marker)

    comment_prefix = spec.comment_prefix if spec is not None else "#"
    lines.insert(0, f"{comment_prefix} filepath: {filepath.as_posix()}\n" + header)
    new_content = "".join(lines)

    if not force and new_content == original:
        logging.info("Already annotated, no changes: %s", filepath)
        return

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(new_content)

    cells = sum(1 for _, m in insertions if ":start]" in m)
    logging.info("Annotated %s with %d cell(s).", filepath, cells)
# %% [func:annotate_file:end]
