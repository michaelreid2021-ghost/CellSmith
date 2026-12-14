# filepath: tests/test_polyglot_and_mcp.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Regression suite for LanguageSpec polyglot support, cellsmith_test, cellsmith_batch, and fail-closed patching."""
# %% [module:init:end]

# %% [imports:start]
import json
import sys
import warnings
from pathlib import Path

import pytest

from cellsmith.annotator import annotate_file
from cellsmith.files import build_ignore_spec, strip_file
from cellsmith.languages import detect_workspace_languages, validate_syntax_for_language
from cellsmith.mcp.server import CellSmithMCPServer
from cellsmith.patcher import apply_revisions
# %% [imports:end]


# %% [func:test_build_ignore_spec_no_deprecation_warnings:start]
def test_build_ignore_spec_no_deprecation_warnings():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        spec = build_ignore_spec(["*.pyc\n", "node_modules/\n"])
    assert spec is not None
    assert spec.match_file("demo.pyc")
    assert spec.match_file("node_modules/pkg/index.js")
    dep_warnings = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert not dep_warnings
# %% [func:test_build_ignore_spec_no_deprecation_warnings:end]


# %% [func:test_tsx_annotate_survey_graph_and_patch_roundtrip:start]
def test_tsx_annotate_survey_graph_and_patch_roundtrip(tmp_path: Path):
    fe = tmp_path / "frontend"
    src = fe / "src"
    src.mkdir(parents=True)
    (fe / "package.json").write_text(
        json.dumps({"name": "demo-ui", "devDependencies": {"vitest": "^2.0.0", "typescript": "^5.0.0"}}),
        encoding="utf-8",
    )
    (fe / "tsconfig.json").write_text("{}", encoding="utf-8")

    app_tsx = src / "App.tsx"
    app_tsx.write_text(
        "\n".join([
            "// @ts-expect-error keep-user-comment",
            "import React from 'react';",
            "import { Badge } from './Badge';",
            "",
            "export interface AppProps {",
            "  title: string;",
            "}",
            "",
            "export const App = ({ title }: AppProps) => {",
            "  const onClick = () => console.log(title);",
            "  return <Badge label={title} onClick={onClick} />;",
            "};",
        ]) + "\n",
        encoding="utf-8",
    )
    badge_tsx = src / "Badge.tsx"
    badge_tsx.write_text(
        "\n".join([
            "export interface BadgeProps {",
            "  label: string;",
            "  onClick: () => void;",
            "}",
            "",
            "export function Badge({ label, onClick }: BadgeProps) {",
            "  return <button onClick={onClick}>{label}</button>;",
            "}",
        ]) + "\n",
        encoding="utf-8",
    )

    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False)
    ann = server.call_tool("cellsmith_annotate", {"target": "."})
    assert ann.startswith("STATUS: 200 OK"), ann

    annotated_text = app_tsx.read_text(encoding="utf-8")
    assert annotated_text.startswith("// filepath:")
    assert "// %% [ai_schema:pointer]" in annotated_text
    assert "// @ts-expect-error keep-user-comment" in annotated_text
    assert "// %% [imports:start]" in annotated_text
    assert "// %% [interface:AppProps:start]" in annotated_text
    assert "// %% [func:App:start]\nexport const App" in annotated_text
    assert "func:onClick" not in annotated_text

    start_cells = server.call_tool("cellsmith_survey", {"mode": "start_cells"})
    assert "frontend/src/App.tsx:func:App" in start_cells
    assert "frontend/src/App.tsx:func:App:start" not in start_cells

    toc = server.call_tool("cellsmith_survey", {"mode": "cell_list", "filename": "frontend/src/App.tsx"})
    assert "[tsx]" in toc
    assert "interface:AppProps" in toc
    assert "func:App" in toc

    sliced = server.call_tool(
        "cellsmith_read",
        {"entry": "frontend/src/App.tsx:func:App:start", "trace_depth": 1},
    )
    assert "export const App" in sliced
    assert "export function Badge" in sliced

    patched = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [
                {
                    "filename": "frontend/src/App.tsx",
                    "revision_type": "CELL_PATCH",
                    "cell_id": "func:App:start",
                    "code_content": "\n".join([
                        "# %% [func:App:start]",
                        "export const App = ({ title }: AppProps) => {",
                        "  const onClick = () => console.log('clicked', title);",
                        "  return <Badge label={title} onClick={onClick} />;",
                        "};",
                        "# %% [func:App:end]",
                    ]),
                }
            ],
            "changelog": [
                {"change_type": "refactor", "summary": "Updated click handler log message in App.tsx."}
            ],
        },
    )
    assert patched.startswith("STATUS: 200 OK"), patched
    updated_text = app_tsx.read_text(encoding="utf-8")
    assert "'clicked'" in updated_text
    assert "# %% [" not in updated_text
    assert "// %% [func:App:start]" in updated_text

    broken = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [
                {
                    "filename": "frontend/src/App.tsx",
                    "revision_type": "CELL_PATCH",
                    "cell_id": "func:App:start",
                    "code_content": "export const App = ( => {{{;",
                }
            ],
            "changelog": [
                {"change_type": "bug_fix", "summary": "Attempted invalid TSX edit."}
            ],
        },
    )
    assert broken.startswith("STATUS: 207 PARTIAL"), broken
    assert app_tsx.read_text(encoding="utf-8") == updated_text

    strip_file(app_tsx, strip_prompt=True, strip_markers=True)
    stripped_text = app_tsx.read_text(encoding="utf-8")
    assert "// %% [" not in stripped_text
    assert "// @ts-expect-error keep-user-comment" in stripped_text
# %% [func:test_tsx_annotate_survey_graph_and_patch_roundtrip:end]


# %% [func:test_polyglot_languages_ts_js_java_rust_go:start]
def test_polyglot_languages_ts_js_java_rust_go(tmp_path: Path):
    samples = {
        "mod.ts": (
            "type Id = string;\nexport class Store {\n  get(id: Id) { return id; }\n}\n",
            ("// %% [type:Id:start]", "// %% [class:Store:start]", "// %% [method:Store.get:start]"),
        ),
        "util.js": (
            "export function sum(a, b) { return a + b; }\n",
            ("// %% [func:sum:start]",),
        ),
        "Main.java": (
            "import java.util.List;\npublic class Main {\n  public static void main(String[] args) {}\n}\n",
            ("// %% [imports:start]", "// %% [class:Main:start]", "// %% [method:Main.main:start]"),
        ),
        "lib.rs": (
            "use std::fmt;\npub struct Item { pub id: u32 }\nimpl Item {\n  pub fn id(&self) -> u32 { self.id }\n}\n",
            ("// %% [imports:start]", "// %% [struct:Item:start]", "// %% [impl:Item:start]", "// %% [method:Item.id:start]"),
        ),
        "main.go": (
            "package main\nimport \"fmt\"\ntype Greeter struct{}\nfunc (g *Greeter) Say() { fmt.Println(\"hi\") }\nfunc main() {}\n",
            ("// %% [imports:start]", "// %% [struct:Greeter:start]", "// %% [method:Greeter.Say:start]", "// %% [func:main:start]"),
        ),
    }
    for filename, (source, expected_markers) in samples.items():
        fp = tmp_path / filename
        fp.write_text(source, encoding="utf-8")
        assert validate_syntax_for_language(fp, source) is None
        annotate_file(fp, force=True)
        text = fp.read_text(encoding="utf-8")
        for marker in expected_markers:
            assert marker in text, f"{marker} missing in {filename}"

    detected = set(detect_workspace_languages(tmp_path))
    assert {"typescript", "javascript", "java", "rust", "go"}.issubset(detected)
# %% [func:test_polyglot_languages_ts_js_java_rust_go:end]


# %% [func:test_fail_closed_missing_or_empty_code_content:start]
def test_fail_closed_missing_or_empty_code_content(tmp_path: Path):
    app = tmp_path / "app.py"
    app.write_text("import os\n\ndef greet():\n    return 'hi'\n", encoding="utf-8")
    annotate_file(app, force=True)
    baseline = app.read_text(encoding="utf-8")

    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False)
    changelog = [{"change_type": "bug_fix", "summary": "Test validation gate."}]

    missing_create = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [{"filename": "app.py", "revision_type": "CELL_CREATE", "append_after": "imports"}],
            "changelog": changelog,
        },
    )
    assert missing_create.startswith("STATUS: 400 REJECTED"), missing_create
    assert "code_content" in missing_create
    assert app.read_text(encoding="utf-8") == baseline

    empty_patch = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [{"filename": "app.py", "revision_type": "CELL_PATCH", "cell_id": "func:greet", "code_content": "   "}],
            "changelog": changelog,
        },
    )
    assert empty_patch.startswith("STATUS: 400 REJECTED"), empty_patch
    assert app.read_text(encoding="utf-8") == baseline

    marker_only = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [
                {
                    "filename": "app.py",
                    "revision_type": "CELL_PATCH",
                    "cell_id": "func:greet:start",
                    "code_content": "# %% [func:greet:start]\n# %% [func:greet:end]\n",
                }
            ],
            "changelog": changelog,
        },
    )
    assert marker_only.startswith("STATUS: 400 REJECTED"), marker_only
    assert app.read_text(encoding="utf-8") == baseline

    alias_key = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [{"filename": "new_mod.py", "revision_type": "FILE_CREATE", "content": "x = 1\n"}],
            "changelog": changelog,
        },
    )
    assert alias_key.startswith("STATUS: 400 REJECTED"), alias_key
    assert "content" in alias_key
    assert not (tmp_path / "new_mod.py").exists()

    empty_init = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [{"filename": "pkg/__init__.py", "revision_type": "FILE_CREATE", "code_content": ""}],
            "changelog": changelog,
        },
    )
    assert empty_init.startswith("STATUS: 200 OK"), empty_init
    assert (tmp_path / "pkg" / "__init__.py").is_file()

    with pytest.raises(ValueError, match="code_content"):
        apply_revisions(
            {
                "revisions": [{"filename": "app.py", "revision_type": "CELL_PATCH", "cell_id": "func:greet"}],
                "changelog": changelog,
            },
            tmp_path,
            auto_smoke_help=False,
        )
    assert app.read_text(encoding="utf-8") == baseline
# %% [func:test_fail_closed_missing_or_empty_code_content:end]


# %% [func:test_inferred_append_after_and_rollback_hint:start]
def test_inferred_append_after_and_rollback_hint(tmp_path: Path):
    mod = tmp_path / "mod.py"
    mod.write_text(
        "import os\n\ndef helper():\n    return 1\n\ndef helper_extra():\n    return 2\n",
        encoding="utf-8",
    )
    annotate_file(mod, force=True)
    baseline = mod.read_text(encoding="utf-8")
    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False)

    ambiguous = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [
                {
                    "filename": "mod.py",
                    "revision_type": "CELL_CREATE",
                    "append_after": "help",
                    "code_content": "VALUE = 1\n",
                }
            ],
            "changelog": [{"change_type": "new_feature", "summary": "Ambiguous anchor test."}],
        },
    )
    assert ambiguous.startswith("STATUS: 409 AMBIGUOUS"), ambiguous
    assert mod.read_text(encoding="utf-8") == baseline

    inferred = server.call_tool(
        "cellsmith_patch",
        {
            "patch_name": "inferred-test.json",
            "revisions": [
                {
                    "filename": "mod.py",
                    "revision_type": "CELL_CREATE",
                    "append_after": "imports",
                    "code_content": "VALUE = 42\n",
                }
            ],
            "changelog": [{"change_type": "new_feature", "summary": "Inserted VALUE after imports."}],
        },
    )
    assert inferred.startswith("STATUS: 200 OK"), inferred
    assert "after [imports:end]" in inferred
    assert "inferred from append_after='imports'" in inferred
    assert "cellsmith_rollback(patch_name='inferred-test.json', targets=['mod.py'])" in inferred
    patched_text = mod.read_text(encoding="utf-8")
    assert patched_text.index("imports:end") < patched_text.index("VALUE = 42") < patched_text.index("func:helper:start")

    reverted = server.call_tool(
        "cellsmith_rollback",
        {"patch_name": "inferred-test.json", "targets": ["mod.py"]},
    )
    assert reverted.startswith("STATUS: 200 OK"), reverted
    assert "VALUE = 42" not in mod.read_text(encoding="utf-8")

    suffix_match = server.call_tool(
        "cellsmith_patch",
        {
            "patch_name": "suffix-test.json",
            "revisions": [
                {
                    "filename": "mod.py",
                    "revision_type": "CELL_CREATE",
                    "append_after": "helper",
                    "code_content": "def after_helper():\n    return 3\n",
                }
            ],
            "changelog": [{"change_type": "new_feature", "summary": "Inserted after_helper via suffix match."}],
        },
    )
    assert suffix_match.startswith("STATUS: 200 OK"), suffix_match
    assert "after [func:helper:end]" in suffix_match
# %% [func:test_inferred_append_after_and_rollback_hint:end]


# %% [func:test_cellsmith_test_confinement_and_deprecation:start]
def test_cellsmith_test_confinement_and_deprecation(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'sample'\n", encoding="utf-8")
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_sample.py").write_text(
        "def test_pass():\n    assert 2 + 2 == 4\n\ndef test_fail():\n    assert 1 == 2\n",
        encoding="utf-8",
    )

    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False, test_python=Path(sys.executable))
    tool_names = [t["name"] for t in server.list_tools()]
    assert "cellsmith_test" in tool_names
    assert "cellsmith_pytest" not in tool_names
    assert server.call_tool("cellsmith_pytest", {}).startswith("STATUS: 404 NOT FOUND")

    status = json.loads(server.call_tool("cellsmith_status", {}))
    assert status["allow_test"] is True
    assert "python" in status["detected_languages"]
    assert "pytest" in status["detected_runners"].get(".", [])

    ok = server.call_tool("cellsmith_test", {"cmdline": "pytest tests/test_sample.py -k test_pass -q"})
    assert ok.startswith("STATUS: 200 OK — pytest passed (exit 0)."), ok

    fail = server.call_tool("cellsmith_test", {"cmdline": "tests/test_sample.py -k test_fail -q"})
    assert fail.startswith("STATUS: 200 FAILED — pytest failed (exit 1)."), fail

    for bad_args in (
        {"cmdline": "../outside.py"},
        {"cmdline": "-c ../pytest.ini tests/"},
        {"cmdline": "-o cache_dir=../escape_cache tests/"},
        {"subdir": "../outside"},
    ):
        rejected = server.call_tool("cellsmith_test", bad_args)
        assert rejected.startswith("STATUS: 400 REJECTED"), (bad_args, rejected)

    disabled = CellSmithMCPServer(tmp_path, allow_test=False, auto_smoke_help=False)
    disabled_names = [t["name"] for t in disabled.list_tools()]
    assert "cellsmith_test" not in disabled_names
    batch_tool = next(t for t in disabled.list_tools() if t["name"] == "cellsmith_batch")
    batch_ops = batch_tool["inputSchema"]["properties"]["ops"]["items"]["properties"]["op"]["enum"]
    assert "test" not in batch_ops
    assert disabled.call_tool("cellsmith_test", {}).startswith("STATUS: 403 FORBIDDEN")
# %% [func:test_cellsmith_test_confinement_and_deprecation:end]


# %% [func:test_cellsmith_batch_read_fusion_and_short_circuit:start]
def test_cellsmith_batch_read_fusion_and_short_circuit(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo-batch-pkg'\n", encoding="utf-8")
    svc = tmp_path / "service.py"
    svc.write_text(
        "\n".join([
            "def alpha():",
            "    return beta()",
            "",
            "def beta():",
            "    return 1",
            "",
            "def gamma():",
            "    return 2",
        ]) + "\n",
        encoding="utf-8",
    )
    annotate_file(svc, force=True)

    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_svc.py").write_text(
        "\n".join([
            "import service",
            "",
            "def test_pass():",
            "    assert service.alpha() == 1",
            "",
            "def test_fail():",
            "    assert service.alpha() == 999",
        ]) + "\n",
        encoding="utf-8",
    )

    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False, test_python=Path(sys.executable))
    fused = server.call_tool(
        "cellsmith_batch",
        {
            "ops": [
                {"op": "read", "args": {"entry": "service.py:func:alpha:start", "include_files": ["pyproject.toml"]}},
                {"op": "read", "args": {"entry": "service.py:func:beta:start", "include_files": ["pyproject.toml"]}},
                {"op": "read", "args": {"entry": "service.py:func:gamma:start"}},
            ]
        },
    )
    assert fused.startswith("STATUS: 200 OK — Batch completed (3/3 ops)."), fused
    assert "--- [1,2" in fused
    assert "def alpha" in fused and "def beta" in fused and "def gamma" in fused
    assert fused.count("demo-batch-pkg") == 1

    repro = server.call_tool(
        "cellsmith_batch",
        {
            "ops": [
                {
                    "op": "patch",
                    "args": {
                        "telemetry": True,
                        "revisions": [
                            {
                                "filename": "service.py",
                                "revision_type": "CELL_PATCH",
                                "cell_id": "func:beta:start",
                                "code_content": "def beta():\n    return 2\n",
                            }
                        ],
                        "changelog": [{"change_type": "refactor", "summary": "Return 2 from beta for telemetry repro."}],
                    },
                },
                {"op": "test", "args": {"cmdline": "tests/test_svc.py -k test_fail -q"}},
                {"op": "test", "args": {"cmdline": "tests/test_svc.py -q"}},
                {"op": "telemetry", "args": {"action": "read_logs"}},
                {"op": "telemetry", "args": {"action": "finalize"}},
            ]
        },
    )
    assert repro.startswith("STATUS: 200 FAILED — Batch stopped after test failure (4/5 ops)."), repro
    assert "--- [3] test ---\nSKIPPED (prior step failed)" in repro
    assert "--- [4] telemetry ---" in repro
    assert "--- [5] telemetry ---\nSTATUS: 200 OK — Removed" in repro
    assert "@focal_trace" not in svc.read_text(encoding="utf-8")

    nested = server.call_tool("cellsmith_batch", {"ops": [{"op": "batch", "args": {}}]}) 
    assert nested.startswith("STATUS: 400 REJECTED"), nested
# %% [func:test_cellsmith_batch_read_fusion_and_short_circuit:end]
