"""Pure validation, outcome decision, and formatting helpers for run_code."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path


def truncate_output(text: str, limit: int) -> str:
    if len(text) > limit:
        return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"
    return text


_STEP_RECORD_REFERENCE = re.compile(r"\.harness[/\\]runs\b|\bstep-\d+\.md\b")


def references_step_records(code: str) -> bool:
    """Whether a program opens the harness's step records. Those are
    markdown logs of earlier tool calls (code, tracebacks, prose), so a
    program parsing them as data turns log lines into records."""
    return bool(_STEP_RECORD_REFERENCE.search(code))


def step_record_parse_message(workspace_files: list[str]) -> str:
    listed = ", ".join(workspace_files) if workspace_files else "the files your task names"
    return (
        "run_code did not run: this program opens the harness's step "
        "records (.harness/runs/.../step-NN.md). Those are markdown logs "
        "of earlier tool calls, not data, and parsing them turns log "
        "lines into records. Open the original workspace files in your "
        f"program instead: {listed}. Values an earlier step worked out "
        "can be typed into the program directly."
    )


def validate_run_code_arguments(
    code: object,
    output_path: object,
    blocked: tuple[str, ...],
    resolve_for_write,
    tool_error_cls: type[Exception],
    refusal_cls: type[Exception],
) -> Path | None:
    if not isinstance(code, str) or not code.strip():
        raise tool_error_cls("code must be a non-empty string")
    if output_path is not None:
        if not isinstance(output_path, str):
            raise tool_error_cls("output_path must be a string")
        if not output_path.strip():
            raise tool_error_cls("output_path must not be blank")
    for blocked_pattern in blocked:
        if blocked_pattern in code:
            raise refusal_cls(f"blocked command pattern: {blocked_pattern!r}")
    if output_path is None:
        return None
    output_file_path = resolve_for_write(output_path)
    if output_file_path.is_dir():
        raise tool_error_cls(f"output_path {output_path!r} is a directory")
    return output_file_path


def file_fingerprint(file_path: Path | None) -> tuple[int, int, bytes] | None:
    """Enough of a file's state to tell whether a program changed it."""
    if file_path is None or not file_path.is_file():
        return None
    file_stat = file_path.stat()
    digest = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return (file_stat.st_mtime_ns, file_stat.st_size, digest.digest())


def decide_output_action(
    returncode: int,
    stdout: str,
    output_path: str | None,
    output_file_path: Path | None,
    before_fingerprint: tuple | None,
    after_fingerprint: tuple | None,
    ignored_harness_store: bool,
) -> str:
    """Decide how run_code handles output_path after script execution."""
    if ignored_harness_store:
        return "ignored_harness_store"
    if output_path is None:
        return "none"
    if returncode != 0:
        return "program_failed"
    if (
        output_file_path is not None
        and after_fingerprint is not None
        and after_fingerprint != before_fingerprint
    ):
        return "kept_program_file"
    if stdout:
        return "write_stdout"
    return "nothing_to_write"


def format_run_code_result(
    returncode: int,
    stdout: str,
    stderr: str,
    output_path: str | None,
    max_output_chars: int,
    output_action: str,
    kept_size: int | None = None,
    store_note: str = "",
) -> str:
    combined_output = truncate_output((stdout + stderr).strip(), max_output_chars) or "(no output)"
    result_text = f"exit={returncode}\n{combined_output}"
    action_suffix = {
        "none": "",
        "ignored_harness_store": store_note,
        "program_failed": "\n(no output file written: the program failed)",
        "kept_program_file": (
            f"\nkept {output_path} as your program wrote it "
            f"({kept_size} bytes); its printed output was not written "
            f"over that file"
        ),
        "write_stdout": f"\nwrote {len(stdout)} bytes to {output_path}",
        "nothing_to_write": "\n(no output file written: the program printed nothing)",
    }[output_action]
    return result_text + action_suffix
