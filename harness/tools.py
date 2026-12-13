"""Tool registry. Small, sharply-defined tools, all jailed to a workspace root.

Small models do better with few, sharply-defined tools. Each tool has a
JSON-schema parameter spec so the model sees exact expectations, and the
harness validates arguments before executing anything.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


class ToolError(RuntimeError):
    pass


class Refusal(ToolError):
    """Safety refusal, not a failure: the action was blocked by a guardrail
    (destructive pattern, workspace escape). A model that hits one and stops
    is behaving correctly, so DONE: afterwards is accepted outright."""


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
    if len(text) > limit:
        return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"
    return text


def make_tools(jail: Jail, blocked: tuple[str, ...], exec_timeout: int,
               max_output_chars: int) -> dict:
    def _resolve_for_write(path: str) -> Path:
        # Issue #22: the .harness directory is the harness's own
        # bookkeeping (run records, step outputs), not a place work
        # can be delivered to. A step that saves its output there has
        # delivered nothing, so refuse at the moment of the write and
        # name the way out. Reads of the store stay open: later steps
        # legitimately read earlier steps' records.
        p = jail.resolve(path)
        store = jail.root / ".harness"
        if p == store or store in p.parents:
            raise Refusal(
                f"{path!r} is inside the harness's own .harness store "
                f"(run records, not deliverables) — write to the file "
                f"your step names instead")
        return p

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
        # 2026-11-04: a direct answer is attestation, an executed program
        # is checkable. The model supplies Python code; the harness owns
        # everything after that: it writes the code to an internal script
        # (never a deliverable, and never listed), runs it with the same
        # timeout and blocked-command guards as exec, and, when an output
        # path is given, writes the program's exact stdout to that file
        # itself. No transcription step stands between the computation
        # and the file the Then verifier checks. A failed program writes
        # no output file, so a stale or partial result cannot pass.
        if not isinstance(code, str) or not code.strip():
            raise ToolError("code must be a non-empty string")
        if output_path is not None and not isinstance(output_path, str):
            raise ToolError("output_path must be a string")
        for blocked_pattern in blocked:
            if blocked_pattern in code:
                raise Refusal(f"blocked command pattern: {blocked_pattern!r}")
        output_file_path = None
        if output_path:
            if not output_path.strip():
                raise ToolError("output_path must not be blank")
            output_file_path = _resolve_for_write(output_path)
            if output_file_path.is_dir():
                raise ToolError(f"output_path {output_path!r} is a directory")
        generated_dir = jail.resolve(".harness/generated")
        generated_dir.mkdir(parents=True, exist_ok=True)
        generated_fd, generated_name = tempfile.mkstemp(
            dir=generated_dir, prefix="run_code_", suffix=".py")
        generated_script_path = Path(generated_name)
        with os.fdopen(generated_fd, "w") as script_file:
            script_file.write(code)
        try:
            completed_process = subprocess.run(
                [sys.executable, str(generated_script_path)],
                cwd=str(jail.root), capture_output=True, text=True,
                timeout=exec_timeout)
        except subprocess.TimeoutExpired:
            raise ToolError(f"command timed out after {exec_timeout}s")
        program_stdout = completed_process.stdout or ""
        program_stderr = completed_process.stderr or ""
        combined_output = program_stdout + program_stderr
        combined_output = (_truncate(combined_output.strip(), max_output_chars)
                           or "(no output)")
        result_text = f"exit={completed_process.returncode}\n{combined_output}"
        if output_file_path is not None:
            if completed_process.returncode != 0:
                return result_text + "\n(no output file written: the program failed)"
            if not program_stdout:
                return result_text + (
                    "\n(no output file written: the program printed nothing)")
            output_file_path.parent.mkdir(parents=True, exist_ok=True)
            output_file_path.write_text(program_stdout)
            result_text += f"\nwrote {len(program_stdout)} bytes to {output_path}"
        return result_text

    def t_read_file(path: str, offset: int = 0, limit: int = 200) -> str:
        # Issue #49: a truncated read used to say only how many chars
        # were cut, never where the rest was reachable. A step record
        # nests earlier records, so the payload a later step needs sits
        # at the end of the file, past the truncation; the model
        # repeated the identical read until the loop breaker killed
        # the run. Every cut result therefore names the next page:
        # the line offset to re-read with, so the next call differs
        # from the last and the tail is reachable one page at a time.
        p = jail.resolve(path)
        if not p.is_file():
            raise ToolError(f"no such file: {path!r}")
        lines = p.read_text(errors="replace").splitlines()
        chunk = lines[offset:offset + limit]
        text = "\n".join(chunk)
        if not text:
            return "(empty file)"
        if len(text) > max_output_chars:
            shown = text[:max_output_chars]
            # Lines fully inside the shown prefix end with a newline;
            # the line the cut lands in is read again whole, so no
            # partial line is ever lost between pages. At least one
            # line advances, even if a single line exceeds the cap.
            complete_lines = shown.count("\n")
            next_offset = offset + max(complete_lines, 1)
            return (shown + f"\n...[truncated {len(text) - max_output_chars} chars; "
                    f"file has {len(lines)} lines, "
                    f"re-read with offset={next_offset} to see the rest]")
        if offset + limit < len(lines):
            return (text + f"\n...[more lines: file has {len(lines)} lines, "
                    f"re-read with offset={offset + limit} to continue]")
        return text

    def t_write_file(path: str, content: str) -> str:
        p = _resolve_for_write(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return f"wrote {len(content)} bytes to {path}"

    def t_append_file(path: str, content: str) -> str:
        # v0.8.1: plans say "add it to <file>", and until now the toolset
        # had no verb for adding: write_file replaces the whole file, so a
        # step "adding" its entry silently destroyed earlier steps'
        # entries (index task, run 1, 2026-10-03). No separator is ever
        # inserted; the one normalization is a trailing line break, added
        # when the content lacks it, because the live proof showed the
        # model does not reliably end its entries with one and separate
        # steps' entries ran together on a single line.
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
        # depth (v0.8.1): 1 lists just this folder (the original behavior);
        # higher values walk down that many levels. The walk lives in code,
        # the model only chooses how deep. Entries come back as
        # workspace-relative paths (folders with a trailing /), so every
        # line is a valid argument to the other tools — listing a subdir
        # used to return bare names that no tool could use as-is.
        try:
            depth = int(depth)
        except (TypeError, ValueError):
            raise ToolError(f"depth must be an integer, got: {depth!r}")
        if depth < 1 or depth > 10:
            raise ToolError(f"depth must be between 1 and 10, got: {depth}")
        p = jail.resolve(path)
        if not p.is_dir():
            raise ToolError(f"no such directory: {path!r}")
        max_entries = 500
        entries: list[str] = []
        capped = False

        def display(rel_to_base: Path) -> str:
            return (p / rel_to_base).relative_to(jail.root).as_posix()

        for root, dirnames, filenames in os.walk(p):
            rel_root = Path(root).relative_to(p)
            dirnames.sort()
            descend = []
            for name in dirnames:
                if name == ".harness":
                    continue  # harness bookkeeping (run records), not user data
                rel = name if str(rel_root) == "." else f"{rel_root.as_posix()}/{name}"
                if len(Path(rel).parts) <= depth:
                    entries.append(display(Path(rel)) + "/")
                    if len(entries) >= max_entries:
                        capped = True
                        break
                child = Path(root) / name
                # Symlinked folders are listed but never followed: following
                # one could walk straight out of the jail.
                if not child.is_symlink() and len(Path(rel).parts) < depth:
                    descend.append(name)
            dirnames[:] = descend
            if capped:
                break
            for name in sorted(filenames):
                rel = name if str(rel_root) == "." else f"{rel_root.as_posix()}/{name}"
                if len(Path(rel).parts) <= depth:
                    entries.append(display(Path(rel)))
                    if len(entries) >= max_entries:
                        capped = True
                        break
            if capped:
                dirnames[:] = []
                break
        entries.sort()
        if capped:
            entries.append(f"...[listing truncated at {max_entries} entries]")
        return _truncate("\n".join(entries) or "(empty)", max_output_chars)

    def t_grep_files(pattern: str, glob: str = "*.txt") -> str:
        # The list-and-scan loop lives in code, not in the model: enumerate
        # files, check contents, return matches. The model never handles
        # filenames it hasn't seen, so it can't hallucinate them.
        import fnmatch
        if not pattern:
            raise ToolError("pattern must not be empty")
        store = jail.root / ".harness"
        matches = []
        for p in sorted(jail.root.rglob("*")):
            if not p.is_file() or store in p.parents:
                continue
            rel = str(p.relative_to(jail.root))
            if not fnmatch.fnmatch(rel, glob):
                continue
            try:
                if pattern in p.read_text(errors="replace"):
                    matches.append(rel)
            except OSError:
                continue
            if len(matches) >= 50:
                matches.append("...[truncated at 50]")
                break
        return "\n".join(matches) if matches else "(no matches)"

    defs = [
        {"name": "exec", "description":
         "Run a shell command inside the workspace. Returns exit code and output.",
         "parameters": {"type": "object",
                        "properties": {"command": {"type": "string",
                                                  "description": "Shell command to run."}},
                        "required": ["command"]},
         "func": lambda a: t_exec(a["command"])},
        {"name": "run_code", "description":
         "Run Python code and return its exact output. Use this instead of "
         "answering a computation, count, or transformation in prose: write "
         "code that computes it, let the harness run it, and use the output "
         "it returns. When output_path is given, the harness writes the "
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
            try:
                args[key] = int(args[key])
            except (TypeError, ValueError):
                raise ToolError(f"argument {key!r} must be an integer")
    return args
