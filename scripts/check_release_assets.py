#!/usr/bin/env python3
"""Check release metadata, and built distributions when --dist is set.

Runnable on Python 3.10+ with the stdlib only. From the repository root:

    python scripts/check_release_assets.py
    python scripts/check_release_assets.py --dist dist
    python scripts/check_release_assets.py --dist dist --tag v0.1.3
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_NAME = "io.github.michaelreid2021-ghost/cellsmith"
SCHEMA_URL = "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"

WHEEL_ASSETS = {
    "cellsmith/mcp/tools.yaml",
    "cellsmith/templates/context_rules.txt",
    "cellsmith/templates/full_schema_header.txt",
    "cellsmith/templates/pointer_header.txt",
    "cellsmith/templates/skill_doc.md",
    "cellsmith/templates/telemetry_runtime.py.txt",
}

SDIST_ASSETS = {
    "src/cellsmith/mcp/tools.yaml",
    "src/cellsmith/templates/context_rules.txt",
    "src/cellsmith/templates/full_schema_header.txt",
    "src/cellsmith/templates/pointer_header.txt",
    "src/cellsmith/templates/skill_doc.md",
    "src/cellsmith/templates/telemetry_runtime.py.txt",
    "README.md",
    "LICENSE",
    "pyproject.toml",
    "server.json",
}

SDIST_JUNK = (
    ".cellsmith-restore/",
    "readme_b64_",
    "restore-readme.yml",
    "test/test_adapters.py",
    "__pycache__",
    ".egg-info/",
)


def fail(message: str) -> None:
    raise SystemExit(message)


def read_pyproject_version() -> str:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("version") and "=" in stripped:
            key, value = stripped.split("=", 1)
            if key.strip() == "version":
                version = value.strip().strip('"').strip("'")
                if version:
                    return version
    fail("project.version missing from pyproject.toml")
    return ""


def read_init_version() -> str:
    module = ast.parse((ROOT / "src/cellsmith/__init__.py").read_text(encoding="utf-8"))
    for node in module.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "__version__":
                version = ast.literal_eval(node.value)
                if not isinstance(version, str):
                    fail("__version__ must be a string")
                return version
    fail("__version__ missing from src/cellsmith/__init__.py")
    return ""


def read_server() -> dict:
    return json.loads((ROOT / "server.json").read_text(encoding="utf-8"))


def aligned_version(tag: str) -> str:
    py_ver = read_pyproject_version()
    init_ver = read_init_version()
    server = read_server()
    if server.get("$schema") != SCHEMA_URL:
        fail(f"server.json $schema must be {SCHEMA_URL}")
    if server.get("name") != SERVER_NAME:
        fail(f"server.json name must be {SERVER_NAME}")
    description = server.get("description")
    if not isinstance(description, str) or not description.strip():
        fail("server.json description is missing")
    if len(description) > 100:
        fail(f"server.json description is {len(description)} chars; schema maxLength is 100")
    packages = server.get("packages")
    if not isinstance(packages, list) or not packages:
        fail("server.json packages must be a non-empty list")
    package = packages[0]
    if package.get("registryType") != "pypi" or package.get("identifier") != "cellsmith":
        fail("server.json package must be registryType=pypi identifier=cellsmith")
    transport = package.get("transport") or {}
    if transport.get("type") != "stdio":
        fail("server.json package transport must be stdio")
    srv_ver = server.get("version")
    pkg_ver = package.get("version")
    if not (py_ver == init_ver == srv_ver == pkg_ver):
        fail(
            "Version mismatch: "
            f"pyproject={py_ver}, __init__={init_ver}, server.json={srv_ver}/{pkg_ver}"
        )
    if tag.startswith("v"):
        tag_ver = tag.removeprefix("v")
        if tag_ver != py_ver:
            fail(f"Version mismatch: tag={tag_ver}, project={py_ver}")
        print(f"Verified release tag {tag} matches {py_ver}")
    else:
        print(f"Verified version {py_ver} across pyproject.toml, __init__.py, and server.json")
    return py_ver


def _missing(required: set[str], names: set[str]) -> list[str]:
    missing = []
    for item in sorted(required):
        if not any(name == item or name.endswith("/" + item) for name in names):
            missing.append(item)
    return missing


def check_wheel(path: Path, version: str) -> None:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        missing = sorted(WHEEL_ASSETS - names)
        if missing:
            fail(f"Missing required wheel assets in {path.name}: {missing}")
        metadata_names = [name for name in names if name.endswith(".dist-info/METADATA")]
        if len(metadata_names) != 1:
            fail(f"Expected one METADATA in {path.name}, found {metadata_names}")
        metadata = archive.read(metadata_names[0]).decode("utf-8")
        entry_names = [name for name in names if name.endswith(".dist-info/entry_points.txt")]
        if len(entry_names) != 1:
            fail(f"Expected entry_points.txt in {path.name}")
        entry_points = archive.read(entry_names[0]).decode("utf-8")
    expected_snippets = (
        f"Version: {version}",
        "Requires-Python: >=3.10",
        f"mcp-name: {SERVER_NAME}",
        "Requires-Dist: mcp>=1.2.0",
        "Provides-Extra: mcp",
        "Provides-Extra: dev",
        "License-Expression: MIT",
    )
    absent = [snippet for snippet in expected_snippets if snippet not in metadata]
    if absent:
        fail(f"Wheel metadata missing {absent}")
    for command in (
        "cellsmith = cellsmith.cli:main",
        "cellsmith-mcp = cellsmith.mcp.server:main",
    ):
        if command not in entry_points:
            fail(f"Wheel entry points missing {command!r}")
    print(f"Verified wheel {path.name} ({len(names)} files)")


def check_sdist(path: Path) -> None:
    with tarfile.open(path) as archive:
        names = set(archive.getnames())
    missing = _missing(SDIST_ASSETS, names)
    if missing:
        fail(f"Missing required sdist assets in {path.name}: {missing}")
    junk = [name for name in sorted(names) if any(marker in name for marker in SDIST_JUNK)]
    if junk:
        fail(f"Sdist contains junk: {junk}")
    print(f"Verified sdist {path.name} ({len(names)} files)")


def check_dist(dist: Path, version: str) -> None:
    if not dist.is_dir():
        fail(f"Distribution directory does not exist: {dist}")
    wheels = sorted(dist.glob("*.whl"))
    sdists = sorted(dist.glob("*.tar.gz"))
    if len(wheels) != 1:
        fail(f"Expected 1 wheel in {dist}, got {[path.name for path in wheels]}")
    if len(sdists) != 1:
        fail(f"Expected 1 sdist in {dist}, got {[path.name for path in sdists]}")
    check_wheel(wheels[0], version)
    check_sdist(sdists[0])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", default="", help="Directory containing the built wheel and sdist")
    parser.add_argument(
        "--tag",
        default="",
        help="Git ref name. Compared to the project version only when it starts with v.",
    )
    args = parser.parse_args(argv)
    version = aligned_version(args.tag)
    if args.dist:
        check_dist(Path(args.dist), version)


if __name__ == "__main__":
    main(sys.argv[1:])
