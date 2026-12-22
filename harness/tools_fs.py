"""Filesystem helpers for jailed workspace tools."""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path


def truncate_text(text: str, limit: int) -> str:
    if len(text) > limit:
        return text[:limit] + f"\n...[truncated {len(text) - limit} chars]"
    return text


def read_paged_file(file_path: Path, display_path: str, offset: int, limit: int,
                    max_output_chars: int, tool_error_cls: type[Exception]) -> str:
    if not file_path.is_file():
        raise tool_error_cls(f"no such file: {display_path!r}")
    lines = file_path.read_text(errors="replace").splitlines()
    chunk = lines[offset:offset + limit]
    text = "\n".join(chunk)
    if not text:
        return "(empty file)"
    if len(text) > max_output_chars:
        shown = text[:max_output_chars]
        complete_lines = shown.count("\n")
        next_offset = offset + max(complete_lines, 1)
        return (
            shown + f"\n...[truncated {len(text) - max_output_chars} chars; "
            f"file has {len(lines)} lines, "
            f"re-read with offset={next_offset} to see the rest]"
        )
    if offset + limit < len(lines):
        return (
            text + f"\n...[more lines: file has {len(lines)} lines, "
            f"re-read with offset={offset + limit} to continue]"
        )
    return text


def _append_dir_entries(
    entries: list[str],
    dirnames: list[str],
    root: Path,
    base_dir: Path,
    jail_root: Path,
    depth: int,
    max_entries: int,
) -> tuple[list[str], bool]:
    rel_root = root.relative_to(base_dir)
    descend: list[str] = []
    for name in sorted(dirnames):
        if name == ".harness":
            continue
        rel = name if str(rel_root) == "." else f"{rel_root.as_posix()}/{name}"
        parts_count = len(Path(rel).parts)
        if parts_count <= depth:
            entries.append((base_dir / rel).relative_to(jail_root).as_posix() + "/")
            if len(entries) >= max_entries:
                return descend, True
        child = root / name
        if not child.is_symlink() and parts_count < depth:
            descend.append(name)
    return descend, False


def _append_file_entries(
    entries: list[str],
    filenames: list[str],
    root: Path,
    base_dir: Path,
    jail_root: Path,
    depth: int,
    max_entries: int,
) -> bool:
    rel_root = root.relative_to(base_dir)
    for name in sorted(filenames):
        rel = name if str(rel_root) == "." else f"{rel_root.as_posix()}/{name}"
        if len(Path(rel).parts) > depth:
            continue
        entries.append((base_dir / rel).relative_to(jail_root).as_posix())
        if len(entries) >= max_entries:
            return True
    return False


def list_directory_entries(
    base_dir: Path,
    jail_root: Path,
    display_path: str,
    depth: object,
    max_output_chars: int,
    tool_error_cls: type[Exception],
) -> str:
    try:
        parsed_depth = int(depth)
    except (TypeError, ValueError):
        raise tool_error_cls(f"depth must be an integer, got: {depth!r}")
    if parsed_depth < 1 or parsed_depth > 10:
        raise tool_error_cls(f"depth must be between 1 and 10, got: {parsed_depth}")
    if not base_dir.is_dir():
        raise tool_error_cls(f"no such directory: {display_path!r}")
    max_entries = 500
    entries: list[str] = []
    capped = False
    for root, dirnames, filenames in os.walk(base_dir):
        root_path = Path(root)
        descend, capped = _append_dir_entries(
            entries, dirnames, root_path, base_dir, jail_root, parsed_depth, max_entries)
        dirnames[:] = descend
        if capped:
            break
        capped = _append_file_entries(
            entries, filenames, root_path, base_dir, jail_root, parsed_depth, max_entries)
        if capped:
            dirnames[:] = []
            break
    entries.sort()
    if capped:
        entries.append(f"...[listing truncated at {max_entries} entries]")
    return truncate_text("\n".join(entries) or "(empty)", max_output_chars)


def _is_searchable_file(candidate: Path, jail_root: Path, store: Path, glob: str) -> str | None:
    if not candidate.is_file() or candidate == store or store in candidate.parents:
        return None
    resolved = candidate.resolve()
    if resolved != jail_root and jail_root not in resolved.parents:
        return None
    rel = str(candidate.relative_to(jail_root))
    return rel if fnmatch.fnmatch(rel, glob) else None


def grep_workspace_files(
    jail_root: Path,
    pattern: str,
    glob: str,
    tool_error_cls: type[Exception],
) -> str:
    if not pattern:
        raise tool_error_cls("pattern must not be empty")
    store = jail_root / ".harness"
    matches: list[str] = []
    for candidate in sorted(jail_root.rglob("*")):
        rel = _is_searchable_file(candidate, jail_root, store, glob)
        if rel is None:
            continue
        try:
            content = candidate.read_text(errors="replace")
        except OSError:
            continue
        if pattern in content:
            matches.append(rel)
        if len(matches) >= 50:
            matches.append("...[truncated at 50]")
            break
    return "\n".join(matches) if matches else "(no matches)"
