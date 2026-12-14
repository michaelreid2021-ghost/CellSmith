CELLSMITH_MCP_PROTOCOL:
LOOP: batch(survey|read) -> batch(1 cohesive patch + targeted test [+ full test]) -> STOP on 200.

ENGINEERING_CONTRACT (FAIL-CLOSED DEFAULT):
- Fail-open code hides error states we MUST see. Raise early with actionable guidance on missing required fields, config, credentials, or violated invariants.
- No silent fallbacks (`dict.get(k, "")` for required keys, bare/broad `except: pass`, guessed defaults) unless explicitly requested or gated behind an explicit debug/dev flag.
- Module layout: module docstring -> imports -> required preconditions/config assertions & logger -> typed implementation. Never silently relax production defaults.
- Verify behavior with probes/tests; never assume a silent pass means invariants hold.

BATCH(ops[], stop_on_error=true, max_characters?):
- Prefer cellsmith_batch whenever issuing 2+ ops in a turn (multi-cell reads, survey+read, patch+test, or telemetry repro).
- ops[] = {op: survey|read|patch|test|rollback|annotate|telemetry|status, args: {...}} (max 32; no nested batch).
- Halts remaining dependent ops on error/207/test-fail; trailing telemetry ops still run after a test failure.

SURVEY(mode, filename?):
- start_cells: cold-start entrypoints. tree: repo layout. cell_list(file): one bare cell id and inclusive span per line (`header  L1-8`, `func:request  L40-53`, `const:api  L62-130`) for any LanguageSpec file (.py/.yaml/.yml/.ts/.tsx/.js/.jsx/.java/.rs/.go).
- Every non-blank line is a cell. `header` is the span before the first AST cell, `gap:N` is an interstitial span, `footer` is the trailing span. A top-level TS/JS `const`/`export const` of >= 5 lines is `const:<name>`; shorter consts fold into header/gap/footer. Arrow functions and function expressions are `func:<name>`.
- `[unclosed]` appears only for a broken marker pair. A final `unclaimed: N lines` row means coverage failed: call cellsmith_bug_report (category unclaimed_code) and do not raw-read the file.
- raw_file(file): non-indexed files ONLY (.md/.toml/.txt/.json). Never read secrets (cred.json, .env). Do not rename source to `.txt` to bypass FILE_MOVE syntax checks.
- Repeated block names get numeric suffixes (module:init:2, imports:2); always use exact IDs from cell_list.

READ(entry, trace_depth=1, trace_type=linear|branching|loops|all, ast_layers=1, max_characters=50000, trace_keep?, trace_exclude_paths?, include_files?):
- entry = "path.py:func:name" or "path.py:func:name:start" | "frontend/src/App.tsx:func:App" | "config.yaml". A bare id reads the whole :start..:end span.
- Output: FULL trace (outer docstrings stripped) + SKELETON neighbors (docstrings kept) + BUDGET line.
- Pin extra cells via trace_keep or wrap multiple reads in cellsmith_batch; prune noise via trace_exclude_paths; on [TRACE_TRUNCATED], shift entry closer.

PATCH(patch_name?, changelog[], revisions[] minItems 1, telemetry?, post_patch_read?):
- Emit patch_name and changelog before revisions. revisions must be non-empty.
- Batch ALL cohesive milestone edits into ONE patch (cross-language edits allowed in one transaction). No micro-patching.
- Comment syntax (# vs //) is inferred from filename via LanguageSpec; never emit a language field.
- changelog[] REQUIRED: {change_type: new_feature|correcting_implementation|bug_fix|refactor|schema_migration, summary: "<final state>"}.
- Ops (all paths workspace-relative). Emit code_content before append_after. append_after matches ^[^\s,]+$ (one token; no comma dumps):
  * CELL_PATCH: filename, cell_id (bare ID "func:x", "method:C.m", "const:api", "imports", "header"; ":start" optional), code_content = COMPLETE non-empty cell (preserve class indent; never partial diff). A bare id is the whole cell.
  * CELL_CREATE: filename, code_content = plain non-empty unmarked code, append_after? (bare id resolves to that cell's :end, including a method id when inserting another method inside the class; ":start" also resolves to :end; unique partial names resolve with a rollback hint; omit for before main_guard/EOF). Missing or ambiguous anchors are rejected.
  * FILE_CREATE | REPLACE: filename, code_content = plain non-empty unmarked code (empty allowed only for __init__.py/.gitkeep/py.typed).
  * FILE_MOVE: filename, new_filename. Destination-extension syntax is checked before the rename; an invalid .txt -> .tsx move leaves the tree unchanged.
  * ARCHIVE | FILE_DELETE: filename (both recoverable in .cellsmith/archive/).

BUG_REPORT(category, file_extension, affected_tool, symptom, syntactic_shape, workaround_used, file_path?):
- Local only. Files land in ~/.cellsmith/bug_reports (server --bug-report-dir), never in the target repo. Describe structure; do not paste source. file_path is an optional dedup key and is not stored.
- category = unclaimed_code|read_blind_spot|patch_rejection|grammar_error|schema_friction.
- Ack is {"logged": "cs-YYYYMMDD-NNN"} or {"logged": "duplicate_suppressed"}.

TEST(runner="auto", cmdline? | args?, subdir?, timeout=120, max_chars=12000):
- Workspace-confined, shell-free runners: auto|pytest|tsc|vitest|jest|cargo|go|maven|gradle. Check cellsmith_status for detected_languages and detected_runners.
- Iterate on targeted tests (`"tests/test_a.py -q"`, `"src/App.test.tsx"`), then full suite (`"tests/ -q"`, `runner="tsc"`).
- Debug loop in one batch: patch(telemetry=true) -> test(repro) -> telemetry(read_logs) -> telemetry(finalize).

STATUS_CONTRACT:
- 200 OK = patch written + AST-valid + re-annotated + smoke/--help passed (or test exit 0). TRUST IT; do NOT re-read patched files.
- 200 FAILED / 200 NO_TESTS = normal test/typecheck failure or 0 tests collected (not a tool error).
- 207 PARTIAL = prior OK ops persisted; error halted remaining ops on THAT file (or remaining batch steps). Re-emit ONLY failed + skipped ops.
- 400 REJECTED / 403 FORBIDDEN / 409 AMBIGUOUS = nothing written. Fix args/paths or run cellsmith_annotate, then retry.
- 404 NOT FOUND (read) = entry key mismatch; re-run cell_list for exact ID—do not assume the file is empty.
- Revert: cellsmith_rollback(patch_name, targets?). Strip @focal_trace: cellsmith_telemetry(action="finalize").
