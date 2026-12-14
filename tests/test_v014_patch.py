"""Phase 2: class-member CELL_CREATE anchors, patch schema guards, and FILE_MOVE syntax."""

from pathlib import Path

from cellsmith.annotator import annotate_file
from cellsmith.mcp.server import CellSmithMCPServer, load_mcp_config
from cellsmith.patcher import apply_revisions

_CHANGELOG = [{"change_type": "new_feature", "summary": "Phase 2 patch contract check."}]


def _patch_schema() -> dict:
    cfg = load_mcp_config()
    tool = next(item for item in cfg["tools"] if item["name"] == "cellsmith_patch")
    return tool["inputSchema"]


def test_patch_schema_orders_keys_and_rejects_empty_or_dirty_anchors():
    schema = _patch_schema()
    names = list(schema["properties"])
    assert names.index("patch_name") < names.index("changelog") < names.index("revisions")
    assert schema["properties"]["revisions"]["minItems"] == 1
    assert schema["required"] == ["changelog", "revisions"]

    rev_props = schema["properties"]["revisions"]["items"]["properties"]
    rev_names = list(rev_props)
    assert rev_names.index("code_content") < rev_names.index("append_after")
    assert rev_props["append_after"]["pattern"] == r"^[^\s,]+$"


def test_server_rejects_empty_revisions_and_polluted_append_after(tmp_path: Path):
    app = tmp_path / "app.py"
    app.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    annotate_file(app, force=True)
    baseline = app.read_text(encoding="utf-8")
    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False)

    empty = server.call_tool(
        "cellsmith_patch",
        {"revisions": [], "changelog": _CHANGELOG},
    )
    assert empty.startswith("STATUS: 400 REJECTED"), empty
    assert app.read_text(encoding="utf-8") == baseline

    for dirty in ("imports:end, func:greet:end", "imports end", "func:greet:end "):
        rejected = server.call_tool(
            "cellsmith_patch",
            {
                "revisions": [
                    {
                        "filename": "app.py",
                        "revision_type": "CELL_CREATE",
                        "append_after": dirty,
                        "code_content": "VALUE = 1\n",
                    }
                ],
                "changelog": _CHANGELOG,
            },
        )
        assert rejected.startswith("STATUS: 400 REJECTED"), rejected
        assert "append_after" in rejected
        assert app.read_text(encoding="utf-8") == baseline


def test_cell_create_inserts_method_inside_class_using_bare_append_after(tmp_path: Path):
    path = tmp_path / "Store.ts"
    path.write_text(
        "export class Store {\n"
        "  get(id: string) {\n"
        "    return id;\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    annotate_file(path, force=True)
    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False)
    result = server.call_tool(
        "cellsmith_patch",
        {
            "patch_name": "add-set.json",
            "revisions": [
                {
                    "filename": "Store.ts",
                    "revision_type": "CELL_CREATE",
                    "append_after": "method:Store.get",
                    "code_content": "  set(id: string, value: string) {\n    return value;\n  }\n",
                }
            ],
            "changelog": [{"change_type": "new_feature", "summary": "Store.set writes a value."}],
        },
    )
    assert result.startswith("STATUS: 200 OK"), result
    text = path.read_text(encoding="utf-8")
    assert text.index("get(id: string)") < text.index("set(id: string, value: string)")
    assert text.index("set(id: string, value: string)") < text.rindex("\n}")
    assert "// %% [method:Store.set:start]" in text
    assert text.index("// %% [method:Store.set:end]") < text.index("// %% [class:Store:end]")

    missing = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [
                {
                    "filename": "Store.ts",
                    "revision_type": "CELL_CREATE",
                    "append_after": "method:Store.missing",
                    "code_content": "  extra() { return 1; }\n",
                }
            ],
            "changelog": [{"change_type": "bug_fix", "summary": "Missing anchor must not write."}],
        },
    )
    assert "not found" in missing
    assert "extra()" not in path.read_text(encoding="utf-8")


def test_file_move_rejects_invalid_tsx_and_leaves_the_tree_clean(tmp_path: Path):
    source = tmp_path / "draft.txt"
    source.write_text("export const Banner = (\n  <button>Branch & Send</button>\n", encoding="utf-8")
    dest = tmp_path / "nested" / "Banner.tsx"
    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False)
    rejected = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [
                {
                    "filename": "draft.txt",
                    "revision_type": "FILE_MOVE",
                    "new_filename": "nested/Banner.tsx",
                }
            ],
            "changelog": [{"change_type": "bug_fix", "summary": "Invalid TSX staging move is refused."}],
        },
    )
    assert "syntax check" in rejected
    assert source.is_file()
    assert not dest.exists()
    assert not (tmp_path / "nested").exists()

    source.write_text(
        "export function Banner() {\n  return <button>Branch & Send</button>;\n}\n",
        encoding="utf-8",
    )
    accepted = server.call_tool(
        "cellsmith_patch",
        {
            "revisions": [
                {
                    "filename": "draft.txt",
                    "revision_type": "FILE_MOVE",
                    "new_filename": "nested/Banner.tsx",
                }
            ],
            "changelog": [{"change_type": "refactor", "summary": "Draft banner is a TSX module."}],
        },
    )
    assert accepted.startswith("STATUS: 200 OK"), accepted
    assert not source.exists()
    assert "Branch & Send" in dest.read_text(encoding="utf-8")


def test_cli_preflight_rejects_comma_append_after_without_writing(tmp_path: Path):
    app = tmp_path / "app.py"
    app.write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    annotate_file(app, force=True)
    baseline = app.read_text(encoding="utf-8")
    try:
        apply_revisions(
            {
                "revisions": [
                    {
                        "filename": "app.py",
                        "revision_type": "CELL_CREATE",
                        "append_after": "func:greet, func:other",
                        "code_content": "VALUE = 1\n",
                    }
                ],
                "changelog": _CHANGELOG,
            },
            tmp_path,
            auto_smoke_help=False,
        )
    except ValueError as err:
        assert "append_after" in str(err)
    else:
        raise AssertionError("comma-separated append_after was accepted")
    assert app.read_text(encoding="utf-8") == baseline
