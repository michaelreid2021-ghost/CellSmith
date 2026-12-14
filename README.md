# CellSmith

[![PyPI version](https://img.shields.io/pypi/v/cellsmith)](https://pypi.org/project/cellsmith/)
[![Python versions](https://img.shields.io/pypi/pyversions/cellsmith)](https://pypi.org/project/cellsmith/)
[![License: MIT](https://img.shields.io/pypi/l/cellsmith)](https://github.com/michaelreid2021-ghost/CellSmith/blob/main/LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/michaelreid2021-ghost/CellSmith/ci.yml?branch=main&label=CI)](https://github.com/michaelreid2021-ghost/CellSmith/actions/workflows/ci.yml)

**AST-native code slicing, fail-closed transactional patching, and workspace-confined testing for LLM coding workflows — over CLI or MCP.**

CellSmith splits source into stable cells so an agent can read a call-graph slice and patch one function, method, or block instead of rewriting a file. Every read, write, and test stays inside the workspace root you pin.

Requires Python 3.10+. Tree-sitter grammars and the MCP server are included. Check what you are running with `cellsmith status`. It prints `available cellsmith` plus the version, for example `available cellsmith 0.1.4`.

---

## Installation and updating

Pick one method. Mixing them is what leaves a stale `cellsmith` earlier on `PATH`.

| You want | Install | Update |
| :--- | :--- | :--- |
| MCP only, nothing installed | `uvx` | `uvx --refresh cellsmith status` |
| A `cellsmith` command on `PATH` | `uv tool install cellsmith` | `uv tool upgrade cellsmith` |
| Same, isolated from other Python tools | `pipx install cellsmith` | `pipx upgrade cellsmith` |
| This project’s virtualenv | `pip install cellsmith` inside that venv | `pip install -U cellsmith` in that same venv |
| Hacking on this repo | editable install from a clone | reinstall editable, or pull and the checkout updates in place |

### uvx (no install, for MCP clients)

`uvx` downloads the package when the client starts the server. There is no `cellsmith` command to put on `PATH`.

```bash
uvx cellsmith mcp --root /path/to/repo
uvx --refresh cellsmith status
```

`--refresh` drops the cached package so the next run picks up the current PyPI release.

### uv tool (CLI on PATH)

```bash
uv tool install cellsmith
uv tool upgrade cellsmith
cellsmith status
```

If this copy was originally installed from a local checkout (`uv tool install .` or `--from`), upgrade will not switch it to PyPI. Reinstall from PyPI:

```bash
uv tool install --force cellsmith
cellsmith status
```

### pipx

```bash
pipx install cellsmith
pipx upgrade cellsmith
cellsmith status
```

### pip, inside a virtualenv

Do this in the environment that should own the command. A system or another project’s venv will not see it.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install cellsmith
python -m pip install -U cellsmith
cellsmith status
```

### Editable install from source

```bash
git clone https://github.com/michaelreid2021-ghost/CellSmith.git
cd CellSmith
uv venv
uv pip install -e ".[dev]"
cellsmith status
pytest
```

`pip install -e ".[dev]"` in an activated venv is the same install. `pip install cellsmith[mcp]` still works and installs nothing extra: the MCP SDK is already a dependency.

### Which copy is running?

List every `cellsmith` on `PATH`. The first one is the one your shell runs.

```bash
# macOS and Linux
which -a cellsmith

# Windows
where cellsmith
```

A typical stale layout on Windows is a shim in `%USERPROFILE%\.local\bin` plus another `cellsmith.exe` inside a different tool’s venv (`...\Scripts\cellsmith.exe`). Remove only the copy you do not want:

```bash
uv tool uninstall cellsmith
pipx uninstall cellsmith
```

For a pip install, activate that environment first, then `python -m pip uninstall cellsmith`. If an uninstaller leaves a shim behind, delete the path `where` / `which -a` printed (on Windows that is often `%USERPROFILE%\.local\bin\cellsmith.exe`). Leave another project’s venv alone unless you intend to remove CellSmith from that project. Open a new terminal and run `cellsmith status` again.

---

## MCP server

Agents should use the stdio server. Point it at the repo:

```bash
cellsmith mcp --root /path/to/repo
# or, with no install:
uvx --refresh cellsmith mcp --root /path/to/repo
```

`cellsmith-mcp` is the same server without the `cellsmith` subcommand.

### Client config

No local install. `uvx` refreshes when you change the args to include `--refresh`, or you run `uvx --refresh` once yourself:

```json
{
  "mcpServers": {
    "cellsmith": {
      "command": "uvx",
      "args": ["--refresh", "cellsmith", "mcp", "--root", "/absolute/path/to/your/project"]
    }
  }
}
```

Already installed with `uv tool`, `pipx`, or `pip`:

```json
{
  "mcpServers": {
    "cellsmith": {
      "command": "cellsmith-mcp",
      "args": ["--root", "/absolute/path/to/your/project"]
    }
  }
}
```

The agent protocol is [skill_cellsmith_mcp.md](https://github.com/michaelreid2021-ghost/CellSmith/blob/main/skill_cellsmith_mcp.md). Cold start is `cellsmith_survey` (`start_cells` or `tree`), then `cell_list`, then `cellsmith_read` with the bare id `cell_list` prints. Patch in one `cellsmith_patch`. Trust `STATUS: 200 OK` and do not re-read the file.

### Server flags

| Flag | Default | Purpose |
| :--- | :--- | :--- |
| `--root PATH` | `.` | Workspace root for every file, read, patch, and test |
| `--tools-config PATH` | bundled `tools.yaml` | Replacement MCP tool schema |
| `--smoke-test-cmd CMD` | none | Command run after a clean patch |
| `--no-auto-help-smoke` | off | Skip automatic `python <file> --help` on touched CLI scripts |
| `--allow-custom-smoke-test` | off | Let the client send `smoke_test_cmd` on a patch |
| `--no-test` | off | Remove `cellsmith_test` and the `test` batch op |
| `--test-python PATH` | `.venv`, else this interpreter | Python used for `pytest` |
| `--bug-report-dir PATH` | `~/.cellsmith/bug_reports` | Where `cellsmith_bug_report` writes. A directory inside the workspace is rejected |

### Tools

| Tool | Role |
| :--- | :--- |
| `cellsmith_survey` | `start_cells`, `tree`, `cell_list`, `raw_file` |
| `cellsmith_read` | Call-graph slice. A bare id (`src/app.py:func:main`) is the whole cell. `:start` and `:end` are optional and mean the same span |
| `cellsmith_patch` | One transactional payload. `patch_name` and `changelog` come before `revisions` (at least one revision). `code_content` comes before `append_after` |
| `cellsmith_test` | `auto`, `pytest`, `tsc`, `vitest`, `jest`, `cargo`, `go`, `maven`, `gradle`. No shell |
| `cellsmith_batch` | Up to 32 ordered ops. Consecutive reads are fused. Stops on error; trailing telemetry still runs |
| `cellsmith_rollback` | Restore a filed patch, or only the files in `targets` |
| `cellsmith_annotate` | Re-annotate with pointer headers and refresh `CELLSMITH_PATCH_SCHEMA.md` |
| `cellsmith_telemetry` | `read_logs` or `finalize` (`@focal_trace`) |
| `cellsmith_bug_report` | One local Markdown report. Structural text only, no source code, never inside the repo |
| `cellsmith_status` | Version, root, detected languages, detected runners, filed patches |

Resources: `cellsmith://schema`, `cellsmith://changelog`, `cellsmith://status`. Workflow workspaces also get `cellsmith://lexicon` and `cellsmith://dag-summary`.

| Status | Meaning |
| :--- | :--- |
| `200 OK` | Patch written, syntax-checked, re-annotated, smoke passed (or the test exited 0). Do not re-read. |
| `200 FAILED` / `NO_TESTS` | The test or typecheck failed, or pytest collected nothing. The tool call itself worked. |
| `207 PARTIAL` | Earlier revisions on that file stayed. Re-send the failed revision and the ones skipped after it. |
| `400` / `403` | Nothing written. Bad payload, empty `code_content`, path escape, or a disabled tool. |
| `404` | Unknown tool, patch name, or cell id. Run `cell_list` again. |
| `409 AMBIGUOUS` | Nothing written. The anchor matched more than one cell. |

When a partial `append_after` is inferred, the OK line names the resolved marker and the `cellsmith_rollback` call that puts it back.

---

## Cells

A cell id is bare. `func:hello` is the whole function. You may pass `func:hello:start` or `func:hello:end`; read and patch treat those as the same cell. `cell_list` does not print `:start` or `:end`.

```text
header          L1-4
imports         L6-8
func:request    L10-24
const:api       L26-40
footer          L42-43
```

| Id | What it is |
| :--- | :--- |
| `func:name` | Function, including a top-level TS/JS arrow function or `function` expression |
| `method:Cls.name` | Method. Nested helper: `method:Cls.name.helper`. Property accessor: `method:Cls.name.setter` |
| `class:Name` | Class. Python also has `class_header:Name` for the signature and class attributes above the first method |
| `interface:`, `type:`, `enum:`, `struct:`, `trait:`, `impl:`, `record:`, `mod:` | The matching declaration in TS, Java, Rust, or Go |
| `const:name` | Top-level TS/JS `const` or `export const` of 5 lines or more. Shorter consts are not their own cells |
| `imports` | Import block. A later block is `imports:2` |
| `module:init` | Python statements that are not imports, defs, or the main guard. A later block is `module:init:2` |
| `module:main_guard` | Python `if __name__ == "__main__"` |
| `top:key` | Top-level YAML key |
| `header` | Non-blank lines before the first of those cells |
| `gap:1`, `gap:2`, … | Non-blank lines between cells |
| `footer` | Non-blank lines after the last cell |

`[unclosed]` is printed only when a start marker has no end. `unclaimed: N lines` means some non-blank line is in no cell; that is the signal to call `cellsmith_bug_report`.

Markers in the file are comments: `# %% [func:hello:start]` in Python and YAML, `// %% [func:hello:start]` in the other languages. You do not type those suffixes when you call read or patch.

---

## Languages

The filename picks the comment syntax, parser, and test runner. There is no language argument.

| Language | Extensions | Parser | `cellsmith_test` |
| :--- | :--- | :--- | :--- |
| Python | `.py` | `ast` | `pytest` |
| YAML | `.yaml`, `.yml` | PyYAML | — |
| TypeScript | `.ts`, `.mts`, `.cts` | `tree-sitter-typescript` | `vitest`, `jest`, `tsc` |
| TSX | `.tsx` | `tree-sitter-typescript` (TSX) | `vitest`, `jest`, `tsc` |
| JavaScript / JSX | `.js`, `.jsx`, `.mjs`, `.cjs` | `tree-sitter-javascript` | `vitest`, `jest` |
| Java | `.java` | `tree-sitter-java` | `maven`, `gradle` |
| Rust | `.rs` | `tree-sitter-rust` | `cargo` |
| Go | `.go` | `tree-sitter-go` | `go` |

JSX text may contain bare ampersands (`Branch & Send & More`, including several elements). The syntax check masks those characters in a copy of the same length and does not change the file. A broken tag or other syntax error still fails.

---

## CLI

```bash
cellsmith read --list-start-cell .
cellsmith read --get-cell-list src/app.py .
cellsmith read --entry "src/app.py:func:main" --trace-depth 2 .

cellsmith read --tree .
cellsmith read --get-file-contents pyproject.toml .

cellsmith annotate src/                 # full schema header in each file
cellsmith annotate-agent .              # short pointer header + CELLSMITH_PATCH_SCHEMA.md
cellsmith reannotate src/
cellsmith strip . -y

cellsmith patch patch.json .
cellsmith patch patch.json . --trace --smoke-test "pytest tests/ -q"
cellsmith rollback patch.json . --targets src/app.py

cellsmith status
cellsmith adaptors
cellsmith mcp --root .
```

`annotate-node` writes workflow-node headers. `logic-app unpack` / `logic-app pack` convert a Logic App JSON file to numbered YAML and back. `telemetry` installs the trace runtime; `finalize` removes `@focal_trace`.

---

## Patch payload

`changelog` is required. `revisions` must contain at least one item. `append_after`, when present, is one token: no spaces and no commas.

```json
{
  "patch_name": "0012-validate-token.json",
  "changelog": [
    {
      "change_type": "bug_fix",
      "summary": "UserService.validate rejects a blank bearer token."
    }
  ],
  "revisions": [
    {
      "filename": "src/auth.py",
      "revision_type": "CELL_PATCH",
      "cell_id": "method:UserService.validate",
      "code_content": "    def validate(self, token: str) -> bool:\n        if not token or not token.strip():\n            raise ValueError(\"Bearer token is required.\")\n        return self._verify_signature(token)\n"
    },
    {
      "filename": "frontend/src/App.tsx",
      "revision_type": "CELL_CREATE",
      "append_after": "imports",
      "code_content": "export const API_TIMEOUT_MS = 10_000;\n"
    }
  ]
}
```

| Type | Required | What it does |
| :--- | :--- | :--- |
| `CELL_PATCH` | `filename`, `cell_id`, `code_content` | Replaces one cell. Bare id, or `file.py:func:name`. Markers inside `code_content` are optional; comment style follows the filename |
| `CELL_CREATE` | `filename`, `code_content` | Inserts plain code. `append_after` is a bare id and inserts after that cell. A method id inserts inside the class. `:start` on the anchor also means “after the end”. Omit it to insert before `module:main_guard` or at end of file. A unique partial name is accepted and the result names the rollback. An unknown or ambiguous anchor writes nothing |
| `FILE_CREATE` | `filename`, `code_content` | New file. Empty content is allowed only for `__init__.py`, `.gitkeep`, and `py.typed` |
| `REPLACE` | `filename`, `code_content` | Replace the whole file, then re-annotate |
| `FILE_MOVE` | `filename`, `new_filename` | Syntax-check the destination extension, then rename. An invalid `.txt` to `.tsx` move leaves both paths untouched |
| `FILE_DELETE`, `ARCHIVE` | `filename` | Move the file to `.cellsmith/archive/` |
| `SPLICE_NODE` | `filename` (workflow directory), `new_id` | Insert a numbered YAML step after `after_id` and rewire `runAfter`. Optional `code_content`, `node_type` (default `step`), `statuses` |

`change_type` is `new_feature`, `correcting_implementation`, `bug_fix`, `refactor`, or `schema_migration`. The summary is one sentence about the resulting state. Entries append to `CHANGELOG.cellsmith.jsonl`.

`cellsmith patch` exits `0` when every revision applies, `1` when the JSON file is missing or invalid, `2` when the changelog or preflight rejects the payload, `3` on a partial apply, and `4` when a marker is ambiguous. `cellsmith read` exits `5` when the entry matches no cell.

A clean Python patch also runs `python <file> --help` on touched CLI scripts unless `--no-smoke-help` is set.

### Read request

```json
{
  "read_request": {
    "entry": "src/app.py:func:process",
    "trace_depth": 2,
    "trace_type": "branching",
    "ast_layers": 1,
    "laconic_background_layers": 1,
    "max_characters": 50000,
    "trace_exclude_paths": ["func:noisy_helper"],
    "trace_keep": ["func:critical"],
    "include_files": ["pyproject.toml"]
  }
}
```

`trace_type` is `linear` (default), `branching`, `loops`, or `all`. Full-fidelity cells omit their outer docstring. Skeletons keep the signature and docstring. A class is a shell; each method is its own cell. Passing the budget emits `[TRACE_TRUNCATED]`.

`post_patch_read` on a patch uses the same fields and prints the slice after a fully successful apply.

### Bug reports

`cellsmith_bug_report` records a parser or schema miss without putting source in the repo.

| Argument | Role |
| :--- | :--- |
| `category` | `unclaimed_code`, `read_blind_spot`, `patch_rejection`, `grammar_error`, or `schema_friction` |
| `file_extension` | `.ts`, `.tsx`, `.py`, … |
| `affected_tool` | `cellsmith_read`, `cellsmith_patch`, `cell_list`, … |
| `symptom`, `syntactic_shape`, `workaround_used` | Short structural prose. A code paste is rejected |
| `file_path` | Optional. Used only to suppress a duplicate in this server session. Not written into the file |

The file is `~/.cellsmith/bug_reports/YYYYMMDD-NNN_<category>_<ext>.md` unless `--bug-report-dir` points somewhere outside the workspace. The reply is `{"logged": "cs-YYYYMMDD-NNN"}` or `{"logged": "duplicate_suppressed"}`. The server fills version, Python, OS, language, and grammars.

### Telemetry

```bash
cellsmith patch patch.json . --trace
pytest tests/test_repro.py -q
cellsmith finalize .
```

Traces go to `.agents/logs/focal_session.jsonl`. Over MCP, one batch can be `patch` with `telemetry: true`, then `test`, then `telemetry` `read_logs`, then `telemetry` `finalize`.

---

## Files CellSmith writes

```text
.cellsmith/
├── archive/          # FILE_DELETE and ARCHIVE
├── backups/          # pre-patch copies and transaction baselines
├── patches/          # filed payloads
└── transactions/     # rollback manifests
.agents/              # @focal_trace runtime and focal_session.jsonl
CHANGELOG.cellsmith.jsonl
CELLSMITH_PATCH_SCHEMA.md   # written by annotate-agent / cellsmith_annotate
```

`.cellsmith/` and `.agents/` are added to `.gitignore`. Bug reports are not in this tree.

---

## Layout

```text
src/cellsmith/
├── cli.py            # annotate, annotate-agent, read, patch, rollback, mcp, …
├── languages.py      # LanguageSpec, parsers, JSX ampersand mask for validation
├── annotator.py      # cell planner, gap sweep, annotate_file
├── patcher.py        # preflight, apply, rollback
├── survey.py         # start_cells, tree, cell_list, raw_file
├── bugreport.py      # cellsmith_bug_report inbox
├── mcp/server.py     # MCP tools
├── mcp/tools.yaml    # tool schemas
└── reader/           # call graph and slice compiler
```

Tests live in `tests/`. Release metadata is checked by `scripts/check_release_assets.py`.

---

## License

MIT. Release notes: [CHANGELOG.md](https://github.com/michaelreid2021-ghost/CellSmith/blob/main/CHANGELOG.md).

<!-- mcp-name: io.github.michaelreid2021-ghost/cellsmith -->
