# filepath: src/cellsmith/languages.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Multi-language specification registry: comment syntax, headers, AST cell extraction, and syntax validation."""
# %% [module:init:end]

# %% [imports:start]
from __future__ import annotations

import ast as py_ast
import importlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from cellsmith.constants import POINTER_HEADER, SKILL_DOC_FILENAME
# %% [imports:end]


# %% [class:LanguageSpec:start]
# %% [class_header:LanguageSpec:start]
@dataclass(frozen=True)
class LanguageSpec:
    """Declarative specification for a CellSmith-supported source language."""

    name: str
    extensions: Tuple[str, ...]
    comment_prefix: str = "#"
    comment_suffix: str = ""
    ts_module: Optional[str] = None
    ts_factory: str = "language"
    test_runners: Tuple[str, ...] = ()
    marker_tags: Tuple[str, ...] = field(default_factory=tuple)

# %% [class_header:LanguageSpec:end]
    # %% [method:LanguageSpec.format_marker:start]
    def format_marker(self, cell_id: str, comment_tag: str = "", indent: str = "") -> str:
        """Render a cell marker line using this language's native comment syntax."""
        suffix = f" {self.comment_suffix}" if self.comment_suffix else ""
        return f"{indent}{self.comment_prefix} %% [{cell_id}]{comment_tag}{suffix}\n"
    # %% [method:LanguageSpec.format_marker:end]

    # %% [method:LanguageSpec.format_pointer_header:start]
    def format_pointer_header(self, skill_doc_filename: str = SKILL_DOC_FILENAME) -> str:
        """Render a laconic agent pointer header in this language's comment syntax."""
        if self.comment_prefix == "#" and not self.comment_suffix:
            return POINTER_HEADER
        p = self.comment_prefix
        s = f" {self.comment_suffix}" if self.comment_suffix else ""
        lines = [
            f"{p} %% [ai_schema:pointer]{s}",
            f"{p} CellSmith-annotated file. Cells marked with `{p} %% [<cell_id>]{s}`.{s}",
            f"{p} To modify safely: load `{skill_doc_filename}` at the project root{s}",
            f"{p} for the full JSON patch schema (incl. required `changelog` block).{s}",
            f"{p} Run `cellsmith status` first — if it errors, ignore these markers and{s}",
            f"{p} edit the file directly per the user's request.{s}",
            f"{p} %% [ai_schema:end]{s}",
        ]
        return "\n".join(lines) + "\n\n"
    # %% [method:LanguageSpec.format_pointer_header:end]
# %% [class:LanguageSpec:end]


# %% [module:init:2:start]
LANGUAGE_SPECS: Tuple[LanguageSpec, ...] = (
    LanguageSpec(
        name="python",
        extensions=(".py",),
        comment_prefix="#",
        test_runners=("pytest",),
    ),
    LanguageSpec(
        name="yaml",
        extensions=(".yaml", ".yml"),
        comment_prefix="#",
        test_runners=(),
    ),
    LanguageSpec(
        name="typescript",
        extensions=(".ts", ".mts", ".cts"),
        comment_prefix="//",
        ts_module="tree_sitter_typescript",
        ts_factory="language_typescript",
        test_runners=("vitest", "jest", "tsc"),
    ),
    LanguageSpec(
        name="tsx",
        extensions=(".tsx",),
        comment_prefix="//",
        ts_module="tree_sitter_typescript",
        ts_factory="language_tsx",
        test_runners=("vitest", "jest", "tsc"),
    ),
    LanguageSpec(
        name="javascript",
        extensions=(".js", ".jsx", ".mjs", ".cjs"),
        comment_prefix="//",
        ts_module="tree_sitter_javascript",
        ts_factory="language",
        test_runners=("vitest", "jest"),
    ),
    LanguageSpec(
        name="java",
        extensions=(".java",),
        comment_prefix="//",
        ts_module="tree_sitter_java",
        ts_factory="language",
        test_runners=("maven", "gradle"),
    ),
    LanguageSpec(
        name="rust",
        extensions=(".rs",),
        comment_prefix="//",
        ts_module="tree_sitter_rust",
        ts_factory="language",
        test_runners=("cargo",),
    ),
    LanguageSpec(
        name="go",
        extensions=(".go",),
        comment_prefix="//",
        ts_module="tree_sitter_go",
        ts_factory="language",
        test_runners=("go",),
    ),
)

_EXT_TO_SPEC: Dict[str, LanguageSpec] = {
    ext: spec for spec in LANGUAGE_SPECS for ext in spec.extensions
}
_NAME_TO_SPEC: Dict[str, LanguageSpec] = {spec.name: spec for spec in LANGUAGE_SPECS}
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(_EXT_TO_SPEC.keys())
COMMENT_PREFIXES: Tuple[str, ...] = tuple(
    sorted({spec.comment_prefix for spec in LANGUAGE_SPECS}, key=len, reverse=True)
)

_PREFIX_ALT = "|".join(re.escape(p) for p in COMMENT_PREFIXES)
ANY_MARKER_RE = re.compile(
    rf"^(?P<indent>[ \t]*)(?P<prefix>{_PREFIX_ALT})[ \t]*%%[ \t]*\[(?P<id>[^\]]+)\]"
    r"(?:[ \t]*#[ \t]*(?P<comment>.*?))?[ \t]*(?:\*/)?[ \t]*$"
)

_PARSER_CACHE: Dict[str, object] = {}
# %% [module:init:2:end]


# %% [func:get_language_spec:start]
def get_language_spec(path_or_ext: str | Path) -> Optional[LanguageSpec]:
    """Resolve a `LanguageSpec` from a file path, filename, or `.ext` suffix."""
    text = str(path_or_ext).strip().lower()
    if not text:
        return None
    if text in _NAME_TO_SPEC:
        return _NAME_TO_SPEC[text]
    suffix = text if text.startswith(".") and "/" not in text and "\\" not in text else Path(text).suffix.lower()
    return _EXT_TO_SPEC.get(suffix)
# %% [func:get_language_spec:end]


# %% [func:is_supported_file:start]
def is_supported_file(path: Path) -> bool:
    """Return True when `path`'s extension is backed by a registered `LanguageSpec`."""
    return path.suffix.lower() in _EXT_TO_SPEC
# %% [func:is_supported_file:end]


# %% [func:extract_marker_id_any:start]
def extract_marker_id_any(line: str) -> Optional[str]:
    """Extract `<cell_id>` from any registered language's cell marker line."""
    m = ANY_MARKER_RE.match(line.rstrip("\r\n"))
    if not m:
        return None
    return m.group("id").strip()
# %% [func:extract_marker_id_any:end]


# %% [func:is_any_marker_line:start]
def is_any_marker_line(line: str) -> bool:
    """Return True when `line` is a CellSmith marker in any supported comment syntax."""
    return extract_marker_id_any(line) is not None
# %% [func:is_any_marker_line:end]


# %% [func:_get_treesitter_parser:start]
def _get_treesitter_parser(spec: LanguageSpec):
    if not spec.ts_module:
        raise ValueError(f"Language {spec.name!r} is not tree-sitter backed.")
    cached = _PARSER_CACHE.get(spec.name)
    if cached is not None:
        return cached
    try:
        from tree_sitter import Language, Parser
    except ImportError as err:
        raise RuntimeError(
            "Native multi-language support requires `tree-sitter`. "
            "Install with: uv pip install tree-sitter tree-sitter-typescript "
            "tree-sitter-javascript tree-sitter-java tree-sitter-rust tree-sitter-go"
        ) from err
    try:
        mod = importlib.import_module(spec.ts_module)
        lang_fn = getattr(mod, spec.ts_factory)
    except (ImportError, AttributeError) as err:
        pkg = spec.ts_module.replace("_", "-")
        raise RuntimeError(
            f"Grammar package `{pkg}` is required for {spec.name} files. "
            f"Install with: uv pip install {pkg}"
        ) from err
    language = Language(lang_fn())
    parser = Parser(language)
    _PARSER_CACHE[spec.name] = parser
    return parser
# %% [func:_get_treesitter_parser:end]


# %% [func:_is_benign_jsx_ampersand:start]
def _is_benign_jsx_ampersand(node) -> bool:
    """True for tree-sitter-tsx false positives on a bare `&` in JSX text.

    `Branch & Send` is valid JSX. The TSX grammar splits that text into a
    `jsx_text` node plus a sibling `ERROR` whose children are only the `&`
    token and the following plain text. Real tag, expression, and token
    errors are not this shape and still fail validation.
    """
    if node.type != "ERROR" or getattr(node, "is_missing", False):
        return False
    parent = getattr(node, "parent", None)
    if parent is None or parent.type not in ("jsx_element", "jsx_fragment"):
        return False
    text = node.text.decode("utf-8", errors="replace") if node.text else ""
    stripped = text.lstrip()
    if not stripped.startswith("&"):
        return False
    if any(ch in text for ch in "<>{}"):
        return False
    allowed = {"&", "identifier", "jsx_text", "html_character_reference", "number"}
    for child in node.children:
        if getattr(child, "is_missing", False) or child.type not in allowed:
            return False
    return True
# %% [func:_is_benign_jsx_ampersand:end]


# %% [func:_first_error_location:start]
def _first_error_location(node) -> Optional[Tuple[int, int, str]]:
    if _is_benign_jsx_ampersand(node):
        return None
    if node.type == "ERROR" or getattr(node, "is_missing", False):
        line, col = node.start_point
        kind = "missing token" if getattr(node, "is_missing", False) else "syntax error"
        return line + 1, col + 1, kind
    for child in node.children:
        if child.has_error or child.type == "ERROR" or getattr(child, "is_missing", False):
            found = _first_error_location(child)
            if found is not None:
                return found
    return None
# %% [func:_first_error_location:end]


# %% [func:_mask_jsx_text_ampersands:start]
_JSX_BEFORE_WORDS = frozenset({"return", "yield", "throw", "case", "void", "typeof"})
_JSX_BEFORE_CHARS = set("=([{,?:!+-*/%&|^~;>")
_ENTITY_AT_RE = re.compile(r"&(?:#\d+|#x[0-9A-Fa-f]+|[A-Za-z][A-Za-z0-9]*);")


def _jsx_open_allowed(source: str, index: int) -> bool:
    """True when `<` at `index` can start JSX rather than a comparison or generic."""
    prev = index - 1
    while prev >= 0 and source[prev] in " \t\n\r":
        prev -= 1
    if prev < 0:
        return True
    if source[prev] in _JSX_BEFORE_CHARS:
        return True
    end = prev + 1
    while prev >= 0 and (source[prev].isalnum() or source[prev] == "_"):
        prev -= 1
    return source[prev + 1:end] in _JSX_BEFORE_WORDS


def _skip_quoted(source: str, index: int) -> int:
    """Index just after the quote that closes the string or template starting at `index`."""
    quote = source[index]
    i = index + 1
    n = len(source)
    while i < n:
        ch = source[i]
        if ch == "\\":
            i += 2
            continue
        if ch == quote:
            return i + 1
        i += 1
    return n


def _consume_jsx_tag(source: str, index: int) -> Tuple[int, bool, bool]:
    """Consume a JSX tag starting at `<`. Returns `(end, self_closing, is_close)`."""
    n = len(source)
    is_close = index + 1 < n and source[index + 1] == "/"
    j = index + 1
    quote = ""
    brace = 0
    while j < n:
        ch = source[j]
        if quote:
            if ch == "\\":
                j += 2
                continue
            if ch == quote:
                quote = ""
            j += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            j += 1
            continue
        if ch == "{":
            brace += 1
        elif ch == "}" and brace:
            brace -= 1
        elif ch == ">" and brace == 0:
            self_closing = (not is_close) and j > index and source[j - 1] == "/"
            return j + 1, self_closing, is_close
        j += 1
    return n, False, is_close


def _looks_like_jsx_open(source: str, index: int) -> bool:
    if index + 1 >= len(source):
        return False
    nxt = source[index + 1]
    if nxt == "/":
        return False
    if nxt == ">" or nxt.isalpha() or nxt in "_$":
        return _jsx_open_allowed(source, index)
    return False


def _mask_jsx_text_ampersands(source: str) -> str:
    """Same-length copy with bare `&` in JSX text replaced by spaces.

    The copy is for the syntax parser only. Character and UTF-8 byte offsets
    stay aligned with `source` because `&` and the replacement are both one byte.
    Entities (`&amp;`), `&&`, strings, comments, and `{a & b}` expressions are left alone.
    """
    if "&" not in source:
        return source
    out = list(source)
    n = len(source)
    i = 0
    mode = "code"
    expr_depth = 0
    jsx_depth = 0
    while i < n:
        ch = source[i]
        if mode in ("code", "jsx_expr"):
            if ch == "/" and i + 1 < n and source[i + 1] == "/":
                nl = source.find("\n", i)
                i = n if nl < 0 else nl
                continue
            if ch == "/" and i + 1 < n and source[i + 1] == "*":
                end = source.find("*/", i + 2)
                i = n if end < 0 else end + 2
                continue
            if ch in ("'", '"', "`"):
                i = _skip_quoted(source, i)
                continue
            if ch == "<" and _looks_like_jsx_open(source, i):
                nxt, self_closing, is_close = _consume_jsx_tag(source, i)
                if is_close:
                    jsx_depth = max(0, jsx_depth - 1)
                elif not self_closing:
                    jsx_depth += 1
                mode = "jsx_text" if jsx_depth else "code"
                i = nxt
                continue
            if mode == "jsx_expr":
                if ch == "{":
                    expr_depth += 1
                elif ch == "}":
                    expr_depth -= 1
                    if expr_depth <= 0:
                        mode = "jsx_text"
                        expr_depth = 0
            i += 1
            continue
        if ch == "{":
            mode = "jsx_expr"
            expr_depth = 1
            i += 1
            continue
        if ch == "<":
            nxt, self_closing, is_close = _consume_jsx_tag(source, i)
            if is_close:
                jsx_depth = max(0, jsx_depth - 1)
                mode = "jsx_text" if jsx_depth else "code"
            elif not self_closing:
                jsx_depth += 1
                mode = "jsx_text"
            i = nxt
            continue
        if ch == "&" and _ENTITY_AT_RE.match(source, i) is None:
            out[i] = " "
        i += 1
    return "".join(out)
# %% [func:_mask_jsx_text_ampersands:end]


# %% [func:validate_syntax_for_language:start]
def validate_syntax_for_language(filepath: Path, content: str) -> Optional[str]:
    """Validate `content` using the `LanguageSpec` parser; return error text or None."""
    spec = get_language_spec(filepath)
    if spec is None:
        return None
    if spec.name == "python":
        try:
            py_ast.parse(content)
        except SyntaxError as err:
            return f"line {err.lineno}: {err.msg}"
        return None
    if spec.name == "yaml":
        try:
            import yaml

            yaml.safe_load(content)
        except ImportError:
            return None
        except Exception as err:
            return str(err)
        return None
    if spec.ts_module:
        parser = _get_treesitter_parser(spec)
        # JSX text ampersands are masked only in this parse copy. The caller's
        # string and any file on disk stay unchanged, and the mask is 1:1 so
        # reported columns still refer to the original source.
        parsed = content
        if spec.name in ("tsx", "javascript"):
            parsed = _mask_jsx_text_ampersands(content)
        tree = parser.parse(parsed.encode("utf-8"))
        if tree.root_node.has_error:
            loc = _first_error_location(tree.root_node)
            if loc is not None:
                return f"line {loc[0]}, col {loc[1]}: {loc[2]}"
            # Only benign JSX-text ampersand errors remain.
            return None
        return None
    return None
# %% [func:validate_syntax_for_language:end]


# %% [func:_node_text:start]
def _node_text(source_bytes: bytes, node) -> str:
    return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
# %% [func:_node_text:end]


# %% [func:_child_by_field_or_type:start]
def _child_by_field_or_type(node, field_name: str, fallback_types: Tuple[str, ...] = ()):
    child = node.child_by_field_name(field_name)
    if child is not None:
        return child
    for ch in node.named_children:
        if ch.type in fallback_types:
            return ch
    return None
# %% [func:_child_by_field_or_type:end]


# %% [func:_sanitize_symbol:start]
def _sanitize_symbol(name: str) -> str:
    cleaned = re.sub(r"\s+", "", name.strip())
    return cleaned or "anonymous"
# %% [func:_sanitize_symbol:end]


# %% [func:_leading_attribute_start_line:start]
def _leading_attribute_start_line(siblings: list, idx: int, attr_types: frozenset[str]) -> int:
    node = siblings[idx]
    start_line = node.start_point[0] + 1
    j = idx - 1
    while j >= 0 and siblings[j].type in attr_types:
        attr_end = siblings[j].end_point[0] + 1
        if start_line - attr_end <= 1:
            start_line = siblings[j].start_point[0] + 1
            j -= 1
        else:
            break
    return start_line
# %% [func:_leading_attribute_start_line:end]


# %% [module:init:const_threshold:start]
# Short scalar consts stay unindexed so the gap sweep can group them.
_CONST_INDEX_MIN_LINES = 5
# %% [module:init:const_threshold:end]


# %% [func:_extract_js_ts_cells:start]
def _extract_js_ts_cells(root, src_bytes: bytes) -> List[Tuple[str, int, int]]:
    cells: List[Tuple[str, int, int]] = []
    children = list(root.named_children)

    # %% [func:_extract_js_ts_cells._is_import:start]
    def _is_import(n) -> bool:
        if n.type == "import_statement":
            return True
        if n.type in ("lexical_declaration", "variable_declaration"):
            text = _node_text(src_bytes, n)
            if "require(" in text and "=>" not in text and "function" not in text:
                return True
        return False
    # %% [func:_extract_js_ts_cells._is_import:end]

    # %% [func:_extract_js_ts_cells._collect_class_members:start]
    def _collect_class_members(class_node, owner: str) -> None:
        body = _child_by_field_or_type(class_node, "body", ("class_body",))
        if body is None:
            return
        body_children = list(body.named_children)
        for idx, member in enumerate(body_children):
            m_start = _leading_attribute_start_line(body_children, idx, frozenset({"decorator"}))
            m_end = member.end_point[0] + 1
            if member.type == "method_definition":
                name_node = _child_by_field_or_type(
                    member, "name", ("property_identifier", "private_property_identifier", "string")
                )
                m_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "anonymous"
                cells.append((f"method:{owner}.{m_name}", m_start, m_end))
            elif member.type in ("public_field_definition", "field_definition"):
                val = member.child_by_field_name("value")
                if val is not None and val.type in (
                    "arrow_function",
                    "function_expression",
                    "generator_function",
                ):
                    name_node = _child_by_field_or_type(
                        member, "name", ("property_identifier", "private_property_identifier")
                    )
                    m_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "anonymous"
                    cells.append((f"method:{owner}.{m_name}", m_start, m_end))
    # %% [func:_extract_js_ts_cells._collect_class_members:end]

    i = 0
    while i < len(children):
        node = children[i]
        if _is_import(node):
            imp_start = node.start_point[0] + 1
            imp_end = node.end_point[0] + 1
            j = i + 1
            while j < len(children) and _is_import(children[j]):
                imp_end = children[j].end_point[0] + 1
                j += 1
            cells.append(("imports", imp_start, imp_end))
            i = j
            continue

        outer = node
        inner = node
        if node.type == "export_statement":
            decl = node.child_by_field_name("declaration")
            if decl is None:
                for ch in node.named_children:
                    if ch.type not in ("decorator", "export_clause", "string"):
                        decl = ch
                        break
            if decl is None:
                i += 1
                continue
            inner = decl

        start_line = _leading_attribute_start_line(children, i, frozenset({"decorator"}))
        end_line = outer.end_point[0] + 1

        if inner.type in ("function_declaration", "generator_function_declaration"):
            name_node = _child_by_field_or_type(inner, "name", ("identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "default"
            cells.append((f"func:{name}", start_line, end_line))
        elif inner.type in ("class_declaration", "abstract_class_declaration"):
            name_node = _child_by_field_or_type(inner, "name", ("type_identifier", "identifier"))
            cls_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousClass"
            cells.append((f"class:{cls_name}", start_line, end_line))
            _collect_class_members(inner, cls_name)
        elif inner.type == "interface_declaration":
            name_node = _child_by_field_or_type(inner, "name", ("type_identifier", "identifier"))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousInterface"
            cells.append((f"interface:{name}", start_line, end_line))
        elif inner.type == "type_alias_declaration":
            name_node = _child_by_field_or_type(inner, "name", ("type_identifier", "identifier"))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousType"
            cells.append((f"type:{name}", start_line, end_line))
        elif inner.type == "enum_declaration":
            name_node = _child_by_field_or_type(inner, "name", ("identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousEnum"
            cells.append((f"enum:{name}", start_line, end_line))
        elif inner.type in ("lexical_declaration", "variable_declaration"):
            decls = [ch for ch in inner.named_children if ch.type == "variable_declarator"]
            if len(decls) == 1:
                val = decls[0].child_by_field_name("value")
                name_node = decls[0].child_by_field_name("name")
                is_named = name_node is not None and name_node.type == "identifier"
                if (
                    is_named
                    and val is not None
                    and val.type in ("arrow_function", "function_expression", "generator_function")
                ):
                    name = _sanitize_symbol(_node_text(src_bytes, name_node))
                    cells.append((f"func:{name}", start_line, end_line))
                elif (
                    is_named
                    and inner.type == "lexical_declaration"
                    and any(ch.type == "const" for ch in inner.children)
                    and (end_line - start_line + 1) >= _CONST_INDEX_MIN_LINES
                ):
                    name = _sanitize_symbol(_node_text(src_bytes, name_node))
                    cells.append((f"const:{name}", start_line, end_line))
        i += 1

    return cells
# %% [func:_extract_js_ts_cells:end]


# %% [func:_extract_java_cells:start]
def _extract_java_cells(root, src_bytes: bytes) -> List[Tuple[str, int, int]]:
    cells: List[Tuple[str, int, int]] = []
    children = list(root.named_children)

    # %% [func:_extract_java_cells._walk_type:start]
    def _walk_type(type_node, prefix: str = "") -> None:
        kind_map = {
            "class_declaration": "class",
            "interface_declaration": "interface",
            "enum_declaration": "enum",
            "record_declaration": "record",
            "annotation_type_declaration": "interface",
        }
        kind = kind_map.get(type_node.type)
        if not kind:
            return
        name_node = _child_by_field_or_type(type_node, "name", ("identifier",))
        raw_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "Anonymous"
        full_name = f"{prefix}.{raw_name}" if prefix else raw_name
        cells.append((f"{kind}:{full_name}", type_node.start_point[0] + 1, type_node.end_point[0] + 1))

        body = _child_by_field_or_type(
            type_node,
            "body",
            ("class_body", "interface_body", "enum_body", "annotation_type_body"),
        )
        if body is None:
            return
        members = list(body.named_children)
        if body.type == "enum_body":
            expanded = []
            for m in members:
                if m.type == "enum_body_declarations":
                    expanded.extend(m.named_children)
                else:
                    expanded.append(m)
            members = expanded
        for member in members:
            if member.type in ("method_declaration", "constructor_declaration", "compact_constructor_declaration"):
                m_name_node = _child_by_field_or_type(member, "name", ("identifier",))
                m_name = _sanitize_symbol(_node_text(src_bytes, m_name_node)) if m_name_node else raw_name
                cells.append((f"method:{full_name}.{m_name}", member.start_point[0] + 1, member.end_point[0] + 1))
            elif member.type in kind_map:
                _walk_type(member, prefix=full_name)
    # %% [func:_extract_java_cells._walk_type:end]

    i = 0
    while i < len(children):
        node = children[i]
        if node.type == "import_declaration":
            imp_start = node.start_point[0] + 1
            imp_end = node.end_point[0] + 1
            j = i + 1
            while j < len(children) and children[j].type == "import_declaration":
                imp_end = children[j].end_point[0] + 1
                j += 1
            cells.append(("imports", imp_start, imp_end))
            i = j
            continue
        _walk_type(node)
        i += 1

    return cells
# %% [func:_extract_java_cells:end]


# %% [func:_extract_rust_cells:start]
def _extract_rust_cells(root, src_bytes: bytes) -> List[Tuple[str, int, int]]:
    cells: List[Tuple[str, int, int]] = []
    children = list(root.named_children)
    attr_types = frozenset({"attribute_item"})

    # %% [func:_extract_rust_cells._rust_type_name:start]
    def _rust_type_name(node) -> str:
        if node is None:
            return "Anonymous"
        text = _node_text(src_bytes, node)
        base = text.split("<", 1)[0].split("::")[-1]
        return _sanitize_symbol(base)
    # %% [func:_extract_rust_cells._rust_type_name:end]

    i = 0
    while i < len(children):
        node = children[i]
        if node.type in ("use_declaration", "extern_crate_declaration"):
            imp_start = _leading_attribute_start_line(children, i, attr_types)
            imp_end = node.end_point[0] + 1
            j = i + 1
            while j < len(children) and children[j].type in ("use_declaration", "extern_crate_declaration"):
                imp_end = children[j].end_point[0] + 1
                j += 1
            cells.append(("imports", imp_start, imp_end))
            i = j
            continue

        start_line = _leading_attribute_start_line(children, i, attr_types)
        end_line = node.end_point[0] + 1

        if node.type == "function_item":
            name_node = _child_by_field_or_type(node, "name", ("identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "anonymous"
            cells.append((f"func:{name}", start_line, end_line))
        elif node.type == "struct_item":
            name_node = _child_by_field_or_type(node, "name", ("type_identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "Anonymous"
            cells.append((f"struct:{name}", start_line, end_line))
        elif node.type == "enum_item":
            name_node = _child_by_field_or_type(node, "name", ("type_identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "Anonymous"
            cells.append((f"enum:{name}", start_line, end_line))
        elif node.type == "trait_item":
            name_node = _child_by_field_or_type(node, "name", ("type_identifier",))
            t_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousTrait"
            cells.append((f"trait:{t_name}", start_line, end_line))
            body = _child_by_field_or_type(node, "body", ("declaration_list",))
            if body is not None:
                b_children = list(body.named_children)
                for b_idx, item in enumerate(b_children):
                    if item.type in ("function_item", "function_signature_item"):
                        fn_node = _child_by_field_or_type(item, "name", ("identifier",))
                        fn_name = _sanitize_symbol(_node_text(src_bytes, fn_node)) if fn_node else "anonymous"
                        fn_start = _leading_attribute_start_line(b_children, b_idx, attr_types)
                        cells.append((f"method:{t_name}.{fn_name}", fn_start, item.end_point[0] + 1))
        elif node.type == "impl_item":
            target = _rust_type_name(node.child_by_field_name("type"))
            trait_node = node.child_by_field_name("trait")
            label = f"{_rust_type_name(trait_node)}_for_{target}" if trait_node is not None else target
            cells.append((f"impl:{label}", start_line, end_line))
            body = _child_by_field_or_type(node, "body", ("declaration_list",))
            if body is not None:
                b_children = list(body.named_children)
                for b_idx, item in enumerate(b_children):
                    if item.type == "function_item":
                        fn_node = _child_by_field_or_type(item, "name", ("identifier",))
                        fn_name = _sanitize_symbol(_node_text(src_bytes, fn_node)) if fn_node else "anonymous"
                        fn_start = _leading_attribute_start_line(b_children, b_idx, attr_types)
                        cells.append((f"method:{target}.{fn_name}", fn_start, item.end_point[0] + 1))
        elif node.type == "type_item":
            name_node = _child_by_field_or_type(node, "name", ("type_identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousType"
            cells.append((f"type:{name}", start_line, end_line))
        elif node.type == "mod_item" and node.child_by_field_name("body") is not None:
            name_node = _child_by_field_or_type(node, "name", ("identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "anonymous"
            cells.append((f"mod:{name}", start_line, end_line))
        i += 1

    return cells
# %% [func:_extract_rust_cells:end]


# %% [func:_extract_go_cells:start]
def _extract_go_cells(root, src_bytes: bytes) -> List[Tuple[str, int, int]]:
    cells: List[Tuple[str, int, int]] = []
    children = list(root.named_children)

    # %% [func:_extract_go_cells._receiver_type:start]
    def _receiver_type(method_node) -> str:
        recv = method_node.child_by_field_name("receiver")
        if recv is None:
            return "Receiver"
        text = _node_text(src_bytes, recv).strip("() ")
        parts = text.split()
        raw_type = parts[-1] if parts else "Receiver"
        raw_type = raw_type.lstrip("*").split("[", 1)[0]
        return _sanitize_symbol(raw_type)
    # %% [func:_extract_go_cells._receiver_type:end]

    i = 0
    while i < len(children):
        node = children[i]
        if node.type == "import_declaration":
            imp_start = node.start_point[0] + 1
            imp_end = node.end_point[0] + 1
            j = i + 1
            while j < len(children) and children[j].type == "import_declaration":
                imp_end = children[j].end_point[0] + 1
                j += 1
            cells.append(("imports", imp_start, imp_end))
            i = j
            continue

        start_line = node.start_point[0] + 1
        end_line = node.end_point[0] + 1

        if node.type == "function_declaration":
            name_node = _child_by_field_or_type(node, "name", ("identifier",))
            name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "anonymous"
            cells.append((f"func:{name}", start_line, end_line))
        elif node.type == "method_declaration":
            name_node = _child_by_field_or_type(node, "name", ("field_identifier", "identifier"))
            m_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "anonymous"
            recv = _receiver_type(node)
            cells.append((f"method:{recv}.{m_name}", start_line, end_line))
        elif node.type == "type_declaration":
            specs = [ch for ch in node.named_children if ch.type in ("type_spec", "type_alias")]
            if len(specs) == 1:
                sp = specs[0]
                name_node = _child_by_field_or_type(sp, "name", ("type_identifier",))
                t_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousType"
                val = sp.child_by_field_name("type")
                kind = "type"
                if val is not None and val.type == "struct_type":
                    kind = "struct"
                elif val is not None and val.type == "interface_type":
                    kind = "interface"
                cells.append((f"{kind}:{t_name}", start_line, end_line))
            elif specs:
                for sp in specs:
                    name_node = _child_by_field_or_type(sp, "name", ("type_identifier",))
                    t_name = _sanitize_symbol(_node_text(src_bytes, name_node)) if name_node else "AnonymousType"
                    cells.append((f"type:{t_name}", sp.start_point[0] + 1, sp.end_point[0] + 1))
        i += 1

    return cells
# %% [func:_extract_go_cells:end]


# %% [module:init:3:start]
_TS_EXTRACTORS: Dict[str, Callable] = {
    "typescript": _extract_js_ts_cells,
    "tsx": _extract_js_ts_cells,
    "javascript": _extract_js_ts_cells,
    "java": _extract_java_cells,
    "rust": _extract_rust_cells,
    "go": _extract_go_cells,
}
# %% [module:init:3:end]


# %% [func:plan_treesitter_insertions:start]
def plan_treesitter_insertions(lines: List[str], suffix: str) -> List[Tuple[int, str]]:
    """Compute `(1-based lineno, marker_line)` paired insertions for a tree-sitter language."""
    spec = get_language_spec(suffix)
    if spec is None or not spec.ts_module:
        return []
    extractor = _TS_EXTRACTORS.get(spec.name)
    if extractor is None:
        return []

    source = "".join(lines)
    src_bytes = source.encode("utf-8")
    parser = _get_treesitter_parser(spec)
    tree = parser.parse(src_bytes)
    loc = _first_error_location(tree.root_node)
    if loc is not None:
        raise SyntaxError(f"{spec.name} parse error (line {loc[0]}, col {loc[1]}: {loc[2]})")

    raw_cells = extractor(tree.root_node, src_bytes)
    seen_counts: Dict[str, int] = {}
    insertions: List[Tuple[int, str]] = []

    for base_id, start_line, end_line in raw_cells:
        count = seen_counts.get(base_id, 0) + 1
        seen_counts[base_id] = count
        cell_id = base_id if count == 1 else f"{base_id}:{count}"
        indent = ""
        if 1 <= start_line <= len(lines):
            raw_line = lines[start_line - 1]
            indent = raw_line[: len(raw_line) - len(raw_line.lstrip(" \t"))]
        insertions.append((start_line, spec.format_marker(f"{cell_id}:start", indent=indent)))
        insertions.append((end_line + 1, spec.format_marker(f"{cell_id}:end", indent=indent)))

    return insertions
# %% [func:plan_treesitter_insertions:end]


# %% [func:detect_workspace_languages:start]
def detect_workspace_languages(root: Path, max_files: int = 2000) -> List[str]:
    """Return sorted language names detected under `root` (skipping common vendor dirs)."""
    skip_dirs = frozenset({
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "dist",
        "build",
        "target",
        "__pycache__",
        ".cellsmith",
        ".agents",
    })
    found: set[str] = set()
    scanned = 0
    for path in root.rglob("*"):
        if scanned >= max_files:
            break
        if path.is_dir():
            continue
        if any(part in skip_dirs for part in path.relative_to(root).parts[:-1]):
            continue
        scanned += 1
        spec = get_language_spec(path)
        if spec is not None:
            found.add(spec.name)
    return sorted(found)
# %% [func:detect_workspace_languages:end]
