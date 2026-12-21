"""Parent-side subprocess launcher and resource limits for run_code."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

try:
    import resource as _resource
except ImportError:
    _resource = None

_SANDBOX_FILE_LIMIT_BYTES = 16 * 1024 * 1024


def sanitized_environment(system_root: str | None = None) -> dict[str, str]:
    environment = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONUTF8": "1",
    }
    resolved_system_root = system_root if system_root is not None else os.getenv("SYSTEMROOT")
    if os.name == "nt" and resolved_system_root:
        environment["SYSTEMROOT"] = resolved_system_root
    return environment


def _apply_single_rlimit(limit_name: str, target_value: int) -> None:
    resource_id = getattr(_resource, limit_name, None)
    if resource_id is None:
        return
    _, hard_limit = _resource.getrlimit(resource_id)
    bounded_value = target_value
    if hard_limit != _resource.RLIM_INFINITY:
        bounded_value = min(target_value, hard_limit)
    _resource.setrlimit(resource_id, (bounded_value, bounded_value))


def _build_resource_limiter(exec_timeout: int):
    if _resource is None or os.name != "posix":
        return None
    cpu_limit_seconds = max(int(exec_timeout) + 1, 1)

    def apply_limits() -> None:
        _apply_single_rlimit("RLIMIT_CPU", cpu_limit_seconds)
        _apply_single_rlimit("RLIMIT_FSIZE", _SANDBOX_FILE_LIMIT_BYTES)

    return apply_limits


def _kill_timed_out_process(process: subprocess.Popen[str]) -> None:
    if os.name != "posix":
        process.kill()
        process.communicate()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        if process.poll() is None:
            raise
    process.communicate()


def _read_refusal_message(read_fd: int) -> str:
    refusal_chunks: list[bytes] = []
    while True:
        chunk = os.read(read_fd, 4096)
        if not chunk:
            break
        refusal_chunks.append(chunk)
    os.close(read_fd)
    return b"".join(refusal_chunks).decode("utf-8", errors="replace").strip()


def execute_sandboxed_script(
    jail_root: Path,
    script_path: Path,
    exec_timeout: int,
    tool_error_cls: type[Exception],
    refusal_cls: type[Exception],
) -> tuple[int, str, str]:
    read_fd, write_fd = os.pipe()
    sandbox_entry = Path(__file__).resolve().with_name("run_code.py")
    command = [
        sys.executable,
        "-I",
        str(sandbox_entry),
        str(jail_root),
        str(script_path),
        str(write_fd),
    ]
    process = subprocess.Popen(
        command,
        cwd=str(jail_root),
        env=sanitized_environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        pass_fds=(write_fd,),
        start_new_session=(os.name == "posix"),
        preexec_fn=_build_resource_limiter(exec_timeout),
    )
    os.close(write_fd)
    try:
        stdout, stderr = process.communicate(timeout=exec_timeout)
    except subprocess.TimeoutExpired:
        _kill_timed_out_process(process)
        os.close(read_fd)
        raise tool_error_cls(f"command timed out after {exec_timeout}s")
    refusal_message = _read_refusal_message(read_fd)
    if refusal_message:
        raise refusal_cls(refusal_message)
    return process.returncode, stdout or "", stderr or ""
