# filepath: src/cellsmith/runners.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""LanguageSpec-driven, workspace-confined test and typecheck runners (shell=False)."""
# %% [module:init:end]

# %% [imports:start]
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from cellsmith.smoke import _build_smoke_env
# %% [imports:end]

# %% [module:init:2:start]
VALID_RUNNERS = frozenset({"auto", "pytest", "tsc", "vitest", "jest", "cargo", "go", "maven", "gradle"})

_CMD_SHELL_META = frozenset({"&", "|", ";", "<", ">", "%", "^", "`", "\n", "\r"})

_PYTEST_PATH_FLAGS = frozenset({
    "-c", "--config-file", "--rootdir", "--confcutdir", "--basetemp",
    "--ignore", "--junitxml", "--junit-xml", "--log-file", "--cov-config", "--html",
})
_PYTEST_GLOB_FLAGS = frozenset({"--ignore-glob", "--doctest-glob"})
_PYTEST_VALUE_FLAGS = frozenset({
    "-k", "-m", "-p", "-r", "-W", "--pythonwarnings", "--tb", "--maxfail",
    "--durations", "--durations-min", "--capture", "--show-capture", "--color",
    "--code-highlight", "--import-mode", "--junit-prefix", "--log-level",
    "--log-cli-level", "--log-format", "--log-date-format", "--log-cli-format",
    "--log-cli-date-format", "--log-file-level", "--log-file-format",
    "--log-file-date-format", "--verbosity", "-n", "--dist", "--cov",
    "--cov-report", "--cov-fail-under", "--timeout", "--asyncio-mode",
})
_PYTEST_PATH_INI_KEYS = frozenset({"cache_dir", "testpaths", "pythonpath", "log_file"})

_JS_PATH_FLAGS = frozenset({
    "-c", "--config", "--root", "--rootDir", "--dir", "--outputFile",
    "--setupFiles", "--setupFilesAfterEnv", "--globalSetup", "--globalTeardown",
    "--coverageDirectory", "--cacheDirectory",
})
_JS_VALUE_FLAGS = frozenset({
    "-t", "--testNamePattern", "--reporter", "--reporters", "--environment",
    "--pool", "--maxWorkers", "--testTimeout", "--bail", "--shard", "--mode",
    "--project", "--sequence.seed", "--maxConcurrency",
})

_TSC_PATH_FLAGS = frozenset({
    "-p", "--project", "--outDir", "--outFile", "--tsBuildInfoFile",
    "--rootDir", "--declarationDir", "--typeRoots",
})
_TSC_VALUE_FLAGS = frozenset({"--target", "--module", "--jsx", "--moduleResolution", "--lib"})

_CARGO_ALLOWED_SUBCOMMANDS = frozenset({"test", "check", "clippy"})
_CARGO_PATH_FLAGS = frozenset({"--manifest-path", "--target-dir"})
_CARGO_VALUE_FLAGS = frozenset({
    "-p", "--package", "--bin", "--test", "--example", "--bench", "--features",
    "--profile", "--target", "--color", "-j", "--jobs", "--message-format",
})

_GO_ALLOWED_SUBCOMMANDS = frozenset({"test", "vet"})
_GO_VALUE_FLAGS = frozenset({
    "-run", "-skip", "-bench", "-count", "-timeout", "-parallel", "-p",
    "-tags", "-covermode", "-coverpkg", "-cpu", "-fuzz", "-fuzztime",
})
_GO_PATH_FLAGS = frozenset({"-coverprofile", "-cpuprofile", "-memprofile", "-trace", "-o"})

_MAVEN_ALLOWED_GOALS = frozenset({"test", "verify", "compile", "test-compile"})
_MAVEN_PATH_FLAGS = frozenset({"-f", "--file", "-s", "--settings", "-gs", "--global-settings"})
_MAVEN_VALUE_FLAGS = frozenset({"-D", "-P", "-pl", "--projects", "-T", "--threads", "-am"})

_GRADLE_ALLOWED_TASKS = frozenset({"test", "check", "compileJava", "compileTestJava"})
_GRADLE_PATH_FLAGS = frozenset({"-p", "--project-dir", "-b", "--build-file", "-c", "--settings-file"})
_GRADLE_VALUE_FLAGS = frozenset({"--tests", "-P", "-D", "--max-workers", "--console"})
# %% [module:init:2:end]


# %% [func:_safe_path:start]
def _safe_path(root: Path, cwd: Path, raw_path: str) -> Path:
    """Resolve `raw_path` relative to `cwd` and assert it stays inside `root`."""
    resolved_root = root.resolve()
    candidate = Path(raw_path)
    resolved = (candidate if candidate.is_absolute() else (cwd / candidate)).resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as err:
        raise ValueError(f"Path escapes workspace root: {raw_path!r}") from err
    return resolved
# %% [func:_safe_path:end]


# %% [func:_safe_glob:start]
def _safe_glob(root: Path, cwd: Path, pattern: str) -> None:
    sanitized = pattern.replace("*", "_").replace("?", "_")
    _safe_path(root, cwd, sanitized)
# %% [func:_safe_glob:end]


# %% [func:tokenize_cmdline:start]
def tokenize_cmdline(cmdline: str) -> List[str]:
    """Split a command string safely across POSIX and Windows quoting conventions."""
    tokens = shlex.split(cmdline, posix=(os.name != "nt"))
    if os.name == "nt":
        cleaned: List[str] = []
        for tok in tokens:
            if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
                cleaned.append(tok[1:-1])
            elif tok.startswith("-") and "=" in tok:
                flag, val = tok.split("=", 1)
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    cleaned.append(f"{flag}={val[1:-1]}")
                else:
                    cleaned.append(tok)
            else:
                cleaned.append(tok)
        tokens = cleaned
    return tokens
# %% [func:tokenize_cmdline:end]


# %% [func:_truncate_output:start]
def _truncate_output(text: str, max_chars: int = 12000) -> str:
    """Preserve leading failure details and trailing summary within `max_chars`."""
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


# %% [func:_resolve_workspace_python:start]
def _resolve_workspace_python(
    root: Path,
    cwd: Path,
    explicit_python: Optional[Path] = None,
) -> str:
    if explicit_python is not None:
        return str(explicit_python)
    search_dirs = [cwd.resolve()]
    if root.resolve() not in search_dirs:
        search_dirs.append(root.resolve())
    rel_candidates = (
        (
            Path(".venv/Scripts/python.exe"),
            Path("venv/Scripts/python.exe"),
            Path(".venv/bin/python"),
            Path("venv/bin/python"),
        )
        if os.name == "nt"
        else (
            Path(".venv/bin/python"),
            Path("venv/bin/python"),
            Path(".venv/Scripts/python.exe"),
            Path("venv/Scripts/python.exe"),
        )
    )
    for base in search_dirs:
        for rel in rel_candidates:
            cand = base / rel
            if cand.is_file():
                return str(cand)
    return sys.executable
# %% [func:_resolve_workspace_python:end]


# %% [func:_find_node_bin:start]
def _find_node_bin(root: Path, cwd: Path, tool: str) -> Optional[str]:
    """Locate a Node binary under `node_modules/.bin` within `[cwd..root]` or PATH."""
    resolved_root = root.resolve()
    names = (f"{tool}.cmd", f"{tool}.exe", tool) if os.name == "nt" else (tool,)
    cur = cwd.resolve()
    while True:
        bin_dir = cur / "node_modules" / ".bin"
        if bin_dir.is_dir():
            for name in names:
                cand = bin_dir / name
                if cand.is_file():
                    return str(cand)
        if cur == resolved_root or cur.parent == cur:
            break
        cur = cur.parent
    return shutil.which(tool)
# %% [func:_find_node_bin:end]


# %% [func:_find_wrapper_or_tool:start]
def _find_wrapper_or_tool(
    root: Path, cwd: Path, wrappers: Tuple[str, ...], fallback: str
) -> Optional[str]:
    resolved_root = root.resolve()
    cur = cwd.resolve()
    while True:
        for w in wrappers:
            cand = cur / w
            if cand.is_file():
                return str(cand)
        if cur == resolved_root or cur.parent == cur:
            break
        cur = cur.parent
    return shutil.which(fallback)
# %% [func:_find_wrapper_or_tool:end]


# %% [func:_read_package_json:start]
def _read_package_json(directory: Path) -> Dict[str, Any]:
    pkg_path = directory / "package.json"
    if not pkg_path.is_file():
        return {}
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}
# %% [func:_read_package_json:end]


# %% [func:_detect_runners_in_dir:start]
def _detect_runners_in_dir(directory: Path) -> List[str]:
    found: List[str] = []
    if (
        (directory / "pytest.ini").is_file()
        or (directory / "conftest.py").is_file()
        or (directory / "pyproject.toml").is_file()
        or ((directory / "tests").is_dir() and any((directory / "tests").glob("test_*.py")))
    ):
        found.append("pytest")

    pkg = _read_package_json(directory)
    all_deps: Dict[str, Any] = {}
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        val = pkg.get(key)
        if isinstance(val, dict):
            all_deps.update(val)
    scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
    test_script = str(scripts.get("test", ""))

    if (
        "vitest" in all_deps
        or "vitest" in test_script
        or (directory / "vitest.config.ts").is_file()
        or (directory / "vitest.config.js").is_file()
    ):
        found.append("vitest")
    if (
        "jest" in all_deps
        or "jest" in test_script
        or (directory / "jest.config.js").is_file()
        or (directory / "jest.config.ts").is_file()
    ):
        found.append("jest")
    if (directory / "tsconfig.json").is_file() or "typescript" in all_deps:
        found.append("tsc")

    if (directory / "Cargo.toml").is_file():
        found.append("cargo")
    if (directory / "go.mod").is_file():
        found.append("go")
    if (directory / "pom.xml").is_file():
        found.append("maven")
    if (directory / "build.gradle").is_file() or (directory / "build.gradle.kts").is_file():
        found.append("gradle")

    return found
# %% [func:_detect_runners_in_dir:end]


# %% [func:detect_workspace_runners:start]
def detect_workspace_runners(root: Path) -> Dict[str, List[str]]:
    """Map relative workspace directories (root + immediate project subdirs) to detected runners."""
    resolved = root.resolve()
    result: Dict[str, List[str]] = {}
    root_runners = _detect_runners_in_dir(resolved)
    if root_runners:
        result["."] = root_runners

    skip = frozenset({
        ".git", ".venv", "venv", "node_modules", "dist", "build",
        "target", "__pycache__", ".cellsmith", ".agents",
    })
    for child in sorted(resolved.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name in skip or child.name.startswith("."):
            continue
        sub_runners = _detect_runners_in_dir(child)
        if sub_runners:
            result[child.name] = sub_runners
    return result
# %% [func:detect_workspace_runners:end]


# %% [func:infer_runner_and_strip_prefix:start]
def infer_runner_and_strip_prefix(
    runner: str,
    tokens: List[str],
    root: Path,
    cwd: Path,
) -> Tuple[str, List[str]]:
    """Resolve `runner='auto'` and strip redundant leading executable tokens."""
    norm = runner.strip().lower()
    if norm not in VALID_RUNNERS:
        raise ValueError(
            f"Unsupported runner {runner!r}. Valid runners: {', '.join(sorted(VALID_RUNNERS))}."
        )

    toks = list(tokens)
    while len(toks) >= 2 and Path(toks[0]).name.lower() in ("uv", "uv.exe") and toks[1] == "run":
        toks = toks[2:]
    while len(toks) >= 2 and Path(toks[0]).name.lower() in ("npx", "npx.cmd", "pnpm", "pnpm.cmd") and toks[1] in (
        "vitest", "jest", "tsc", "exec", "run"
    ):
        if toks[1] in ("exec", "run"):
            toks = toks[2:]
        else:
            toks = toks[1:]

    detected_from_prefix: Optional[str] = None
    if (
        len(toks) >= 3
        and Path(toks[0]).name.lower() in ("python", "python3", "python.exe", "python3.exe", "py", "py.exe")
        and toks[1] == "-m"
        and toks[2].lower() == "pytest"
    ):
        detected_from_prefix = "pytest"
        toks = toks[3:]
    elif toks:
        head = Path(toks[0]).name.lower()
        prefix_map = {
            "pytest": "pytest",
            "pytest.exe": "pytest",
            "tsc": "tsc",
            "tsc.cmd": "tsc",
            "vitest": "vitest",
            "vitest.cmd": "vitest",
            "jest": "jest",
            "jest.cmd": "jest",
            "cargo": "cargo",
            "cargo.exe": "cargo",
            "go": "go",
            "go.exe": "go",
            "mvn": "maven",
            "mvn.cmd": "maven",
            "mvnw": "maven",
            "mvnw.cmd": "maven",
            "gradle": "gradle",
            "gradle.bat": "gradle",
            "gradlew": "gradle",
            "gradlew.bat": "gradle",
        }
        if head in prefix_map:
            detected_from_prefix = prefix_map[head]
            toks = toks[1:]

    if norm != "auto":
        return norm, toks

    if detected_from_prefix is not None:
        return detected_from_prefix, toks

    local_runners = _detect_runners_in_dir(cwd)
    for tok in toks:
        if tok.startswith("-"):
            continue
        path_part = tok.split("::", 1)[0]
        ext = Path(path_part).suffix.lower()
        if ext == ".py":
            return "pytest", toks
        if ext in (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"):
            if "vitest" in local_runners:
                return "vitest", toks
            if "jest" in local_runners:
                return "jest", toks
            if ext in (".ts", ".tsx", ".mts", ".cts") and "tsc" in local_runners:
                return "tsc", toks
            return "vitest", toks
        if ext == ".rs":
            return "cargo", toks
        if ext == ".go":
            return "go", toks
        if ext == ".java":
            return "gradle" if "gradle" in local_runners and "maven" not in local_runners else "maven", toks

    if local_runners:
        return local_runners[0], toks

    raise ValueError(
        f"Could not auto-detect a test runner in {cwd.relative_to(root.resolve()).as_posix() or '.'!r}. "
        "Specify `runner` explicitly (pytest|tsc|vitest|jest|cargo|go|maven|gradle) or pass `subdir`."
    )
# %% [func:infer_runner_and_strip_prefix:end]


# %% [func:_validate_pytest_args:start]
def _validate_pytest_args(tokens: List[str], root: Path, cwd: Path) -> List[str]:
    validated: List[str] = []
    after_ddash = False
    has_rootdir = False
    has_confcutdir = False
    has_tb = False
    i = 0

    # %% [func:_validate_pytest_args._validate_ini:start]
    def _validate_ini(expr: str) -> None:
        if "=" not in expr:
            return
        key, val = expr.split("=", 1)
        if key.strip().lower() in _PYTEST_PATH_INI_KEYS:
            for part in tokenize_cmdline(val):
                if part:
                    _safe_path(root, cwd, part)
    # %% [func:_validate_pytest_args._validate_ini:end]

    while i < len(tokens):
        tok = tokens[i]
        if not after_ddash and tok == "--":
            after_ddash = True
            validated.append(tok)
            i += 1
            continue

        if after_ddash or not tok.startswith("-"):
            path_part = tok.split("::", 1)[0]
            if not path_part:
                raise ValueError(f"Empty path in pytest target: {tok!r}")
            _safe_path(root, cwd, path_part)
            validated.append(tok)
            i += 1
            continue

        if tok == "--rootdir" or tok.startswith("--rootdir="):
            has_rootdir = True
        elif tok == "--confcutdir" or tok.startswith("--confcutdir="):
            has_confcutdir = True
        elif tok in ("--tb", "--full-trace") or tok.startswith("--tb="):
            has_tb = True

        if "=" in tok:
            flag, val = tok.split("=", 1)
            if flag in _PYTEST_PATH_FLAGS:
                _safe_path(root, cwd, val)
            elif flag in _PYTEST_GLOB_FLAGS:
                _safe_glob(root, cwd, val)
            elif flag == "--deselect":
                _safe_path(root, cwd, val.split("::", 1)[0])
            elif flag in ("-o", "--override-ini"):
                _validate_ini(val)
            validated.append(tok)
            i += 1
            continue

        if tok.startswith("-c") and len(tok) > 2:
            _safe_path(root, cwd, tok[2:])
            validated.append(tok)
            i += 1
            continue
        if tok.startswith("-o") and len(tok) > 2:
            _validate_ini(tok[2:])
            validated.append(tok)
            i += 1
            continue

        if tok in _PYTEST_PATH_FLAGS:
            if i + 1 >= len(tokens):
                raise ValueError(f"Pytest flag {tok!r} requires a path value.")
            _safe_path(root, cwd, tokens[i + 1])
            validated.extend((tok, tokens[i + 1]))
            i += 2
            continue
        if tok in _PYTEST_GLOB_FLAGS:
            if i + 1 >= len(tokens):
                raise ValueError(f"Pytest flag {tok!r} requires a glob value.")
            _safe_glob(root, cwd, tokens[i + 1])
            validated.extend((tok, tokens[i + 1]))
            i += 2
            continue
        if tok == "--deselect":
            if i + 1 >= len(tokens):
                raise ValueError("Pytest flag '--deselect' requires a node ID.")
            _safe_path(root, cwd, tokens[i + 1].split("::", 1)[0])
            validated.extend((tok, tokens[i + 1]))
            i += 2
            continue
        if tok in ("-o", "--override-ini"):
            if i + 1 >= len(tokens):
                raise ValueError(f"Pytest flag {tok!r} requires a key=value argument.")
            _validate_ini(tokens[i + 1])
            validated.extend((tok, tokens[i + 1]))
            i += 2
            continue
        if tok in _PYTEST_VALUE_FLAGS:
            if i + 1 >= len(tokens):
                raise ValueError(f"Pytest flag {tok!r} requires a value.")
            validated.extend((tok, tokens[i + 1]))
            i += 2
            continue

        validated.append(tok)
        i += 1

    prefix: List[str] = []
    if not has_rootdir:
        prefix.append(f"--rootdir={cwd.resolve()}")
    if not has_confcutdir:
        prefix.append(f"--confcutdir={root.resolve()}")
    if not has_tb:
        prefix.append("--tb=short")
    return prefix + validated
# %% [func:_validate_pytest_args:end]


# %% [func:_validate_flag_and_path_args:start]
def _validate_flag_and_path_args(
    tokens: List[str],
    root: Path,
    cwd: Path,
    path_flags: frozenset[str],
    value_flags: frozenset[str],
    *,
    allow_positional_paths: bool = True,
) -> List[str]:
    validated: List[str] = []
    after_ddash = False
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not after_ddash and tok == "--":
            after_ddash = True
            validated.append(tok)
            i += 1
            continue
        if after_ddash or not tok.startswith("-"):
            if allow_positional_paths:
                _safe_path(root, cwd, tok)
            validated.append(tok)
            i += 1
            continue
        if "=" in tok:
            flag, val = tok.split("=", 1)
            if flag in path_flags:
                _safe_path(root, cwd, val)
            validated.append(tok)
            i += 1
            continue
        if tok in path_flags:
            if i + 1 >= len(tokens):
                raise ValueError(f"Flag {tok!r} requires a path value.")
            _safe_path(root, cwd, tokens[i + 1])
            validated.extend((tok, tokens[i + 1]))
            i += 2
            continue
        if tok in value_flags:
            if i + 1 >= len(tokens):
                raise ValueError(f"Flag {tok!r} requires a value.")
            validated.extend((tok, tokens[i + 1]))
            i += 2
            continue
        validated.append(tok)
        i += 1
    return validated
# %% [func:_validate_flag_and_path_args:end]


# %% [func:_validate_cmd_metachars_if_batch_script:start]
def _validate_cmd_metachars_if_batch_script(executable: str, args: Sequence[str]) -> None:
    if os.name == "nt" and Path(executable).suffix.lower() in (".cmd", ".bat"):
        for arg in args:
            if any(ch in _CMD_SHELL_META for ch in arg):
                raise ValueError(
                    f"Argument {arg!r} contains disallowed shell metacharacters for Windows batch wrapper."
                )
# %% [func:_validate_cmd_metachars_if_batch_script:end]


# %% [func:_resolve_single_subproject_cwd:start]
def _resolve_single_subproject_cwd(root: Path, runner: str) -> Optional[Path]:
    """If `runner` is not configured at `root` but uniquely matches one subdir, return that subdir."""
    detected = detect_workspace_runners(root)
    if runner in detected.get(".", []):
        return None
    matches = [sub for sub, rlist in detected.items() if sub != "." and runner in rlist]
    if len(matches) == 1:
        return (root / matches[0]).resolve()
    return None
# %% [func:_resolve_single_subproject_cwd:end]


# %% [func:_build_runner_command:start]
def _build_runner_command(
    runner: str,
    tokens: List[str],
    root: Path,
    cwd: Path,
    python_executable: Optional[Path] = None,
) -> List[str]:
    if runner == "pytest":
        py_bin = _resolve_workspace_python(root, cwd, python_executable)
        args = _validate_pytest_args(tokens, root, cwd)
        return [py_bin, "-m", "pytest", *args]

    if runner == "tsc":
        tsc_bin = _find_node_bin(root, cwd, "tsc")
        if not tsc_bin:
            raise RuntimeError(
                "TypeScript compiler `tsc` not found under node_modules/.bin or PATH."
            )
        args = _validate_flag_and_path_args(tokens, root, cwd, _TSC_PATH_FLAGS, _TSC_VALUE_FLAGS)
        if "--noEmit" not in args and "-b" not in args and "--build" not in args:
            args = ["--noEmit", *args]
        _validate_cmd_metachars_if_batch_script(tsc_bin, args)
        return [tsc_bin, *args]

    if runner == "vitest":
        vitest_bin = _find_node_bin(root, cwd, "vitest")
        if not vitest_bin:
            raise RuntimeError("`vitest` not found under node_modules/.bin or PATH.")
        toks = list(tokens)
        subcmd = "run"
        if toks and toks[0] in ("run", "list", "bench"):
            subcmd = toks.pop(0)
        elif toks and toks[0] == "watch":
            raise ValueError("Interactive watch mode is not allowed in cellsmith_test.")
        args = _validate_flag_and_path_args(toks, root, cwd, _JS_PATH_FLAGS, _JS_VALUE_FLAGS)
        full_args = [subcmd, *args]
        _validate_cmd_metachars_if_batch_script(vitest_bin, full_args)
        return [vitest_bin, *full_args]

    if runner == "jest":
        jest_bin = _find_node_bin(root, cwd, "jest")
        if not jest_bin:
            raise RuntimeError("`jest` not found under node_modules/.bin or PATH.")
        args = _validate_flag_and_path_args(tokens, root, cwd, _JS_PATH_FLAGS, _JS_VALUE_FLAGS)
        if "--watch" in args or "--watchAll" in args:
            raise ValueError("Interactive watch mode is not allowed in cellsmith_test.")
        if "--watchAll=false" not in args and "--ci" not in args:
            args = ["--watchAll=false", *args]
        _validate_cmd_metachars_if_batch_script(jest_bin, args)
        return [jest_bin, *args]

    if runner == "cargo":
        cargo_bin = shutil.which("cargo")
        if not cargo_bin:
            raise RuntimeError("`cargo` not found on PATH.")
        toks = list(tokens)
        subcmd = "test"
        if toks and not toks[0].startswith("-"):
            if toks[0] in _CARGO_ALLOWED_SUBCOMMANDS:
                subcmd = toks.pop(0)
            else:
                raise ValueError(
                    f"Unsupported cargo subcommand {toks[0]!r}; allowed: {sorted(_CARGO_ALLOWED_SUBCOMMANDS)}."
                )
        args = _validate_flag_and_path_args(
            toks, root, cwd, _CARGO_PATH_FLAGS, _CARGO_VALUE_FLAGS, allow_positional_paths=False
        )
        return [cargo_bin, subcmd, *args]

    if runner == "go":
        go_bin = shutil.which("go")
        if not go_bin:
            raise RuntimeError("`go` not found on PATH.")
        toks = list(tokens)
        subcmd = "test"
        if toks and not toks[0].startswith("-") and toks[0] in _GO_ALLOWED_SUBCOMMANDS:
            subcmd = toks.pop(0)
        args = _validate_flag_and_path_args(
            toks, root, cwd, _GO_PATH_FLAGS, _GO_VALUE_FLAGS, allow_positional_paths=True
        )
        has_pkg = any(not t.startswith("-") for t in args)
        if not has_pkg:
            args.append("./...")
        return [go_bin, subcmd, *args]

    if runner == "maven":
        wrappers = ("mvnw.cmd", "mvnw") if os.name == "nt" else ("mvnw",)
        mvn_bin = _find_wrapper_or_tool(root, cwd, wrappers, "mvn")
        if not mvn_bin:
            raise RuntimeError("`mvn` / `mvnw` not found in workspace or PATH.")
        toks = list(tokens)
        goal = "test"
        if toks and not toks[0].startswith("-"):
            if toks[0] in _MAVEN_ALLOWED_GOALS:
                goal = toks.pop(0)
            else:
                raise ValueError(
                    f"Unsupported maven goal {toks[0]!r}; allowed: {sorted(_MAVEN_ALLOWED_GOALS)}."
                )
        args = _validate_flag_and_path_args(
            toks, root, cwd, _MAVEN_PATH_FLAGS, _MAVEN_VALUE_FLAGS, allow_positional_paths=False
        )
        full_args = [goal, *args]
        _validate_cmd_metachars_if_batch_script(mvn_bin, full_args)
        return [mvn_bin, *full_args]

    if runner == "gradle":
        wrappers = ("gradlew.bat", "gradlew") if os.name == "nt" else ("gradlew",)
        gradle_bin = _find_wrapper_or_tool(root, cwd, wrappers, "gradle")
        if not gradle_bin:
            raise RuntimeError("`gradle` / `gradlew` not found in workspace or PATH.")
        toks = list(tokens)
        task = "test"
        if toks and not toks[0].startswith("-"):
            if toks[0] in _GRADLE_ALLOWED_TASKS:
                task = toks.pop(0)
            else:
                raise ValueError(
                    f"Unsupported gradle task {toks[0]!r}; allowed: {sorted(_GRADLE_ALLOWED_TASKS)}."
                )
        args = _validate_flag_and_path_args(
            toks, root, cwd, _GRADLE_PATH_FLAGS, _GRADLE_VALUE_FLAGS, allow_positional_paths=False
        )
        full_args = [task, *args]
        _validate_cmd_metachars_if_batch_script(gradle_bin, full_args)
        return [gradle_bin, *full_args]

    raise ValueError(f"Unknown test runner: {runner!r}")
# %% [func:_build_runner_command:end]


# %% [func:run_workspace_test:start]
def run_workspace_test(
    root: Path,
    *,
    runner: str = "auto",
    raw_tokens: Optional[List[str]] = None,
    subdir: Optional[str] = None,
    python_executable: Optional[Path] = None,
    timeout: int = 120,
    max_chars: int = 12000,
) -> Tuple[str, Optional[int], str]:
    """Execute a workspace-confined test/typecheck runner without shell expansion."""
    resolved_root = root.resolve()
    cwd = _safe_path(resolved_root, resolved_root, subdir) if subdir else resolved_root
    if not cwd.is_dir():
        raise ValueError(f"Test working directory does not exist: {subdir!r}")

    resolved_runner, cleaned_tokens = infer_runner_and_strip_prefix(
        runner, list(raw_tokens or []), resolved_root, cwd
    )
    if not subdir:
        auto_sub = _resolve_single_subproject_cwd(resolved_root, resolved_runner)
        if auto_sub is not None and not any(not t.startswith("-") for t in cleaned_tokens):
            cwd = auto_sub

    cmd = _build_runner_command(
        resolved_runner, cleaned_tokens, resolved_root, cwd, python_executable=python_executable
    )

    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            cwd=str(cwd),
            env=_build_smoke_env(resolved_root),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as err:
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
        partial = "\n\n" + _truncate_output(combined, max_chars=max_chars) if combined else ""
        return resolved_runner, None, f"{resolved_runner} timed out after {timeout}s{partial}"
    except OSError as err:
        return resolved_runner, None, f"Failed to launch {resolved_runner} ({cmd[0]}): {err}"

    combined = proc.stdout + ("\n" + proc.stderr if proc.stderr else "")
    return resolved_runner, proc.returncode, _truncate_output(combined, max_chars=max_chars)
# %% [func:run_workspace_test:end]
