# filepath: src/cellsmith/smoke.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Post-patch startup verification: automatic `--help` probes and custom smoke commands."""
# %% [module:init:end]

# %% [imports:start]
import ast
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

from cellsmith.annotator import is_main_guard
# %% [imports:end]

# %% [module:init:2:start]
_CLI_MODULES = frozenset({"argparse", "optparse", "click", "typer", "docopt", "fire"})
_CLI_NAMES = frozenset({"ArgumentParser", "OptionParser", "parse_args"})
_TEST_RUNNERS = frozenset({"unittest", "pytest"})
# %% [module:init:2:end]


# %% [func:_guard_invokes_test_runner:start]
def _guard_invokes_test_runner(guard_stmt: ast.If) -> bool:
    for node in ast.walk(guard_stmt):
        if isinstance(node, ast.Call):
            fn = node.func
            if (
                isinstance(fn, ast.Attribute)
                and fn.attr == "main"
                and isinstance(fn.value, ast.Name)
                and fn.value.id in _TEST_RUNNERS
            ):
                return True
    return False
# %% [func:_guard_invokes_test_runner:end]


# %% [func:detect_cli_help_capable:start]
def detect_cli_help_capable(filepath: Path) -> bool:
    """True when `filepath` has a CLI-oriented `__main__` guard suitable for `--help`."""
    if filepath.suffix != ".py" or not filepath.is_file():
        return False
    try:
        tree = ast.parse(filepath.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return False

    guards = [stmt for stmt in tree.body if is_main_guard(stmt)]
    if not guards:
        return False
    if any(_guard_invokes_test_runner(g) for g in guards):
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(alias.name.split(".")[0] in _CLI_MODULES for alias in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in _CLI_MODULES:
                return True
        elif isinstance(node, ast.Attribute) and node.attr in _CLI_NAMES:
            return True
        elif isinstance(node, ast.Name) and node.id in _CLI_NAMES:
            return True
    return False
# %% [func:detect_cli_help_capable:end]


# %% [func:_build_smoke_env:start]
def _build_smoke_env(target_dir: Path) -> dict:
    env = os.environ.copy()
    extra_paths = [str(target_dir.resolve())]
    src_dir = target_dir.resolve() / "src"
    if src_dir.is_dir():
        extra_paths.insert(0, str(src_dir))
    existing = env.get("PYTHONPATH")
    if existing:
        extra_paths.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(extra_paths)
    return env
# %% [func:_build_smoke_env:end]


# %% [func:_compact_tail:start]
def _compact_tail(text: str, max_lines: int = 8, max_chars: int = 800) -> str:
    lines = [ln.rstrip() for ln in text.strip().splitlines() if ln.strip()]
    if not lines:
        return ""
    tail = "\n".join(lines[-max_lines:])
    return tail if len(tail) <= max_chars else tail[-max_chars:]
# %% [func:_compact_tail:end]


# %% [func:run_help_smoke_test:start]
def run_help_smoke_test(
    filepath: Path,
    target_dir: Path,
    *,
    timeout: int = 8,
) -> Tuple[bool, str]:
    """Execute `python <filepath> --help` and report startup health."""
    try:
        rel = filepath.resolve().relative_to(target_dir.resolve()).as_posix()
    except ValueError:
        rel = filepath.name

    try:
        proc = subprocess.run(
            [sys.executable, str(filepath), "--help"],
            cwd=str(target_dir),
            env=_build_smoke_env(target_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"Smoke [--help {rel}] FAILED - timed out after {timeout}s"
    except OSError as err:
        return False, f"Smoke [--help {rel}] FAILED - {err}"

    if proc.returncode == 0:
        return True, f"Smoke [--help {rel}] OK - exited 0"

    detail = _compact_tail(proc.stderr or proc.stdout)
    suffix = f": {detail}" if detail else ""
    return False, f"Smoke [--help {rel}] FAILED - exit {proc.returncode}{suffix}"
# %% [func:run_help_smoke_test:end]


# %% [func:run_smoke_command:start]
def run_smoke_command(
    cmd: str,
    target_dir: Path,
    *,
    timeout: int = 30,
) -> Tuple[bool, str]:
    """Execute a configured smoke-test command inside `target_dir`."""
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(target_dir),
            env=_build_smoke_env(target_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"Smoke [{cmd}] FAILED - timed out after {timeout}s"
    except OSError as err:
        return False, f"Smoke [{cmd}] FAILED - {err}"

    output = _compact_tail(proc.stdout + ("\n" + proc.stderr if proc.stderr else ""))
    if proc.returncode == 0:
        tail_block = f"\n{output}" if output else ""
        return True, f"Smoke [{cmd}] OK - exited 0{tail_block}"
    tail_block = f"\n{output}" if output else ""
    return False, f"Smoke [{cmd}] FAILED - exit {proc.returncode}{tail_block}"
# %% [func:run_smoke_command:end]


# %% [func:run_post_patch_smoke:start]
def run_post_patch_smoke(
    touched_files: Iterable[Path],
    target_dir: Path,
    *,
    auto_help: bool = True,
    smoke_cmd: Optional[str] = None,
    help_timeout: int = 8,
    cmd_timeout: int = 30,
) -> List[Tuple[bool, str]]:
    """Run automatic `--help` probes on touched CLI scripts and an optional command."""
    outcomes: List[Tuple[bool, str]] = []
    if auto_help:
        for filepath in sorted({p for p in touched_files if p.exists()}):
            if detect_cli_help_capable(filepath):
                outcomes.append(run_help_smoke_test(filepath, target_dir, timeout=help_timeout))
    if smoke_cmd:
        outcomes.append(run_smoke_command(smoke_cmd, target_dir, timeout=cmd_timeout))
    return outcomes
# %% [func:run_post_patch_smoke:end]

# %% [func:_resolve_workspace_python:start]
def _resolve_workspace_python(
    target_dir: Path,
    explicit_python: Optional[Path] = None,
) -> str:
    """Resolve the workspace virtualenv Python interpreter, falling back to `sys.executable`."""
    if explicit_python is not None:
        return str(explicit_python)
    root = target_dir.resolve()
    candidates = (
        (
            root / ".venv" / "Scripts" / "python.exe",
            root / "venv" / "Scripts" / "python.exe",
            root / ".venv" / "bin" / "python",
            root / "venv" / "bin" / "python",
        )
        if os.name == "nt"
        else (
            root / ".venv" / "bin" / "python",
            root / "venv" / "bin" / "python",
            root / ".venv" / "Scripts" / "python.exe",
            root / "venv" / "Scripts" / "python.exe",
        )
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable
# %% [func:_resolve_workspace_python:end]


# %% [func:_truncate_output:start]
def _truncate_output(text: str, max_chars: int = 12000) -> str:
    """Preserve head failures and tail summary when pytest output exceeds `max_chars`."""
    cleaned = text.strip()
    if len(cleaned) <= max_chars:
        return cleaned
    head_budget = int(max_chars * 0.4)
    tail_budget = max_chars - head_budget
    dropped = len(cleaned) - head_budget - tail_budget
    return (
        f"{cleaned[:head_budget].rstrip()}\n\n"
        f"... [truncated {dropped} chars] ...\n\n"
        f"{cleaned[-tail_budget:].lstrip()}"
    )
# %% [func:_truncate_output:end]


# %% [func:run_pytest_command:start]
def run_pytest_command(
    args: Sequence[str],
    target_dir: Path,
    *,
    python_executable: Optional[Path] = None,
    timeout: int = 120,
    max_chars: int = 12000,
) -> Tuple[Optional[int], str]:
    """Execute `python -m pytest` inside `target_dir` without shell expansion."""
    python_bin = _resolve_workspace_python(target_dir, python_executable)
    cmd = [python_bin, "-m", "pytest", *args]
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            cwd=str(target_dir),
            env=_build_smoke_env(target_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as err:
        partial = ""
        out_str = (
            err.stdout.decode("utf-8", errors="replace")
            if isinstance(err.stdout, bytes)
            else (err.stdout or "")
        )
        err_str = (
            err.stderr.decode("utf-8", errors="replace")
            if isinstance(err.stderr, bytes)
            else (err.stderr or "")
        )
        combined = (out_str + ("\n" + err_str if err_str else "")).strip()
        if combined:
            partial = "\n\n" + _truncate_output(combined, max_chars=max_chars)
        return None, f"pytest timed out after {timeout}s{partial}"
    except OSError as err:
        return None, f"Failed to launch pytest ({python_bin}): {err}"

    combined = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, _truncate_output(combined, max_chars=max_chars)
# %% [func:run_pytest_command:end]
