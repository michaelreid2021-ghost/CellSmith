# filepath: tests/test_cellsmith_stress.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Comprehensive stress & unit test suite for CellSmith engine, reader, and CLI.

Run from `Repos/cellsmith/tests` (or repo root) via either:
    python3 test_cellsmith_stress.py -v
    pytest test_cellsmith_stress.py -v
"""
# %% [module:init:end]

# %% [imports:start]
import ast
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cellsmith
from cellsmith.annotator import annotate_file, plan_insertions
from cellsmith.files import encode_marker_comment, extract_marker_id, parse_marker, strip_file
from cellsmith.mcp.server import CellSmithMCPServer
from cellsmith.patcher import (
    AmbiguousMarkerError,
    apply_revisions,
    reannotate_file,
    rollback_revisions,
)
from cellsmith.reader import build_graph
from cellsmith.reader.compiler import FULL, SKELETON, ReadCompiler, compile_read
from cellsmith.reader.graph import BRANCHING, LINEAR, LOOPS
from cellsmith.reader.schema import ReadRequest
from cellsmith.registry import AdaptorRegistry, get_adapter, load_all_adapters
from cellsmith.smoke import detect_cli_help_capable
from cellsmith.survey import cell_list_report, tree_report
from cellsmith.telemetry import instrument_file
# %% [imports:end]


# %% [func:_make_changelog:start]
def _make_changelog(summary: str = "Automated stress test revision.") -> list[dict]:
    return [
        dict(
            change_type="bug_fix",
            summary=summary,
            details=["Executed by test_cellsmith_stress.py"],
        )
    ]
# %% [func:_make_changelog:end]


# %% [func:_write_json:start]
def _write_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path
# %% [func:_write_json:end]


# %% [func:_run_cli:start]
def _run_cli(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "cellsmith"] + list(args)
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)
# %% [func:_run_cli:end]


# %% [func:_load_module_from_path:start]
def _load_module_from_path(mod_name: str, filepath: Path):
    spec = importlib.util.spec_from_file_location(mod_name, str(filepath))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
# %% [func:_load_module_from_path:end]


# %% [class:CellSmithStressSuite:start]
# %% [class_header:CellSmithStressSuite:start]
class CellSmithStressSuite(unittest.TestCase):
    """End-to-end stress tests covering transactions, scoping, markup, and graph."""

# %% [class_header:CellSmithStressSuite:end]
    # %% [method:CellSmithStressSuite.test_01_cellsmith_source_integrity_and_ast_health:start]
    def test_01_cellsmith_source_integrity_and_ast_health(self) -> None:
        """Verify every module in cellsmith parses cleanly with zero empty f-strings."""
        pkg_root = Path(cellsmith.__file__).resolve().parent
        py_files = sorted(pkg_root.rglob("*.py"))
        self.assertGreaterEqual(len(py_files), 8)

        for py_file in py_files:
            src = py_file.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr):
                    self.assertTrue(
                        len(node.values) > 0,
                        "Suspicious empty f-string found in %s:%d" % (py_file.name, node.lineno),
                    )
    # %% [method:CellSmithStressSuite.test_01_cellsmith_source_integrity_and_ast_health:end]

    # %% [method:CellSmithStressSuite.test_02_multi_patch_same_file_single_baseline_and_idempotent_rollback:start]
    def test_02_multi_patch_same_file_single_baseline_and_idempotent_rollback(self) -> None:
        """Multiple edits on one file must keep a single baseline and roll back idempotently."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc = root / "service.py"
            v0_raw = (
                '"""Baseline service."""\n\n'
                "import math\n\n\n"
                "def alpha(x: int) -> int:\n"
                "    return x + 1\n\n\n"
                "def omega(x: int) -> int:\n"
                "    return x * 2\n"
            )
            svc.write_text(v0_raw, encoding="utf-8")
            annotate_file(svc)
            v0_annotated = svc.read_text(encoding="utf-8")

            payload = dict(
                patch_name="multi-same-file.json",
                revisions=[
                    dict(
                        filename="service.py",
                        revision_type="CELL_PATCH",
                        cell_id="imports:start",
                        code_content=(
                            "# %% [imports:start]\n"
                            "import math\n"
                            "import os\n"
                            "# %% [imports:end]\n"
                        ),
                    ),
                    dict(
                        filename="service.py",
                        revision_type="CELL_PATCH",
                        cell_id="func:alpha:start",
                        code_content=(
                            "# %% [func:alpha:start]\n"
                            "def alpha(x: int) -> int:\n"
                            "    return x + 100\n"
                            "# %% [func:alpha:end]\n"
                        ),
                    ),
                    dict(
                        filename="service.py",
                        revision_type="CELL_CREATE",
                        append_after="func:alpha:end",
                        code_content=(
                            "def beta(x: int) -> int:\n"
                            "    return alpha(x) + 5\n"
                        ),
                    ),
                ],
                changelog=_make_changelog("Apply three operations to service.py"),
            )
            patch_path = _write_json(root / "patch_multi.json", payload)

            res = _run_cli("patch", str(patch_path), str(root), cwd=root)
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            mod = _load_module_from_path("svc_patched", svc)
            self.assertEqual(mod.alpha(5), 105)
            self.assertEqual(mod.beta(5), 110)

            # Exactly one backup should exist (no `.bak.1` from subsequent same-file ops)
            bak_0 = root / ".cellsmith" / "backups" / "service.py.bak"
            bak_1 = root / ".cellsmith" / "backups" / "service.py.bak.1"
            self.assertTrue(bak_0.is_file())
            self.assertFalse(bak_1.exists(), "Multiple backups rotated within a single patch!")

            # Baseline snapshot must match pre-patch annotated v0 exactly
            baseline = root / ".cellsmith" / "baselines" / "multi-same-file" / "service.py"
            self.assertTrue(baseline.is_file())
            self.assertEqual(baseline.read_text(encoding="utf-8"), v0_annotated)

            # First rollback restores exact v0
            rb1 = _run_cli("rollback", "multi-same-file.json", str(root), cwd=root)
            self.assertEqual(rb1.returncode, 0, msg=rb1.stdout + rb1.stderr)
            self.assertEqual(svc.read_text(encoding="utf-8"), v0_annotated)

            # Second rollback is completely idempotent
            rb2 = _run_cli("rollback", "multi-same-file.json", str(root), cwd=root)
            self.assertEqual(rb2.returncode, 0, msg=rb2.stdout + rb2.stderr)
            self.assertEqual(svc.read_text(encoding="utf-8"), v0_annotated)
    # %% [method:CellSmithStressSuite.test_02_multi_patch_same_file_single_baseline_and_idempotent_rollback:end]

    # %% [method:CellSmithStressSuite.test_03_file_create_followed_by_replace_unlinks_on_rollback:start]
    def test_03_file_create_followed_by_replace_unlinks_on_rollback(self) -> None:
        """Net-new files created in a transaction must unlink cleanly on rollback."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = dict(
                patch_name="create-then-edit.json",
                revisions=[
                    dict(
                        filename="ephemeral.py",
                        revision_type="FILE_CREATE",
                        code_content="VALUE = 1\n",
                    ),
                    dict(
                        filename="ephemeral.py",
                        revision_type="REPLACE",
                        code_content="VALUE = 2\n",
                    ),
                ],
                changelog=_make_changelog("Create and update ephemeral.py in one transaction"),
            )
            pfile = _write_json(root / "p.json", payload)
            self.assertTrue(apply_revisions(payload, root, json_file=pfile))
            self.assertTrue((root / "ephemeral.py").is_file())

            rollback_revisions(payload, root, json_file=pfile)
            self.assertFalse(
                (root / "ephemeral.py").exists(),
                "Net-new file was restored from intermediate backup instead of unlinked!",
            )
    # %% [method:CellSmithStressSuite.test_03_file_create_followed_by_replace_unlinks_on_rollback:end]

    # %% [method:CellSmithStressSuite.test_04_selective_targets_rollback_and_move_delete_idempotency:start]
    def test_04_selective_targets_rollback_and_move_delete_idempotency(self) -> None:
        """`--targets` selectively reverts named files while leaving others untouched."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, val in [("a.py", 1), ("b.py", 2), ("old.py", 3), ("trash.py", 4)]:
                p = root / name
                p.write_text("VAL = %d\n" % val, encoding="utf-8")
                annotate_file(p)

            a_v0 = (root / "a.py").read_text(encoding="utf-8")
            b_v0 = (root / "b.py").read_text(encoding="utf-8")
            old_v0 = (root / "old.py").read_text(encoding="utf-8")
            trash_v0 = (root / "trash.py").read_text(encoding="utf-8")

            payload = dict(
                patch_name="selective-tx.json",
                revisions=[
                    dict(
                        filename="a.py",
                        revision_type="CELL_PATCH",
                        cell_id="module:init:start",
                        code_content="# %% [module:init:start]\nVAL = 10\n# %% [module:init:end]\n",
                    ),
                    dict(
                        filename="b.py",
                        revision_type="CELL_PATCH",
                        cell_id="module:init:start",
                        code_content="# %% [module:init:start]\nVAL = 20\n# %% [module:init:end]\n",
                    ),
                    dict(
                        filename="created.py",
                        revision_type="FILE_CREATE",
                        code_content="VAL = 99\n",
                    ),
                    dict(
                        filename="old.py",
                        revision_type="FILE_MOVE",
                        new_filename="moved.py",
                    ),
                    dict(
                        filename="trash.py",
                        revision_type="FILE_DELETE",
                    ),
                ],
                changelog=_make_changelog("Batch multi-file transaction"),
            )
            pfile = _write_json(root / "sel.json", payload)
            res = _run_cli("patch", str(pfile), str(root), cwd=root)
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)

            # Roll back ONLY a.py and created.py
            rb_partial = _run_cli(
                "rollback", "selective-tx.json", str(root), "--targets", "a.py", "created.py",
                cwd=root,
            )
            self.assertEqual(rb_partial.returncode, 0, msg=rb_partial.stdout + rb_partial.stderr)

            self.assertEqual((root / "a.py").read_text(encoding="utf-8"), a_v0)
            self.assertFalse((root / "created.py").exists())
            # b.py, moved.py, and deleted trash.py must still reflect patched state!
            self.assertIn("VAL = 20", (root / "b.py").read_text(encoding="utf-8"))
            self.assertTrue((root / "moved.py").is_file())
            self.assertFalse((root / "old.py").exists())
            self.assertFalse((root / "trash.py").exists())

            # Now roll back ALL (default `--targets all`)
            rb_all = _run_cli("rollback", "selective-tx.json", str(root), cwd=root)
            self.assertEqual(rb_all.returncode, 0, msg=rb_all.stdout + rb_all.stderr)

            self.assertEqual((root / "a.py").read_text(encoding="utf-8"), a_v0)
            self.assertEqual((root / "b.py").read_text(encoding="utf-8"), b_v0)
            self.assertEqual((root / "old.py").read_text(encoding="utf-8"), old_v0)
            self.assertFalse((root / "moved.py").exists())
            self.assertEqual((root / "trash.py").read_text(encoding="utf-8"), trash_v0)
    # %% [method:CellSmithStressSuite.test_04_selective_targets_rollback_and_move_delete_idempotency:end]

    # %% [method:CellSmithStressSuite.test_05_mid_file_breaking_error_preserves_prior_valid_edits_and_other_files:start]
    def test_05_mid_file_breaking_error_preserves_prior_valid_edits_and_other_files(self) -> None:
        """A syntax error in rev 2 on app.py preserves rev 1, halts rev 3, and allows other.py."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = root / "app.py"
            app.write_text(
                "def first() -> int:\n    return 1\n\n\n"
                "def second() -> int:\n    return 2\n\n\n"
                "def third() -> int:\n    return 3\n",
                encoding="utf-8",
            )
            annotate_file(app)

            payload = dict(
                patch_name="partial-err.json",
                revisions=[
                    dict(
                        filename="app.py",
                        revision_type="CELL_PATCH",
                        cell_id="func:first:start",
                        code_content="# %% [func:first:start]\ndef first() -> int:\n    return 11\n# %% [func:first:end]\n",
                    ),
                    dict(
                        filename="app.py",
                        revision_type="CELL_PATCH",
                        cell_id="func:second:start",
                        code_content="# %% [func:second:start]\ndef second( -> int:\n    return 22\n# %% [func:second:end]\n",
                    ),
                    dict(
                        filename="app.py",
                        revision_type="CELL_PATCH",
                        cell_id="func:third:start",
                        code_content="# %% [func:third:start]\ndef third() -> int:\n    return 33\n# %% [func:third:end]\n",
                    ),
                    dict(
                        filename="independent.py",
                        revision_type="FILE_CREATE",
                        code_content="def ok() -> str:\n    return 'yes'\n",
                    ),
                ],
                changelog=_make_changelog("Test progressive per-file error halting"),
            )
            pfile = _write_json(root / "partial.json", payload)
            res = _run_cli("patch", str(pfile), str(root), cwd=root)
            self.assertEqual(res.returncode, 3, msg=res.stdout + res.stderr)

            # app.py must still parse cleanly, keep rev 1 (11), and preserve second (2) & third (3)
            mod_app = _load_module_from_path("app_after_err", app)
            self.assertEqual(mod_app.first(), 11)
            self.assertEqual(mod_app.second(), 2)
            self.assertEqual(mod_app.third(), 3)

            # independent.py must have succeeded and been annotated
            self.assertTrue((root / "independent.py").is_file())
            mod_ind = _load_module_from_path("ind_after_err", root / "independent.py")
            self.assertEqual(mod_ind.ok(), "yes")
    # %% [method:CellSmithStressSuite.test_05_mid_file_breaking_error_preserves_prior_valid_edits_and_other_files:end]

    # %% [method:CellSmithStressSuite.test_06_anti_duplication_decorators_setters_cell_create_and_header_leak:start]
    def test_06_anti_duplication_decorators_setters_cell_create_and_header_leak(self) -> None:
        """Verify decorator encapsulation, property setter disambiguation, and duplicate guards."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            acct = root / "account.py"
            acct.write_text(
                "from dataclasses import dataclass\n\n\n"
                "@dataclass\n"
                "class Account:\n"
                "    balance: int = 0\n\n"
                "    @property\n"
                "    def dollars(self) -> int:\n"
                "        return self.balance\n\n"
                "    @dollars.setter\n"
                "    def dollars(self, val: int) -> None:\n"
                "        self.balance = val\n",
                encoding="utf-8",
            )
            annotate_file(acct)
            annotated = acct.read_text(encoding="utf-8")
            lines = annotated.splitlines()

            # 1. `class:Account:start` must appear strictly BEFORE `class_header:Account:start`
            cls_idx = next(i for i, l in enumerate(lines) if extract_marker_id(l) == "class:Account:start")
            hdr_idx = next(i for i, l in enumerate(lines) if extract_marker_id(l) == "class_header:Account:start")
            dc_idx = next(i for i, l in enumerate(lines) if "@dataclass" in l)
            self.assertLess(cls_idx, hdr_idx)
            self.assertLess(hdr_idx, dc_idx, "@dataclass must sit inside class_header cell!")

            # 2. Property getter & setter must get distinct cell IDs
            self.assertIn("# %% [method:Account.dollars:start]", annotated)
            self.assertIn("# %% [method:Account.dollars.setter:start]", annotated)

            # 3. Patching `@property` method with `@property` inside code_content must NOT duplicate `@property`
            patch_prop = dict(
                revisions=[
                    dict(
                        filename="account.py",
                        revision_type="CELL_PATCH",
                        cell_id="method:Account.dollars:start",
                        code_content=(
                            "    # %% [method:Account.dollars:start]\n"
                            "    @property\n"
                            "    def dollars(self) -> int:\n"
                            "        return max(0, self.balance)\n"
                            "    # %% [method:Account.dollars:end]\n"
                        ),
                    ),
                ],
                changelog=_make_changelog("Update @property getter without stranding decorator"),
            )
            self.assertTrue(apply_revisions(patch_prop, root))
            self.assertEqual(acct.read_text(encoding="utf-8").count("@property"), 1)

            # 4. Identical CELL_CREATE must succeed idempotently without duplicating the method
            patch_idem = dict(
                revisions=[
                    dict(
                        filename="account.py",
                        revision_type="CELL_CREATE",
                        append_after="method:Account.dollars.setter:end",
                        code_content=(
                            "    def deposit(self, amount: int) -> None:\n"
                            "        self.balance += amount\n"
                        ),
                    ),
                ],
                changelog=_make_changelog("Add deposit method"),
            )
            self.assertTrue(apply_revisions(patch_idem, root))
            self.assertTrue(apply_revisions(patch_idem, root))
            self.assertEqual(acct.read_text(encoding="utf-8").count("def deposit"), 1)

            # 5. Conflicting CELL_CREATE for existing `deposit` must reject and direct to CELL_PATCH
            patch_conflict = dict(
                revisions=[
                    dict(
                        filename="account.py",
                        revision_type="CELL_CREATE",
                        append_after="method:Account.dollars.setter:end",
                        code_content=(
                            "    def deposit(self, amount: int) -> None:\n"
                            "        self.balance += amount * 2\n"
                        ),
                    ),
                ],
                changelog=_make_changelog("Attempt conflicting duplicate method via CELL_CREATE"),
            )
            self.assertFalse(apply_revisions(patch_conflict, root))
            self.assertEqual(acct.read_text(encoding="utf-8").count("def deposit"), 1)

            # 6. `class_header` patch leaking an existing method must be rejected
            patch_leak = dict(
                revisions=[
                    dict(
                        filename="account.py",
                        revision_type="CELL_PATCH",
                        cell_id="class_header:Account:start",
                        code_content=(
                            "# %% [class_header:Account:start]\n"
                            "@dataclass\n"
                            "class Account:\n"
                            "    balance: int = 10\n"
                            "    def deposit(self, amount: int) -> None:\n"
                            "        self.balance += amount\n"
                            "# %% [class_header:Account:end]\n"
                        ),
                    ),
                ],
                changelog=_make_changelog("Attempt class_header leak"),
            )
            self.assertFalse(apply_revisions(patch_leak, root))
            self.assertEqual(acct.read_text(encoding="utf-8").count("def deposit"), 1)
    # %% [method:CellSmithStressSuite.test_06_anti_duplication_decorators_setters_cell_create_and_header_leak:end]

    # %% [method:CellSmithStressSuite.test_07_nested_scopes_without_control_flow_bloat:start]
    def test_07_nested_scopes_without_control_flow_bloat(self) -> None:
        """Nested helpers get lexical markers while control-flow blocks stay clean."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            flow = root / "flow.py"
            flow.write_text(
                "class Processor:\n"
                "    def evaluate(self, items: list[int], mode: str) -> list[int]:\n"
                "        def transform(v: int) -> int:\n"
                "            return v * 2\n\n"
                "        out: list[int] = []\n"
                "        if mode == 'empty':\n"
                "            return []\n"
                "        elif mode == 'single':\n"
                "            if items:\n"
                "                out.append(transform(items[0]))\n"
                "        else:\n"
                "            for num in items:\n"
                "                out.append(transform(num))\n"
                "            else:\n"
                "                out.append(-1)\n"
                "        return out\n",
                encoding="utf-8",
            )
            annotate_file(flow)
            content = flow.read_text(encoding="utf-8")

            self.assertIn("# %% [method:Processor.evaluate.transform:start]", content)
            self.assertIn("# %% [method:Processor.evaluate.transform:end]", content)
            self.assertNotIn("# %% [0:conditional:", content)
            self.assertNotIn("# %% [0:loop:", content)

            surgical = dict(
                revisions=[
                    dict(
                        filename="flow.py",
                        revision_type="CELL_PATCH",
                        cell_id="method:Processor.evaluate.transform:start",
                        code_content=(
                            "        # %% [method:Processor.evaluate.transform:start]\n"
                            "        def transform(v: int) -> int:\n"
                            "            return v * 10\n"
                            "        # %% [method:Processor.evaluate.transform:end]\n"
                        ),
                    ),
                ],
                changelog=_make_changelog("Surgically patch nested helper without touching parent"),
            )
            self.assertTrue(apply_revisions(surgical, root))

            mod = _load_module_from_path("flow_patched", flow)
            proc = mod.Processor()
            self.assertEqual(proc.evaluate([2, 7], "single"), [20])
            self.assertEqual(proc.evaluate([2, 3], "all"), [20, 30, -1])
    # %% [method:CellSmithStressSuite.test_07_nested_scopes_without_control_flow_bloat:end]

    # %% [method:CellSmithStressSuite.test_08_docstring_promotion_and_comment_marker_roundtrip:start]
    def test_08_docstring_promotion_and_comment_marker_roundtrip(self) -> None:
        """Default annotation keeps comments lossless; opt-in promotes docstrings."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc_file = root / "comments.py"
            original_src = (
                "# Core OS and sys imports\n"
                "# Required by runtime environment\n"
                "import os\n"
                "import sys\n\n\n"
                "# Compute deterministic checksum\n"
                "# Uses simple modulo arithmetic\n"
                "def checksum(data: list[int]) -> int:\n"
                "    return sum(data) % 256\n"
            )
            doc_file.write_text(original_src, encoding="utf-8")
            annotate_file(doc_file)
            annotated = doc_file.read_text(encoding="utf-8")

            tree = ast.parse(annotated)
            fn_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "checksum")
            self.assertIsNone(ast.get_docstring(fn_node))

            imp_line = next(l for l in annotated.splitlines() if "imports:start" in l)
            parsed = parse_marker(imp_line)
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed[0], "imports:start")
            self.assertIn("Core OS and sys imports", parsed[1] or "")

            patch_imp = dict(
                revisions=[
                    dict(
                        filename="comments.py",
                        revision_type="CELL_PATCH",
                        cell_id="imports:start",
                        code_content=(
                            "# %% [imports:start]\n"
                            "import json\n"
                            "import os\n"
                            "import sys\n"
                            "# %% [imports:end]\n"
                        ),
                    ),
                ],
                changelog=_make_changelog("Add json import while preserving attached comment"),
            )
            self.assertTrue(apply_revisions(patch_imp, root))

            strip_file(doc_file, strip_prompt=True, strip_markers=True)
            stripped = doc_file.read_text(encoding="utf-8")
            self.assertNotIn("# %% [", stripped)
            self.assertIn("# Core OS and sys imports\n# Required by runtime environment\nimport json", stripped)
            self.assertIn("# Compute deterministic checksum\n# Uses simple modulo arithmetic\ndef checksum", stripped)
            ast.parse(stripped)

            annotate_file(doc_file, promote_docstrings=True)
            promoted_tree = ast.parse(doc_file.read_text(encoding="utf-8"))
            promoted_fn = next(
                n for n in promoted_tree.body if isinstance(n, ast.FunctionDef) and n.name == "checksum"
            )
            doc = ast.get_docstring(promoted_fn)
            self.assertIsNotNone(doc)
            self.assertIn("Compute deterministic checksum", doc)
            self.assertIn("Uses simple modulo arithmetic", doc)
    # %% [method:CellSmithStressSuite.test_08_docstring_promotion_and_comment_marker_roundtrip:end]

    # %% [method:CellSmithStressSuite.test_09_graph_branch_traversal_constructors_reexports_and_typed_receivers:start]
    def test_09_graph_branch_traversal_constructors_reexports_and_typed_receivers(self) -> None:
        """Verify CellGraph edge accuracy and ReadCompiler branch skeleton surfacing."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "pkg"
            pkg.mkdir()

            (pkg / "__init__.py").write_text(
                "from pkg.worker import Worker, shared_util\n",
                encoding="utf-8",
            )
            (pkg / "worker.py").write_text(
                "def init_db() -> None:\n"
                "    pass\n\n\n"
                "def shared_util() -> int:\n"
                "    return 42\n\n\n"
                "class Decoy:\n"
                "    def execute(self) -> int:\n"
                "        return -1\n\n\n"
                "class Worker:\n"
                "    def __init__(self) -> None:\n"
                "        init_db()\n\n"
                "    def execute(self) -> int:\n"
                "        return shared_util()\n",
                encoding="utf-8",
            )
            (root / "driver.py").write_text(
                "from pkg import Worker\n"
                "import pkg.worker as wmod\n\n\n"
                "def on_branch() -> None:\n"
                "    pass\n\n\n"
                "def on_loop() -> None:\n"
                "    pass\n\n\n"
                "def on_try_body() -> None:\n"
                "    pass\n\n\n"
                "def on_finally() -> None:\n"
                "    pass\n\n\n"
                "def entry(flag: bool, seq: list[int]) -> int:\n"
                "    worker = Worker()\n"
                "    try:\n"
                "        on_try_body()\n"
                "        val = worker.execute() + wmod.shared_util()\n"
                "    finally:\n"
                "        on_finally()\n"
                "    if flag:\n"
                "        on_branch()\n"
                "    for _ in seq:\n"
                "        on_loop()\n"
                "    return val\n",
                encoding="utf-8",
            )

            graph = build_graph(root)
            entry_edges = graph.edges["driver.py:func:entry"]

            self.assertEqual(entry_edges.get("pkg/worker.py:method:Worker.__init__"), LINEAR)
            self.assertEqual(entry_edges.get("pkg/worker.py:method:Worker.execute"), LINEAR)
            self.assertNotIn("pkg/worker.py:method:Decoy.execute", entry_edges)
            self.assertEqual(entry_edges.get("pkg/worker.py:func:shared_util"), LINEAR)
            self.assertEqual(entry_edges.get("driver.py:func:on_try_body"), LINEAR)
            self.assertEqual(entry_edges.get("driver.py:func:on_finally"), LINEAR)
            self.assertEqual(entry_edges.get("driver.py:func:on_branch"), BRANCHING)
            self.assertEqual(entry_edges.get("driver.py:func:on_loop"), LOOPS)

            req = ReadRequest(
                entry="driver.py:func:entry:start",
                trace_depth=1,
                trace_type="linear",
                ast_layers=1,
            )
            compiler = ReadCompiler(graph, req)
            rendered = compiler.compile()

            self.assertEqual(compiler.fidelity.get("pkg/worker.py:method:Worker.__init__"), FULL)
            self.assertEqual(compiler.fidelity.get("pkg/worker.py:method:Worker.execute"), FULL)
            self.assertEqual(compiler.fidelity.get("driver.py:func:on_try_body"), FULL)
            self.assertEqual(compiler.fidelity.get("driver.py:func:on_finally"), FULL)
            self.assertEqual(compiler.fidelity.get("driver.py:func:on_branch"), SKELETON)
            self.assertEqual(compiler.fidelity.get("driver.py:func:on_loop"), SKELETON)
            self.assertNotIn("# %% [0:conditional:", rendered)
            self.assertNotIn("# %% [0:loop:", rendered)
    # %% [method:CellSmithStressSuite.test_09_graph_branch_traversal_constructors_reexports_and_typed_receivers:end]

    # %% [method:CellSmithStressSuite.test_10_live_hello_world_sandbox_if_bootstrapped:start]
    def test_10_live_hello_world_sandbox_if_bootstrapped(self) -> None:
        """If `hello_world.py` + `greeter_pkg` are present alongside this test, verify them."""
        here = Path(__file__).resolve().parent
        hw = here / "hello_world.py"
        pkg = here / "greeter_pkg" / "engine.py"
        if not (hw.is_file() and pkg.is_file()):
            self.skipTest("hello_world.py + greeter_pkg not yet bootstrapped in tests/")

        proc = subprocess.run(
            [sys.executable, str(hw), "Ada", "Grace"],
            cwd=str(here),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("STANDARD MODE", proc.stdout)
        self.assertIn("Hello, Ada.", proc.stdout)
        self.assertIn("Hello, Grace.", proc.stdout)

        read_res = _run_cli(
            "read", "--entry", "hello_world.py:func:run_cli:start",
            "--trace-depth", "2", str(here),
            cwd=here,
        )
        self.assertEqual(read_res.returncode, 0, msg=read_res.stderr)
        self.assertIn("method:Greeter.__init__", read_res.stdout)
        self.assertIn("method:Greeter.render_greeting", read_res.stdout)
    # %% [method:CellSmithStressSuite.test_10_live_hello_world_sandbox_if_bootstrapped:end]

    # %% [method:CellSmithStressSuite.test_11_regression_fixes_registry_ignore_scope_telemetry_and_escapes:start]
    def test_11_regression_fixes_registry_ignore_scope_telemetry_and_escapes(self) -> None:
        """Verify AdaptorRegistry singleton, comment unescaping, .gitignore scoping, and telemetry markers."""
        r1 = AdaptorRegistry()
        r2 = AdaptorRegistry()
        self.assertIs(r1, r2)
        load_all_adapters()
        self.assertIsNone(get_adapter("__nonexistent_adapter__"))

        raw_comment = "Use \\n for newline, \\\\ for slash, and [a] for list\nSecond line"
        marker_line = f"    # %% [func:demo:start]{encode_marker_comment(raw_comment)}\n"
        parsed = parse_marker(marker_line)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed[0], "func:demo:start")
        self.assertEqual(parsed[1], raw_comment)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a").mkdir()
            (root / "b").mkdir()
            (root / "a" / ".gitignore").write_text("secret.txt\n", encoding="utf-8")
            (root / "a" / "secret.txt").write_text("hidden", encoding="utf-8")
            (root / "b" / "secret.txt").write_text("visible", encoding="utf-8")

            report = tree_report(root)
            self.assertNotIn("F a/secret.txt", report)
            self.assertIn("F b/secret.txt", report)

            mod_file = root / "traced.py"
            mod_file.write_text(
                "# Important helper\n"
                "def target(x: int) -> int:\n"
                "    return x + 1\n",
                encoding="utf-8",
            )
            annotate_file(mod_file)
            wrapped = instrument_file(mod_file, ["func:target"])
            self.assertEqual(wrapped, 1)
            lines = mod_file.read_text(encoding="utf-8").splitlines()
            dec_idx = next(i for i, l in enumerate(lines) if "@focal_trace" in l)
            start_idx = next(i for i, l in enumerate(lines) if extract_marker_id(l) == "func:target:start")
            self.assertLess(dec_idx, start_idx)
    # %% [method:CellSmithStressSuite.test_11_regression_fixes_registry_ignore_scope_telemetry_and_escapes:end]

    # %% [method:CellSmithStressSuite.test_12_mcp_server_yaml_tools_smoke_help_and_force_reannotate:start]
    def test_12_mcp_server_yaml_tools_smoke_help_and_force_reannotate(self) -> None:
        """Verify decoupled YAML MCP tools, path jail, auto --help smoke tests, and forced reannotate."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli_script = root / "tool_cli.py"
            cli_script.write_text(
                "import argparse\n\n"
                "def run() -> int:\n"
                "    return 1\n\n"
                "if __name__ == '__main__':\n"
                "    p = argparse.ArgumentParser(description='demo')\n"
                "    p.parse_args()\n",
                encoding="utf-8",
            )
            self.assertTrue(detect_cli_help_capable(cli_script))

            engine = CellSmithMCPServer(root=root)
            tool_names = [t["name"] for t in engine.list_tools()]
            self.assertIn("cellsmith_annotate", tool_names)
            self.assertIn("cellsmith_patch", tool_names)
            self.assertIn("cellsmith_read", tool_names)

            # Annotate via MCP always applies agent pointer header and refreshes skill doc
            ann_res = engine.call_tool("cellsmith_annotate", {"target": "."})
            self.assertIn("STATUS: 200 OK", ann_res)
            self.assertIn("[ai_schema:pointer]", cli_script.read_text(encoding="utf-8"))
            self.assertTrue((root / "CELLSMITH_PATCH_SCHEMA.md").is_file())

            # Force reannotate rewrites file cleanly even when already annotated
            mtime_before = cli_script.stat().st_mtime_ns
            reannotate_file(cli_script, root, force=True)
            self.assertGreaterEqual(cli_script.stat().st_mtime_ns, mtime_before)

            # Path traversal outside workspace root is rejected
            escape_res = engine.call_tool(
                "cellsmith_survey",
                {"mode": "raw_file", "filename": "../outside.txt"},
            )
            self.assertIn("escapes workspace root", escape_res)

            # Clean patch triggers automatic `--help` smoke check and returns 200 OK
            patch_res = engine.call_tool(
                "cellsmith_patch",
                {
                    "patch_name": "mcp-smoke.json",
                    "revisions": [
                        {
                            "filename": "tool_cli.py",
                            "revision_type": "CELL_PATCH",
                            "cell_id": "func:run:start",
                            "code_content": (
                                "# %% [func:run:start]\n"
                                "def run() -> int:\n"
                                "    return 42\n"
                                "# %% [func:run:end]\n"
                            ),
                        }
                    ],
                    "changelog": _make_changelog("Return 42 from run()"),
                },
            )
            self.assertIn("STATUS: 200 OK", patch_res)
            self.assertIn("Smoke [--help tool_cli.py] OK - exited 0", patch_res)

            # Patch introducing a broken import passes AST syntax check but fails startup smoke test
            broken_res = engine.call_tool(
                "cellsmith_patch",
                {
                    "patch_name": "mcp-broken-import.json",
                    "revisions": [
                        {
                            "filename": "tool_cli.py",
                            "revision_type": "CELL_PATCH",
                            "cell_id": "imports:start",
                            "code_content": (
                                "# %% [imports:start]\n"
                                "import argparse\n"
                                "import nonexistent_cellsmith_dep_xyz\n"
                                "# %% [imports:end]\n"
                            ),
                        }
                    ],
                    "changelog": _make_changelog("Introduce broken import to test startup smoke"),
                },
            )
            self.assertIn("STATUS: 207 PARTIAL", broken_res)
            self.assertIn("Smoke [--help tool_cli.py] FAILED", broken_res)

            # Rollback via MCP restores clean state
            rb_res = engine.call_tool("cellsmith_rollback", {"patch_name": "mcp-broken-import.json"})
            self.assertIn("STATUS: 200 OK", rb_res)
            self.assertNotIn("nonexistent_cellsmith_dep_xyz", cli_script.read_text(encoding="utf-8"))
    # %% [method:CellSmithStressSuite.test_12_mcp_server_yaml_tools_smoke_help_and_force_reannotate:end]

    # %% [method:CellSmithStressSuite.test_13_yaml_graph_read_mcp_cache_and_compact_context:start]
    def test_13_yaml_graph_read_mcp_cache_and_compact_context(self) -> None:
        """Verify YAML indexing in CellGraph, MCP graph caching, and compact MCP read output."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.yaml"
            cfg.write_text(
                "search_engines:\n"
                "  - google.com\n"
                "redirect_limit: 10\n",
                encoding="utf-8",
            )
            annotate_file(cfg)

            cl = cell_list_report(root, "config.yaml")
            self.assertIn("# best entry:  config.yaml:top:search_engines", cl)
            self.assertNotIn("# best entry:  config.yaml:top:search_engines:start", cl)

            engine = CellSmithMCPServer(root=root)
            yaml_slice = engine.call_tool("cellsmith_read", {"entry": "config.yaml"})
            self.assertIn("# %% [top:search_engines:start]", yaml_slice)
            self.assertIn("# %% [top:redirect_limit:start]", yaml_slice)
            self.assertNotIn("[ai_schema:context_rules]", yaml_slice)

            g1 = engine._get_graph()
            g2 = engine._get_graph()
            self.assertIs(g1, g2)

            cli_slice = compile_read(g1, ReadRequest(entry="config.yaml:top:search_engines:start"))
            self.assertIn("[ai_schema:context_rules]", cli_slice)
            self.assertIn("redirect_limit: 10", cli_slice)

            patch_res = engine.call_tool(
                "cellsmith_patch",
                {
                    "patch_name": "yaml-bump.json",
                    "revisions": [
                        {
                            "filename": "config.yaml",
                            "revision_type": "CELL_PATCH",
                            "cell_id": "top:redirect_limit:start",
                            "code_content": (
                                "# %% [top:redirect_limit:start]\n"
                                "redirect_limit: 20\n"
                                "# %% [top:redirect_limit:end]\n"
                            ),
                        }
                    ],
                    "changelog": _make_changelog("Increase redirect_limit in config.yaml"),
                },
            )
            self.assertIn("STATUS: 200 OK", patch_res)
            g3 = engine._get_graph()
            self.assertIsNot(g1, g3)
            updated_slice = engine.call_tool("cellsmith_read", {"entry": "config.yaml"})
            self.assertIn("redirect_limit: 20", updated_slice)
    # %% [method:CellSmithStressSuite.test_13_yaml_graph_read_mcp_cache_and_compact_context:end]

    # %% [method:CellSmithStressSuite.test_14_cell_id_filename_prefix_normalization_and_mcp_schema_docs:start]
    def test_14_cell_id_filename_prefix_normalization_and_mcp_schema_docs(self) -> None:
        """Verify filename-prefixed cell_id/append_after tolerance and self-documenting MCP schema."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "pkg"
            pkg.mkdir()
            mod_path = pkg / "mod.py"
            mod_path.write_text(
                "def greet(name: str) -> str:\n"
                "    return f'hi {name}'\n",
                encoding="utf-8",
            )
            annotate_file(mod_path)

            engine = CellSmithMCPServer(root=root)
            patch_tool = next(t for t in engine.list_tools() if t["name"] == "cellsmith_patch")
            rev_props = patch_tool["inputSchema"]["properties"]["revisions"]["items"]["properties"]
            for field in ("filename", "revision_type", "cell_id", "code_content", "new_filename", "append_after"):
                self.assertTrue(rev_props[field].get("description"), f"Missing description on revisions.{field}")
            cl_props = patch_tool["inputSchema"]["properties"]["changelog"]["items"]["properties"]
            for field in ("change_type", "summary", "details", "author"):
                self.assertTrue(cl_props[field].get("description"), f"Missing description on changelog.{field}")

            mcp_res = engine.call_tool(
                "cellsmith_patch",
                {
                    "patch_name": "prefixed-ids.json",
                    "revisions": [
                        {
                            "filename": "pkg/mod.py",
                            "revision_type": "CELL_PATCH",
                            "cell_id": "pkg/mod.py:func:greet:start",
                            "code_content": (
                                "def greet(name: str) -> str:\n"
                                "    return f'hello {name}'\n"
                            ),
                        },
                        {
                            "filename": "pkg/mod.py",
                            "revision_type": "CELL_CREATE",
                            "append_after": "pkg/mod.py:func:greet:end",
                            "code_content": (
                                "def farewell(name: str) -> str:\n"
                                "    return f'bye {name}'\n"
                            ),
                        },
                    ],
                    "changelog": _make_changelog("Patch and append using filename-prefixed cell IDs"),
                },
            )
            self.assertIn("STATUS: 200 OK", mcp_res)

            basename_patch = dict(
                revisions=[
                    dict(
                        filename="pkg/mod.py",
                        revision_type="CELL_PATCH",
                        cell_id="mod.py:func:greet:start",
                        code_content="def greet(name: str) -> str:\n    return f'hey {name}'\n",
                    ),
                ],
                changelog=_make_changelog("Patch using basename-prefixed cell ID"),
            )
            self.assertTrue(apply_revisions(basename_patch, root))

            mod = _load_module_from_path("prefixed_mod", mod_path)
            self.assertEqual(mod.greet("Ada"), "hey Ada")
            self.assertEqual(mod.farewell("Ada"), "bye Ada")

            dup_text = mod_path.read_text(encoding="utf-8")
            dup_text += "\n# %% [func:greet:start]\ndef greet_dup():\n    pass\n# %% [func:greet:end]\n"
            mod_path.write_text(dup_text, encoding="utf-8")
            with self.assertRaises(AmbiguousMarkerError):
                apply_revisions(
                    dict(
                        revisions=[
                            dict(
                                filename="pkg/mod.py",
                                revision_type="CELL_PATCH",
                                cell_id="./pkg/mod.py:func:greet:start",
                                code_content="def greet(name: str) -> str:\n    return name\n",
                            )
                        ],
                        changelog=_make_changelog("Trigger ambiguity with prefixed cell ID"),
                    ),
                    root,
                )
    # %% [method:CellSmithStressSuite.test_14_cell_id_filename_prefix_normalization_and_mcp_schema_docs:end]
# %% [class:CellSmithStressSuite:end]


# %% [module:main_guard:start]
if __name__ == "__main__":
    unittest.main(verbosity=2)
# %% [module:main_guard:end]
