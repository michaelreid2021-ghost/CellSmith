# filepath: src/cellsmith/reader/graph.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Branch-aware static call and dependency graph over CellSmith cells.

Nodes are cells — hierarchical functions, methods, classes, and module
sections — derived directly from `plan_insertions`. Call edges track
narrowest execution width (`linear`, `branching`, `loops`), resolve
module-qualified calls, `__init__.py` re-exports, class constructor
`__init__` chains, and statically typed attribute receivers.
"""
# %% [module:init:end]

# %% [imports:start]
import ast
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from cellsmith.annotator import _def_start_line, is_main_guard, plan_insertions
from cellsmith.constants import SUPPORTED_SUFFIXES
from cellsmith.files import extract_marker_id, iter_target_files, strip_lines
from cellsmith.languages import get_language_spec
# %% [imports:end]

# %% [module:init:2:start]
CALLABLE_KINDS = (
    "func",
    "method",
    "class",
    "interface",
    "type",
    "struct",
    "enum",
    "trait",
    "impl",
    "record",
    "mod",
)
TRACE_LEVELS = {"linear": 0, "branching": 1, "loops": 2, "all": 2}
LINEAR, BRANCHING, LOOPS = 0, 1, 2

_GENERIC_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_GENERIC_SELF_CALL_RE = re.compile(r"\b(?:this|self)\s*(?:\.|::)\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_JSX_COMPONENT_RE = re.compile(r"<([A-Z][A-Za-z0-9_]*)(?=[\s/>])")
_GENERIC_KEYWORDS = frozenset({
    "if", "for", "while", "switch", "catch", "return", "function", "typeof",
    "sizeof", "match", "new", "throw", "await", "super", "this", "self",
    "def", "class", "fn", "func", "import", "export", "from", "case", "else",
    "do", "try", "finally", "with", "synchronized", "assert",
})
# %% [module:init:2:end]


# %% [class:CellNode:start]
# %% [class_header:CellNode:start]
@dataclass
class CellNode:
    """One addressable cell, plus AST metadata and call dependencies."""

    cell_id: str
    filepath: Path
    kind: str
    start: int
    end: int
    source: str
    name: str = ""
    class_name: str = ""
    parent_key: Optional[str] = None
    signature: str = ""
    docstring: Optional[str] = None
    doc_span: Optional[Tuple[int, int]] = None
    calls: Dict[str, int] = field(default_factory=dict)
    self_calls: Dict[str, int] = field(default_factory=dict)
    receiver_calls: Dict[Tuple[str, str], int] = field(default_factory=dict)
    local_types: Dict[str, str] = field(default_factory=dict)

# %% [class_header:CellNode:end]
    # %% [method:CellNode.key:start]
    @property
    def key(self) -> str:
        """Graph-wide identity: `path/to/file.py:cell_id`."""
        return "%s:%s" % (self.filepath.as_posix(), self.cell_id)
    # %% [method:CellNode.key:end]

    # %% [method:CellNode.char_cost:start]
    @property
    def char_cost(self) -> int:
        """Character count ignoring whitespace, as a token proxy."""
        return len("".join(self.source.split()))
    # %% [method:CellNode.char_cost:end]
# %% [class:CellNode:end]


# %% [class:FileIndex:start]
# %% [class_header:FileIndex:start]
@dataclass
class FileIndex:
    """Per-file lookup tables used while resolving call names."""

    filepath: Path
    lines: List[str]
    imports_cell: Optional[str] = None
    # bound alias -> (module_dotted, imported_symbol_or_None)
    import_bindings: Dict[str, Tuple[str, Optional[str]]] = field(default_factory=dict)
    import_sources: Dict[str, str] = field(default_factory=dict)
    local_defs: Dict[str, str] = field(default_factory=dict)
    scoped_defs: Dict[str, str] = field(default_factory=dict)
    class_attr_types: Dict[Tuple[str, str], str] = field(default_factory=dict)
# %% [class_header:FileIndex:end]
# %% [class:FileIndex:end]


# %% [func:_cell_spans:start]
def _cell_spans(insertions: List[Tuple[int, str]]) -> List[Tuple[str, int, int]]:
    """Pair `:start`/`:end` insertions into `(cell_id, start, end)` spans."""
    starts: Dict[str, int] = {}
    ends: Dict[str, int] = {}
    order: List[str] = []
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
    return [(cid, starts[cid], ends.get(cid, starts[cid] + 1)) for cid in order]
# %% [func:_cell_spans:end]


# %% [func:_kind_of:start]
def _kind_of(cell_id: str) -> str:
    if cell_id.startswith("func:"):
        return "func"
    if cell_id.startswith("method:"):
        return "method"
    if cell_id.startswith("class_header:"):
        return "class_header"
    if cell_id.startswith("class:"):
        return "class"
    if cell_id.startswith("interface:"):
        return "interface"
    if cell_id.startswith("type:"):
        return "type"
    if cell_id.startswith("struct:"):
        return "struct"
    if cell_id.startswith("enum:"):
        return "enum"
    if cell_id.startswith("trait:"):
        return "trait"
    if cell_id.startswith("impl:"):
        return "impl"
    if cell_id.startswith("record:"):
        return "record"
    if cell_id.startswith("mod:"):
        return "mod"
    if cell_id.startswith("imports"):
        return "imports"
    if cell_id.startswith("top:"):
        return "yaml"
    if cell_id == "header" or cell_id.startswith("header:"):
        return "header"
    if cell_id == "footer" or cell_id.startswith("footer:"):
        return "footer"
    if cell_id.startswith("gap:"):
        return "gap"
    if cell_id.startswith("const:"):
        return "const"
    return "module"
# %% [func:_kind_of:end]


# %% [func:_signature:start]
def _signature(node: ast.AST, lines: List[str]) -> str:
    """The definition header (including decorators) up to the first body statement."""
    start = _def_start_line(node, lines)
    body = getattr(node, "body", None)
    if not body:
        return lines[start - 1].rstrip("\n")
    first_stmt = body[0]
    first_line = _def_start_line(first_stmt, lines)
    stop = max(first_line - 1, getattr(node, "lineno", start))
    return "".join(lines[start - 1 : stop]).rstrip()
# %% [func:_signature:end]


# %% [func:_docstring_span:start]
def _docstring_span(node: ast.AST) -> Optional[Tuple[int, int]]:
    """1-based inclusive line span of `node`'s docstring, if it has one."""
    body = getattr(node, "body", None)
    if not body:
        return None
    first = body[0]
    if (
        isinstance(first, ast.Expr)
        and isinstance(first.value, ast.Constant)
        and isinstance(first.value.value, str)
    ):
        return (first.lineno, getattr(first, "end_lineno", first.lineno))
    return None
# %% [func:_docstring_span:end]


# %% [func:_dotted_expr:start]
def _dotted_expr(expr: ast.AST) -> Optional[str]:
    """Flatten `a.b.c` AST expressions to `'a.b.c'`, or None."""
    parts: List[str] = []
    cur = expr
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        parts.reverse()
        return ".".join(parts)
    return None
# %% [func:_dotted_expr:end]


# %% [func:_annotation_type_name:start]
def _annotation_type_name(ann: Optional[ast.AST]) -> Optional[str]:
    """Extract a concrete class/type name from a simple type annotation."""
    if ann is None:
        return None
    if isinstance(ann, ast.Name):
        return ann.id
    if isinstance(ann, ast.Attribute):
        return ann.attr
    if isinstance(ann, ast.Constant) and isinstance(ann.value, str):
        return ann.value.split(".")[-1].strip()
    if isinstance(ann, ast.Subscript):
        base = _annotation_type_name(ann.value)
        if base in ("Optional", "Union", "ClassVar", "Final"):
            sl = ann.slice
            if isinstance(sl, ast.Tuple) and sl.elts:
                for elt in sl.elts:
                    cand = _annotation_type_name(elt)
                    if cand and cand != "None":
                        return cand
            return _annotation_type_name(sl)
    if isinstance(ann, ast.BinOp) and isinstance(ann.op, ast.BitOr):
        left = _annotation_type_name(ann.left)
        return left if left and left != "None" else _annotation_type_name(ann.right)
    return None
# %% [func:_annotation_type_name:end]


# %% [func:_assigned_call_type:start]
def _assigned_call_type(val: Optional[ast.AST]) -> Optional[str]:
    """If `val` is `ClassName(...)` or `mod.ClassName(...)`, return `ClassName`."""
    if not isinstance(val, ast.Call):
        return None
    fn = val.func
    if isinstance(fn, ast.Name) and fn.id[:1].isupper():
        return fn.id
    if isinstance(fn, ast.Attribute) and fn.attr[:1].isupper():
        return fn.attr
    return None
# %% [func:_assigned_call_type:end]

# %% [func:_generic_signature:start]
def _generic_signature(lines: List[str], start: int, end: int) -> str:
    """Extract a compact declaration header (up to the opening `{` or 5 lines)."""
    sig_lines: List[str] = []
    for raw in lines[start - 1 : min(end - 1, start - 1 + 5)]:
        if not raw.strip() and not sig_lines:
            continue
        sig_lines.append(raw.rstrip("\n"))
        if "{" in raw or raw.rstrip().endswith(";"):
            break
    return "\n".join(sig_lines).rstrip()
# %% [func:_generic_signature:end]


# %% [func:_extract_generic_calls:start]
def _extract_generic_calls(
    source: str, own_name: str, *, include_jsx: bool = False
) -> Tuple[Dict[str, int], Dict[str, int]]:
    """Lightweight static call and JSX component reference scan for non-Python cells."""
    calls: Dict[str, int] = {}
    self_calls: Dict[str, int] = {}
    for m in _GENERIC_SELF_CALL_RE.finditer(source):
        nm = m.group(1)
        if nm not in _GENERIC_KEYWORDS and nm != own_name:
            self_calls.setdefault(nm, LINEAR)
    for m in _GENERIC_CALL_RE.finditer(source):
        nm = m.group(1)
        if nm not in _GENERIC_KEYWORDS and nm != own_name:
            calls.setdefault(nm, LINEAR)
    if include_jsx:
        for m in _JSX_COMPONENT_RE.finditer(source):
            nm = m.group(1)
            if nm != own_name:
                calls.setdefault(nm, LINEAR)
    return calls, self_calls
# %% [func:_extract_generic_calls:end]


# %% [class:_CallCollector:start]
# %% [class_header:_CallCollector:start]
class _CallCollector(ast.NodeVisitor):
    """Collect calls, qualified calls, and static receiver types within a cell."""

# %% [class_header:_CallCollector:end]
    # %% [method:_CallCollector.__init__:start]
    def __init__(self, skip_defs: bool = False):
        self.skip_defs = skip_defs
        self.calls: Dict[str, int] = {}
        self.self_calls: Dict[str, int] = {}
        self.receiver_calls: Dict[Tuple[str, str], int] = {}
        self.local_types: Dict[str, str] = {}
        self.self_attr_types: Dict[str, str] = {}
        self._level = LINEAR
    # %% [method:_CallCollector.__init__:end]

    # %% [method:_CallCollector._record:start]
    def _record(self, bucket: Dict, key, level: Optional[int] = None) -> None:
        lvl = self._level if level is None else level
        current = bucket.get(key)
        if current is None or lvl < current:
            bucket[key] = lvl
    # %% [method:_CallCollector._record:end]

    # %% [method:_CallCollector._visit_all:start]
    def _visit_all(self, nodes: List[ast.AST], level: int) -> None:
        previous = self._level
        self._level = max(previous, level)
        for child in nodes:
            self.visit(child)
        self._level = previous
    # %% [method:_CallCollector._visit_all:end]

    # %% [method:_CallCollector.visit_If:start]
    def visit_If(self, node: ast.If) -> None:
        # Condition always executes at enclosing width; branches execute conditionally.
        self.visit(node.test)
        self._visit_all(node.body, BRANCHING)
        self._visit_all(node.orelse, BRANCHING)
    # %% [method:_CallCollector.visit_If:end]

    # %% [method:_CallCollector.visit_IfExp:start]
    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.visit(node.test)
        self._visit_all([node.body, node.orelse], BRANCHING)
    # %% [method:_CallCollector.visit_IfExp:end]

    # %% [method:_CallCollector.visit_BoolOp:start]
    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        if node.values:
            self.visit(node.values[0])
            self._visit_all(node.values[1:], BRANCHING)
    # %% [method:_CallCollector.visit_BoolOp:end]

    # %% [method:_CallCollector.visit_Match:start]
    def visit_Match(self, node: ast.Match) -> None:
        self.visit(node.subject)
        for case in node.cases:
            if case.guard is not None:
                self._visit_all([case.guard], BRANCHING)
            self._visit_all(case.body, BRANCHING)
    # %% [method:_CallCollector.visit_Match:end]

    # %% [method:_CallCollector.visit_Try:start]
    def visit_Try(self, node: ast.Try) -> None:
        # `try` body and `finally` run on the main path; `except` / `else` branch.
        for stmt in node.body:
            self.visit(stmt)
        for handler in node.handlers:
            self._visit_all([handler], BRANCHING)
        self._visit_all(node.orelse, BRANCHING)
        for stmt in node.finalbody:
            self.visit(stmt)
    # %% [method:_CallCollector.visit_Try:end]

    # %% [method:_CallCollector.visit_For:start]
    def visit_For(self, node: ast.For) -> None:
        self.visit(node.iter)
        self._visit_all(node.body, LOOPS)
        self._visit_all(node.orelse, LOOPS)
    # %% [method:_CallCollector.visit_For:end]

    # %% [method:_CallCollector.visit_AsyncFor:start]
    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self.visit_For(node)
    # %% [method:_CallCollector.visit_AsyncFor:end]

    # %% [method:_CallCollector.visit_While:start]
    def visit_While(self, node: ast.While) -> None:
        self.visit(node.test)
        self._visit_all(node.body, LOOPS)
        self._visit_all(node.orelse, LOOPS)
    # %% [method:_CallCollector.visit_While:end]

    # %% [method:_CallCollector._visit_comprehension:start]
    def _visit_comprehension(self, elt_nodes: List[ast.AST], generators: List[ast.comprehension]) -> None:
        if generators:
            self.visit(generators[0].iter)
            for gen in generators:
                self._visit_all(gen.ifs, LOOPS)
            for gen in generators[1:]:
                self._visit_all([gen.iter], LOOPS)
        self._visit_all(elt_nodes, LOOPS)
    # %% [method:_CallCollector._visit_comprehension:end]

    # %% [method:_CallCollector.visit_ListComp:start]
    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension([node.elt], node.generators)
    # %% [method:_CallCollector.visit_ListComp:end]

    # %% [method:_CallCollector.visit_SetComp:start]
    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension([node.elt], node.generators)
    # %% [method:_CallCollector.visit_SetComp:end]

    # %% [method:_CallCollector.visit_GeneratorExp:start]
    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension([node.elt], node.generators)
    # %% [method:_CallCollector.visit_GeneratorExp:end]

    # %% [method:_CallCollector.visit_DictComp:start]
    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension([node.key, node.value], node.generators)
    # %% [method:_CallCollector.visit_DictComp:end]

    # %% [method:_CallCollector.visit_FunctionDef:start]
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        if self.skip_defs:
            return
        for dec in node.decorator_list:
            self.visit(dec)
        for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs:
            t_name = _annotation_type_name(arg.annotation)
            if t_name:
                self.local_types[arg.arg] = t_name
        for stmt in node.body:
            self.visit(stmt)
    # %% [method:_CallCollector.visit_FunctionDef:end]

    # %% [method:_CallCollector.visit_AsyncFunctionDef:start]
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)
    # %% [method:_CallCollector.visit_AsyncFunctionDef:end]

    # %% [method:_CallCollector.visit_ClassDef:start]
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        if self.skip_defs:
            return
        self.generic_visit(node)
    # %% [method:_CallCollector.visit_ClassDef:end]

    # %% [method:_CallCollector.visit_AnnAssign:start]
    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        t_name = _annotation_type_name(node.annotation) or _assigned_call_type(node.value)
        if t_name:
            if isinstance(node.target, ast.Name):
                self.local_types[node.target.id] = t_name
            elif (
                isinstance(node.target, ast.Attribute)
                and isinstance(node.target.value, ast.Name)
                and node.target.value.id == "self"
            ):
                self.self_attr_types[node.target.attr] = t_name
        self.generic_visit(node)
    # %% [method:_CallCollector.visit_AnnAssign:end]

    # %% [method:_CallCollector.visit_Assign:start]
    def visit_Assign(self, node: ast.Assign) -> None:
        t_name = _assigned_call_type(node.value)
        if t_name:
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    self.local_types[tgt.id] = t_name
                elif (
                    isinstance(tgt, ast.Attribute)
                    and isinstance(tgt.value, ast.Name)
                    and tgt.value.id == "self"
                ):
                    self.self_attr_types[tgt.attr] = t_name
        self.generic_visit(node)
    # %% [method:_CallCollector.visit_Assign:end]

    # %% [method:_CallCollector.visit_Call:start]
    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name):
            self._record(self.calls, func.id)
        elif isinstance(func, ast.Attribute):
            dotted = _dotted_expr(func)
            if dotted:
                parts = dotted.split(".")
                if parts[0] in ("self", "cls") and len(parts) == 2:
                    self._record(self.self_calls, parts[1])
                elif parts[0] == "self" and len(parts) == 3:
                    self._record(self.receiver_calls, ("self.%s" % parts[1], parts[2]))
                else:
                    self._record(self.calls, dotted)
                    if len(parts) == 2:
                        self._record(self.receiver_calls, (parts[0], parts[1]))
                    self._record(self.calls, func.attr)
            else:
                val_type = _assigned_call_type(func.value)
                if val_type:
                    self._record(self.receiver_calls, (val_type, func.attr))
                self._record(self.calls, func.attr)
        self.generic_visit(node)
    # %% [method:_CallCollector.visit_Call:end]
# %% [class:_CallCollector:end]


# %% [class:_DefIndexer:start]
# %% [class_header:_DefIndexer:start]
class _DefIndexer(ast.NodeVisitor):
    """Map `(start_line, kind_tag)` to `(ast_node, enclosing_class_path)`."""

# %% [class_header:_DefIndexer:end]
    # %% [method:_DefIndexer.__init__:start]
    def __init__(self, lines: List[str]):
        self.lines = lines
        self.defs: Dict[Tuple[int, str], Tuple[ast.AST, str]] = {}
        self._class_stack: List[str] = []
    # %% [method:_DefIndexer.__init__:end]

    # %% [method:_DefIndexer.visit_ClassDef:start]
    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        enclosing = ".".join(self._class_stack)
        s_line = _def_start_line(node, self.lines)
        self.defs[(s_line, "class")] = (node, enclosing)
        self.defs[(node.lineno, "class")] = (node, enclosing)
        self._class_stack.append(node.name)
        self.generic_visit(node)
        self._class_stack.pop()
    # %% [method:_DefIndexer.visit_ClassDef:end]

    # %% [method:_DefIndexer.visit_FunctionDef:start]
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        enclosing = ".".join(self._class_stack)
        kind_tag = "method" if enclosing else "func"
        s_line = _def_start_line(node, self.lines)
        self.defs[(s_line, kind_tag)] = (node, enclosing)
        self.defs[(node.lineno, kind_tag)] = (node, enclosing)
        self.generic_visit(node)
    # %% [method:_DefIndexer.visit_FunctionDef:end]

    # %% [method:_DefIndexer.visit_AsyncFunctionDef:start]
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self.visit_FunctionDef(node)
    # %% [method:_DefIndexer.visit_AsyncFunctionDef:end]
# %% [class:_DefIndexer:end]


# %% [class:CellGraph:start]
# %% [class_header:CellGraph:start]
class CellGraph:
    """Cells indexed by `file:cell_id`, with statically resolved call edges."""

# %% [class_header:CellGraph:end]
    # %% [method:CellGraph.__init__:start]
    def __init__(self, root: Path):
        self.root = root
        self.nodes: Dict[str, CellNode] = {}
        self.files: Dict[Path, FileIndex] = {}
        self.edges: Dict[str, Dict[str, int]] = {}
        self._module_index: Dict[str, Path] = {}
    # %% [method:CellGraph.__init__:end]

    # %% [method:CellGraph.add_file:start]
    def add_file(self, filepath: Path) -> None:
        """Index every cell in `filepath`. Unparseable files are skipped."""
        rel = filepath.relative_to(self.root)
        try:
            raw = filepath.read_text(encoding="utf-8")
        except OSError as err:
            logging.warning("CellGraph: cannot read %s: %s", rel, err)
            return

        lines = strip_lines(raw.splitlines(keepends=True), strip_prompt=True, strip_markers=True)
        ext = filepath.suffix.lower()

        if ext in (".yaml", ".yml"):
            insertions = plan_insertions(lines, ext)
            index = FileIndex(filepath=rel, lines=lines)
            self.files[rel] = index
            spans = _cell_spans(insertions)
            if not spans and lines:
                spans = [("yaml:document", 1, len(lines) + 1)]
            for cell_id, start, end in spans:
                source = "".join(lines[start - 1 : end - 1])
                node = CellNode(
                    cell_id=cell_id,
                    filepath=rel,
                    kind="yaml",
                    start=start,
                    end=end,
                    source=source,
                    name=cell_id.split(":", 1)[-1],
                )
                self.nodes[node.key] = node
            return

        spec = get_language_spec(filepath)
        if spec is not None and spec.ts_module:
            try:
                insertions = plan_insertions(lines, ext)
            except (SyntaxError, RuntimeError) as err:
                logging.warning("CellGraph: skipping unparseable %s: %s", rel, err)
                return

            index = FileIndex(filepath=rel, lines=lines)
            self.files[rel] = index
            spans = _cell_spans(insertions)
            if not spans and lines:
                spans = [("module:init", 1, len(lines) + 1)]

            include_jsx = ext in (".tsx", ".jsx")
            file_nodes: List[CellNode] = []
            for cell_id, start, end in spans:
                kind = _kind_of(cell_id)
                source = "".join(lines[start - 1 : end - 1])
                raw_tail = cell_id.split(":", 1)[1] if ":" in cell_id else cell_id
                tail_base = raw_tail.rsplit(":", 1)[0] if ":" in raw_tail and raw_tail.rsplit(":", 1)[1].isdigit() else raw_tail
                class_name = ""
                sym_name = tail_base
                if kind == "method" and "." in tail_base:
                    class_name, sym_name = tail_base.rsplit(".", 1)

                node = CellNode(
                    cell_id=cell_id,
                    filepath=rel,
                    kind=kind,
                    start=start,
                    end=end,
                    source=source,
                    name=sym_name,
                    class_name=class_name,
                    signature=_generic_signature(lines, start, end),
                )
                if kind == "imports" and index.imports_cell is None:
                    index.imports_cell = cell_id
                elif kind in CALLABLE_KINDS:
                    calls, self_calls = _extract_generic_calls(
                        source, sym_name, include_jsx=include_jsx
                    )
                    node.calls = calls
                    node.self_calls = self_calls
                    index.scoped_defs[tail_base] = cell_id
                    if not class_name and "." not in tail_base:
                        index.local_defs.setdefault(sym_name, cell_id)

                self.nodes[node.key] = node
                file_nodes.append(node)

            for child_node in file_nodes:
                best: Optional[CellNode] = None
                for cand in file_nodes:
                    if cand.key == child_node.key:
                        continue
                    if cand.start <= child_node.start and child_node.end <= cand.end:
                        if (cand.end - cand.start) == (child_node.end - child_node.start):
                            if len(cand.cell_id) >= len(child_node.cell_id):
                                continue
                        if best is None or (cand.end - cand.start) < (best.end - best.start):
                            best = cand
                if best is not None:
                    child_node.parent_key = best.key
            return

        try:
            insertions = plan_insertions(lines, ext)
            tree = ast.parse("".join(lines))
        except SyntaxError as err:
            logging.warning("CellGraph: skipping unparseable %s: %s", rel, err)
            return

        indexer = _DefIndexer(lines)
        indexer.visit(tree)

        index = FileIndex(filepath=rel, lines=lines)
        self.files[rel] = index
        dotted_self = self._dotted(rel)
        self._module_index[dotted_self] = rel
        if rel.name == "__init__.py" and len(rel.parts) > 1:
            pkg_dotted = ".".join(rel.parent.parts)
            self._module_index[pkg_dotted] = rel

        for walk_node in ast.walk(tree):
            if isinstance(walk_node, ast.ImportFrom) and walk_node.module:
                for alias in walk_node.names:
                    bound = alias.asname or alias.name
                    index.import_sources[bound] = walk_node.module
                    index.import_bindings[bound] = (walk_node.module, alias.name)
            elif isinstance(walk_node, ast.Import):
                for alias in walk_node.names:
                    if alias.asname:
                        index.import_sources[alias.asname] = alias.name
                        index.import_bindings[alias.asname] = (alias.name, None)
                    else:
                        top_pkg = alias.name.split(".")[0]
                        index.import_sources[top_pkg] = alias.name
                        index.import_bindings[alias.name] = (alias.name, None)
                        index.import_bindings[top_pkg] = (alias.name, None)

        spans = _cell_spans(insertions)
        file_nodes: List[CellNode] = []

        for cell_id, start, end in spans:
            kind = _kind_of(cell_id)
            source = "".join(lines[start - 1 : end - 1])
            node = CellNode(
                cell_id=cell_id,
                filepath=rel,
                kind=kind,
                start=start,
                end=end,
                source=source,
            )

            if kind == "imports" and index.imports_cell is None:
                index.imports_cell = cell_id

            definition = indexer.defs.get((start, kind))
            if definition is not None and kind in CALLABLE_KINDS:
                ast_node, class_name = definition
                collector = _CallCollector(skip_defs=(kind == "class"))
                if kind == "class":
                    for child in ast_node.bases + ast_node.decorator_list:
                        collector.visit(child)
                    for child in ast_node.body:
                        if isinstance(child, ast.AnnAssign):
                            t_nm = _annotation_type_name(child.annotation) or _assigned_call_type(child.value)
                            if t_nm and isinstance(child.target, ast.Name):
                                index.class_attr_types[(ast_node.name, child.target.id)] = t_nm
                        collector.visit(child)
                else:
                    collector.visit(ast_node)
                    if class_name:
                        for attr_nm, t_nm in collector.self_attr_types.items():
                            index.class_attr_types[(class_name, attr_nm)] = t_nm

                node.name = getattr(ast_node, "name", "")
                node.class_name = class_name
                node.signature = _signature(ast_node, lines)
                node.docstring = ast.get_docstring(ast_node)
                node.doc_span = _docstring_span(ast_node)
                node.calls = collector.calls
                node.self_calls = collector.self_calls
                node.receiver_calls = collector.receiver_calls
                node.local_types = collector.local_types

                bare_qual = cell_id.split(":", 1)[1] if ":" in cell_id else cell_id
                index.scoped_defs[bare_qual] = cell_id
                if not class_name and "." not in bare_qual:
                    index.local_defs.setdefault(node.name, cell_id)

            elif kind == "module":
                collector = _CallCollector()
                for stmt in tree.body:
                    if not (start <= stmt.lineno and getattr(stmt, "end_lineno", stmt.lineno) < end):
                        continue
                    if cell_id == "module:main_guard" and is_main_guard(stmt):
                        for child in stmt.body:
                            collector.visit(child)
                        for child in stmt.orelse:
                            collector._visit_all([child], BRANCHING)
                    else:
                        collector.visit(stmt)
                node.calls = collector.calls
                node.self_calls = collector.self_calls
                node.receiver_calls = collector.receiver_calls
                node.local_types = collector.local_types

            self.nodes[node.key] = node
            file_nodes.append(node)

        for child_node in file_nodes:
            if child_node.kind == "class_header":
                continue
            best: Optional[CellNode] = None
            for cand in file_nodes:
                if cand.key == child_node.key or cand.kind == "class_header":
                    continue
                if cand.start <= child_node.start and child_node.end <= cand.end:
                    if (cand.end - cand.start) == (child_node.end - child_node.start):
                        if len(cand.cell_id) >= len(child_node.cell_id):
                            continue
                    if best is None or (cand.end - cand.start) < (best.end - best.start):
                        best = cand
                    elif (
                        (cand.end - cand.start) == (best.end - best.start)
                        and len(cand.cell_id) > len(best.cell_id)
                    ):
                        best = cand
            if best is not None:
                child_node.parent_key = best.key
    # %% [method:CellGraph.add_file:end]

    # %% [method:CellGraph._dotted:start]
    def _dotted(self, rel: Path) -> str:
        return ".".join(rel.with_suffix("").parts)
    # %% [method:CellGraph._dotted:end]

    # %% [method:CellGraph._lookup_module:start]
    def _lookup_module(self, dotted: str) -> Optional[Path]:
        """Find the indexed file for a dotted module path, by exact or suffix match."""
        if dotted in self._module_index:
            return self._module_index[dotted]
        for known, rel in self._module_index.items():
            if known == dotted or known.endswith("." + dotted):
                return rel
            if dotted.endswith("." + known):
                return rel
        return None
    # %% [method:CellGraph._lookup_module:end]

    # %% [method:CellGraph._resolve_in_module:start]
    def _resolve_in_module(
        self, target_file: Path, symbol: str, _visited: Optional[Set[Tuple[Path, str]]] = None
    ) -> Optional[str]:
        """Resolve `symbol` inside `target_file`, following `__init__.py` re-exports."""
        seen = _visited if _visited is not None else set()
        state = (target_file, symbol)
        if state in seen:
            return None
        seen.add(state)

        t_index = self.files.get(target_file)
        if t_index is None:
            return None

        cid = t_index.local_defs.get(symbol)
        if cid:
            key = "%s:%s" % (target_file.as_posix(), cid)
            if key in self.nodes:
                return key

        binding = t_index.import_bindings.get(symbol)
        if binding:
            mod_dotted, orig_name = binding
            next_sym = orig_name or symbol
            next_file = self._lookup_module(mod_dotted)
            if next_file is not None:
                found = self._resolve_in_module(next_file, next_sym, seen)
                if found:
                    return found
            sub_file = self._lookup_module("%s.%s" % (mod_dotted, next_sym))
            if sub_file is not None and next_sym != symbol:
                found = self._resolve_in_module(sub_file, symbol, seen)
                if found:
                    return found
        return None
    # %% [method:CellGraph._resolve_in_module:end]

    # %% [method:CellGraph._resolve_class_method:start]
    def _resolve_class_method(self, type_name: str, attr: str, origin: CellNode) -> Optional[str]:
        """Resolve `TypeName.attr` to `method:TypeName.attr` across local, imported, or global scopes."""
        cls_key = self._resolve_name(type_name, origin)
        if cls_key and cls_key in self.nodes:
            cls_node = self.nodes[cls_key]
            cand = "%s:method:%s.%s" % (cls_node.filepath.as_posix(), cls_node.name or type_name, attr)
            if cand in self.nodes:
                return cand
        suffix = ":method:%s.%s" % (type_name, attr)
        matches = [k for k in self.nodes if k.endswith(suffix)]
        if len(matches) == 1:
            return matches[0]
        return None
    # %% [method:CellGraph._resolve_class_method:end]

    # %% [method:CellGraph._resolve_name:start]
    def _resolve_name(self, name: str, origin: CellNode) -> Optional[str]:
        """Resolve a called `name` (bare or dotted) seen inside `origin` to a node key."""
        index = self.files.get(origin.filepath)
        if index is None:
            return None

        # 0. Nested helper inside current lexical scope.
        if ":" in origin.cell_id and "." not in name:
            scope_qual = origin.cell_id.split(":", 1)[1]
            nested_cand = "%s.%s" % (scope_qual, name)
            if nested_cand in index.scoped_defs:
                return "%s:%s" % (origin.filepath.as_posix(), index.scoped_defs[nested_cand])

        # 1. Dotted call: `module.func()`, `pkg.mod.func()`, or `ClassName.method()`.
        if "." in name:
            parts = name.split(".")
            head, tail = parts[0], parts[-1]
            prefix_mod = ".".join(parts[:-1])
            if prefix_mod in index.import_bindings:
                mod_dotted, sub = index.import_bindings[prefix_mod]
                full_mod = ("%s.%s" % (mod_dotted, sub)) if sub else mod_dotted
                t_file = self._lookup_module(full_mod)
                if t_file is not None:
                    resolved = self._resolve_in_module(t_file, tail)
                    if resolved:
                        return resolved
            if head in index.import_bindings:
                mod_dotted, sub = index.import_bindings[head]
                base_mod = ("%s.%s" % (mod_dotted, sub)) if sub else mod_dotted
                sub_path = ".".join([base_mod] + parts[1:-1]) if len(parts) > 2 else base_mod
                t_file = self._lookup_module(sub_path)
                if t_file is not None:
                    resolved = self._resolve_in_module(t_file, tail)
                    if resolved:
                        return resolved
            if len(parts) == 2:
                cls_method = self._resolve_class_method(head, tail, origin)
                if cls_method:
                    return cls_method
            return None

        # 2. Same-file module-level definition.
        local = index.local_defs.get(name)
        if local:
            key = "%s:%s" % (origin.filepath.as_posix(), local)
            if key in self.nodes:
                return key

        # 3. Imported name (including re-exports via `__init__.py`).
        binding = index.import_bindings.get(name)
        if binding:
            mod_dotted, orig_sym = binding
            sym = orig_sym or name
            t_file = self._lookup_module(mod_dotted)
            if t_file is not None:
                resolved = self._resolve_in_module(t_file, sym)
                if resolved:
                    return resolved
            sub_file = self._lookup_module("%s.%s" % (mod_dotted, sym))
            if sub_file is not None:
                resolved = self._resolve_in_module(sub_file, name)
                if resolved:
                    return resolved

        # 4. Unique module-level definition across the project.
        matches = [
            key for key, node in self.nodes.items()
            if node.name == name and not node.class_name and node.kind in CALLABLE_KINDS
            and "." not in node.cell_id.split(":", 1)[-1]
        ]
        if len(matches) == 1:
            return matches[0]

        # 5. Unambiguous method name across the project.
        methods = [
            key for key, node in self.nodes.items()
            if node.name == name and node.class_name and node.kind == "method"
        ]
        if len(methods) == 1:
            return methods[0]
        return None
    # %% [method:CellGraph._resolve_name:end]

    # %% [method:CellGraph._resolve_self_call:start]
    def _resolve_self_call(self, attr: str, origin: CellNode) -> Optional[str]:
        """Resolve `self.attr()` to a sibling method of the same class."""
        if not origin.class_name:
            return None
        key = "%s:method:%s.%s" % (origin.filepath.as_posix(), origin.class_name, attr)
        return key if key in self.nodes else None
    # %% [method:CellGraph._resolve_self_call:end]

    # %% [method:CellGraph._resolve_receiver_call:start]
    def _resolve_receiver_call(
        self, receiver: str, attr: str, origin: CellNode
    ) -> Optional[str]:
        """Resolve `var.attr()` or `self.field.attr()` using inferred static types."""
        index = self.files.get(origin.filepath)
        type_name: Optional[str] = None
        if receiver.startswith("self.") and origin.class_name and index is not None:
            field_nm = receiver.split(".", 1)[1]
            type_name = index.class_attr_types.get((origin.class_name, field_nm))
        elif receiver in origin.local_types:
            type_name = origin.local_types[receiver]
        elif receiver[:1].isupper():
            type_name = receiver

        if type_name:
            return self._resolve_class_method(type_name, attr, origin)
        return None
    # %% [method:CellGraph._resolve_receiver_call:end]

    # %% [method:CellGraph.resolve_edges:start]
    def resolve_edges(self) -> None:
        """Populate `edges` once every file has been added."""
        self.edges = {}
        for key, node in self.nodes.items():
            targets: Dict[str, int] = {}

            # %% [method:CellGraph.resolve_edges._add:start]
            def _add(found: Optional[str], level: int) -> None:
                if not found or found == key:
                    return
                if found not in targets or level < targets[found]:
                    targets[found] = level
                target_node = self.nodes.get(found)
                if target_node is not None and target_node.kind == "class":
                    init_key = "%s:method:%s.__init__" % (
                        target_node.filepath.as_posix(),
                        target_node.name,
                    )
                    if init_key in self.nodes and init_key != key:
                        if init_key not in targets or level < targets[init_key]:
                            targets[init_key] = level
            # %% [method:CellGraph.resolve_edges._add:end]

            if node.kind == "yaml":
                for other_key, other_node in self.nodes.items():
                    if (
                        other_key != key
                        and other_node.filepath == node.filepath
                        and other_node.kind == "yaml"
                    ):
                        _add(other_key, LINEAR)
                self.edges[key] = targets
                continue

            for attr, level in node.self_calls.items():
                _add(self._resolve_self_call(attr, node), level)
            for (recv, attr), level in node.receiver_calls.items():
                _add(self._resolve_receiver_call(recv, attr, node), level)
            for name, level in node.calls.items():
                _add(self._resolve_name(name, node), level)
            self.edges[key] = targets
    # %% [method:CellGraph.resolve_edges:end]

    # %% [method:CellGraph.resolve_entry:start]
    def resolve_entry(self, entry_str: str) -> str:
        """Normalize an entry string to a node key."""
        candidate = entry_str.strip()
        for suffix in (":start", ":end"):
            if candidate.endswith(suffix):
                candidate = candidate[: -len(suffix)]

        if candidate in self.nodes:
            return candidate

        yaml_matches = [
            key for key, node in self.nodes.items()
            if node.kind == "yaml" and node.filepath.as_posix() == candidate
        ]
        if yaml_matches:
            return sorted(yaml_matches, key=lambda k: self.nodes[k].start)[0]

        file_matches = [
            key for key, node in self.nodes.items()
            if node.filepath.as_posix() == candidate and node.filepath.suffix.lower() != ".py"
        ]
        if file_matches:
            ordered = sorted(file_matches, key=lambda k: self.nodes[k].start)
            non_imp = [k for k in ordered if self.nodes[k].kind != "imports"]
            return non_imp[0] if non_imp else ordered[0]

        matches = [key for key in self.nodes if key.endswith(":" + candidate)]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise KeyError("entry %r does not match any cell" % (entry_str,))
        raise KeyError(
            "entry %r is ambiguous across %d cells: %s"
            % (entry_str, len(matches), ", ".join(sorted(matches)[:5]))
        )
    # %% [method:CellGraph.resolve_entry:end]

    # %% [method:CellGraph.layers:start]
    def layers(
        self,
        entry_key: str,
        depth: int,
        *,
        trace_type: str = "linear",
        exclude: Optional[Set[str]] = None,
        seen: Optional[Set[str]] = None,
    ) -> List[List[str]]:
        """Breadth-first call layers from `entry_key`, nearest first."""
        visited = seen if seen is not None else set()
        visited.add(entry_key)
        return [[entry_key]] + self.expand(
            [entry_key], depth, trace_type=trace_type, exclude=exclude, seen=visited
        )
    # %% [method:CellGraph.layers:end]

    # %% [method:CellGraph.expand:start]
    def expand(
        self,
        frontier: List[str],
        depth: int,
        *,
        trace_type: str = "linear",
        exclude: Optional[Set[str]] = None,
        seen: Optional[Set[str]] = None,
    ) -> List[List[str]]:
        """Walk `depth` further hops out from `frontier`."""
        max_level = TRACE_LEVELS.get(trace_type, LINEAR)
        excluded = exclude or set()
        visited = seen if seen is not None else set(frontier)
        visited.update(frontier)

        result: List[List[str]] = []
        current = list(frontier)
        for _ in range(max(depth, 0)):
            nxt: List[str] = []
            for key in current:
                for target, level in sorted(self.edges.get(key, {}).items()):
                    if level > max_level or target in visited:
                        continue
                    if self.is_excluded(target, excluded):
                        continue
                    visited.add(target)
                    nxt.append(target)
            if not nxt:
                break
            result.append(nxt)
            current = nxt
        return result
    # %% [method:CellGraph.expand:end]

    # %% [method:CellGraph.is_excluded:start]
    def is_excluded(self, key: str, excluded: Set[str]) -> bool:
        """True when `key` matches any exclusion, by full key or bare cell_id."""
        if not excluded:
            return False
        node = self.nodes.get(key)
        cell_id = node.cell_id if node else key.split(":", 1)[-1]
        for raw in excluded:
            candidate = raw
            for suffix in (":start", ":end"):
                if candidate.endswith(suffix):
                    candidate = candidate[: -len(suffix)]
            if candidate == key or candidate == cell_id:
                return True
        return False
    # %% [method:CellGraph.is_excluded:end]

    # %% [method:CellGraph.imports_for:start]
    def imports_for(self, filepath: Path) -> Optional[CellNode]:
        """The file's top-level imports cell, so rendered slices stay valid."""
        index = self.files.get(filepath)
        if index is None or index.imports_cell is None:
            return None
        return self.nodes.get("%s:%s" % (filepath.as_posix(), index.imports_cell))
    # %% [method:CellGraph.imports_for:end]
# %% [class:CellGraph:end]


# %% [func:build_graph:start]
def build_graph(
    target: Path,
    *,
    use_gitignore: bool = True,
    include_hidden: bool = False,
) -> CellGraph:
    """Index every LanguageSpec-supported file under `target` and resolve call edges."""
    root = target if target.is_dir() else target.parent
    graph = CellGraph(root)
    for filepath in iter_target_files(
        target, use_gitignore=use_gitignore, include_hidden=include_hidden
    ):
        if filepath.suffix.lower() in SUPPORTED_SUFFIXES:
            graph.add_file(filepath)
    graph.resolve_edges()
    return graph
# %% [func:build_graph:end]
