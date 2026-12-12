# filepath: src/cellsmith/reader/compiler.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Render a slice of the CellGraph at mixed fidelity.

Three tiers, chosen by distance and branch width from the entry point:

* **Full** — the execution trace. Complete, marker-wrapped, patchable code
  (including nested helper sub-cell markers) with outer docstring removed.
* **Skeleton** — layers beyond the trace (plus branched/loop callees adjacent
  to a `linear` trace so branches never become blind spots). Signature and
  docstring summary only.
* **Laconic** — far background one-liner naming the cell and its dependencies.
"""
# %% [module:init:end]

# %% [imports:start]
from pathlib import Path
from typing import Dict, List, Optional, Set

from cellsmith.constants import load_template
from cellsmith.reader.budget import Budget
from cellsmith.reader.graph import CellGraph, CellNode
from cellsmith.reader.schema import ReadRequest
# %% [imports:end]

# %% [module:init:2:start]
FULL, SKELETON, LACONIC = "full", "skeleton", "laconic"

TRUNCATION_NOTE = (
    "# [TRACE_TRUNCATED] - Exceeded read budget.\n"
    "# Execute CellRead with a new entry to expand if required.\n"
)
# %% [module:init:2:end]


# %% [func:_dedent_unit:start]
def _dedent_unit(source: str) -> str:
    """The indentation of a cell's first non-blank line."""
    for line in source.splitlines():
        if line.strip():
            return line[: len(line) - len(line.lstrip())]
    return ""
# %% [func:_dedent_unit:end]


# %% [func:_strip_docstring:start]
def _strip_docstring(node: CellNode) -> str:
    """The cell's source with its docstring lines removed."""
    if not node.doc_span:
        return node.source
    start, end = node.doc_span
    offset = node.start
    lines = node.source.splitlines(keepends=True)
    lo, hi = start - offset, end - offset + 1
    if lo < 0 or hi > len(lines):
        return node.source
    return "".join(lines[:lo] + lines[hi:])
# %% [func:_strip_docstring:end]


# %% [func:render_full:start]
def render_full(node: CellNode, subcells: Optional[List[CellNode]] = None) -> str:
    """Complete code wrapped in cell markers, preserving nested sub-cell markers."""
    indent = _dedent_unit(node.source)
    if not subcells:
        body = _strip_docstring(node).rstrip("\n")
        return "%s# %%%% [%s:start]\n%s\n%s# %%%% [%s:end]\n" % (
            indent,
            node.cell_id,
            body,
            indent,
            node.cell_id,
        )

    lines = node.source.splitlines(keepends=True)
    offset = node.start
    doc_drop: Set[int] = set()
    if node.doc_span:
        lo, hi = node.doc_span[0] - offset, node.doc_span[1] - offset + 1
        if 0 <= lo and hi <= len(lines):
            doc_drop.update(range(lo, hi))

    starts_at: Dict[int, List[CellNode]] = {}
    ends_at: Dict[int, List[CellNode]] = {}
    for sub in subcells:
        s_idx = sub.start - offset
        e_idx = sub.end - offset
        if 0 <= s_idx <= len(lines) and 0 <= e_idx <= len(lines):
            starts_at.setdefault(s_idx, []).append(sub)
            ends_at.setdefault(e_idx, []).append(sub)

    out: List[str] = ["%s# %%%% [%s:start]\n" % (indent, node.cell_id)]
    for i in range(len(lines) + 1):
        if i in ends_at:
            ordered_ends = sorted(
                ends_at[i],
                key=lambda c: (-c.start, -len(c.cell_id), c.cell_id),
            )
            for sub in ordered_ends:
                sub_ind = _dedent_unit(sub.source)
                out.append("%s# %%%% [%s:end]\n" % (sub_ind, sub.cell_id))
        if i in starts_at:
            ordered_starts = sorted(
                starts_at[i],
                key=lambda c: (-c.end, len(c.cell_id), c.cell_id),
            )
            for sub in ordered_starts:
                sub_ind = _dedent_unit(sub.source)
                out.append("%s# %%%% [%s:start]\n" % (sub_ind, sub.cell_id))
        if i < len(lines) and i not in doc_drop:
            out.append(lines[i])

    if out and not out[-1].endswith("\n"):
        out[-1] += "\n"
    out.append("%s# %%%% [%s:end]\n" % (indent, node.cell_id))
    return "".join(out)
# %% [func:render_full:end]


# %% [func:render_skeleton:start]
def render_skeleton(node: CellNode) -> str:
    """Signature and docstring, body elided."""
    if not node.signature:
        return render_laconic(node)

    indent = _dedent_unit(node.source)
    out = ["# %%%% [%s:skeleton]\n" % node.cell_id, node.signature.rstrip() + "\n"]
    if node.docstring:
        summary = node.docstring.strip().splitlines()[0].strip()
        triple = '"""'
        out.append("%s    %s%s%s\n" % (indent, triple, summary, triple))
    out.append("%s    ...\n" % indent)
    return "".join(out)
# %% [func:render_skeleton:end]


# %% [func:render_laconic:start]
def render_laconic(node: CellNode, depends_on: Optional[List[str]] = None) -> str:
    """A single line: what the cell is, and what it leans on."""
    label = node.signature.strip() if node.signature else node.cell_id
    label = label.rstrip(":")
    line = "# %s :: %s" % (node.cell_id, label)
    if depends_on:
        line += " | Depends on: %s" % ", ".join(sorted(depends_on)[:6])
    return line + "\n"
# %% [func:render_laconic:end]


# %% [func:render_truncated:start]
def render_truncated(node: CellNode) -> str:
    """A breadcrumb standing in for a cell that did not fit the budget."""
    indent = _dedent_unit(node.source)
    header = node.signature.rstrip() if node.signature else ("# %s" % node.cell_id)
    out = ["# %%%% [%s:truncated]\n" % node.cell_id, header + "\n"]
    for note_line in TRUNCATION_NOTE.splitlines():
        out.append("%s    %s\n" % (indent, note_line))
    if node.signature:
        out.append("%s    pass\n" % indent)
    return "".join(out)
# %% [func:render_truncated:end]


# %% [class:ReadCompiler:start]
# %% [class_header:ReadCompiler:start]
class ReadCompiler:
    """Turns a `ReadRequest` into the text an agent should read."""

# %% [class_header:ReadCompiler:end]
    # %% [method:ReadCompiler.__init__:start]
    def __init__(
        self,
        graph: CellGraph,
        request: ReadRequest,
        *,
        include_rules: bool = True,
    ):
        self.graph = graph
        self.request = request
        self.include_rules = include_rules
        self.budget = Budget(max_characters=request.max_characters)
        self.fidelity: Dict[str, str] = {}
        self.truncated: List[str] = []
    # %% [method:ReadCompiler.__init__:end]

    # %% [method:ReadCompiler._pinned_keys:start]
    def _pinned_keys(self) -> Set[str]:
        pinned: Set[str] = set()
        for raw in self.request.trace_keep:
            try:
                pinned.add(self.graph.resolve_entry(raw))
            except KeyError:
                continue
        return pinned
    # %% [method:ReadCompiler._pinned_keys:end]

    # %% [method:ReadCompiler.plan:start]
    def plan(self) -> str:
        """Assign a fidelity to every reachable cell. Returns the entry key."""
        entry_key = self.graph.resolve_entry(self.request.entry)
        exclude = set(self.request.trace_exclude_paths)
        seen: Set[str] = set()

        trace = self.graph.layers(
            entry_key,
            self.request.trace_depth,
            trace_type=self.request.trace_type,
            exclude=exclude,
            seen=seen,
        )
        all_trace_keys: List[str] = []
        for layer in trace:
            for key in layer:
                self.fidelity[key] = FULL
                all_trace_keys.append(key)

        # Expand skeleton layers from ALL full-trace nodes at `all` width so
        # branched/loop callees off earlier hops are never hidden in linear mode.
        skeleton_seed = all_trace_keys if all_trace_keys else [entry_key]
        skeleton_layers = self.graph.expand(
            skeleton_seed,
            self.request.ast_layers,
            trace_type="all",
            exclude=exclude,
            seen=seen,
        )
        for layer in skeleton_layers:
            for key in layer:
                self.fidelity[key] = SKELETON

        frontier = skeleton_layers[-1] if skeleton_layers else (trace[-1] if trace else [entry_key])
        laconic_layers = self.graph.expand(
            frontier,
            self.request.laconic_background_layers,
            trace_type="all",
            exclude=exclude,
            seen=seen,
        )
        for layer in laconic_layers:
            for key in layer:
                self.fidelity[key] = LACONIC

        for key in self._pinned_keys():
            self.fidelity[key] = FULL

        return entry_key
    # %% [method:ReadCompiler.plan:end]

    # %% [method:ReadCompiler._subcells_for:start]
    def _subcells_for(self, node: CellNode) -> List[CellNode]:
        return [
            other for other in self.graph.nodes.values()
            if other.filepath == node.filepath
            and other.key != node.key
            and other.kind != "class_header"
            and other.start >= node.start
            and other.end <= node.end
            and not (
                other.start == node.start
                and other.end == node.end
                and len(other.cell_id) <= len(node.cell_id)
            )
        ]
    # %% [method:ReadCompiler._subcells_for:end]

    # %% [method:ReadCompiler._class_shell:start]
    def _class_shell(self, node: CellNode) -> str:
        """A class cell without its member methods/classes, which render separately."""
        nested_members = [
            other for other in self.graph.nodes.values()
            if other.filepath == node.filepath
            and other.parent_key == node.key
            and other.kind in ("func", "method", "class")
        ]

        offset = node.start
        lines = node.source.splitlines(keepends=True)
        drop: Set[int] = set()
        for other in nested_members:
            for lineno in range(other.start, other.end):
                drop.add(lineno - offset)
        if node.doc_span:
            for lineno in range(node.doc_span[0], node.doc_span[1] + 1):
                drop.add(lineno - offset)

        kept = [line for i, line in enumerate(lines) if i not in drop]
        indent = _dedent_unit(node.source)
        body = "".join(kept).rstrip("\n")

        qual_name = node.cell_id.split(":", 1)[1] if ":" in node.cell_id else node.name
        header_start = "%s# %%%% [class_header:%s:start]\n" % (indent, qual_name)
        header_end = "\n%s# %%%% [class_header:%s:end]" % (indent, qual_name)

        if nested_members:
            return "%s%s%s\n%s    # ... %d member cell(s) rendered separately" % (
                header_start,
                body,
                header_end,
                indent,
                len(nested_members),
            )
        return "%s%s%s" % (header_start, body, header_end)
    # %% [method:ReadCompiler._class_shell:end]

    # %% [method:ReadCompiler._render_cell:start]
    def _render_cell(self, key: str, node: CellNode, pinned: bool) -> str:
        tier = self.fidelity[key]
        if tier == FULL and node.kind == "class":
            indent = _dedent_unit(node.source)
            text = "%s# %%%% [%s:start]\n%s\n%s# %%%% [%s:end]\n" % (
                indent,
                node.cell_id,
                self._class_shell(node),
                indent,
                node.cell_id,
            )
            cost = len("".join(text.split()))
            if self.budget.charge(cost, key, pinned=pinned):
                return text
            self.truncated.append(key)
            return render_truncated(node)

        if tier == LACONIC:
            depends = [
                self.graph.nodes[t].name or self.graph.nodes[t].cell_id
                for t in self.graph.edges.get(key, {})
                if t in self.graph.nodes
            ]
            text = render_laconic(node, depends)
            self.budget.charge(len("".join(text.split())), key, pinned=True)
            return text

        if tier == FULL:
            text = render_full(node, self._subcells_for(node))
        else:
            text = render_skeleton(node)
        cost = len("".join(text.split()))
        if self.budget.charge(cost, key, pinned=pinned):
            return text

        self.truncated.append(key)
        return render_truncated(node)
    # %% [method:ReadCompiler._render_cell:end]

    # %% [method:ReadCompiler._is_covered_by_full_enclosing:start]
    def _is_covered_by_full_enclosing(self, key: str, file_keys: List[str]) -> bool:
        """True when `key` sits inside an already-FULL non-class cell in `file_keys`."""
        node = self.graph.nodes[key]
        for other_key in file_keys:
            if other_key == key or self.fidelity.get(other_key) != FULL:
                continue
            other = self.graph.nodes[other_key]
            if other.kind in ("class", "class_header"):
                continue
            if other.start <= node.start and node.end <= other.end:
                if (other.start, other.end) == (node.start, node.end) and len(other.cell_id) >= len(node.cell_id):
                    continue
                return True
        return False
    # %% [method:ReadCompiler._is_covered_by_full_enclosing:end]

    # %% [method:ReadCompiler.compile:start]
    def compile(self) -> str:
        """Produce the full read payload."""
        entry_key = self.plan()
        pinned = self._pinned_keys() | set([entry_key])

        by_file: Dict[Path, List[str]] = {}
        for key in self.fidelity:
            node = self.graph.nodes.get(key)
            if node is None:
                continue
            by_file.setdefault(node.filepath, []).append(key)

        chunks: List[str] = [load_template("context_rules.txt"), "\n"] if self.include_rules else []
        entry_node = self.graph.nodes[entry_key]
        chunks.append(
            "# ENTRY: %s:%s\n"
            "# TRACE: depth=%d type=%s ast_layers=%d laconic_layers=%d\n\n"
            % (
                entry_node.filepath.as_posix(),
                entry_node.cell_id,
                self.request.trace_depth,
                self.request.trace_type,
                self.request.ast_layers,
                self.request.laconic_background_layers,
            )
        )

        ordered = sorted(by_file, key=lambda p: (p != entry_node.filepath, p.as_posix()))

        for filepath in ordered:
            raw_keys = sorted(
                by_file[filepath],
                key=lambda k: (self.graph.nodes[k].start, -self.graph.nodes[k].end, len(self.graph.nodes[k].cell_id)),
            )
            keys = [k for k in raw_keys if not self._is_covered_by_full_enclosing(k, raw_keys)]
            visible = [k for k in keys if self.fidelity[k] != LACONIC]

            chunks.append("# filepath: %s\n" % filepath.as_posix())

            if visible:
                imports = self.graph.imports_for(filepath)
                if imports is not None and imports.key not in self.fidelity:
                    self.budget.charge(imports.char_cost, imports.key, pinned=True)
                    chunks.append(render_full(imports))

            for key in keys:
                node = self.graph.nodes[key]
                chunks.append(self._render_cell(key, node, key in pinned))
            chunks.append("\n")

        for extra in self.request.include_files:
            path = self.graph.root / extra
            if not path.exists():
                chunks.append("# [MISSING INCLUDE] %s\n\n" % extra)
                continue
            text = path.read_text(encoding="utf-8")
            self.budget.charge(len("".join(text.split())), extra, pinned=True)
            chunks.append("# filepath: %s\n%s\n\n" % (extra, text.rstrip()))

        chunks.append("# BUDGET: %s\n" % self.budget.summary())
        if self.truncated or self.budget.dropped:
            cut = sorted(set(self.truncated) | set(self.budget.dropped))
            chunks.append("# TRUNCATED CELLS: %d\n" % len(cut))
            for key in cut:
                chunks.append("#   %s\n" % key)
        return "".join(chunks)
    # %% [method:ReadCompiler.compile:end]
# %% [class:ReadCompiler:end]


# %% [func:compile_read:start]
def compile_read(
    graph: CellGraph,
    request: ReadRequest,
    *,
    include_rules: bool = True,
) -> str:
    """Compile `request` against `graph` and return the rendered context."""
    return ReadCompiler(graph, request, include_rules=include_rules).compile()
# %% [func:compile_read:end]
