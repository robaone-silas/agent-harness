"""Isolated execution sandbox child entrypoint for run_code."""
from __future__ import annotations

import errno
import os
import sys
import types
from pathlib import Path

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


def _allowed_read_roots() -> tuple[Path, ...]:
    prefixes = (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix)
    return tuple(Path(prefix).resolve() for prefix in prefixes if prefix)


def _execute_compiled_code(compiled, refusal_fd: int) -> SystemExit | None:
    main_module = types.ModuleType("__main__")
    sys.modules["__main__"] = main_module
    try:
        exec(compiled, main_module.__dict__)
        return None
    except SystemExit as exc:
        return exc
    finally:
        _close_refusal_fd(refusal_fd)


def _run_sandboxed_main() -> int:
    jail_root = Path(sys.argv[1]).resolve()
    script_path = Path(sys.argv[2]).resolve()
    refusal_fd = int(sys.argv[3])
    source_code = script_path.read_text(encoding="utf-8")
    sys.argv = ["<run_code>"]
    compiled = compile(source_code, "<run_code>", "exec")
    violations: list[str] = []
    sys.addaudithook(
        _build_audit_hook(jail_root, jail_root / ".harness", _allowed_read_roots(), violations, refusal_fd)
    )
    caught_exit = _execute_compiled_code(compiled, refusal_fd)
    exit_code, error_message = _resolve_sandbox_exit(caught_exit, bool(violations))
    sys.stderr.write(error_message or "")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(_run_sandboxed_main())
