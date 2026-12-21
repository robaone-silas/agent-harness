"""Validation, formatting, and isolated execution sandbox for run_code."""
from __future__ import annotations

import errno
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
    "os.chdir",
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


def file_fingerprint(file_path: Path | None) -> tuple | None:
    """Enough of a file's state to tell whether a program changed it."""
    if file_path is None or not file_path.is_file():
        return None
    file_stat = file_path.stat()
    return (file_stat.st_mtime_ns, file_stat.st_size, file_path.read_bytes())


def kept_program_file_result(result_text: str, output_path: str,
                             output_file_path: Path) -> str:
    """The program wrote output_path itself: its file is the result.

    Writing stdout over it would replace the program's work with
    whatever it printed, usually a status line such as "written to
    order.txt" (field failure, Marcus parts order, 2026-12-21)."""
    status_text = result_text.rsplit("\nwrote ", 1)[0]
    kept_size = output_file_path.stat().st_size
    return (status_text + f"\nkept {output_path} as your program wrote it "
            f"({kept_size} bytes); its printed output was not written "
            f"over that file")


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
            try:
                os.write(refusal_fd, reason.encode("utf-8", errors="replace"))
            except OSError as exc:
                sys.stderr.write(f"{reason} (refusal pipe unavailable: {exc})\n")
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

    def handle_import(_event: str, args: tuple[object, ...]) -> None:
        module_name = args[0] if args else ""
        top_level = module_name.split(".", 1)[0] if isinstance(module_name, str) else ""
        if top_level in _BLOCKED_IMPORTS:
            record_and_deny(f"sandbox blocked import {module_name!r}")

    def handle_open(_event: str, args: tuple[object, ...]) -> None:
        raw_path, mode, flags = args
        directory_flag = getattr(os, "O_DIRECTORY", 0)
        if isinstance(flags, int) and bool(flags & directory_flag):
            record_and_deny(f"sandbox blocked directory open: {raw_path!r}")
        is_write = (
            (isinstance(mode, str) and any(char in mode for char in "wax+"))
            or (isinstance(flags, int) and bool(flags & write_open_flags))
        )
        resolved = validate_path(raw_path, write=is_write)
        if resolved is not None and resolved.is_dir():
            record_and_deny(f"sandbox blocked directory open: {raw_path!r}")

    def handle_single_path_write(event: str, args: tuple[object, ...]) -> None:
        reject_non_default_dir_fd(event, args)
        validate_path(args[0], write=True)

    def handle_two_path_write(event: str, args: tuple[object, ...]) -> None:
        reject_non_default_dir_fd(event, args)
        validate_path(args[0], write=True)
        validate_path(args[1], write=True)

    def handle_symlink(event: str, args: tuple[object, ...]) -> None:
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

    def handle_copy(_event: str, args: tuple[object, ...]) -> None:
        validate_path(args[0], write=False)
        validate_path(args[1], write=True)

    def handle_single_path_read(_event: str, args: tuple[object, ...]) -> None:
        validate_path(args[0], write=False)

    event_handlers = {
        "import": handle_import,
        "open": handle_open,
        "os.rename": handle_two_path_write,
        "os.link": handle_two_path_write,
        "os.symlink": handle_symlink,
        "shutil.copyfile": handle_copy,
        "shutil.copymode": handle_copy,
        "shutil.copystat": handle_copy,
        "os.listdir": handle_single_path_read,
        "os.scandir": handle_single_path_read,
    }
    for single_write_event in _SINGLE_PATH_WRITE_EVENTS:
        event_handlers[single_write_event] = handle_single_path_write

    def audit_hook(event: str, args: tuple[object, ...]) -> None:
        if event in _BLOCKED_EVENTS:
            record_and_deny(f"sandbox blocked {event}")
        handler = event_handlers.get(event)
        if handler is not None:
            handler(event, args)

    return audit_hook


def _resolve_sandbox_exit(
    system_exit: SystemExit | None,
    has_violations: bool,
) -> tuple[int, str | None]:
    if system_exit is None:
        return (1 if has_violations else 0), None
    if system_exit.code is None:
        exit_code, error_message = 0, None
    elif isinstance(system_exit.code, int):
        exit_code, error_message = system_exit.code, None
    else:
        exit_code, error_message = 1, f"{system_exit.code}\n"
    if has_violations and exit_code == 0:
        return 1, error_message
    return exit_code, error_message


def _close_refusal_fd(refusal_fd: int) -> None:
    try:
        os.close(refusal_fd)
    except OSError as exc:
        if exc.errno != errno.EBADF:
            sys.stderr.write(f"sandbox refusal pipe close error: {exc}\n")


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
    caught_exit: SystemExit | None = None
    try:
        exec(compiled, main_module.__dict__)
    except SystemExit as exc:
        caught_exit = exc
    finally:
        _close_refusal_fd(refusal_fd)
    exit_code, error_message = _resolve_sandbox_exit(caught_exit, bool(violations))
    if error_message is not None:
        sys.stderr.write(error_message)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(_run_sandboxed_main())
