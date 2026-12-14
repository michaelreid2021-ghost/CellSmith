"""Phase 1: zero-gap annotator, TS/JS const cells, and TSX bare-ampersand validation."""

from pathlib import Path

import pytest

from cellsmith.annotator import annotate_file, nonblank_coverage, paired_cell_spans, plan_insertions
from cellsmith.languages import LANGUAGE_SPECS, validate_syntax_for_language

CLIENT_TS = """\
import { request } from "./http";

export function jsonInit(body: string) {
  return JSON.parse(body);
}

const timeout = 30;
const retries = 3;

export const api = {
  list: () => request("/list"),
  get: (id: string) => request("/get/" + id),
  save: (id: string, body: string) => request("/save/" + id, body),
  remove: (id: string) => request("/remove/" + id),
};
"""

SHORT_CONSTS = """\
const a = 1;
const b = 2;
const c = 3;
"""

HEADERLESS_PY = """\
def hello():
    return 1
"""

INTERSTITIAL_PY = """\
def alpha():
    return 1

VALUE = 2

def beta():
    return VALUE
"""

CONST_BETWEEN = """\
export function before() {
  return 1;
}

const a = 1;
const b = 2;

export function after() {
  return 2;
}
"""

CLASS_TS = """\
export class Store {
  get(id: string) {
    return id;
  }
}
"""

AMP_TSX = """\
export function Banner() {
  return <button>Branch & Send</button>;
}
"""

BROKEN_JSX = """\
export function Banner() {
  return <button>Branch & Send</button;
}
"""

BROKEN_TS = """\
export function Banner( {
  return 1
}
"""


def _ids(source: str, suffix: str) -> list[str]:
    lines = source.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    return [span.cell_id for span in paired_cell_spans(plan_insertions(lines, suffix))]


def _assert_full(source: str, suffix: str) -> None:
    lines = source.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    total, covered = nonblank_coverage(lines, suffix)
    assert total > 0
    assert covered == total, f"{suffix} covered {covered} of {total} non-blank lines"


def test_client_ts_indexes_trailing_const_and_covers_every_line():
    _assert_full(CLIENT_TS, ".ts")
    ids = _ids(CLIENT_TS, ".ts")
    assert "func:jsonInit" in ids
    assert "const:api" in ids
    assert "const:timeout" not in ids
    assert "const:retries" not in ids
    # The two short consts sit between functions and the api object: one gap.
    assert "gap:1" in ids
    assert ids.count("header") == 0 or "imports" in ids


def test_short_consts_collapse_into_one_header():
    _assert_full(SHORT_CONSTS, ".ts")
    assert _ids(SHORT_CONSTS, ".ts") == ["header"]


def test_short_consts_between_functions_collapse_into_one_gap():
    _assert_full(CONST_BETWEEN, ".ts")
    ids = _ids(CONST_BETWEEN, ".ts")
    assert "func:before" in ids
    assert "func:after" in ids
    assert "const:a" not in ids
    assert ids.count("gap:1") == 1
    assert "gap:2" not in ids


def test_headerless_python_and_interstitial_statements_are_fully_covered():
    _assert_full(HEADERLESS_PY, ".py")
    assert _ids(HEADERLESS_PY, ".py") == ["func:hello"]
    _assert_full(INTERSTITIAL_PY, ".py")
    ids = _ids(INTERSTITIAL_PY, ".py")
    assert "func:alpha" in ids
    assert "module:init" in ids
    assert "func:beta" in ids
    assert "gap:1" not in ids


def test_arrow_function_const_is_promoted_to_func():
    source = "export const Foo = (x: number): number => {\n  return x + 1;\n};\n"
    _assert_full(source, ".ts")
    ids = _ids(source, ".ts")
    assert "func:Foo" in ids
    assert "const:Foo" not in ids


def test_multiline_class_end_marker_follows_the_method(tmp_path: Path):
    path = tmp_path / "Store.ts"
    path.write_text(CLASS_TS, encoding="utf-8")
    annotate_file(path, force=True)
    text = path.read_text(encoding="utf-8")
    method_end = text.index("// %% [method:Store.get:end]")
    class_brace = text.index("\n}")
    class_end = text.index("// %% [class:Store:end]")
    assert method_end < class_brace < class_end


def test_tsx_multiple_bare_ampersands_pass_validation_without_editing_the_file(tmp_path: Path):
    samples = {
        "many.tsx": "export const X = () => <div>Branch & Send & More</div>;\n",
        "siblings.tsx": "export const X = () => (<div>A & B</div>);\nexport const Y = () => <span>C & D & E</span>;\n",
        "nested.tsx": (
            "export function Banner() {\n"
            "  return (\n"
            "    <div>\n"
            "      Branch & Send\n"
            "      <span>C & D</span>\n"
            "      E & F\n"
            "    </div>\n"
            "  );\n"
            "}\n"
        ),
        "expr.tsx": "export const X = () => <div>{a & b} and {c && d}</div>;\n",
        "bitwise.ts": "export const mask = (a: number, b: number) => a & b;\n",
        "Banner.jsx": "export function Badge() {\n  return <button>Branch & Send & More</button>;\n}\n",
    }
    for name, source in samples.items():
        path = tmp_path / name
        path.write_text(source, encoding="utf-8")
        before = path.read_bytes()
        assert validate_syntax_for_language(path, source) is None, name
        assert path.read_bytes() == before
        assert source == path.read_text(encoding="utf-8")

    broken_tag = tmp_path / "open.tsx"
    broken_src = "export function Banner() {\n  return <button>Branch & Send & More</button;\n}\n"
    broken_tag.write_text(broken_src, encoding="utf-8")
    assert validate_syntax_for_language(broken_tag, broken_src) is not None
    assert broken_tag.read_text(encoding="utf-8") == broken_src

    broken_ts = tmp_path / "bad.ts"
    bad = "export function Banner( {\n  return 1\n}\n"
    broken_ts.write_text(bad, encoding="utf-8")
    assert validate_syntax_for_language(broken_ts, bad) is not None


def test_tsx_bare_ampersand_passes_and_broken_jsx_fails(tmp_path: Path):
    ok = tmp_path / "Banner.tsx"
    ok.write_text(AMP_TSX, encoding="utf-8")
    assert validate_syntax_for_language(ok, AMP_TSX) is None
    annotate_file(ok, force=True)
    annotated = ok.read_text(encoding="utf-8")
    assert "Branch & Send" in annotated
    assert "// %% [func:Banner:start]" in annotated

    broken = tmp_path / "Broken.tsx"
    broken.write_text(BROKEN_JSX, encoding="utf-8")
    assert validate_syntax_for_language(broken, BROKEN_JSX) is not None

    syntax = tmp_path / "Bad.ts"
    syntax.write_text(BROKEN_TS, encoding="utf-8")
    assert validate_syntax_for_language(syntax, BROKEN_TS) is not None


def test_jsx_bare_ampersand_passes(tmp_path: Path):
    path = tmp_path / "Banner.jsx"
    source = "export function Banner() {\n  return <button>Branch & Send</button>;\n}\n"
    path.write_text(source, encoding="utf-8")
    assert validate_syntax_for_language(path, source) is None


_FIXTURES = {
    ".py": "def main():\n    return 1\n",
    ".yaml": "search_engines:\n  - google.com\nredirect_limit: 10\n",
    ".yml": "# routing table\nhost: example.com\nport: 443\n",
    ".ts": CLIENT_TS,
    ".mts": "export const build = {\n  target: 'es2022',\n  minify: false,\n  sourcemap: true,\n};\n",
    ".cts": "export function id(x: string) {\n  return x;\n}\n",
    ".tsx": "import React from 'react';\n\nexport const App = () => {\n  return <button>Branch & Send</button>;\n};\n",
    ".js": "export function sum(a, b) {\n  return a + b;\n}\n",
    ".jsx": "export function Badge({ label }) {\n  return <button>Branch & Send</button>;\n}\n",
    ".mjs": "const ready = true;\nexport function main() {\n  return ready;\n}\n",
    ".cjs": "function main() {\n  return 1;\n}\nmodule.exports = { main };\n",
    ".java": "package demo;\n\nimport java.util.List;\n\npublic class Main {\n  public static void main(String[] args) {}\n}\n",
    ".rs": "use std::fmt;\n\n/// crate greeting\npub fn hello() -> &'static str {\n    \"hi\"\n}\n",
    ".go": "package main\n\nimport \"fmt\"\n\nfunc main() {\n\tfmt.Println(\"hi\")\n}\n",
}


def test_every_supported_extension_has_a_fixture():
    supported = {ext for spec in LANGUAGE_SPECS for ext in spec.extensions}
    assert supported == set(_FIXTURES)


@pytest.mark.parametrize("suffix", sorted(_FIXTURES))
def test_zero_unclaimed_lines_for_every_supported_language(suffix: str):
    _assert_full(_FIXTURES[suffix], suffix)


def test_repo_python_fixtures_have_no_unclaimed_lines():
    root = Path(__file__).resolve().parent
    for path in [root / "hello_world.py", root / "greeter_pkg" / "engine.py", root / "greeter_pkg" / "__init__.py"]:
        raw = path.read_text(encoding="utf-8")
        from cellsmith.files import strip_lines

        lines = strip_lines(raw.splitlines(keepends=True), strip_prompt=True, strip_markers=True)
        total, covered = nonblank_coverage(lines, path.suffix.lower())
        assert covered == total, path.name
