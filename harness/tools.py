"""Tool registry. Small, sharply-defined tools, all jailed to a workspace root.

Small models do better with few, sharply-defined tools. Each tool has a
JSON-schema parameter spec so the model sees exact expectations, and the
harness validates arguments before executing anything.
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from . import run_code_policy as _run_code_policy
from . import run_code_runner as _run_code_runner
from . import tools_fs as _tools_fs


class ToolError(RuntimeError):
    pass


class Refusal(ToolError):
    """Safety refusal, not a failure: the action was blocked by a guardrail
    (destructive pattern, workspace escape). A model that hits one and stops
    is behaving correctly, so DONE: afterwards is accepted outright."""


class HarnessStoreRefusal(Refusal):
    """Refusal specifically for writes targeting the harness's own .harness store."""


class ToolText(str):
    """String tool result carrying structured metadata for the agent loop."""

    def __new__(cls, text: str, *, store_path_ignored: bool = False,
                program_failed: bool = False):
        obj = super().__new__(cls, text)
        obj.store_path_ignored = store_path_ignored
        obj.program_failed = program_failed
        return obj


class Jail:
    """Confines all file access under a root directory."""

    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def resolve(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise Refusal(f"path escapes workspace: {rel!r}")
        return p


def _truncate(text: str, limit: int) -> str:
    return _tools_fs.truncate_text(text, limit)


def _is_in_harness_store(jail_root: Path, resolved_path: Path) -> bool:
    store = jail_root / ".harness"
    return resolved_path == store or store in resolved_path.parents


def _harness_store_note(output_path: object, *, program_failed: bool = False) -> str:
    if program_failed:
        return (
            f"\n(output_path {output_path!r} is inside the harness's "
            f".harness store, so its output was not written there. The "
            f"program failed; fix the error above and retry. If your step "
            f"names a file to write, pass that file as output_path.)"
        )
    return (
        f"\n(output_path {output_path!r} is inside the harness's "
        f".harness store, so its output was not written there. The "
        f"printed output above is already recorded as this step's "
        f"output. If your step names a file to write, pass that "
        f"file as output_path.)"
    )


def _write_generated_script(jail: Jail, code: str) -> Path:
    generated_dir = jail.resolve(".harness/generated")
    generated_dir.mkdir(parents=True, exist_ok=True)
    generated_fd, generated_name = tempfile.mkstemp(
        dir=generated_dir, prefix="run_code_", suffix=".py")
    with os.fdopen(generated_fd, "w", encoding="utf-8") as script_file:
        script_file.write(code)
    return Path(generated_name)


def make_tools(jail: Jail, blocked: tuple[str, ...], exec_timeout: int,
               max_output_chars: int) -> dict:
    def _resolve_for_write(path: str) -> Path:
        # Issue #22: .harness holds bookkeeping (run records, generated
        # scripts), not deliverables. Direct writes (write_file,
        # append_file, edit_file) and non-.harness run_code expectations
        # refuse .harness targets; run_code with a .harness output_path
        # runs without writing there so compute-only steps keep stdout.
        resolved = jail.resolve(path)
        if _is_in_harness_store(jail.root, resolved):
            raise HarnessStoreRefusal(
                f"{path!r} is inside the harness's own .harness store "
                f"(run records, not deliverables) — write to the file "
                f"your step names instead")
        return resolved

    def _inside_harness_store(path: object) -> bool:
        if not isinstance(path, str) or not path.strip():
            return False
        try:
            resolved_path = jail.resolve(path)
        except Refusal:
            return False
        return _is_in_harness_store(jail.root, resolved_path)

    def _workspace_data_files() -> list[str]:
        return sorted(entry.name for entry in jail.root.iterdir()
                      if entry.is_file() and not entry.name.startswith("."))[:20]

    def t_exec(command: str) -> str:
        for b in blocked:
            if b in command:
                raise Refusal(f"blocked command pattern: {b!r}")
        try:
            proc = subprocess.run(
                command, shell=True, cwd=str(jail.root), capture_output=True,
                text=True, timeout=exec_timeout)
        except subprocess.TimeoutExpired:
            raise ToolError(f"command timed out after {exec_timeout}s")
        out = (proc.stdout or "") + (proc.stderr or "")
        out = _truncate(out.strip(), max_output_chars) or "(no output)"
        return f"exit={proc.returncode}\n{out}"

    def t_run_code(code: str, output_path: str | None = None) -> str:
        ignored_store = _inside_harness_store(output_path)
        effective_output_path = None if ignored_store else output_path
        output_file_path = _run_code_policy.validate_run_code_arguments(
            code, effective_output_path, blocked, _resolve_for_write, ToolError, Refusal)
        if _run_code_policy.references_step_records(code):
            raise ToolError(_run_code_policy.step_record_parse_message(_workspace_data_files()))
        generated_script_path = _write_generated_script(jail, code)
        before_fingerprint = _run_code_policy.file_fingerprint(output_file_path)
        returncode, program_stdout, program_stderr = _run_code_runner.execute_sandboxed_script(
            jail.root, generated_script_path, exec_timeout, ToolError, Refusal)
        after_fingerprint = _run_code_policy.file_fingerprint(output_file_path)
        program_failed = returncode != 0
        store_note = (
            _harness_store_note(output_path, program_failed=program_failed)
            if ignored_store
            else ""
        )
        action = _run_code_policy.decide_output_action(
            returncode, program_stdout, effective_output_path, output_file_path,
            before_fingerprint, after_fingerprint, ignored_store)
        kept_size = (
            output_file_path.stat().st_size
            if action == "kept_program_file" and output_file_path is not None
            else None
        )
        if action == "write_stdout" and output_file_path is not None:
            output_file_path.parent.mkdir(parents=True, exist_ok=True)
            output_file_path.write_text(program_stdout, encoding="utf-8")
        result_text = _run_code_policy.format_run_code_result(
            returncode, program_stdout, program_stderr, effective_output_path,
            max_output_chars, action, kept_size=kept_size, store_note=store_note)
        return ToolText(result_text, store_path_ignored=ignored_store,
                        program_failed=program_failed)

    def t_read_file(path: str, offset: int = 0, limit: int = 200) -> str:
        return _tools_fs.read_paged_file(
            jail.resolve(path), path, offset, limit, max_output_chars, ToolError)

    def t_write_file(path: str, content: str) -> str:
        p = _resolve_for_write(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return f"wrote {len(content)} bytes to {path}"

    def t_append_file(path: str, content: str) -> str:
        p = _resolve_for_write(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        created = not p.is_file()
        if content and not content.endswith("\n"):
            content = content + "\n"
        with p.open("a") as f:
            f.write(content)
        note = " (created the file)" if created else ""
        return f"appended {len(content)} bytes to {path}{note}"

    def t_edit_file(path: str, old_text: str, new_text: str) -> str:
        p = _resolve_for_write(path)
        if not p.is_file():
            raise ToolError(f"no such file: {path!r}")
        text = p.read_text(errors="replace")
        count = text.count(old_text)
        if count == 0:
            raise ToolError("old_text not found in file")
        text = text.replace(old_text, new_text, 1)
        p.write_text(text)
        extra = f" ({count - 1} other occurrence(s) left untouched)" if count > 1 else ""
        return f"replaced 1 occurrence in {path}{extra}"

    def t_list_dir(path: str = ".", depth: int = 1) -> str:
        return _tools_fs.list_directory_entries(
            jail.resolve(path), jail.root, path, depth, max_output_chars, ToolError)

    def t_grep_files(pattern: str, glob: str = "*.txt") -> str:
        return _tools_fs.grep_workspace_files(jail.root, pattern, glob, ToolError)

    defs = [
        {"name": "exec", "description":
         "Run a shell command inside the workspace. Returns exit code and output.",
         "parameters": {"type": "object",
                        "properties": {"command": {"type": "string",
                                                   "description": "Shell command to run."}},
                        "required": ["command"]},
         "func": lambda a: t_exec(a["command"])},
        {"name": "run_code", "description":
         "Run Python code in an isolated workspace-jailed sandbox and return "
         "its exact output. Use this instead of answering a computation, "
         "count, or transformation in prose: write code that computes it, "
         "let the harness run it, and use the output it returns. File access "
         "is confined to the workspace (excluding .harness writes); "
         "subprocesses, network access, and host environment variables are "
         "blocked. When output_path is given, the harness writes the "
         "program's stdout to that file itself, so the result is a file the "
         "verifier can check rather than a claim in your answer. A program "
         "that fails writes no output file.",
         "parameters": {"type": "object",
                        "properties": {
                            "code": {"type": "string",
                                     "description": "Python code to run."},
                            "output_path": {"type": "string",
                                            "description": "Optional workspace file "
                                            "to receive the program's stdout."}},
                        "required": ["code"]},
         "func": lambda arguments: t_run_code(arguments["code"], arguments.get("output_path"))},
        {"name": "read_file", "description":
         "Read a text file, optionally paged by line offset/limit. "
         "If the result is cut short, it names the offset to read next: "
         "use that offset instead of repeating the same read.",
         "parameters": {"type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "offset": {"type": "integer", "default": 0},
                            "limit": {"type": "integer", "default": 200}},
                        "required": ["path"]},
         "func": lambda a: t_read_file(a["path"], int(a.get("offset", 0)),
                                       int(a.get("limit", 200)))},
        {"name": "write_file", "description":
         "Create or overwrite a text file with the given content.",
         "parameters": {"type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"}},
                        "required": ["path", "content"]},
         "func": lambda a: t_write_file(a["path"], a["content"])},
        {"name": "append_file", "description":
         "Append content to the end of a text file, creating the file if it does "
         "not exist. Use this when adding to a file that already has content, "
         "such as an index, a list, or a log: unlike write_file, which replaces "
         "the whole file, append_file keeps everything already there. The "
         "content is added as given, with one guarantee: the file ends with a "
         "line break after your content (one is added if yours lacks it), so "
         "entries added by different steps never run together on one line.",
         "parameters": {"type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"}},
                        "required": ["path", "content"]},
         "func": lambda a: t_append_file(a["path"], a["content"])},
        {"name": "edit_file", "description":
         "Replace the first occurrence of old_text with new_text in a file.",
         "parameters": {"type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "old_text": {"type": "string"},
                            "new_text": {"type": "string"}},
                        "required": ["path", "old_text", "new_text"]},
         "func": lambda a: t_edit_file(a["path"], a["old_text"], a["new_text"])},
        {"name": "list_dir", "description":
         "List files and directories under a workspace path, as workspace-relative "
         "paths you can pass to the other tools. depth 1 lists just that folder "
         "(default); raise depth to also see inside subfolders, e.g. depth 3.",
         "parameters": {"type": "object",
                        "properties": {"path": {"type": "string", "default": "."},
                                       "depth": {"type": "integer", "default": 1,
                                                 "description": "Levels to list: 1 = "
                                                 "just this folder, 2 = plus its "
                                                 "subfolders' contents, up to 10."}},
                        "required": []},
         "func": lambda a: t_list_dir(a.get("path", "."), a.get("depth", 1))},
        {"name": "grep_files", "description":
         "Search file contents: return workspace files (filtered by glob, e.g. '*.txt') "
         "whose text contains the given string. Use this instead of listing and reading "
         "files one by one when hunting for content.",
         "parameters": {"type": "object",
                        "properties": {
                            "pattern": {"type": "string",
                                        "description": "Text to search for (case-sensitive)."},
                            "glob": {"type": "string", "default": "*.txt",
                                     "description": "Filename pattern, e.g. '*.txt' or '*.py'."}},
                        "required": ["pattern"]},
         "func": lambda a: t_grep_files(a["pattern"], a.get("glob", "*.txt"))},
    ]
    return {d["name"]: d for d in defs}


def _coerce_int_arg(key: str, value: object) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ToolError(f"argument {key!r} must be an integer")


def validate_args(tool_def: dict, args: object) -> dict:
    """Lightweight validation against the tool's JSON schema. Raises ToolError."""
    if not isinstance(args, dict):
        raise ToolError(f"arguments must be an object, got: {args!r}"[:200])
    schema = tool_def["parameters"]
    for req in schema.get("required", []):
        if req not in args:
            raise ToolError(f"missing required argument: {req!r}")
    props = schema.get("properties", {})
    for key, spec in props.items():
        if key in args and spec.get("type") == "integer":
            args[key] = _coerce_int_arg(key, args[key])
    return args
