# filepath: src/cellsmith/workspace.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Support directories and transaction ledger for a patched project.

Everything CellSmith keeps for its own bookkeeping lives under `.cellsmith/`:

    .cellsmith/archive/       files retired by ARCHIVE or FILE_DELETE
    .cellsmith/backups/       rotated pre-patch copies
    .cellsmith/baselines/     immutable per-transaction baseline snapshots
    .cellsmith/patches/       payloads that have been processed
    .cellsmith/transactions/  transaction manifests for idempotent rollback
"""
# %% [module:init:end]

# %% [imports:start]
import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional
# %% [imports:end]

# %% [module:init:2:start]
SUPPORT_DIR = ".cellsmith"
ARCHIVE_DIRNAME = "archive"
BACKUPS_DIRNAME = "backups"
BASELINES_DIRNAME = "baselines"
PATCHES_DIRNAME = "patches"
TRANSACTIONS_DIRNAME = "transactions"
PATCH_INDEX_FILENAME = "index.jsonl"

# Written into .gitignore when the support tree is first created.
IGNORE_ENTRIES = ("%s/" % SUPPORT_DIR,)
# %% [module:init:2:end]


# %% [func:support_root:start]
def support_root(root: Path) -> Path:
    return root / SUPPORT_DIR
# %% [func:support_root:end]


# %% [func:archive_dir:start]
def archive_dir(root: Path) -> Path:
    return support_root(root) / ARCHIVE_DIRNAME
# %% [func:archive_dir:end]


# %% [func:backups_dir:start]
def backups_dir(root: Path) -> Path:
    return support_root(root) / BACKUPS_DIRNAME
# %% [func:backups_dir:end]


# %% [func:baselines_dir:start]
def baselines_dir(root: Path) -> Path:
    return support_root(root) / BASELINES_DIRNAME
# %% [func:baselines_dir:end]


# %% [func:patches_dir:start]
def patches_dir(root: Path) -> Path:
    return support_root(root) / PATCHES_DIRNAME
# %% [func:patches_dir:end]


# %% [func:transactions_dir:start]
def transactions_dir(root: Path) -> Path:
    return support_root(root) / TRANSACTIONS_DIRNAME
# %% [func:transactions_dir:end]


# %% [func:_relative_to_root:start]
def _relative_to_root(filepath: Path, root: Path) -> Path:
    """`filepath` relative to `root`, falling back to its bare name."""
    try:
        return filepath.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return Path(filepath.name)
# %% [func:_relative_to_root:end]


# %% [func:backup_path:start]
def backup_path(filepath: Path, root: Path, index: int = 0) -> Path:
    """Where the `index`-th backup of `filepath` lives."""
    relative = _relative_to_root(filepath, root)
    suffix = ".bak" if index == 0 else (".bak.%d" % index)
    return backups_dir(root) / relative.parent / (relative.name + suffix)
# %% [func:backup_path:end]


# %% [func:legacy_backup_path:start]
def legacy_backup_path(filepath: Path, index: int = 0) -> Path:
    """The pre-`.cellsmith` location: a sibling of the source file."""
    suffix = ".bak" if index == 0 else (".bak.%d" % index)
    return filepath.with_suffix(filepath.suffix + suffix)
# %% [func:legacy_backup_path:end]


# %% [func:archive_path:start]
def archive_path(filepath: Path, root: Path, index: int = 0) -> Path:
    """Where an archived copy of `filepath` lives."""
    relative = _relative_to_root(filepath, root)
    if index == 0:
        return archive_dir(root) / relative
    return archive_dir(root) / relative.parent / ("%s.%d" % (relative.name, index))
# %% [func:archive_path:end]


# %% [func:store_in_archive:start]
def store_in_archive(filepath: Path, root: Path) -> Path:
    """Move `filepath` into the archive, ageing any copies already there."""
    destination = archive_path(filepath, root)
    destination.parent.mkdir(parents=True, exist_ok=True)

    index = 1
    while archive_path(filepath, root, index).exists():
        index += 1
    for i in range(index - 1, 0, -1):
        shutil.move(
            str(archive_path(filepath, root, i)),
            str(archive_path(filepath, root, i + 1)),
        )
    if destination.exists():
        shutil.move(str(destination), str(archive_path(filepath, root, 1)))

    shutil.move(str(filepath), str(destination))
    return destination
# %% [func:store_in_archive:end]


# %% [func:restore_from_archive:start]
def restore_from_archive(filepath: Path, root: Path) -> bool:
    """Put the most recent archived copy of `filepath` back, ageing the rest."""
    current = archive_path(filepath, root)
    if not current.exists():
        return False

    filepath.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(current), str(filepath))

    index = 1
    while archive_path(filepath, root, index).exists():
        shutil.move(
            str(archive_path(filepath, root, index)),
            str(archive_path(filepath, root, index - 1)),
        )
        index += 1
    return True
# %% [func:restore_from_archive:end]


# %% [func:ensure_ignored:start]
def ensure_ignored(root: Path) -> None:
    """Make sure `.gitignore` exists and excludes the support directory."""
    gitignore = root / ".gitignore"
    existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
    missing: List[str] = [e for e in IGNORE_ENTRIES if e not in existing.split()]
    if not missing:
        return

    lead_nl = "" if not existing or existing.endswith("\n") else "\n"
    with open(gitignore, "a", encoding="utf-8") as handle:
        handle.write("%s\n# CellSmith support directories\n" % lead_nl)
        for item in missing:
            handle.write("%s\n" % item)
    logging.info("Added %s to %s", ", ".join(missing), gitignore)
# %% [func:ensure_ignored:end]


# %% [func:ensure_support_dirs:start]
def ensure_support_dirs(root: Path, *, ignore: bool = True) -> Path:
    """Create `.cellsmith/` and register it in `.gitignore`."""
    target = support_root(root)
    target.mkdir(parents=True, exist_ok=True)
    if ignore:
        ensure_ignored(root)
    return target
# %% [func:ensure_support_dirs:end]


# %% [func:store_patch_file:start]
def store_patch_file(
    json_file: Path,
    root: Path,
    patch_name: Optional[str] = None,
) -> Optional[Path]:
    """Move a processed payload into `.cellsmith/patches/`."""
    if not json_file.exists():
        return None

    destination_dir = patches_dir(root)
    destination_dir.mkdir(parents=True, exist_ok=True)

    name = sanitize_patch_name(patch_name) if patch_name else json_file.name
    destination = destination_dir / name
    if destination.resolve() == json_file.resolve():
        return destination

    if destination.exists():
        stem, suffix = destination.stem, destination.suffix
        index = 1
        while destination.exists():
            destination = destination_dir / ("%s.%d%s" % (stem, index, suffix))
            index += 1

    original_name = json_file.name
    try:
        shutil.move(str(json_file), str(destination))
    except OSError as err:
        logging.warning("Could not move %s to %s: %s", json_file, destination_dir, err)
        return None
    _record_patch(root, original_name, destination)
    logging.info("Filed patch payload at %s", destination)
    return destination
# %% [func:store_patch_file:end]


# %% [func:patch_index_path:start]
def patch_index_path(root: Path) -> Path:
    return patches_dir(root) / PATCH_INDEX_FILENAME
# %% [func:patch_index_path:end]


# %% [func:_record_patch:start]
def _record_patch(root: Path, original_name: str, destination: Path) -> None:
    """Note where a payload was filed, keyed by the name it arrived under."""
    record = {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "original": original_name,
        "filed": destination.name,
    }
    try:
        with open(patch_index_path(root), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError as err:
        logging.warning("Could not update the patch index: %s", err)
# %% [func:_record_patch:end]


# %% [func:_filed_as:start]
def _filed_as(root: Path, original_name: str) -> Optional[Path]:
    """The most recent filed location for a payload named `original_name`."""
    index = patch_index_path(root)
    if not index.exists():
        return None
    match = None
    try:
        for line in index.read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("original") == original_name:
                match = record.get("filed")
    except OSError:
        return None
    if not match:
        return None
    candidate = patches_dir(root) / match
    return candidate if candidate.exists() else None
# %% [func:_filed_as:end]


# %% [func:filed_patches:start]
def filed_patches(root: Path) -> List[str]:
    """Names of the payloads currently held in `.cellsmith/patches/`."""
    directory = patches_dir(root)
    if not directory.is_dir():
        return []
    return sorted(
        f.name for f in directory.iterdir()
        if f.is_file() and f.name != PATCH_INDEX_FILENAME
    )
# %% [func:filed_patches:end]


# %% [func:sanitize_patch_name:start]
def sanitize_patch_name(name: str) -> str:
    """Reduce `patch_name` to a bare filename ending in `.json`."""
    cleaned = Path(str(name).strip().replace("\\", "/")).name
    cleaned = "".join(c for c in cleaned if c.isalnum() or c in "._- ").strip()
    cleaned = cleaned.replace(" ", "_") or "patch"
    if not cleaned.lower().endswith(".json"):
        cleaned += ".json"
    return cleaned
# %% [func:sanitize_patch_name:end]


# %% [func:find_patch_file:start]
def find_patch_file(json_file: Path, root: Path) -> Path:
    """Resolve a payload path, looking in `.cellsmith/patches/` as a fallback."""
    if json_file.exists():
        return json_file
    filed = patches_dir(root) / json_file.name
    if filed.exists():
        return filed
    recorded = _filed_as(root, json_file.name)
    if recorded is not None:
        logging.info("Using filed payload %s", recorded)
        return recorded
    return json_file
# %% [func:find_patch_file:end]


# %% [func:resolve_tx_id:start]
def resolve_tx_id(
    json_file: Optional[Path] = None,
    patch_name: Optional[str] = None,
) -> str:
    """Deterministic transaction identifier for a patch payload."""
    if patch_name:
        return Path(sanitize_patch_name(patch_name)).stem
    if json_file is not None:
        return Path(sanitize_patch_name(json_file.name)).stem
    return datetime.now(timezone.utc).strftime("tx-%Y%m%dT%H%M%SZ")
# %% [func:resolve_tx_id:end]


# %% [func:baseline_snapshot_path:start]
def baseline_snapshot_path(filepath: Path, root: Path, tx_id: str) -> Path:
    """Immutable pre-transaction snapshot path for `filepath` under `tx_id`."""
    relative = _relative_to_root(filepath, root)
    return baselines_dir(root) / tx_id / relative
# %% [func:baseline_snapshot_path:end]


# %% [func:capture_baseline_snapshot:start]
def capture_baseline_snapshot(
    filepath: Path, root: Path, tx_id: str
) -> Optional[str]:
    """Copy `filepath` once into `.cellsmith/baselines/<tx_id>/`."""
    if not filepath.exists() or not filepath.is_file():
        return None
    dest = baseline_snapshot_path(filepath, root, tx_id)
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(filepath, dest)
    return _relative_to_root(filepath, root).as_posix()
# %% [func:capture_baseline_snapshot:end]


# %% [func:save_transaction:start]
def save_transaction(root: Path, tx_id: str, manifest: dict) -> Path:
    """Persist the pre-flight transaction ledger to `.cellsmith/transactions/`."""
    directory = transactions_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / ("%s.json" % tx_id)
    dest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return dest
# %% [func:save_transaction:end]


# %% [func:load_transaction:start]
def load_transaction(
    root: Path,
    json_file: Optional[Path] = None,
    patch_name: Optional[str] = None,
) -> Optional[dict]:
    """Load a saved transaction manifest matching `patch_name` or `json_file`."""
    directory = transactions_dir(root)
    if not directory.is_dir():
        return None

    candidates: List[str] = []
    if patch_name:
        candidates.append(Path(sanitize_patch_name(patch_name)).stem)
    if json_file is not None:
        candidates.append(Path(sanitize_patch_name(json_file.name)).stem)
        candidates.append(json_file.stem)
        filed = _filed_as(root, json_file.name)
        if filed is not None:
            candidates.append(filed.stem)

    for stem in candidates:
        path = directory / ("%s.json" % stem)
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue

    if json_file is not None:
        needle = json_file.name
        for item in sorted(directory.glob("*.json"), reverse=True):
            try:
                data = json.loads(item.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if data.get("original_file") == needle or data.get("filed_file") == needle:
                return data
    return None
# %% [func:load_transaction:end]
