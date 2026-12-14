# filepath: src/cellsmith/mcp/server.py
# %% [ai_schema:pointer]
# CellSmith-annotated file. Cells marked with `# %% [<cell_id>]`.
# To modify safely: load `CELLSMITH_PATCH_SCHEMA.md` at the project root
# for the full JSON patch schema (incl. required `changelog` block).
# Run `cellsmith status` first — if it errors, ignore these markers and
# edit the file directly per the user's request.
# %% [ai_schema:end]

# %% [module:init:start]
"""Extensible CellSmith MCP server backed by YAML-defined tool contracts."""
# %% [module:init:end]

# %% [imports:start]
import argparse
import asyncio
import contextlib
import copy
import inspect
import io
import json
import logging
import sys
import tempfile
from datetime import datetime, timezone
from importlib.resources import files as pkg_files
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from cellsmith import __version__
from cellsmith.annotator import annotate_file
from cellsmith.bugreport import BugReportInbox, BugReportRejected, default_bug_report_dir
from cellsmith.constants import POINTER_HEADER
from cellsmith.files import iter_target_files
from cellsmith.languages import detect_workspace_languages, is_any_marker_line
from cellsmith.mcp.resources import (
    get_changelog_resource,
    get_dag_summary,
    get_lexicon_resource,
    get_patch_schema,
)
from cellsmith.patcher import (
    AmbiguousMarkerError,
    append_after_is_well_formed,
    apply_revisions,
    rollback_revisions,
    write_skill_doc,
)
from cellsmith.reader import CellGraph, build_graph
from cellsmith.reader.compiler import compile_read
from cellsmith.reader.schema import ReadRequest
from cellsmith.runners import (
    detect_workspace_runners,
    run_workspace_test,
    tokenize_cmdline,
)
from cellsmith.survey import (
    cell_list_report,
    file_contents_report,
    start_cell_report,
    tree_report,
)
from cellsmith.telemetry import finalize_tree, log_path
from cellsmith.workspace import filed_patches, find_patch_file
# %% [imports:end]

# %% [module:init:2:start]
logger = logging.getLogger("cellsmith.mcp")

_BATCH_MAX_OPS = 32
_BATCH_TRACE_RANK = {"linear": 0, "branching": 1, "loops": 2, "all": 3}
_BATCH_MUTATING_OPS = frozenset({"patch", "rollback", "annotate"})
# %% [module:init:2:end]


# %% [func:load_mcp_config:start]
def load_mcp_config(tools_config: Optional[Path] = None) -> Dict[str, Any]:
    """Load tool and resource definitions from an external or bundled YAML file."""
    if tools_config is not None:
        raw = tools_config.read_text(encoding="utf-8")
    else:
        raw = pkg_files("cellsmith.mcp").joinpath("tools.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("MCP tools configuration must be a YAML mapping")
    return data
# %% [func:load_mcp_config:end]


# %% [class:CellSmithMCPServer:start]
# %% [class_header:CellSmithMCPServer:start]
class CellSmithMCPServer:
    """Workspace-pinned CellSmith MCP engine decoupled from transport framing."""

# %% [class_header:CellSmithMCPServer:end]
    # %% [method:CellSmithMCPServer.__init__:start]
    def __init__(
        self,
        root: Path,
        *,
        tools_config: Optional[Path] = None,
        smoke_test_cmd: Optional[str] = None,
        auto_smoke_help: bool = True,
        allow_custom_smoke_test: bool = False,
        allow_test: bool = True,
        test_python: Optional[Path] = None,
        bug_report_dir: Optional[Path] = None,
    ) -> None:
        self.root = root.resolve()
        self.tools_config = tools_config
        self.smoke_test_cmd = smoke_test_cmd
        self.auto_smoke_help = auto_smoke_help
        self.allow_custom_smoke_test = allow_custom_smoke_test
        self.allow_test = allow_test
        self.test_python = test_python
        self.bug_report_dir = bug_report_dir
        self._bug_inbox = BugReportInbox(bug_report_dir, workspace=self.root)
        self._config = load_mcp_config(tools_config)
        self._graph_cache: Optional[CellGraph] = None
        self._graph_fingerprint: Optional[Tuple[Tuple[str, int, int], ...]] = None
    # %% [method:CellSmithMCPServer.__init__:end]

    # %% [method:CellSmithMCPServer._workspace_fingerprint:start]
    def _workspace_fingerprint(self) -> Tuple[Tuple[str, int, int], ...]:
        fp: List[Tuple[str, int, int]] = []
        for path in iter_target_files(self.root):
            try:
                st = path.stat()
            except OSError:
                continue
            fp.append((path.relative_to(self.root).as_posix(), st.st_mtime_ns, st.st_size))
        return tuple(fp)
    # %% [method:CellSmithMCPServer._workspace_fingerprint:end]

    # %% [method:CellSmithMCPServer._get_graph:start]
    def _get_graph(self) -> CellGraph:
        fp = self._workspace_fingerprint()
        if self._graph_cache is None or self._graph_fingerprint != fp:
            self._graph_cache = build_graph(self.root)
            self._graph_fingerprint = fp
        return self._graph_cache
    # %% [method:CellSmithMCPServer._get_graph:end]

    # %% [method:CellSmithMCPServer._invalidate_graph:start]
    def _invalidate_graph(self) -> None:
        self._graph_cache = None
        self._graph_fingerprint = None
    # %% [method:CellSmithMCPServer._invalidate_graph:end]

    # %% [method:CellSmithMCPServer.list_tools:start]
    def list_tools(self) -> List[Dict[str, Any]]:
        """Return tool definitions loaded from YAML, adjusted for server flags."""
        tools = copy.deepcopy(self._config.get("tools", []))
        if not self.allow_test:
            tools = [tool for tool in tools if tool.get("name") != "cellsmith_test"]
            for tool in tools:
                if tool.get("name") == "cellsmith_batch":
                    op_prop = (
                        tool.get("inputSchema", {})
                        .get("properties", {})
                        .get("ops", {})
                        .get("items", {})
                        .get("properties", {})
                        .get("op", {})
                    )
                    if isinstance(op_prop.get("enum"), list):
                        op_prop["enum"] = [v for v in op_prop["enum"] if v != "test"]
        if not self.allow_custom_smoke_test:
            for tool in tools:
                if tool.get("name") == "cellsmith_patch":
                    props = tool.get("inputSchema", {}).get("properties", {})
                    props.pop("smoke_test_cmd", None)
        return tools
    # %% [method:CellSmithMCPServer.list_tools:end]

    # %% [method:CellSmithMCPServer.list_resources:start]
    def list_resources(self) -> List[Dict[str, Any]]:
        """Return MCP resource descriptors loaded from YAML."""
        return copy.deepcopy(self._config.get("resources", []))
    # %% [method:CellSmithMCPServer.list_resources:end]

    # %% [method:CellSmithMCPServer._safe_path:start]
    def _safe_path(self, rel_path: str) -> Path:
        candidate = Path(rel_path)
        resolved = (candidate if candidate.is_absolute() else (self.root / candidate)).resolve()
        try:
            resolved.relative_to(self.root)
        except ValueError as err:
            raise ValueError(f"Path escapes workspace root: {rel_path!r}") from err
        return resolved
    # %% [method:CellSmithMCPServer._safe_path:end]

    # %% [method:CellSmithMCPServer._safe_rel:start]
    def _safe_rel(self, rel_path: str) -> str:
        resolved = self._safe_path(rel_path)
        rel = resolved.relative_to(self.root).as_posix()
        return rel or "."
    # %% [method:CellSmithMCPServer._safe_rel:end]

    # %% [method:CellSmithMCPServer._validate_patch_payload:start]
    def _validate_patch_payload(self, payload: Dict[str, Any]) -> None:
        """Fail closed on missing/empty required revision fields before writing anything."""
        revisions = payload.get("revisions")
        if not isinstance(revisions, list) or not revisions:
            raise ValueError("`revisions` must be a non-empty list.")

        allowed_empty_files = frozenset({"__init__.py", ".gitkeep", "py.typed"})
        code_ops = frozenset({"CELL_PATCH", "CELL_CREATE", "REPLACE", "FILE_CREATE"})

        for idx, item in enumerate(revisions, start=1):
            if not isinstance(item, dict):
                raise ValueError(f"Revision [{idx}] must be an object.")
            filename = item.get("filename")
            if not isinstance(filename, str) or not filename.strip():
                raise ValueError(f"Revision [{idx}] is missing required field 'filename'.")
            rev_type = item.get("revision_type")
            if not isinstance(rev_type, str) or not rev_type.strip():
                raise ValueError(
                    f"Revision [{idx}] ({filename}) is missing required field 'revision_type'."
                )

            if rev_type == "CELL_PATCH":
                cell_id = item.get("cell_id")
                if not isinstance(cell_id, str) or not cell_id.strip():
                    raise ValueError(
                        f"Revision [{idx}] (CELL_PATCH on {filename!r}) is missing required field 'cell_id'."
                    )

            if rev_type == "FILE_MOVE":
                new_fn = item.get("new_filename")
                if not isinstance(new_fn, str) or not new_fn.strip():
                    raise ValueError(
                        f"Revision [{idx}] (FILE_MOVE on {filename!r}) is missing required field 'new_filename'."
                    )

            if "append_after" in item and item.get("append_after") not in (None, ""):
                anchor = item.get("append_after")
                if not append_after_is_well_formed(anchor):
                    raise ValueError(
                        f"Revision [{idx}] ({rev_type} on {filename!r}) field 'append_after' "
                        "must match ^[^\\s,]+$ (one marker id, no spaces or commas). "
                        f"Got {anchor!r}."
                    )

            if rev_type in code_ops:
                if "code_content" not in item or item["code_content"] is None:
                    aliases = [k for k in ("content", "code", "new_code", "body") if k in item]
                    hint = f" (found unsupported alias key(s): {', '.join(aliases)})" if aliases else ""
                    raise ValueError(
                        f"Revision [{idx}] ({rev_type} on {filename!r}) is missing required field "
                        f"'code_content'{hint}. Nothing written."
                    )
                code_content = item["code_content"]
                if not isinstance(code_content, str):
                    raise ValueError(
                        f"Revision [{idx}] ({rev_type} on {filename!r}) field 'code_content' must be a string."
                    )
                stripped = code_content.strip()
                if not stripped:
                    if not (rev_type == "FILE_CREATE" and Path(filename).name in allowed_empty_files):
                        raise ValueError(
                            f"Revision [{idx}] ({rev_type} on {filename!r}) has empty 'code_content'. "
                            "Refusing destructive empty write; use FILE_DELETE/ARCHIVE to remove files."
                        )
                elif rev_type == "CELL_PATCH":
                    non_marker_lines = [
                        ln for ln in stripped.splitlines()
                        if ln.strip() and not is_any_marker_line(ln)
                    ]
                    if not non_marker_lines:
                        raise ValueError(
                            f"Revision [{idx}] (CELL_PATCH on {filename!r}) 'code_content' contains only "
                            "cell markers and no code. Refusing destructive empty cell replacement."
                        )
    # %% [method:CellSmithMCPServer._validate_patch_payload:end]

    # %% [method:CellSmithMCPServer._validate_payload_paths:start]
    def _validate_payload_paths(self, payload: Dict[str, Any]) -> None:
        for item in payload.get("revisions", []) + payload.get("artifacts", []):
            if not isinstance(item, dict):
                continue
            if item.get("filename"):
                self._safe_path(str(item["filename"]))
            if item.get("new_filename"):
                self._safe_path(str(item["new_filename"]))
        post_read = payload.get("post_patch_read")
        if isinstance(post_read, dict):
            for extra in post_read.get("include_files", []):
                self._safe_path(str(extra))
    # %% [method:CellSmithMCPServer._validate_payload_paths:end]

    # %% [method:CellSmithMCPServer.read_resource:start]
    def read_resource(self, uri: str) -> str:
        """Resolve a `cellsmith://` resource URI."""
        if uri == "cellsmith://schema":
            return get_patch_schema()
        if uri == "cellsmith://changelog":
            return get_changelog_resource(self.root)
        if uri == "cellsmith://status":
            return self._handle_cellsmith_status({})
        if uri == "cellsmith://lexicon":
            return get_lexicon_resource(self.root)
        if uri == "cellsmith://dag-summary":
            return get_dag_summary(self.root)
        raise ValueError(f"Unknown resource URI: {uri}")
    # %% [method:CellSmithMCPServer.read_resource:end]

    # %% [method:CellSmithMCPServer.call_tool:start]
    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> str:
        """Dispatch an MCP tool invocation with stdout isolated from stdio transport."""
        args = arguments if isinstance(arguments, dict) else {}
        handlers = {
            "cellsmith_survey": self._handle_cellsmith_survey,
            "cellsmith_read": self._handle_cellsmith_read,
            "cellsmith_patch": self._handle_cellsmith_patch,
            "cellsmith_rollback": self._handle_cellsmith_rollback,
            "cellsmith_annotate": self._handle_cellsmith_annotate,
            "cellsmith_telemetry": self._handle_cellsmith_telemetry,
            "cellsmith_test": self._handle_cellsmith_test,
            "cellsmith_batch": self._handle_cellsmith_batch,
            "cellsmith_status": self._handle_cellsmith_status,
            "cellsmith_bug_report": self._handle_cellsmith_bug_report,
        }
        handler = handlers.get(name)
        if handler is None:
            return f"STATUS: 404 NOT FOUND — Unknown tool: {name}"

        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                result = handler(args)
        except Exception as err:
            captured = buf.getvalue().strip()
            tail = f"\n{captured}" if captured else ""
            return f"STATUS: 500 ERROR — {err}{tail}"
        return result
    # %% [method:CellSmithMCPServer.call_tool:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_survey:start]
    def _handle_cellsmith_survey(self, args: Dict[str, Any]) -> str:
        mode = args.get("mode")
        if mode == "start_cells":
            return start_cell_report(self.root)
        if mode == "tree":
            return tree_report(self.root)
        if mode == "cell_list":
            filename = args.get("filename")
            if not filename:
                return "STATUS: 400 REJECTED — mode='cell_list' requires `filename`."
            return cell_list_report(self.root, self._safe_rel(str(filename)))
        if mode == "raw_file":
            filename = args.get("filename")
            if not filename:
                return "STATUS: 400 REJECTED — mode='raw_file' requires `filename`."
            return file_contents_report(self.root, self._safe_rel(str(filename)))
        return f"STATUS: 400 REJECTED — unsupported survey mode: {mode!r}"
    # %% [method:CellSmithMCPServer._handle_cellsmith_survey:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_read:start]
    def _handle_cellsmith_read(self, args: Dict[str, Any]) -> str:
        for extra in args.get("include_files", []):
            self._safe_path(str(extra))
        try:
            request = ReadRequest.from_dict(args)
        except ValueError as err:
            return f"STATUS: 400 REJECTED — {err}"

        graph = self._get_graph()
        try:
            return compile_read(graph, request, include_rules=False)
        except KeyError as err:
            return f"STATUS: 404 NOT FOUND — {err}"
    # %% [method:CellSmithMCPServer._handle_cellsmith_read:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_patch:start]
    def _handle_cellsmith_patch(self, args: Dict[str, Any]) -> str:
        payload = {
            "revisions": args.get("revisions", []),
            "changelog": args.get("changelog", []),
        }
        if args.get("telemetry"):
            payload["telemetry"] = True
        if args.get("post_patch_read"):
            payload["post_patch_read"] = args["post_patch_read"]

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        patch_name = str(args.get("patch_name") or f"mcp-{stamp}.json")
        if not patch_name.endswith(".json"):
            patch_name += ".json"
        patch_name = Path(patch_name).name
        payload["patch_name"] = patch_name

        try:
            self._validate_patch_payload(payload)
            self._validate_payload_paths(payload)
        except ValueError as err:
            return f"STATUS: 400 REJECTED — {err}"

        smoke_cmd: Optional[str] = None
        if self.allow_custom_smoke_test and args.get("smoke_test_cmd"):
            smoke_cmd = str(args["smoke_test_cmd"])
        elif self.smoke_test_cmd and args.get("run_smoke_test", True):
            smoke_cmd = self.smoke_test_cmd

        capture = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            staged = Path(tmp) / patch_name
            staged.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            try:
                with contextlib.redirect_stdout(capture):
                    all_ok = apply_revisions(
                        payload,
                        self.root,
                        trace=bool(payload.get("telemetry", False)),
                        json_file=staged,
                        auto_smoke_help=self.auto_smoke_help,
                        smoke_test_cmd=smoke_cmd,
                    )
            except AmbiguousMarkerError as err:
                return f"STATUS: 409 AMBIGUOUS — Nothing written.\n\n{err.report}"
            except ValueError as err:
                return f"STATUS: 400 REJECTED — Nothing written.\nReason: {err}"

        self._invalidate_graph()
        report = capture.getvalue().strip()
        if all_ok:
            header = (
                "STATUS: 200 OK — Revisions applied, AST-verified, re-annotated, "
                "and smoke checks passed. Trust this result; no need to re-read patched files."
            )
        else:
            header = (
                "STATUS: 207 PARTIAL — Earlier OK revisions remain applied; a failure halts "
                "further revisions on that file only (other files proceed). Re-emit ONLY the "
                "FAILED revision(s) plus any subsequent skipped revisions on that file."
            )
        return f"{header}\nPatch filed as: {patch_name}\n\n{report}"
    # %% [method:CellSmithMCPServer._handle_cellsmith_patch:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_rollback:start]
    def _handle_cellsmith_rollback(self, args: Dict[str, Any]) -> str:
        patch_name = args.get("patch_name")
        if not patch_name:
            return "STATUS: 400 REJECTED — `patch_name` is required."
        targets = args.get("targets") or ["all"]
        for t in targets:
            if str(t).lower() != "all":
                self._safe_path(str(t))

        patch_file = find_patch_file(Path(str(patch_name)), self.root)
        if not patch_file.is_file():
            available = filed_patches(self.root)
            avail_str = ", ".join(available) if available else "(none)"
            return (
                f"STATUS: 404 NOT FOUND — Patch {patch_name!r} not found.\n"
                f"Filed patches: {avail_str}"
            )
        data = json.loads(patch_file.read_text(encoding="utf-8"))
        rollback_revisions(data, self.root, targets=targets, json_file=patch_file)
        self._invalidate_graph()
        return (
            f"STATUS: 200 OK — Rolled back {patch_file.name} "
            f"(targets: {', '.join(str(t) for t in targets)})."
        )
    # %% [method:CellSmithMCPServer._handle_cellsmith_rollback:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_annotate:start]
    def _handle_cellsmith_annotate(self, args: Dict[str, Any]) -> str:
        target_arg = str(args.get("target") or ".")
        target_path = self._safe_path(target_arg)
        if not target_path.exists():
            return f"STATUS: 404 NOT FOUND — Target does not exist: {target_arg}"

        files = iter_target_files(target_path)
        promote = bool(args.get("promote_docstrings", False))
        for filepath in files:
            annotate_file(
                filepath,
                header=POINTER_HEADER,
                promote_docstrings=promote,
                force=True,
            )
        skill_path = write_skill_doc(self.root)
        self._invalidate_graph()
        return (
            f"STATUS: 200 OK — Force-annotated {len(files)} file(s) with agent pointer headers "
            f"and refreshed {skill_path.name}."
        )
    # %% [method:CellSmithMCPServer._handle_cellsmith_annotate:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_telemetry:start]
    def _handle_cellsmith_telemetry(self, args: Dict[str, Any]) -> str:
        action = args.get("action")
        if action == "finalize":
            files_cnt, lines_cnt = finalize_tree(self.root)
            return (
                f"STATUS: 200 OK — Removed {lines_cnt} telemetry line(s) "
                f"across {files_cnt} file(s)."
            )
        if action == "read_logs":
            lp = log_path(self.root)
            if not lp.is_file():
                return "No focal telemetry log found yet (.agents/logs/focal_session.jsonl)."
            tail_n = max(int(args.get("tail_lines", 50)), 1)
            cell_filter = args.get("cell_id")
            lines = [ln for ln in lp.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if cell_filter:
                lines = [ln for ln in lines if str(cell_filter) in ln]
            selected = lines[-tail_n:]
            return "\n".join(selected) if selected else "No matching telemetry records."
        return f"STATUS: 400 REJECTED — unsupported telemetry action: {action!r}"
    # %% [method:CellSmithMCPServer._handle_cellsmith_telemetry:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_test:start]
    def _handle_cellsmith_test(self, args: Dict[str, Any]) -> str:
        if not self.allow_test:
            return "STATUS: 403 FORBIDDEN — cellsmith_test is disabled on this server."

        has_cmdline = args.get("cmdline") is not None
        has_args = args.get("args") is not None
        if has_cmdline and has_args:
            return "STATUS: 400 REJECTED — Provide either `cmdline` or `args`, not both."

        try:
            if has_cmdline:
                raw_tokens = tokenize_cmdline(str(args["cmdline"]))
            elif has_args:
                raw_val = args["args"]
                if not isinstance(raw_val, list):
                    return "STATUS: 400 REJECTED — `args` must be a list of strings."
                raw_tokens = [str(item) for item in raw_val]
            else:
                raw_tokens = []
            runner = str(args.get("runner") or "auto")
            subdir = str(args["subdir"]) if args.get("subdir") is not None else None
            timeout = max(1, min(int(args.get("timeout", 120)), 600))
            max_chars = max(500, min(int(args.get("max_chars", 12000)), 50000))
        except (TypeError, ValueError) as err:
            return f"STATUS: 400 REJECTED — {err}"

        try:
            resolved_runner, returncode, output = run_workspace_test(
                self.root,
                runner=runner,
                raw_tokens=raw_tokens,
                subdir=subdir,
                python_executable=self.test_python,
                timeout=timeout,
                max_chars=max_chars,
            )
        except ValueError as err:
            return f"STATUS: 400 REJECTED — {err}"
        except RuntimeError as err:
            return f"STATUS: 500 ERROR — {err}"

        if returncode is None:
            return f"STATUS: 500 ERROR — {output}"
        if resolved_runner == "pytest" and returncode == 1 and "No module named pytest" in output:
            return (
                "STATUS: 500 ERROR — pytest is not installed in the resolved "
                f"Python environment.\n\n{output}"
            )
        if returncode == 0:
            header = f"STATUS: 200 OK — {resolved_runner} passed (exit 0)."
        elif resolved_runner == "pytest" and returncode == 4:
            header = "STATUS: 400 REJECTED — pytest command-line usage error (exit 4)."
        elif resolved_runner == "pytest" and returncode == 5:
            header = "STATUS: 200 NO_TESTS — pytest collected 0 tests (exit 5)."
        else:
            header = f"STATUS: 200 FAILED — {resolved_runner} failed (exit {returncode})."
        return f"{header}\n\n{output}" if output else header
    # %% [method:CellSmithMCPServer._handle_cellsmith_test:end]

    # %% [method:CellSmithMCPServer._split_read_entry:start]
    def _split_read_entry(self, entry: str) -> Tuple[str, str]:
        if ":" not in entry:
            return entry, ""
        path_part, cell_part = entry.split(":", 1)
        return path_part, cell_part
    # %% [method:CellSmithMCPServer._split_read_entry:end]

    # %% [method:CellSmithMCPServer._status_prefix:start]
    def _status_prefix(self, output: str) -> str:
        parts = output.split(" ", 2)
        return f"{parts[0]} {parts[1]}" if len(parts) >= 2 else output[:11]
    # %% [method:CellSmithMCPServer._status_prefix:end]

    # %% [method:CellSmithMCPServer._entry_materialized_in_slice:start]
    def _entry_materialized_in_slice(
        self,
        entry: str,
        rendered: str,
        expected_bare_counts: Dict[str, int],
    ) -> bool:
        path_part, bare_id = self._split_read_entry(entry)
        if not bare_id:
            return False
        norm_path = path_part.replace("\\", "/")
        if norm_path and norm_path not in rendered.replace("\\", "/"):
            return False
        bare_start = bare_id if bare_id.endswith(":start") else f"{bare_id}:start"
        candidates = (
            f"%% [{bare_start}]",
            f"%% [{bare_id}]",
        )
        needed = expected_bare_counts.get(bare_start, 1)
        matched_token = candidates[0]
        count = rendered.count(matched_token)
        if count == 0 and candidates[1] != matched_token:
            matched_token = candidates[1]
            count = rendered.count(matched_token)
        if count < needed:
            return False
        if "[TRACE_TRUNCATED]" in rendered:
            idx = rendered.find(matched_token)
            if idx != -1:
                window = rendered[max(0, idx - 120):idx + 240]
                if "[TRACE_TRUNCATED]" in window:
                    return False
        return True
    # %% [method:CellSmithMCPServer._entry_materialized_in_slice:end]

    # %% [method:CellSmithMCPServer._execute_read_wave:start]
    def _execute_read_wave(
        self,
        wave: List[Tuple[int, Dict[str, Any]]],
        max_chars_override: Optional[int],
        stop_on_error: bool,
    ) -> Tuple[List[Tuple[str, str]], Optional[str], int]:
        if len(wave) == 1:
            step_num, raw_args = wave[0]
            call_args = dict(raw_args)
            if max_chars_override is not None and "max_characters" not in call_args:
                call_args["max_characters"] = max_chars_override
            out = self._handle_cellsmith_read(call_args)
            err_code = self._status_prefix(out) if out.startswith(("STATUS: 4", "STATUS: 5")) else None
            return [(f"[{step_num}] read", out)], err_code, 1

        shared_includes: List[str] = []
        seen_includes: set = set()
        normalized_items: List[Tuple[List[int], Dict[str, Any]]] = []
        seen_entries: Dict[str, int] = {}

        for idx, (step_num, raw_args) in enumerate(wave):
            item_args = dict(raw_args)
            for extra in item_args.get("include_files", []) or []:
                extra_str = str(extra)
                try:
                    rel_extra = self._safe_rel(extra_str)
                except ValueError as err:
                    sections = [(f"[{step_num}] read", f"STATUS: 400 REJECTED — {err}")]
                    if stop_on_error:
                        for rem_step, _ in wave[idx + 1:]:
                            sections.append((f"[{rem_step}] read", "SKIPPED (prior step failed)"))
                    return sections, "STATUS: 400", idx + 1
                if rel_extra not in seen_includes:
                    seen_includes.add(rel_extra)
                    shared_includes.append(rel_extra)
            item_args.pop("include_files", None)

            entry = item_args.get("entry")
            if not isinstance(entry, str) or not entry.strip():
                sections = [(f"[{step_num}] read", "STATUS: 400 REJECTED — `entry` is required for read.")]
                if stop_on_error:
                    for rem_step, _ in wave[idx + 1:]:
                        sections.append((f"[{rem_step}] read", "SKIPPED (prior step failed)"))
                return sections, "STATUS: 400", idx + 1

            try:
                ReadRequest.from_dict(item_args)
            except ValueError as err:
                sections = [(f"[{step_num}] read", f"STATUS: 400 REJECTED — {err}")]
                if stop_on_error:
                    for rem_step, _ in wave[idx + 1:]:
                        sections.append((f"[{rem_step}] read", "SKIPPED (prior step failed)"))
                return sections, "STATUS: 400", idx + 1

            if entry in seen_entries:
                prev_idx = seen_entries[entry]
                prev_steps, prev_args = normalized_items[prev_idx]
                prev_steps.append(step_num)
                prev_args["trace_depth"] = max(
                    int(prev_args.get("trace_depth", 1)),
                    int(item_args.get("trace_depth", 1)),
                )
                prev_rank = _BATCH_TRACE_RANK.get(str(prev_args.get("trace_type", "linear")), 0)
                cur_rank = _BATCH_TRACE_RANK.get(str(item_args.get("trace_type", "linear")), 0)
                if cur_rank > prev_rank:
                    prev_args["trace_type"] = item_args.get("trace_type", "linear")
                prev_args["ast_layers"] = max(
                    int(prev_args.get("ast_layers", 1)),
                    int(item_args.get("ast_layers", 1)),
                )
                prev_args["laconic_background_layers"] = max(
                    int(prev_args.get("laconic_background_layers", 0)),
                    int(item_args.get("laconic_background_layers", 0)),
                )
                merged_keep = list(prev_args.get("trace_keep", []) or [])
                for k in item_args.get("trace_keep", []) or []:
                    if k not in merged_keep:
                        merged_keep.append(k)
                if merged_keep:
                    prev_args["trace_keep"] = merged_keep
                normalized_items[prev_idx] = (prev_steps, prev_args)
                continue

            seen_entries[entry] = len(normalized_items)
            normalized_items.append(([step_num], item_args))

        graph = self._get_graph()
        sections: List[Tuple[str, str]] = []
        pending = list(normalized_items)
        rendered_entries: List[str] = []
        includes_attached = False
        first_err: Optional[str] = None
        executed_count = 0

        # %% [method:CellSmithMCPServer._execute_read_wave._fmt_steps:start]
        def _fmt_steps(step_nums: List[int]) -> str:
            ordered = sorted(step_nums)
            return f"[{','.join(str(s) for s in ordered)}] read"
        # %% [method:CellSmithMCPServer._execute_read_wave._fmt_steps:end]

        while pending:
            primary_steps, primary_args = pending[0]
            primary_entry = str(primary_args["entry"])
            primary_depth = int(primary_args.get("trace_depth", 1))
            primary_rank = _BATCH_TRACE_RANK.get(str(primary_args.get("trace_type", "linear")), 0)

            fusible: List[Tuple[List[int], Dict[str, Any]]] = [(primary_steps, primary_args)]
            deferred: List[Tuple[List[int], Dict[str, Any]]] = []

            for cand_steps, cand_args in pending[1:]:
                cand_entry = str(cand_args["entry"])
                _, cand_bare = self._split_read_entry(cand_entry)
                cand_depth = int(cand_args.get("trace_depth", 1))
                cand_rank = _BATCH_TRACE_RANK.get(str(cand_args.get("trace_type", "linear")), 0)
                if cand_bare and cand_depth <= primary_depth and cand_rank <= primary_rank:
                    fusible.append((cand_steps, cand_args))
                else:
                    deferred.append((cand_steps, cand_args))

            if len(fusible) == 1:
                req_args = dict(primary_args)
                if max_chars_override is not None and "max_characters" not in req_args:
                    req_args["max_characters"] = max_chars_override
                if shared_includes and not includes_attached:
                    req_args["include_files"] = list(shared_includes)
                keep_set = {primary_entry} | set(req_args.get("trace_keep", []) or [])
                excl = list(req_args.get("trace_exclude_paths", []) or [])
                for seen_entry in rendered_entries:
                    if seen_entry not in keep_set and seen_entry not in excl:
                        excl.append(seen_entry)
                if excl:
                    req_args["trace_exclude_paths"] = excl
                out = self._handle_cellsmith_read(req_args)
                sections.append((_fmt_steps(primary_steps), out))
                executed_count += len(primary_steps)
                if out.startswith(("STATUS: 4", "STATUS: 5")):
                    if first_err is None:
                        first_err = self._status_prefix(out)
                    if stop_on_error:
                        for rem_steps, _ in deferred:
                            sections.append((_fmt_steps(rem_steps), "SKIPPED (prior step failed)"))
                        return sections, first_err, executed_count
                else:
                    if shared_includes and not includes_attached:
                        includes_attached = True
                    rendered_entries.append(primary_entry)
                pending = deferred
                continue

            fused_keep: List[str] = list(primary_args.get("trace_keep", []) or [])
            fused_max_chars = int(primary_args.get("max_characters", 50000))
            fused_ast = int(primary_args.get("ast_layers", 1))
            fused_laconic = int(primary_args.get("laconic_background_layers", 0))
            exclude_sets: List[set] = [set(primary_args.get("trace_exclude_paths", []) or [])]

            for _, cand_args in fusible[1:]:
                cand_entry = str(cand_args["entry"])
                if cand_entry not in fused_keep:
                    fused_keep.append(cand_entry)
                for extra_keep in cand_args.get("trace_keep", []) or []:
                    if extra_keep not in fused_keep:
                        fused_keep.append(extra_keep)
                fused_max_chars = max(fused_max_chars, int(cand_args.get("max_characters", 50000)))
                fused_ast = max(fused_ast, int(cand_args.get("ast_layers", 1)))
                fused_laconic = max(fused_laconic, int(cand_args.get("laconic_background_layers", 0)))
                exclude_sets.append(set(cand_args.get("trace_exclude_paths", []) or []))

            if max_chars_override is not None:
                fused_max_chars = min(fused_max_chars, max_chars_override)

            protected = {primary_entry} | set(fused_keep)
            common_excl = set.intersection(*exclude_sets) if exclude_sets else set()
            fused_excl = sorted((common_excl | set(rendered_entries)) - protected)

            fused_args: Dict[str, Any] = {
                "entry": primary_entry,
                "trace_depth": primary_depth,
                "trace_type": primary_args.get("trace_type", "linear"),
                "ast_layers": fused_ast,
                "laconic_background_layers": fused_laconic,
                "max_characters": fused_max_chars,
                "trace_keep": fused_keep,
            }
            if fused_excl:
                fused_args["trace_exclude_paths"] = fused_excl
            if shared_includes and not includes_attached:
                fused_args["include_files"] = list(shared_includes)

            try:
                fused_req = ReadRequest.from_dict(fused_args)
                rendered = compile_read(graph, fused_req, include_rules=False)
            except KeyError:
                single_args = dict(primary_args)
                if max_chars_override is not None and "max_characters" not in single_args:
                    single_args["max_characters"] = max_chars_override
                if shared_includes and not includes_attached:
                    single_args["include_files"] = list(shared_includes)
                out = self._handle_cellsmith_read(single_args)
                sections.append((_fmt_steps(primary_steps), out))
                executed_count += len(primary_steps)
                if out.startswith(("STATUS: 4", "STATUS: 5")):
                    if first_err is None:
                        first_err = self._status_prefix(out)
                    if stop_on_error:
                        for rem_steps, _ in fusible[1:] + deferred:
                            sections.append((_fmt_steps(rem_steps), "SKIPPED (prior step failed)"))
                        return sections, first_err, executed_count
                else:
                    if shared_includes and not includes_attached:
                        includes_attached = True
                    rendered_entries.append(primary_entry)
                pending = fusible[1:] + deferred
                continue
            except ValueError as err:
                msg = f"STATUS: 400 REJECTED — {err}"
                sections.append((_fmt_steps(primary_steps), msg))
                executed_count += len(primary_steps)
                if first_err is None:
                    first_err = "STATUS: 400"
                if stop_on_error:
                    for rem_steps, _ in fusible[1:] + deferred:
                        sections.append((_fmt_steps(rem_steps), "SKIPPED (prior step failed)"))
                    return sections, first_err, executed_count
                pending = fusible[1:] + deferred
                continue

            if shared_includes and not includes_attached:
                includes_attached = True

            bare_counts: Dict[str, int] = {}
            for _, item in fusible:
                _, bare = self._split_read_entry(str(item["entry"]))
                if bare:
                    bare_start = bare if bare.endswith(":start") else f"{bare}:start"
                    bare_counts[bare_start] = bare_counts.get(bare_start, 0) + 1

            materialized_steps: List[int] = list(primary_steps)
            rendered_entries.append(primary_entry)
            unmaterialized: List[Tuple[List[int], Dict[str, Any]]] = []

            for cand_steps, cand_args in fusible[1:]:
                cand_entry = str(cand_args["entry"])
                if self._entry_materialized_in_slice(cand_entry, rendered, bare_counts):
                    materialized_steps.extend(cand_steps)
                    rendered_entries.append(cand_entry)
                else:
                    unmaterialized.append((cand_steps, cand_args))

            sections.append((_fmt_steps(materialized_steps), rendered))
            executed_count += len(materialized_steps)
            pending = unmaterialized + deferred

        return sections, first_err, executed_count
    # %% [method:CellSmithMCPServer._execute_read_wave:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_batch:start]
    def _handle_cellsmith_batch(self, args: Dict[str, Any]) -> str:
        ops = args.get("ops")
        if not isinstance(ops, list) or not ops:
            return "STATUS: 400 REJECTED — `ops` must be a non-empty list of operations."
        if len(ops) > _BATCH_MAX_OPS:
            return f"STATUS: 400 REJECTED — Batch exceeds maximum of {_BATCH_MAX_OPS} ops."

        stop_on_error = bool(args.get("stop_on_error", True))
        max_chars_override: Optional[int] = None
        if args.get("max_characters") is not None:
            try:
                max_chars_override = max(1000, min(int(args["max_characters"]), 200000))
            except (TypeError, ValueError) as err:
                return f"STATUS: 400 REJECTED — Invalid max_characters: {err}"

        dispatch = {
            "survey": self._handle_cellsmith_survey,
            "read": self._handle_cellsmith_read,
            "patch": self._handle_cellsmith_patch,
            "rollback": self._handle_cellsmith_rollback,
            "annotate": self._handle_cellsmith_annotate,
            "telemetry": self._handle_cellsmith_telemetry,
            "test": self._handle_cellsmith_test,
            "status": self._handle_cellsmith_status,
        }

        parsed_ops: List[Tuple[int, str, Dict[str, Any]]] = []
        for idx, raw_op in enumerate(ops, start=1):
            if not isinstance(raw_op, dict):
                return f"STATUS: 400 REJECTED — ops[{idx}] must be an object."
            op_name = str(raw_op.get("op") or "").strip()
            if op_name.startswith("cellsmith_"):
                op_name = op_name[len("cellsmith_"):]
            if op_name == "batch":
                return f"STATUS: 400 REJECTED — ops[{idx}]: nested batch is not allowed."
            if op_name not in dispatch:
                return f"STATUS: 400 REJECTED — ops[{idx}]: unknown op {raw_op.get('op')!r}."
            op_args = raw_op.get("args")
            if op_args is None:
                op_args = {}
            if not isinstance(op_args, dict):
                return f"STATUS: 400 REJECTED — ops[{idx}].args must be an object."
            parsed_ops.append((idx, op_name, op_args))

        sections: List[Tuple[str, str]] = []
        seen_surveys: set = set()
        executed = 0
        total = len(parsed_ops)
        mutated = False
        first_error_status: Optional[str] = None
        test_failed = False
        halted = False
        i = 0

        while i < total:
            step_num, op_name, op_args = parsed_ops[i]

            if halted:
                if test_failed and op_name == "telemetry":
                    out = self._handle_cellsmith_telemetry(op_args)
                    sections.append((f"[{step_num}] telemetry", out))
                    executed += 1
                    i += 1
                    continue
                sections.append((f"[{step_num}] {op_name}", "SKIPPED (prior step failed)"))
                i += 1
                continue

            if op_name == "read":
                wave: List[Tuple[int, Dict[str, Any]]] = []
                while i < total and parsed_ops[i][1] == "read":
                    wave.append((parsed_ops[i][0], parsed_ops[i][2]))
                    i += 1
                wave_sections, wave_err, wave_executed = self._execute_read_wave(
                    wave, max_chars_override, stop_on_error
                )
                sections.extend(wave_sections)
                executed += wave_executed
                if wave_err:
                    if first_error_status is None:
                        first_error_status = wave_err
                    if stop_on_error:
                        halted = True
                continue

            if op_name == "survey":
                sig = (op_args.get("mode"), op_args.get("filename"))
                if sig in seen_surveys:
                    executed += 1
                    i += 1
                    continue
                out = self._handle_cellsmith_survey(op_args)
                sections.append((f"[{step_num}] survey", out))
                executed += 1
                i += 1
                if out.startswith(("STATUS: 4", "STATUS: 5")):
                    if first_error_status is None:
                        first_error_status = self._status_prefix(out)
                    if stop_on_error:
                        halted = True
                else:
                    seen_surveys.add(sig)
                continue

            out = dispatch[op_name](op_args)
            sections.append((f"[{step_num}] {op_name}", out))
            executed += 1
            i += 1

            is_mutation = op_name in _BATCH_MUTATING_OPS or (
                op_name == "telemetry" and op_args.get("action") == "finalize"
            )
            if is_mutation:
                seen_surveys.clear()
                if out.startswith(("STATUS: 200", "STATUS: 207")):
                    mutated = True

            if out.startswith(("STATUS: 4", "STATUS: 5")):
                if first_error_status is None:
                    first_error_status = self._status_prefix(out)
                if stop_on_error:
                    halted = True
            elif out.startswith("STATUS: 207"):
                if first_error_status is None:
                    first_error_status = "STATUS: 207"
                if stop_on_error:
                    halted = True
            elif op_name == "test" and out.startswith("STATUS: 200 FAILED"):
                test_failed = True
                if stop_on_error:
                    halted = True

        if first_error_status is not None:
            if first_error_status == "STATUS: 207" or (mutated and executed > 1):
                header = f"STATUS: 207 PARTIAL — Batch halted ({executed}/{total} ops)."
            else:
                header = f"{first_error_status} ERROR — Batch halted ({executed}/{total} ops)."
        elif test_failed:
            header = f"STATUS: 200 FAILED — Batch stopped after test failure ({executed}/{total} ops)."
        else:
            header = f"STATUS: 200 OK — Batch completed ({executed}/{total} ops)."

        body_parts = [f"--- {label} ---\n{content}" for label, content in sections]
        return header + "\n\n" + "\n\n".join(body_parts)
    # %% [method:CellSmithMCPServer._handle_cellsmith_batch:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_bug_report:start]
    def _handle_cellsmith_bug_report(self, args: Dict[str, Any]) -> str:
        try:
            ack = self._bug_inbox.log(args)
        except BugReportRejected as err:
            return f"STATUS: 400 REJECTED — {err}"
        return json.dumps(ack)
    # %% [method:CellSmithMCPServer._handle_cellsmith_bug_report:end]

    # %% [method:CellSmithMCPServer._handle_cellsmith_status:start]
    def _handle_cellsmith_status(self, _args: Dict[str, Any]) -> str:
        payload = {
            "status": "available",
            "version": __version__,
            "root": self.root.as_posix(),
            "auto_smoke_help": self.auto_smoke_help,
            "smoke_test_cmd": self.smoke_test_cmd,
            "allow_custom_smoke_test": self.allow_custom_smoke_test,
            "allow_test": self.allow_test,
            "test_python": self.test_python.as_posix() if self.test_python else None,
            "detected_languages": detect_workspace_languages(self.root),
            "detected_runners": detect_workspace_runners(self.root),
            "filed_patches": filed_patches(self.root),
        }
        return json.dumps(payload, indent=2)
    # %% [method:CellSmithMCPServer._handle_cellsmith_status:end]
# %% [class:CellSmithMCPServer:end]


# %% [func:build_mcp_app:start]
def build_mcp_app(engine: CellSmithMCPServer):
    """Wire `engine` into an official `mcp.server.Server` instance (SDK v2 and v1)."""
    try:
        from mcp.server import Server
        from mcp.types import (
            CallToolResult,
            ListResourcesResult,
            ListToolsResult,
            ReadResourceResult,
            Resource,
            TextContent,
            TextResourceContents,
            Tool,
        )
    except ImportError as err:
        raise RuntimeError(
            "The official MCP Python SDK is required. "
            "It is a core dependency of cellsmith (mcp>=1.2.0); reinstall the package if it is missing."
        ) from err

    init_params = inspect.signature(Server.__init__).parameters
    if "on_list_tools" in init_params:
        resource_mimes = {
            item["uri"]: item.get("mimeType", "text/plain")
            for item in engine.list_resources()
        }

        # %% [func:build_mcp_app._on_list_tools:start]
        async def _on_list_tools(_ctx: Any, _params: Any) -> ListToolsResult:
            return ListToolsResult(
                tools=[
                    Tool(
                        name=item["name"],
                        description=item["description"],
                        input_schema=item["inputSchema"],
                    )
                    for item in engine.list_tools()
                ]
            )
        # %% [func:build_mcp_app._on_list_tools:end]

        # %% [func:build_mcp_app._on_call_tool:start]
        async def _on_call_tool(_ctx: Any, params: Any) -> CallToolResult:
            output = engine.call_tool(params.name, params.arguments)
            is_error = output.startswith(("STATUS: 4", "STATUS: 5"))
            return CallToolResult(
                content=[TextContent(type="text", text=output)],
                is_error=is_error,
            )
        # %% [func:build_mcp_app._on_call_tool:end]

        # %% [func:build_mcp_app._on_list_resources:start]
        async def _on_list_resources(_ctx: Any, _params: Any) -> ListResourcesResult:
            return ListResourcesResult(
                resources=[
                    Resource(
                        uri=item["uri"],
                        name=item["name"],
                        description=item.get("description", ""),
                        mime_type=item.get("mimeType", "text/plain"),
                    )
                    for item in engine.list_resources()
                ]
            )
        # %% [func:build_mcp_app._on_list_resources:end]

        # %% [func:build_mcp_app._on_read_resource:start]
        async def _on_read_resource(_ctx: Any, params: Any) -> ReadResourceResult:
            uri = str(params.uri)
            text = engine.read_resource(uri)
            mime = resource_mimes.get(uri, "text/plain")
            return ReadResourceResult(
                contents=[TextResourceContents(uri=uri, mime_type=mime, text=text)]
            )
        # %% [func:build_mcp_app._on_read_resource:end]

        return Server(
            "cellsmith",
            on_list_tools=_on_list_tools,
            on_call_tool=_on_call_tool,
            on_list_resources=_on_list_resources,
            on_read_resource=_on_read_resource,
        )

    app = Server("cellsmith")

    # %% [func:build_mcp_app._list_tools:start]
    @app.list_tools()
    async def _list_tools() -> List[Tool]:
        return [
            Tool(
                name=item["name"],
                description=item["description"],
                inputSchema=item["inputSchema"],
            )
            for item in engine.list_tools()
        ]
    # %% [func:build_mcp_app._list_tools:end]

    # %% [func:build_mcp_app._call_tool:start]
    @app.call_tool()
    async def _call_tool(name: str, arguments: Optional[Dict[str, Any]]) -> List[TextContent]:
        output = engine.call_tool(name, arguments)
        return [TextContent(type="text", text=output)]
    # %% [func:build_mcp_app._call_tool:end]

    # %% [func:build_mcp_app._list_resources:start]
    @app.list_resources()
    async def _list_resources() -> List[Resource]:
        return [
            Resource(
                uri=item["uri"],
                name=item["name"],
                description=item.get("description", ""),
                mimeType=item.get("mimeType", "text/plain"),
            )
            for item in engine.list_resources()
        ]
    # %% [func:build_mcp_app._list_resources:end]

    # %% [func:build_mcp_app._read_resource:start]
    @app.read_resource()
    async def _read_resource(uri: Any) -> str:
        return engine.read_resource(str(uri))
    # %% [func:build_mcp_app._read_resource:end]

    return app
# %% [func:build_mcp_app:end]


# %% [func:_run_stdio:start]
async def _run_stdio(engine: CellSmithMCPServer) -> None:
    try:
        from mcp.server.stdio import stdio_server
    except ImportError as err:
        raise RuntimeError(
            "The official MCP Python SDK is required. "
            "It is a core dependency of cellsmith (mcp>=1.2.0); reinstall the package if it is missing."
        ) from err

    app = build_mcp_app(engine)
    options = app.create_initialization_options()
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, options)
# %% [func:_run_stdio:end]


# %% [func:serve_mcp:start]
def serve_mcp(
    root: Path = Path("."),
    *,
    tools_config: Optional[Path] = None,
    smoke_test_cmd: Optional[str] = None,
    auto_smoke_help: bool = True,
    allow_custom_smoke_test: bool = False,
    allow_test: bool = True,
    test_python: Optional[Path] = None,
    bug_report_dir: Optional[Path] = None,
) -> None:
    """Configure stderr-only logging and run the CellSmith MCP server over stdio."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        stream=sys.stderr,
        force=True,
    )
    engine = CellSmithMCPServer(
        root=root,
        tools_config=tools_config,
        smoke_test_cmd=smoke_test_cmd,
        auto_smoke_help=auto_smoke_help,
        allow_custom_smoke_test=allow_custom_smoke_test,
        allow_test=allow_test,
        test_python=test_python,
        bug_report_dir=bug_report_dir,
    )
    asyncio.run(_run_stdio(engine))
# %% [func:serve_mcp:end]


# %% [func:main:start]
def main() -> None:
    parser = argparse.ArgumentParser(description="CellSmith MCP stdio server")
    parser.add_argument("--root", type=Path, default=Path("."), help="Pinned workspace root")
    parser.add_argument("--tools-config", type=Path, default=None, help="Custom tools YAML override")
    parser.add_argument("--smoke-test-cmd", default=None, help="Default smoke-test command")
    parser.add_argument("--no-auto-help-smoke", action="store_true", help="Disable auto --help probes")
    parser.add_argument(
        "--allow-custom-smoke-test", action="store_true",
        help="Allow client-supplied smoke_test_cmd on patch calls",
    )
    parser.add_argument(
        "--no-test", action="store_true",
        help="Disable the cellsmith_test MCP tool",
    )
    parser.add_argument(
        "--test-python", type=Path, default=None,
        help="Optional Python interpreter for pytest runs (defaults to workspace .venv or current interpreter)",
    )
    parser.add_argument(
        "--bug-report-dir", type=Path, default=None,
        help=f"Directory for cellsmith_bug_report files (default: {default_bug_report_dir()})",
    )
    args = parser.parse_args()
    serve_mcp(
        root=args.root,
        tools_config=args.tools_config,
        smoke_test_cmd=args.smoke_test_cmd,
        auto_smoke_help=not args.no_auto_help_smoke,
        allow_custom_smoke_test=args.allow_custom_smoke_test,
        allow_test=not args.no_test,
        test_python=args.test_python,
        bug_report_dir=args.bug_report_dir,
    )
# %% [func:main:end]


# %% [module:main_guard:start]
if __name__ == "__main__":
    main()
# %% [module:main_guard:end]
