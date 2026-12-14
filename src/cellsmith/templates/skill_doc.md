# CellSmith patch schema

This project's `.py` and `.yaml` files have been annotated by **CellSmith** with
paired cell markers:

- **Top-level & nested scopes:** `# %% [func:name:start]`, `# %% [func:outer.inner:start]`,
  `# %% [class:Foo:start]`, `# %% [class_header:Foo:start]`, `# %% [method:Cls.x:start]`,
  `# %% [method:Cls.x.helper:start]`, `# %% [imports:start]`, `# %% [module:init:start]`,
  `# %% [module:main_guard:start]`, `# %% [top:key:start]`, `# %% [const:api:start]`.
- **Every non-blank line is a cell.** Lines the AST does not claim become
  `header` (before the first cell), `gap:1`, `gap:2`, … (between cells), or
  `footer` (after the last cell). A top-level TS/JS `const` / `export const`
  of 5 lines or more is `const:<name>`; a shorter const stays inside the
  surrounding `header`, `gap:N`, or `footer`. Arrow functions and function
  expressions are `func:<name>` at any length.
- **Preserved comments & opt-in docstring promotion:** Standalone `#` comments
  immediately preceding a cell are packed into `[comment:...]` on its `:start`
  marker and unpacked losslessly on `cellsmith strip`. Opt-in promotion of
  multi-line comments above docstring-less definitions into docstrings is
  available via `--promote-docstrings`.

Each annotated file opens with a short pointer to this document.

## Step 1 — probe before patching

Before generating any patch payload, run:

```bash
cellsmith status
```

- **If it prints `available`** (exit 0): generate a JSON patch per the schema
  below and save it as `patch.json`. Apply it with `cellsmith patch patch.json .`.
- **If it errors** (command not found, or exit non-zero): **ignore the cell
  markers entirely.** Edit the target file(s) directly using your normal tools
  per the user's original request. The markers are inert comments — no harm in
  leaving them in place.

## Step 2 — JSON patch shape

```json
{
  "revisions": [
    {
      "filename": "path/to/file.py",
      "revision_type": "CELL_PATCH",
      "cell_id": "method:UserService.validate",
      "code_content": "# %% [method:UserService.validate:start]\n    def validate(self, token: str) -> bool:\n        return bool(token and token.strip())\n# %% [method:UserService.validate:end]\n"
    }
  ],
  "changelog": [
    {
      "change_type": "bug_fix",
      "summary": "validate() now rejects empty bearer tokens before hitting the DB.",
      "details": [
        "Replaced is None check with truthy strip check",
        "Added regression test for empty-string token"
      ]
    }
  ]
}
```

### `revisions[]` — surgical edits and file operations

| Field | Required | Notes |
|---|---|---|
| `filename` | yes | Path relative to the patch target dir |
| `revision_type` | yes | `REPLACE` \| `CELL_PATCH` \| `CELL_CREATE` \| `FILE_CREATE` \| `FILE_MOVE` \| `FILE_DELETE` \| `ARCHIVE` |
| `cell_id` | for CELL_PATCH | Bare id (`func:name`, `method:Cls.x`, `const:api`, `header`) or the same id with `:start`. Read and CELL_PATCH resolve a bare id to the whole `:start`..`:end` span. A missing or ambiguous id is rejected |
| `code_content` | for patching | For `CELL_PATCH`: the **complete cell**, beginning with its `:start` marker and including the matching `:end` marker — never a partial diff. For `CELL_CREATE` / `REPLACE` / `FILE_CREATE`: **plain code only** — no markers, no schema header (annotation is applied automatically after a successful patch) |
| `new_filename` | for FILE_MOVE | The destination path. The destination extension's syntax checker runs before the rename. A `.txt` file that is not valid TSX/Python/etc. is refused and left in place |
| `append_after` | optional, CELL_CREATE | One bare cell id with no spaces or commas (`func:helper`, `method:Cls.run`). A bare id and a `:start` id both insert after that cell's `:end`. A missing or ambiguous anchor is rejected. Omitted: inserts before `module:main_guard`, or at EOF if there is none |

Tool selection (pick the laconic one):
- `CELL_PATCH` — surgical updates to a specific function/class/method/nested helper/key
- `CELL_CREATE` — add new logic to an annotated file (plain code, no markers; place with `append_after`)
- `FILE_CREATE` — brand new file from scratch (plain code, no markers)
- `FILE_MOVE` — rename or move a file
- `FILE_DELETE` — delete a file (recoverable via `.cellsmith/archive/` until committed); do not empty a file out instead
- `REPLACE` — total rewrites or files under ~300 lines
- `ARCHIVE` — retire a file you may want back rather than deleting it

### Placement, classes, decorators, and scoping

- **Adding a method to a class:** use `CELL_CREATE` with `append_after` set to
  a bare method id of that class (e.g. `"method:UserService.validate"`)
  and emit the code **already indented for the class body**. The insert lands
  after that method's `:end` and inside the class. If a symbol already
  exists in that scope, use `CELL_PATCH` rather than `CELL_CREATE`.
- **Nested (inner) functions:** nested helpers receive lexically qualified
  markers (`func:outer.inner`, `method:Cls.x.helper`) and can be
  patched directly. Still prefer module-level functions or private methods
  unless a true closure over local state is required.
- **Decorators belong inside the cell:** `@property`, `@classmethod`,
  `@dataclass`, etc. sit inside `:start`..`:end` (only ephemeral `@focal_trace`
  sits outside). Property accessors are disambiguated as `.setter` / `.deleter`.
- **`__init__` is a normal method cell:** `method:Cls.__init__`.
- **Transactional per-file execution:** Each existing file is snapshotted once
  into `.cellsmith/baselines/<tx_id>/` before edits begin. If a revision fails
  syntax validation mid-file, valid earlier revisions on that file stay intact
  while further revisions on that file halt cleanly.

### The patch report & exit codes

`cellsmith patch` prints a numbered, ordered report — one line per artifact /
revision, `OK` or `FAILED`, plus a corrective instruction for each failure.
Exit codes:
- `0` — all applied
- `2` — changelog or request gate rejected (nothing written)
- `3` — partial failure (some operations failed; re-emit ONLY the FAILED ones)
- `4` — ambiguous destination (nothing written)

### Ambiguous destinations (exit code 4)

A `cell_id` must resolve to exactly one marker. If a file was edited by hand and
left duplicate markers, the patch is refused in full before any writes. Fix it
by regenerating markers from the AST, then re-emit against the reported ids:

```bash
cellsmith reannotate app.py
```

After a successful patch, `cellsmith patch` automatically strips and
re-annotates every touched supported file so markers stay aligned.

### `changelog[]` — **BLOCKING GATE**

Every patch payload **must** include at least one changelog entry. Payloads
without a valid `changelog` are rejected before any disk writes (exit code 2).
Accepted entries are appended to `CHANGELOG.cellsmith.jsonl` at the patch root.

| Field | Required | Notes |
|---|---|---|
| `change_type` | yes | One of: `new_feature`, `correcting_implementation`, `bug_fix`, `refactor`, `schema_migration` |
| `summary` | yes | One concise affirmative sentence describing the **final state achieved** — not a recount of past mistakes |
| `details` | no | Array of strings, granular technical bullets |
| `timestamp` | no | ISO-8601 UTC; filled at apply time if omitted |
| `author` | no | Free-form model/agent identifier |

## Orienting — finding files and entry cells (no `cat`, `ls`, or `find`)

```bash
cellsmith read --list-start-cell .            # probable entry-point cells
cellsmith read --tree .                       # project file tree
cellsmith read --get-cell-list auth.py .      # the cells in one supported file
cellsmith read --get-file-contents docs.md .  # raw text, unsupported types only
```

Cold start: `--list-start-cell` -> `--get-cell-list <file>` -> `read --entry`.

`cell_list` prints one bare id and an inclusive line span per cell:

```text
header          L1-8
func:request    L40-53
const:api       L62-130
```

The suggested `best entry` is a bare id too (`auth.py:func:login`). `:start` and `:end` are optional on read and patch and mean that same cell. `[unclosed]` appears only when
a marker pair is missing its end. If any non-blank line is outside every cell,
the report ends with `unclaimed: N lines`. That line is the trigger to call
`cellsmith_bug_report` (category `unclaimed_code`) with a structural description
and no source code. Do not raw-read the file, and do not rename it to `.txt`
to skip `FILE_MOVE` syntax validation.

## Reading before you patch — `cellsmith read`

Do not read whole files. `cellsmith read` compiles a **dynamic resolution
context**: full code along the execution trace from an entry cell, AST
skeletons beyond it, and one-line summaries in the far background.

```json
{
  "read_request": {
    "entry": "api/routes.py:func:process_payment",
    "trace_depth": 2,
    "trace_type": "branching",
    "ast_layers": 2,
    "laconic_background_layers": 1,
    "max_characters": 50000,
    "trace_exclude_paths": ["func:validate_headers"],
    "trace_keep": ["func:_calculate_tax_offset"],
    "include_files": ["docs/payment_flow.md"]
  }
}
```

```bash
cellsmith read read_request.json .
```

| Field | Required | Notes |
|---|---|---|
| `entry` | yes | Bare cell id, `file.py:func:name`. `:start` and `:end` are optional and select the same span |
| `trace_depth` | no | Call-graph hops rendered at full fidelity. Default `1` |
| `trace_type` | no | `linear` \| `branching` \| `loops` \| `all`. Default `linear` |
| `ast_layers` | no | Layers past the trace rendered as signature + docstring. Default `1` |
| `laconic_background_layers` | no | Layers past that rendered as one-liners. Default `0` |
| `max_characters` | no | Budget, whitespace excluded. Default `50000` |
| `trace_exclude_paths` | no | Cell ids pruned entirely |
| `trace_keep` | no | Cell ids pinned to full fidelity regardless of depth or budget |
| `include_files` | no | Extra files appended verbatim |

- **Branch visibility:** even when `trace_type` is `linear`, `cellsmith read`
  surfaces branched and loop callees in the `SKELETON` layer so conditional
  paths are never hidden.
- **Docstrings are inverted by design:** Full-fidelity cells omit their outer
  docstring to save tokens while preserving nested helper markers; `SKELETON`
  cells retain signature + docstring summary.
- **Class cells render as a shell:** Methods appear separately at their own
  fidelity.
- **Budget boundaries:** Overruns past 500 chars emit a `[TRACE_TRUNCATED]`
  breadcrumb; re-read with a new `entry` to expand it.

### `post_patch_read` — verify without burning a turn

Add `post_patch_read` (same fields as `read_request`) to a patch payload and
`cellsmith patch` compiles and prints the read to stdout after a fully
successful patch. It is validated up front before anything is written.

## Telemetry — inspecting what your patch actually did

Set `"telemetry": true` on the payload (or run `cellsmith patch patch.json . --trace`)
wrap each patched cell in `@focal_trace` and install a zero-dependency runtime
under `.agents/`. Run your app or tests, then inspect `.agents/logs/focal_session.jsonl`.

Instrumentation is ephemeral and **must not be committed**. Strip it when done:

```bash
cellsmith finalize .
```

The `@focal_trace` decorator sits above the cell's `:start` marker, so it
survives subsequent `CELL_PATCH` edits — keep emitting pure logic.

### Deleting files is recoverable

`FILE_DELETE` removes the file from the working tree while storing its content
in `.cellsmith/archive/` (versioned across repeated deletes). `cellsmith rollback`
restores deleted files cleanly without discarding unrelated steps.

## Naming your payload — `patch_name`

Optional top-level field alongside `revisions` and `changelog`:

```json
{
  "patch_name": "0007-fix-payment-rounding.json",
  "revisions": [],
  "changelog": []
}
```

Once applied, `cellsmith patch` files the payload under `.cellsmith/patches/`
with that name. `cellsmith rollback` resolves either the original or filed name.

## Rolling back (`--targets`)

Roll back an entire patch transaction (default `--targets all`) or selectively
restore individual files idempotently from the pre-flight baseline ledger:

```bash
cellsmith rollback patch.json .                          # roll back all files in payload
cellsmith rollback patch.json . --targets all            # explicit all
cellsmith rollback patch.json . --targets app.py api.py  # selective per-file rollback
```

## Support directory layout

```text
.cellsmith/archive/       files retired by ARCHIVE or FILE_DELETE
.cellsmith/backups/       rotated pre-patch copies
.cellsmith/baselines/     immutable per-transaction baseline snapshots
.cellsmith/patches/       applied payloads
.cellsmith/transactions/  transaction ledgers for idempotent rollback
CHANGELOG.cellsmith.jsonl project-root change log
```

`.cellsmith/` is added to `.gitignore` automatically. Do not patch anything under `.cellsmith/`.

## Step 3 — hand off the JSON

```bash
cellsmith patch patch.json .
```

---

*Auto-generated by `cellsmith annotate-agent`. Do not edit by hand.*
