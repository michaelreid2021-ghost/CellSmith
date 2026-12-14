"""Phase 3: bare cell_list rows and the local cellsmith_bug_report inbox."""

import json
from pathlib import Path

from cellsmith import __version__
from cellsmith.mcp.server import CellSmithMCPServer
from cellsmith.survey import cell_list_report, format_cell_list

_REPORT = {
    "category": "unclaimed_code",
    "file_extension": ".ts",
    "affected_tool": "cellsmith_read",
    "symptom": "68 non-blank lines after func:jsonInit were omitted from cell_list.",
    "syntactic_shape": "Trailing export-const object literal of about 70 lines containing arrow-function methods.",
    "workaround_used": "none",
}


def test_cell_list_clean_snapshot_uses_bare_ids(tmp_path: Path):
    source = "# note\nimport os\n\ndef hello():\n    return 1\n\n# tail\n"
    (tmp_path / "mod.py").write_text(source, encoding="utf-8")
    report = cell_list_report(tmp_path, "mod.py")
    rows = [
        line for line in report.splitlines()
        if line and not line.startswith("#") and not line.startswith("unclaimed:")
    ]
    assert rows == [
        "header      L1-1",
        "imports     L2-2",
        "func:hello  L4-5",
        "footer      L6-7",
    ]
    assert ":start" not in "\n".join(rows)
    assert ":end" not in "\n".join(rows)
    assert "[unclosed]" not in report
    assert "unclaimed:" not in report
    assert "# best entry:  mod.py:func:hello\n" in report
    assert "func:hello:start" not in report
    assert '--entry "mod.py:func:hello"' in report


def test_read_accepts_bare_cell_ids(tmp_path: Path):
    from cellsmith.annotator import annotate_file

    (tmp_path / "mod.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    annotate_file(tmp_path / "mod.py", force=True)
    server = CellSmithMCPServer(tmp_path, auto_smoke_help=False)
    for entry in ("mod.py:func:hello", "mod.py:func:hello:start", "mod.py:func:hello:end"):
        sliced = server.call_tool("cellsmith_read", {"entry": entry, "trace_depth": 0})
        assert "def hello" in sliced, entry
        assert not sliced.startswith("STATUS: 404"), sliced


def test_cell_list_unclosed_and_gapped_snapshots():
    unclosed = format_cell_list(
        "bad.py",
        ["def broken():\n", "    pass\n"],
        [(1, "# %% [func:broken:start]\n")],
    )
    assert unclosed == (
        "# CELLS: bad.py — 1 cell(s)\n"
        "func:broken  [unclosed]\n"
        "unclaimed: 2 lines\n"
    )
    assert "func:broken:start" not in unclosed
    assert "func:broken:end" not in unclosed

    gapped = format_cell_list(
        "gap.py",
        ["def a():\n", "    return 1\n", "\n", "ORPHAN = 1\n"],
        [
            (1, "# %% [func:a:start]\n"),
            (3, "# %% [func:a:end]\n"),
        ],
    )
    assert gapped == (
        "# CELLS: gap.py — 1 cell(s)\n"
        "func:a  L1-2\n"
        "unclaimed: 1 lines\n"
    )
    assert "[unclosed]" not in gapped


def test_bug_report_writes_stamped_markdown_outside_the_repo(tmp_path: Path):
    workspace = tmp_path / "repo"
    inbox = tmp_path / "inbox"
    workspace.mkdir()
    (workspace / "client.ts").write_text("export const n = 1;\n", encoding="utf-8")
    server = CellSmithMCPServer(workspace, auto_smoke_help=False, bug_report_dir=inbox)
    sentinel = "zz_secret_path_token/client.ts"
    ack = json.loads(server.call_tool(
        "cellsmith_bug_report",
        {**_REPORT, "file_path": sentinel},
    ))
    assert ack["logged"].startswith("cs-")
    files = list(inbox.glob("*.md"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    assert files[0].name.endswith("_unclaimed_code_ts.md")
    assert f"id: {ack['logged']}" in text
    assert __version__ == "0.1.4"
    assert "cellsmith_version: 0.1.4" in text
    assert "python_version:" in text
    assert "language_spec: typescript" in text
    assert "typescript" in text.split("loaded_grammars:", 1)[1].split("---", 1)[0]
    assert "tsx" in text
    assert "## Symptom" in text
    assert "68 non-blank lines" in text
    assert "## Syntactic Shape" in text
    assert "## Workaround Used" in text
    assert sentinel not in text
    assert "export const" not in text
    assert not (workspace / ".cellsmith").exists()

    again = json.loads(server.call_tool(
        "cellsmith_bug_report",
        {**_REPORT, "file_path": sentinel, "symptom": "same failure, different wording."},
    ))
    assert again == {"logged": "duplicate_suppressed"}
    assert len(list(inbox.glob("*.md"))) == 1

    other = json.loads(server.call_tool(
        "cellsmith_bug_report",
        {**_REPORT, "file_path": "other.ts", "file_extension": ".tsx"},
    ))
    assert other["logged"] != ack["logged"]
    assert other["logged"] != "duplicate_suppressed"
    assert len(list(inbox.glob("*.md"))) == 2
    second = next(path for path in inbox.glob("*.md") if path != files[0])
    second_text = second.read_text(encoding="utf-8")
    assert "language_spec: tsx" in second_text
    assert "other.ts" not in second_text


def test_bug_report_rejects_source_and_workspace_directories(tmp_path: Path):
    workspace = tmp_path / "repo"
    workspace.mkdir()
    inbox = workspace / ".cellsmith" / "bug_reports"
    server = CellSmithMCPServer(workspace, auto_smoke_help=False, bug_report_dir=inbox)
    inside = server.call_tool("cellsmith_bug_report", _REPORT)
    assert inside.startswith("STATUS: 400 REJECTED"), inside
    assert "target repository" in inside
    assert not inbox.exists()

    outside = tmp_path / "inbox"
    clean = CellSmithMCPServer(workspace, auto_smoke_help=False, bug_report_dir=outside)
    pasted = clean.call_tool(
        "cellsmith_bug_report",
        {
            **_REPORT,
            "symptom": "export function Banner() {\n  return <button>Branch & Send</button>;\n}\n",
        },
    )
    assert pasted.startswith("STATUS: 400 REJECTED"), pasted
    assert "source" in pasted
    assert list(outside.glob("*.md")) == []
