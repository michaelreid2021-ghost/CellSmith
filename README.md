# CellSmith

[![PyPI version](https://img.shields.io/pypi/v/cellsmith)](https://pypi.org/project/cellsmith/)
[![Python versions](https://img.shields.io/pypi/pyversions/cellsmith)](https://pypi.org/project/cellsmith/)
[![License: MIT](https://img.shields.io/pypi/l/cellsmith)](https://github.com/michaelreid2021-ghost/CellSmith/blob/main/LICENSE)
[![CI](https://img.shields.io/github/actions/workflow/status/michaelreid2021-ghost/CellSmith/ci.yml?branch=main&label=CI)](https://github.com/michaelreid2021-ghost/CellSmith/actions/workflows/ci.yml)

**AST-native code slicing, fail-closed transactional patching, and workspace-confined testing for LLM coding workflows—over CLI or MCP.**

Standard coding agents waste context reading whole files and burn turns repairing fragile search-and-replace diffs. CellSmith replaces raw file dumps and brittle hunks with deterministic, AST-derived cell boundaries, call-graph context slicing, and an official MCP server that keeps every read, write, and test strictly inside your workspace root.

---

## Why CellSmith

* **No diff anchor drift:** Agents address functions, methods, classes, interfaces, structs, long TS/JS consts, and YAML blocks by stable bare cell IDs (`func:process`, `method:UserService.validate`, `const:api`, `interface:AppProps`) instead of reproducing unchanged context lines. Every non-blank line is in a cell (`header`, `gap:N`, and `footer` cover the rest).
* **Cohesive multi-file transactions:** Batch `CELL_PATCH`, `CELL_CREATE`, `FILE_CREATE`, `REPLACE`, `FILE_MOVE`, `FILE_DELETE`, and `ARCHIVE` across languages in a single payload—backed by immutable pre-flight snapshots, AST syntax checks, automatic re-annotation, and one-command selective rollback.
* **Dynamic context slicing (`cellsmith read`):** Render full code along the execution trace, signature+docstring skeletons one hop out, and one-line summaries in the far background—bounded strictly at cell boundaries.
* **Workspace-confined execution (`cellsmith_test`):** Run `pytest`, `tsc`, `vitest`, `jest`, `cargo`, `go`, `maven`, and `gradle` with `shell=False` and every path/flag validated against the pinned workspace root—no unrestricted bash required.
* **Chain-aware batching (`cellsmith_batch`):** Collapse multi-cell reads, `survey` → `read` discovery, `patch` → `test` verification, and `@focal_trace` repro loops into single turns with automatic read fusion and short-circuiting.
* **Fail-closed by default:** Missing changelogs, missing/empty/marker-only `code_content`, ambiguous targets, path escapes, and syntax errors are rejected before touching disk.

---

## Native Multi-Language Support (`LanguageSpec`)

CellSmith infers comment syntax, headers, AST cell extraction, syntax gates, and test runners directly from `filename`—agents never need to pass a language flag or remember `#` vs. `//`.

| Language | Extensions | Marker Syntax | Parser / Syntax Gate | `cellsmith_test` Runners |
| :--- | :--- | :--- | :--- | :--- |
| **Python** | `.py` | `# %% [cell_id]` | Python `ast` | `pytest` |
| **YAML** | `.yaml`, `.yml` | `# %% [top:key]` | PyYAML | — |
| **TypeScript / TSX** | `.ts`, `.tsx`, `.mts`, `.cts` | `// %% [cell_id]` | `tree-sitter-typescript` | `vitest`, `jest`, `tsc` |
| **JavaScript / JSX** | `.js`, `.jsx`, `.mjs`, `.cjs` | `// %% [cell_id]` | `tree-sitter-javascript` | `vitest`, `jest` |
| **Java** | `.java` | `// %% [cell_id]` | `tree-sitter-java` | `maven`, `gradle` |
| **Rust** | `.rs` | `// %% [cell_id]` | `tree-sitter-rust` | `cargo` |
| **Go** | `.go` | `// %% [cell_id]` | `tree-sitter-go` | `go` |

---

## Installation

Requires Python 3.10+. Native Tree-sitter grammars and the MCP stdio server are included.

MCP clients can start the server without a separate install:

```bash
uvx cellsmith mcp --root /path/to/repo
```

Install the CLI and the `cellsmith-mcp` console script with any of:

```bash
uv tool install cellsmith
pipx install cellsmith
pip install cellsmith
```

### Upgrading

```bash
uv tool upgrade cellsmith
# If a previous copy was installed from a local checkout:
uv tool install --force cellsmith

pipx upgrade cellsmith
pip install -U cellsmith

# uvx caches the package; refresh it before the next run
uvx --refresh cellsmith status
```

`cellsmith status` prints the installed version (`available cellsmith` plus the version string).

---

## MCP Server (Recommended for Agents)

Start the workspace-pinned stdio server via `cellsmith mcp` or the standalone `cellsmith-mcp` entrypoint:

```bash
cellsmith mcp --root /path/to/repo
```

### Server Flags

| Flag | Default | Purpose |
| :--- | :--- | :--- |
| `--root PATH` | `.` | Workspace root pinned for all file, read, patch, and test operations |
| `--tools-config PATH` | bundled `tools.yaml` | Override MCP tool/resource schemas externally |
| `--smoke-test-cmd CMD` | `None` | Optional command run automatically after clean patches |
| `--no-auto-help-smoke` | off | Disable automatic `python <file> --help` checks on touched CLI scripts |
| `--allow-custom-smoke-test` | off | Allow clients to supply per-patch `smoke_test_cmd` |
| `--no-test` | off | Disable `cellsmith_test` (and strip `test` from `cellsmith_batch`) |
| `--test-python PATH` | auto (`.venv` → current) | Explicit Python interpreter for `pytest` runs |
| `--bug-report-dir PATH` | `~/.cellsmith/bug_reports` | Where `cellsmith_bug_report` writes Markdown reports. Never a directory inside the workspace |

### Client Config Example

```json
{
  "mcpServers": {
    "cellsmith": {
      "command": "uvx",
      "args": ["cellsmith", "mcp", "--root", "/path/to/your/project"]
    }
  }
}
```

If CellSmith is already installed (`uv tool install`, `pipx install`, or `pip install`), point the client at the console script instead:

```json
{
  "mcpServers": {
    "cellsmith": {
      "command": "cellsmith-mcp",
      "args": ["--root", "/path/to/your/project"]
    }
  }
}
```

Pair the server with the laconic agent protocol in [skill_cellsmith_mcp.md](https://github.com/michaelreid2021-ghost/CellSmith/blob/main/skill_cellsmith_mcp.md) as a project instruction or system skill. If you paste a compact rule directly into a system prompt: cold-start with `cellsmith_survey` (`start_cells` or `tree`), inspect targets via `cell_list` and `cellsmith_read`, batch cohesive edits into `cellsmith_patch`, and trust `STATUS: 200 OK` without re-reading patched files.

### MCP Tools & Resources

| Tool | Role |
| :--- | :--- |
| `cellsmith_survey` | Workspace orientation without whole-file reads (`start_cells`, `tree`, `cell_list`, `raw_file`). `cell_list` is one bare id and line span per cell, plus `unclaimed: N lines` when coverage is short |
| `cellsmith_bug_report` | Local parser/schema report (structural fields only, no source code) written outside the repo |
| `cellsmith_read` | Dynamic-resolution call-graph slice (`full` trace + `AST` skeletons + `laconic` background) |
| `cellsmith_patch` | Fail-closed transactional multi-file patching with mandatory changelog and smoke checks |
| `cellsmith_test` | Shell-free, workspace-confined test/typecheck runner (`auto`, `pytest`, `tsc`, `vitest`, `jest`, `cargo`, `go`, `maven`, `gradle`) |
| `cellsmith_batch` | Ordered multi-op execution (up to 32 ops) with consecutive-read fusion and short-circuiting |
| `cellsmith_rollback` | Idempotent full or per-file (`targets`) rollback from immutable pre-flight baselines |
| `cellsmith_annotate` | Force re-annotation with language-native pointer headers + refresh `CELLSMITH_PATCH_SCHEMA.md` |
| `cellsmith_telemetry` | Read `.agents/logs/focal_session.jsonl` traces or strip `@focal_trace` (`finalize`) |
| `cellsmith_status` | Report version, pinned root, `detected_languages`, `detected_runners`, and filed patches |

**Read-only resources:** `cellsmith://schema`, `cellsmith://changelog`, `cellsmith://status` (plus `cellsmith://lexicon` and `cellsmith://dag-summary` for workflow workspaces).

### MCP Status Contract

| Status | Meaning |
| :--- | :--- |
| `STATUS: 200 OK` | Patch written, AST-verified, re-annotated, and smoke checks passed (or test exited 0). Trust it—no need to re-read patched files. |
| `STATUS: 200 FAILED` / `NO_TESTS` | Normal test/typecheck failure or 0 collected tests (feedback, not a broken tool call). |
| `STATUS: 207 PARTIAL` | Earlier OK revisions persisted; an error halted remaining revisions on **that file only** (or remaining batch ops). Re-emit only failed + skipped ops. |
| `STATUS: 400 REJECTED` / `403 FORBIDDEN` | Nothing written. Invalid payload, missing/empty `code_content`, path escape, or disabled tool. |
| `STATUS: 404 NOT FOUND` | Unknown cell entry, patch filename, or tool. Re-run `cell_list` / `cellsmith_status`. |
| `STATUS: 409 AMBIGUOUS` | Nothing written. Duplicate or ambiguous marker/anchor—specify exact ID or run `cellsmith_annotate`. |

> **Inferred `append_after` notice:** When `CELL_CREATE` resolves a partial `append_after` anchor (assumed `:end` or unique substring match), the tool emits an inline notice naming the resolved marker and the exact `cellsmith_rollback(patch_name='<filed>', targets=['<file>'])` handle so the agent can immediately revert and resend if placement was unintended.

---

## CLI Quick Start

```bash
# Cold-start orientation sequence (start_cells -> cell_list -> focused slice)
cellsmith read --list-start-cell .
cellsmith read --get-cell-list src/app.py .
# header          L1-4
# func:main       L6-20
# const:api       L22-40
# A trailing `unclaimed: N lines` row means file cellsmith_bug_report.
cellsmith read --entry "src/app.py:func:main:start" --trace-depth 2 .

# Project tree and non-code file inspection
cellsmith read --tree .
cellsmith read --get-file-contents pyproject.toml .

# Annotate with full embedded headers (standalone chat/file paste)
cellsmith annotate src/

# Annotate for agents (short pointer headers + single root CELLSMITH_PATCH_SCHEMA.md)
cellsmith annotate-agent .

# Apply a patch (with optional telemetry or custom smoke command)
cellsmith patch patch.json .
cellsmith patch patch.json . --trace --smoke-test "pytest tests/ -q"

# Roll back an entire patch or specific files only
cellsmith rollback patch.json .
cellsmith rollback patch.json . --targets src/app.py

# Regenerate drifted markers or strip all annotations before release
cellsmith reannotate src/
cellsmith strip . -y

# Probe installation or list workflow adaptors
cellsmith status
cellsmith adaptors
```

---

## JSON Patch Contract

Every patch payload requires `revisions` and at least one `changelog` entry:

```json
{
  "patch_name": "0012-validate-token.json",
  "revisions": [
    {
      "filename": "src/auth.py",
      "revision_type": "CELL_PATCH",
      "cell_id": "method:UserService.validate:start",
      "code_content": "    def validate(self, token: str) -> bool:\n        if not token or not token.strip():\n            raise ValueError(\"Bearer token is required.\")\n        return self._verify_signature(token)\n"
    },
    {
      "filename": "frontend/src/App.tsx",
      "revision_type": "CELL_CREATE",
      "append_after": "imports",
      "code_content": "export const API_TIMEOUT_MS = 10_000;\n"
    }
  ],
  "changelog": [
    {
      "change_type": "bug_fix",
      "summary": "UserService.validate now rejects blank bearer tokens fail-closed and App.tsx defines API_TIMEOUT_MS.",
      "details": [
        "Raised ValueError on empty/whitespace tokens in src/auth.py",
        "Added API_TIMEOUT_MS constant after imports in frontend/src/App.tsx"
      ]
    }
  ]
}
```

### Revision Types

| Type | Required Fields | Notes |
| :--- | :--- | :--- |
| `CELL_PATCH` | `filename`, `cell_id`, `code_content` | Replaces one cell. Bare IDs or filename-prefixed IDs both work; bounding markers and comment prefixes (`#` vs `//`) auto-align. |
| `CELL_CREATE` | `filename`, `code_content` | Plain unmarked code. Optional `append_after` is one bare cell id (no spaces or commas). A bare id and a `:start` id both insert after that cell's end, including a new method inside a class. Unique partial anchors resolve with a rollback hint. Ambiguous or missing anchors are rejected. |
| `FILE_CREATE` | `filename`, `code_content` | Creates a new file (plain unmarked source; empty allowed only for `__init__.py`, `.gitkeep`, `py.typed`). |
| `REPLACE` | `filename`, `code_content` | Full-file replacement with syntax validation and automatic re-annotation. |
| `FILE_MOVE` | `filename`, `new_filename` | Moves/renames a file after the destination extension's syntax check. An invalid `.txt` → `.tsx` move is refused and the tree is left unchanged. Fully reversible via `rollback`. |
| `FILE_DELETE` / `ARCHIVE` | `filename` | Removes from working tree while preserving versioned copy under `.cellsmith/archive/`. |
| `SPLICE_NODE` | `filename`, `new_id` | Inserts a workflow DAG step, shifts downstream numeric prefixes, and rewires `runAfter` edges. |

### Fail-Closed Guards & Exit Codes

* **Changelog gate:** `change_type` must be one of `new_feature`, `correcting_implementation`, `bug_fix`, `refactor`, `schema_migration` with a non-empty affirmative `summary`. Accepted entries append to `CHANGELOG.cellsmith.jsonl`.
* **Preflight content gate:** Code-bearing revisions missing `code_content`, passing non-strings, or containing only empty/marker lines abort before any disk write.
* **Partial `append_after` recovery notice:** When a partial `append_after` match is inferred, CellSmith prints the resolved marker plus the exact `cellsmith_rollback` handle; ambiguous partial matches fail closed before writing (`409 AMBIGUOUS` / exit `4`).
* **Automatic smoke verification:** Clean Python patches automatically run `python <file> --help` on touched CLI scripts (and optional `--smoke-test` commands).
* **CLI exit codes (`cellsmith patch`):** `0` all OK, `1` missing/invalid JSON, `2` changelog/preflight rejected (nothing written), `3` partial failure, `4` ambiguous marker/anchor (nothing written).

---

## Dynamic Resolution Context (`cellsmith read`)

Compile a call-graph slice instead of dumping files:

```json
{
  "read_request": {
    "entry": "src/app.py:func:process:start",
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

* `trace_type` controls edge width: `linear`, `branching` (`if`/`try`/`match`), `loops` (`for`/`while`/comprehensions), or `all`.
* Outer docstrings are stripped on full-fidelity trace cells and preserved on skeletons.
* Works across Python, YAML (`config.yaml` or `config.yaml:top:key:start`), and Tree-sitter languages (including TSX/JSX `<Component />` edges).
* Orientation flags (`--list-start-cell`, `--tree`, `--get-cell-list FILE`, `--get-file-contents FILE`) inspect manifests (`pyproject.toml`, `setup.cfg`, `setup.py`, `Dockerfile*`, `package.json`, `Cargo.toml`, `go.mod`) and enforce an anti-`cat` guard on supported source files.

---

## Focal Telemetry (`--trace`, `finalize`)

Capture function-level arguments, locals, return values, durations, and exceptions for patched Python cells without editing application logging:

```bash
cellsmith patch patch.json . --trace    # patch + inject @focal_trace above :start markers
pytest tests/test_repro.py -q           # execute reproducer
cat .agents/logs/focal_session.jsonl    # inspect JSONL trace records (secrets auto-redacted)
cellsmith finalize .                    # strip all @focal_trace decorators and imports
```

Over MCP, the entire repro loop runs in one `cellsmith_batch` call (`patch(telemetry=true)` → `test` → `telemetry(read_logs)` → `telemetry(finalize)`), and trailing `telemetry` steps still execute even when `test` fails.

---

## Workflow DAGs & Adapters

Convert monolithic Logic App / SOAR playbook JSON into topologically ordered numbered YAML trees (`01_…`, `02_…`) with optional action-name interning (`A001`…) and cycle-checked splicing:

```bash
# JSON <-> numbered YAML tree (optional --intern writes lexicon.yaml)
cellsmith logic-app unpack playbook.json workflows/my_flow --intern
cellsmith logic-app pack workflows/my_flow playbook.out.json

# Annotate workflow YAML nodes and write DAG skill doc
cellsmith annotate-node workflows/my_flow
```

Use `SPLICE_NODE` in a patch payload to insert steps mid-workflow—CellSmith shifts subsequent numeric prefixes, rewires `runAfter` dependencies, verifies acyclicity via Kahn's algorithm, and records the operation for `cellsmith rollback`.

---

## Workspace Bookkeeping

```text
.cellsmith/
├── archive/                  # recoverable files from FILE_DELETE / ARCHIVE
├── backups/                  # versioned pre-patch file backups + tx baselines
├── patches/                  # archived patch payloads + index.jsonl
└── transactions/             # immutable rollback manifests (full or --targets)
.agents/                      # ephemeral @focal_trace runtime + focal_session.jsonl
CHANGELOG.cellsmith.jsonl     # append-only structured change log at repo root
```

`.cellsmith/` and `.agents/` are automatically added to `.gitignore`.

---

## Project Layout

```text
src/cellsmith/
├── __init__.py               # package version + public exports
├── __main__.py               # python -m cellsmith entrypoint
├── cli.py                    # CLI subcommands (annotate, read, patch, rollback, mcp, logic-app, ...)
├── languages.py              # LanguageSpec registry, comment syntax, Tree-sitter AST extractors
├── runners.py                # workspace-confined, shell-free test/typecheck runners
├── annotator.py              # AST/YAML/Tree-sitter cell planner + annotate_file()
├── patcher.py                # fail-closed preflight, transactional apply_revisions(), rollback_revisions()
├── files.py                  # comment-agnostic marker parsing, stripping, backups, file walking
├── smoke.py                  # post-patch --help probes and custom smoke-test runner
├── survey.py                 # start_cells, tree, cell_list, raw_file orientation reports
├── telemetry.py              # ephemeral @focal_trace instrumentation and finalize
├── workspace.py              # .cellsmith/ transaction manifests, baselines, archives, patch filing
├── registry.py               # workflow adaptor discovery
├── constants.py              # supported suffixes, valid change types, template loaders
├── mcp/
│   ├── __init__.py           # MCP package marker
│   ├── server.py             # CellSmithMCPServer (SDK v1/v2), cellsmith_test, cellsmith_batch
│   ├── resources.py          # read-only MCP resource providers
│   └── tools.yaml            # externalized YAML MCP tool/resource schemas
├── reader/
│   ├── graph.py              # polyglot CellGraph: cells + static call/JSX edges
│   ├── compiler.py           # dynamic-resolution renderer (full / skeleton / laconic)
│   ├── budget.py             # cell-boundary character budget enforcement
│   └── schema.py             # ReadRequest validation
├── adapters/
│   ├── base.py               # adaptor base protocol
│   ├── dag.py                # Kahn cycle validation, SPLICE_NODE / unsplice, node skill doc
│   ├── lexicon.py            # action-name interning / rehydration + lexicon.yaml
│   └── logic_app.py          # Logic App JSON <-> numbered YAML converter
└── templates/                # schema headers, skill docs, telemetry runtime template

tests/
├── test_cellsmith_stress.py  # core annotation, patching, rollback, DAG, and MCP stress tests
├── test_polyglot_and_mcp.py  # LanguageSpec polyglot, cellsmith_test, cellsmith_batch, fail-closed tests
└── test_release_metadata.py  # version alignment across pyproject, package, and server.json
```

## Development

To contribute, clone the repository and install an editable copy with the test tools:

```bash
git clone https://github.com/michaelreid2021-ghost/CellSmith.git
cd CellSmith
uv pip install -e ".[dev]"
pytest
```

`pip install -e ".[dev]"` works the same way. `pip install cellsmith[mcp]` still succeeds; the `mcp` extra installs nothing further because the MCP SDK is already a dependency of the package.

## License

MIT. Release notes: [CHANGELOG.md](https://github.com/michaelreid2021-ghost/CellSmith/blob/main/CHANGELOG.md).

<!-- mcp-name: io.github.michaelreid2021-ghost/cellsmith -->
