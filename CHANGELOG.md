# Changelog

## 0.1.4

- Every non-blank line belongs to a cell. TS/JS arrow functions and function expressions are `func:<name>`; a top-level `const` / `export const` of 5 lines or more is `const:<name>`; other unclaimed spans are `header`, `gap:N`, or `footer`.
- Valid JSX text passes the syntax check even with several bare ampersands (`Branch & Send & More`, including ampersands in sibling elements). The check uses a same-length masked copy and does not rewrite the file. A broken tag or TypeScript error still fails.
- `CELL_CREATE` `append_after` takes a bare cell id and inserts after that cell's end, including a new method inside a class. `append_after` must be one token (no spaces or commas), and `revisions` must be non-empty.
- `FILE_MOVE` checks the destination extension's syntax before renaming.
- `cell_list` prints one bare id and line span per cell. The suggested read entry is a bare id too (`file.py:func:name`). `:start` and `:end` remain optional on read and patch and select the same cell. `[unclosed]` appears only for a broken marker pair, and `unclaimed: N lines` appears when coverage is short.
- `cellsmith_bug_report` writes a server-stamped Markdown report under `~/.cellsmith/bug_reports` (override with `--bug-report-dir`). Reports stay out of the target repo and reject pasted source.

## 0.1.3

First release published to PyPI.

- AST cell annotation and fail-closed transactional patching for Python, YAML, TypeScript/TSX, JavaScript/JSX, Java, Rust, and Go
- Dynamic call-graph reads, workspace-confined test runners, and chain-aware MCP batching
- MCP stdio server via `cellsmith mcp` and `cellsmith-mcp`, with the MCP SDK installed by default
- Built wheels include `tools.yaml` and the `templates/` assets the runtime loads
