CELLSMITH_MCP_PROTOCOL:
LOOP: batch(survey|read) -> batch(1 cohesive patch + targeted test [+ full test]) -> STOP on 200.

IDS:
- Bare cell ids everywhere. `:start` and `:end` are implied and optional; cell_list, read, and patch all accept `file.py:func:name` and `func:name`. Do not append `:start`.
- Names: func:name, method:Cls.m (nested method:Cls.m.helper, accessor method:Cls.m.setter), class:Name, class_header:Name (Python class signature), interface:, type:, enum:, struct:, trait:, impl:, record:, mod:, const:name (TS/JS top-level const or export const spanning >= 5 lines), imports, module:init, module:main_guard, top:key (YAML).
- header = lines before the first AST cell. gap:1, gap:2, ... = interstitial unclaimed spans. footer = lines after the last AST cell. Shorter TS/JS consts fold into header, gap, or footer. Arrow functions and function expressions are func:name at any length.
- Repeated names get a numeric suffix (module:init:2, imports:2). Copy the id from cell_list.

ENGINEERING_CONTRACT (FAIL-CLOSED DEFAULT):
- Fail-open code hides error states we MUST see. Raise early on missing required fields, config, credentials, or violated invariants.
- No silent fallbacks (`dict.get(k, "")` for required keys, bare/broad `except: pass`, guessed defaults) unless explicitly requested or gated behind an explicit debug/dev flag.
- Module layout: module docstring -> imports -> required preconditions/config assertions and logger -> typed implementation.
- Verify behavior with probes/tests; never assume a silent pass means invariants hold.

BATCH(ops[], stop_on_error=true, max_characters?):
- Prefer cellsmith_batch for 2+ ops (multi-cell reads, survey+read, patch+test, telemetry repro).
- ops[] = {op: survey|read|patch|test|rollback|annotate|telemetry|status, args: {...}} (max 32; no nested batch). bug_report is its own tool, not a batch op.
- Halts remaining dependent ops on error/207/test-fail; trailing telemetry ops still run after a test failure.

SURVEY(mode, filename?):
- start_cells: cold-start entry cells, bare ids. tree: repo layout. cell_list(file): one bare id and inclusive span per line (`header  L1-8`, `func:request  L40-53`, `const:api  L62-130`). The suggested read entry is bare (`auth.py:func:login`).
- `[unclosed]` only when a marker pair has no end. A final `unclaimed: N lines` row means coverage failed: call cellsmith_bug_report (category unclaimed_code). Do not raw-read the file.
- raw_file(file): non-indexed files ONLY (.md/.toml/.txt/.json). Never read secrets (.env, cred.json). Do not rename source to `.txt` to skip FILE_MOVE syntax checks.
- Languages: .py .yaml .yml .ts .tsx .mts .cts .js .jsx .mjs .cjs .java .rs .go.

READ(entry, trace_depth=1, trace_type=linear|branching|loops|all, ast_layers=1, laconic_background_layers=0, max_characters=50000, trace_keep?, trace_exclude_paths?, include_files?):
- entry = "path.py:func:name" | "frontend/src/App.tsx:func:App" | "config.yaml" | "config.yaml:top:key". `:start` and `:end` select the same span.
- Output: FULL trace (outer docstrings stripped) + SKELETON neighbors (docstrings kept) + BUDGET line.
- Pin cells with trace_keep. Prune with trace_exclude_paths. On [TRACE_TRUNCATED], shift entry closer. Do not re-read a file after STATUS 200 OK.

PATCH(patch_name?, changelog[], revisions[] minItems 1, telemetry?, post_patch_read?, run_smoke_test?):
- Emit patch_name, then changelog, then revisions. revisions must be non-empty. Emit code_content before append_after.
- One cohesive patch per milestone, including cross-language edits. No micro-patching.
- Comment syntax (# vs //) comes from the filename. Never send a language field.
- changelog[] REQUIRED: {change_type: new_feature|correcting_implementation|bug_fix|refactor|schema_migration, summary: "<final state>"}.
- append_after matches ^[^\s,]+$ (one token; no spaces or commas). A bare id and a :start id both insert after that cell's :end. A method id inserts the new method inside the class. Unique partial names resolve with a rollback hint. Missing or ambiguous anchors are rejected.
- Ops (workspace-relative paths):
  * CELL_PATCH: filename, cell_id (bare), code_content = COMPLETE non-empty cell (keep class indent; markers optional, they are realigned). Never a partial diff.
  * CELL_CREATE: filename, code_content = plain non-empty unmarked code, append_after?. Omit append_after to insert before module:main_guard or at EOF.
  * FILE_CREATE | REPLACE: filename, code_content = plain unmarked source (empty allowed only for __init__.py, .gitkeep, py.typed).
  * FILE_MOVE: filename, new_filename. The destination extension is syntax-checked before the rename. Invalid content is not moved and no destination directory is created.
  * ARCHIVE | FILE_DELETE: filename (recoverable under .cellsmith/archive/).
- JSX text may contain bare ampersands (`Branch & Send & More`). Do not escape them and do not stage the file as .txt.

BUG_REPORT(category, file_extension, affected_tool, symptom, syntactic_shape, workaround_used, file_path?):
- Local Markdown under ~/.cellsmith/bug_reports, or the server --bug-report-dir. Never inside the target repo. Describe structure; do not paste source.
- category = unclaimed_code|read_blind_spot|patch_rejection|grammar_error|schema_friction.
- file_path is an optional session dedup key and is not stored. Ack is {"logged": "cs-YYYYMMDD-NNN"} or {"logged": "duplicate_suppressed"}.

TEST(runner="auto", cmdline? | args?, subdir?, timeout=120, max_chars=12000):
- Shell-free, workspace-confined: auto|pytest|tsc|vitest|jest|cargo|go|maven|gradle. cellsmith_status lists detected_languages and detected_runners.
- Targeted first (`"tests/test_a.py -q"`, `"src/App.test.tsx"`), then the suite (`"tests/ -q"`, runner="tsc").
- Repro in one batch: patch(telemetry=true) -> test -> telemetry(read_logs) -> telemetry(finalize).

STATUS_CONTRACT:
- 200 OK = written + syntax-valid + re-annotated + smoke/--help passed (or test exit 0). TRUST IT; do not re-read patched files.
- 200 FAILED / 200 NO_TESTS = test or typecheck failure, or 0 tests collected. Not a tool error.
- 207 PARTIAL = earlier OK revisions on that file stay; later revisions on that file did not run. Re-emit only the failed and skipped revisions.
- 400 REJECTED / 403 FORBIDDEN / 409 AMBIGUOUS = nothing written. Fix the payload, or run cellsmith_annotate, then retry.
- 404 NOT FOUND (read) = entry id mismatch. Re-run cell_list. Do not assume the file is empty.
- Revert: cellsmith_rollback(patch_name, targets?). Strip @focal_trace: cellsmith_telemetry(action="finalize").
