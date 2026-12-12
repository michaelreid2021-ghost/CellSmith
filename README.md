# CellSmith

**AST-native code slicing, fail-closed transactional patching, and workspace-confined testing for LLM coding workflows—over CLI or MCP.**

Standard coding agents waste context reading whole files and burn turns repairing fragile search-and-replace diffs. CellSmith replaces raw file dumps and brittle hunks with deterministic, AST-derived cell boundaries, call-graph context slicing, and an official MCP server that keeps every read, write, and test strictly inside your workspace root.

---

## Why CellSmith

* **No diff anchor drift:** Agents address functions, methods, classes, interfaces, structs, and YAML blocks by stable cell IDs (`func:process:start`, `method:UserService.validate:start`, `interface:AppProps:start`) instead of reproducing unchanged context lines.
* **Cohesive multi-file transactions:** Batch `CELL_PATCH`, `CELL_CREATE`, `FILE_CREATE`, `REPLACE`, `FILE_MOVE`, `FILE_DELETE`, and `ARCHIVE` across languages in a single payload—backed by immutable pre-flight snapshots, AST syntax checks, automatic re-annotation, and one-command selective rollback.
* **Dynamic context slicing (`cellsmith read`):** Render full code along the execution trace, signature+docstring skeletons one hop out, and one-line summaries in the far background—bounded strictly at cell boundaries.
* **Workspace-confined execution (`cellsmith_test`):** Run `pytest`, `tsc`, `vitest`, `jest`, `cargo`, `go`, `maven`, and `gradle` with `shell=False` and every path/flag validated against the pinned workspace root—no unrestricted bash required.
* **Chain-aware batching (`cellsmith_batch`):** Collapse multi-cell reads, `survey -> read` discovery, `patch -> test` verification, and `@focal_trace` repro loops into single turns with automatic read fusion and short-circuiting.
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

Requires Python 3.10+. Tree-sitter grammars install natively by default; add the `[mcp]` extra for the MCP stdio server.

```bash
git clone [https://github.com/michaelreid2021-ghost/CellSmith.git](https://github.com/michaelreid2021-ghost/CellSmith.git)
cd CellSmith

# CLI + native polyglot Tree-sitter grammars
uv pip install -e .

# With official MCP stdio server
uv pip install -e ".[mcp]"
