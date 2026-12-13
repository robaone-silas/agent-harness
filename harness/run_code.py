"""Validation, formatting, and isolated execution sandbox for run_code."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import types
from pathlib import Path

try:
    import resource as _resource
except ImportError:
    _resource = None


_SANDBOX_FILE_LIMIT_BYTES = 16 * 1024 * 1024

_BLOCKED_EVENTS = frozenset({
    "os.system",
    "os.posix_spawn",
    "os.spawn",
    "os.exec",
    "os.fork",
    "os.forkpty",
    "os.kill",
    "subprocess.Popen",
    "pty.spawn",
    "webbrowser.open",
    "ctypes.dlopen",
    "ctypes.dlsym",
    "ctypes.dllist",
    "socket.__new__",
    "socket.connect",
    "socket.bind",
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "urllib.Request",
    "http.client.connect",
    "ftplib.connect",
    "smtplib.connect",
    "sys.addaudithook",
})

_BLOCKED_IMPORTS = frozenset({
    "ctypes",
    "_ctypes",
    "subprocess",
    "_posixsubprocess",
    "socket",
    "_socket",
    "pty",
    "multiprocessing",
    "_multiprocessing",
})

_SINGLE_PATH_WRITE_EVENTS = frozenset({
    "os.mkdir",
    "os.rmdir",
    "os.remove",
    "os.chmod",
    "os.chown",
    "os.chflags",
    "os.truncate",
    "os.utime",
    "shutil.rmtree",
    "shutil.chown",
})

_DIR_FD_BY_EVENT = {
    "os.mkdir": (2,),
    "os.rmdir": (1,),
    "os.remove": (1,),
    "os.chmod": (2,),
    "os.chown": (3,),
    "os.utime": (3,),
    "os.rename": (2, 3),
    "os.link": (2, 3),
    "os.symlink": (2,),
}

_ALLOWED_DEVICE_READS = frozenset({"/dev/urandom", "/dev/null"})


def truncate_output(text: str, limit: int) -> str:
    if len(text) > limit:
        return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"
    return text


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


def sanitized_environment() -> dict[str, str]:
    environment = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONUTF8": "1",
    }
    if os.name == "nt" and "SYSTEMROOT" in os.environ:
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    return environment


def format_run_code_result(
    returncode: int,
    stdout: str,
    stderr: str,
    output_path: str | None,
    max_output_chars: int,
) -> tuple[str, bool]:
    combined_output = truncate_output((stdout + stderr).strip(), max_output_chars) or "(no output)"
    result_text = f"exit={returncode}\n{combined_output}"
    if output_path is None:
        return result_text, False
    if returncode != 0:
        return result_text + "\n(no output file written: the program failed)", False
    if not stdout:
        return result_text + "\n(no output file written: the program printed nothing)", False
    return result_text + f"\nwrote {len(stdout)} bytes to {output_path}", True


def _build_resource_limiter(exec_timeout: int):
    if _resource is None or os.name != "posix":
        return None
    cpu_limit_seconds = max(int(exec_timeout) + 1, 1)

    def apply_limits() -> None:
        for limit_name, target_value in (
            ("RLIMIT_CPU", cpu_limit_seconds),
            ("RLIMIT_FSIZE", _SANDBOX_FILE_LIMIT_BYTES),
        ):
            resource_id = getattr(_resource, limit_name, None)
            if resource_id is None:
                continue
            _, hard_limit = _resource.getrlimit(resource_id)
            bounded_value = target_value
            if hard_limit != _resource.RLIM_INFINITY:
                bounded_value = min(target_value, hard_limit)
            _resource.setrlimit(resource_id, (bounded_value, bounded_value))

    return apply_limits


def _kill_timed_out_process(process: subprocess.Popen[str]) -> None:
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.communicate()


def execute_sandboxed_script(
    jail_root: Path,
    script_path: Path,
    exec_timeout: int,
    tool_error_cls: type[Exception],
    refusal_cls: type[Exception],
) -> tuple[int, str, str]:
    read_fd, write_fd = os.pipe()
    command = [
        sys.executable,
        "-I",
        str(Path(__file__).resolve()),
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
    refusal_chunks: list[bytes] = []
    while True:
        chunk = os.read(read_fd, 4096)
        if not chunk:
            break
        refusal_chunks.append(chunk)
    os.close(read_fd)
    refusal_message = b"".join(refusal_chunks).decode("utf-8", errors="replace").strip()
    if refusal_message:
        raise refusal_cls(refusal_message)
    return process.returncode, stdout or "", stderr or ""


def _is_under_directory(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _build_audit_hook(
    jail_root: Path,
    harness_store: Path,
    allowed_read_roots: tuple[Path, ...],
    violations: list[str],
    refusal_fd: int,
):
    generated_store = harness_store / "generated"
    write_open_flags = (
        getattr(os, "O_WRONLY", 0)
        | getattr(os, "O_RDWR", 0)
        | getattr(os, "O_CREAT", 0)
        | getattr(os, "O_TRUNC", 0)
        | getattr(os, "O_APPEND", 0)
    )

    def record_and_deny(reason: str) -> None:
        if not violations:
            violations.append(reason)
            os.write(refusal_fd, reason.encode("utf-8", errors="replace"))
        raise PermissionError(reason)

    def validate_path(raw_path: object, write: bool) -> Path | None:
        if isinstance(raw_path, int):
            if raw_path in (0, 1, 2):
                return None
            record_and_deny(f"sandbox blocked file descriptor access: {raw_path}")
        if not isinstance(raw_path, (str, bytes, os.PathLike)):
            record_and_deny(f"sandbox blocked non-path argument: {raw_path!r}")
        resolved = Path(os.fsdecode(raw_path)).resolve()
        if write:
            if not _is_under_directory(resolved, jail_root) or _is_under_directory(resolved, harness_store):
                record_and_deny(f"sandbox blocked write outside jail: {raw_path!r}")
            return resolved
        if str(resolved) in _ALLOWED_DEVICE_READS:
            return resolved
        if _is_under_directory(resolved, jail_root) and not _is_under_directory(resolved, generated_store):
            return resolved
        if any(_is_under_directory(resolved, root) for root in allowed_read_roots):
            return resolved
        record_and_deny(f"sandbox blocked read outside jail: {raw_path!r}")
        return resolved

    def reject_non_default_dir_fd(event: str, args: tuple[object, ...]) -> None:
        for index in _DIR_FD_BY_EVENT.get(event, ()):
            if index < len(args) and args[index] not in (-1, None):
                record_and_deny(f"sandbox blocked dir_fd argument in {event}")

    def audit_hook(event: str, args: tuple[object, ...]) -> None:
        if event in _BLOCKED_EVENTS:
            record_and_deny(f"sandbox blocked {event}")
        if event == "import":
            module_name = args[0] if args else ""
            top_level = module_name.split(".", 1)[0] if isinstance(module_name, str) else ""
            if top_level in _BLOCKED_IMPORTS:
                record_and_deny(f"sandbox blocked import {module_name!r}")
            return
        if event == "open":
            raw_path, mode, flags = args
            is_write = (
                (isinstance(mode, str) and any(char in mode for char in "wax+"))
                or (isinstance(flags, int) and bool(flags & write_open_flags))
            )
            validate_path(raw_path, write=is_write)
            return
        if event in _SINGLE_PATH_WRITE_EVENTS:
            reject_non_default_dir_fd(event, args)
            validate_path(args[0], write=True)
            return
        if event in ("os.rename", "os.link"):
            reject_non_default_dir_fd(event, args)
            validate_path(args[0], write=True)
            validate_path(args[1], write=True)
            return
        if event == "os.symlink":
            reject_non_default_dir_fd(event, args)
            dst_resolved = validate_path(args[1], write=True)
            raw_target = os.fsdecode(args[0])
            target_path = Path(raw_target)
            if not target_path.is_absolute() and dst_resolved is not None:
                target_resolved = (dst_resolved.parent / target_path).resolve()
            else:
                target_resolved = target_path.resolve()
            if not _is_under_directory(target_resolved, jail_root) or _is_under_directory(target_resolved, harness_store):
                record_and_deny(f"sandbox blocked symlink target outside jail: {args[0]!r}")
            return
        if event in ("shutil.copyfile", "shutil.copymode", "shutil.copystat"):
            validate_path(args[0], write=False)
            validate_path(args[1], write=True)
            return
        if event in ("os.listdir", "os.scandir"):
            validate_path(args[0], write=False)
            return
        if event == "os.chdir":
            target = validate_path(args[0], write=False)
            if target is not None and not _is_under_directory(target, jail_root):
                record_and_deny(f"sandbox blocked chdir outside jail: {args[0]!r}")
            if target is not None and _is_under_directory(target, harness_store):
                record_and_deny(f"sandbox blocked chdir into .harness: {args[0]!r}")

    return audit_hook


def _run_sandboxed_main() -> int:
    jail_root = Path(sys.argv[1]).resolve()
    script_path = Path(sys.argv[2]).resolve()
    refusal_fd = int(sys.argv[3])
    source_code = script_path.read_text(encoding="utf-8")
    sys.argv = ["<run_code>"]
    compiled = compile(source_code, "<run_code>", "exec")
    harness_store = jail_root / ".harness"
    allowed_read_roots = tuple(
        Path(prefix).resolve()
        for prefix in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix)
        if prefix
    )
    violations: list[str] = []
    sys.addaudithook(
        _build_audit_hook(jail_root, harness_store, allowed_read_roots, violations, refusal_fd)
    )
    main_module = types.ModuleType("__main__")
    sys.modules["__main__"] = main_module
    exit_code = 0
    try:
        exec(compiled, main_module.__dict__)
    except SystemExit as exc:
        if exc.code is None:
            exit_code = 0
        elif isinstance(exc.code, int):
            exit_code = exc.code
        else:
            sys.stderr.write(f"{exc.code}\n")
            exit_code = 1
    finally:
        os.close(refusal_fd)
    if violations and exit_code == 0:
        return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(_run_sandboxed_main())
