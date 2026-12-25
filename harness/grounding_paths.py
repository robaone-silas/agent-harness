"""Path-based read extraction and matching for read coverage (issue #100).

Pure helpers that determine which workspace paths a tool call actually
read, instead of searching raw JSON argument blobs by substring.
"""
from __future__ import annotations

import ast
import json
import posixpath
import shlex

_SHELL_SEPARATORS = frozenset({"|", "||", "&&", ";", "&", "\n"})
_INPUT_REDIRECTS = frozenset({"<"})
_HEREDOC_REDIRECTS = frozenset({"<<", "<<-", "<<<"})
_OUTPUT_REDIRECTS = frozenset({">", ">>", ">|", ">&", "&>", "&>>"})
_SKIPPED_REDIRECTS = _OUTPUT_REDIRECTS | _HEREDOC_REDIRECTS

_EXEC_READ_COMMANDS = frozenset({
    "cat", "head", "tail", "nl", "tac", "sort", "uniq", "cut", "less", "more",
})
_EXEC_PATTERN_READ_COMMANDS = frozenset({
    "grep", "egrep", "fgrep", "rg", "sed", "awk", "jq",
})
_VALUE_FLAGS_BY_COMMAND: dict[str, frozenset[str]] = {
    "head": frozenset({"-n", "-c", "--lines", "--bytes"}),
    "tail": frozenset({"-n", "-c", "--lines", "--bytes"}),
    "cut": frozenset({"-d", "-f", "-b", "-c", "--delimiter", "--fields", "--bytes", "--characters"}),
    "sort": frozenset({"-k", "-t", "-o", "-S", "-T", "--key", "--field-separator", "--output"}),
    "grep": frozenset({"-A", "-B", "-C", "-m", "--max-count", "--include", "--exclude", "--exclude-dir"}),
    "egrep": frozenset({"-A", "-B", "-C", "-m", "--max-count", "--include", "--exclude", "--exclude-dir"}),
    "fgrep": frozenset({"-A", "-B", "-C", "-m", "--max-count", "--include", "--exclude", "--exclude-dir"}),
    "rg": frozenset({"-A", "-B", "-C", "-m", "-g", "-t", "--max-count", "--glob", "--type"}),
    "sed": frozenset(),
    "awk": frozenset({"-F", "-v"}),
    "jq": frozenset({"-L", "--library-path", "--indent"}),
}
_TWO_VALUE_FLAGS_BY_COMMAND: dict[str, frozenset[str]] = {
    "jq": frozenset({"--arg", "--argjson", "--slurpfile", "--rawfile", "--argfile"}),
}
_FILENAME_ONLY_FLAGS_BY_COMMAND: dict[str, frozenset[str]] = {
    "grep": frozenset({"-l", "-L", "--files-with-matches", "--files-without-match"}),
    "egrep": frozenset({"-l", "-L", "--files-with-matches", "--files-without-match"}),
    "fgrep": frozenset({"-l", "-L", "--files-with-matches", "--files-without-match"}),
    "rg": frozenset({"-l", "-L", "--files-with-matches", "--files-without-match", "--files"}),
}
_OPEN_CALL_NAMES = frozenset({"open"})
_OPEN_MODULE_ATTRS = frozenset({("io", "open"), ("builtins", "open")})
_PATH_READ_METHODS = frozenset({"read_text", "read_bytes"})


def normalize_relative_path(raw_path: str) -> str:
    """Normalize a path string for boundary-safe comparison."""
    cleaned = raw_path.strip().replace("\\", "/")
    if not cleaned:
        return ""
    normalized = posixpath.normpath(cleaned)
    return "" if normalized in (".", "") else normalized


def path_matches_item(read_path: str, item: str) -> bool:
    """Whether a normalized read path satisfies a covered item name.

    Exact matches always pass. Suffix matches on a '/' boundary allow
    absolute workspace paths to match relative items and bare filenames
    (such as "a.md") to match nested reads (such as "sub/a.md"), while
    preventing substring collisions ("data.md" vs "a.md") and wrong
    parent directories ("other/sub/a.md" vs "sub/a.md").
    """
    normalized_item = normalize_relative_path(item)
    normalized_read = normalize_relative_path(read_path)
    if not normalized_item or not normalized_read:
        return False
    if normalized_read == normalized_item:
        return True
    if normalized_read.startswith("/") or "/" not in normalized_item:
        return normalized_read.endswith("/" + normalized_item)
    return False


def _read_file_paths(arguments: dict) -> list[str]:
    path_value = arguments.get("path")
    if isinstance(path_value, str) and path_value.strip():
        return [path_value]
    return []


def _split_shell_segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return []
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in _SHELL_SEPARATORS:
            if current:
                segments.append(current)
                current = []
            continue
        current.append(token)
    if current:
        segments.append(current)
    return segments


def _extract_redirections(segment: list[str]) -> tuple[list[str], list[str]]:
    words: list[str] = []
    input_paths: list[str] = []
    index = 0
    while index < len(segment):
        token = segment[index]
        if token in _INPUT_REDIRECTS and index + 1 < len(segment):
            if words and words[-1].isdigit():
                words.pop()
            input_paths.append(segment[index + 1])
            index += 2
            continue
        if token in _SKIPPED_REDIRECTS and index + 1 < len(segment):
            if words and words[-1].isdigit():
                words.pop()
            index += 2
            continue
        words.append(token)
        index += 1
    return words, input_paths


def _skip_env_assignments(words: list[str]) -> list[str]:
    index = 0
    while index < len(words):
        word = words[index]
        if "=" in word and not word.startswith("=") and word.split("=", 1)[0].isidentifier():
            index += 1
            continue
        break
    return words[index:]


def _simple_command_read_paths(arguments: list[str], value_flags: frozenset[str]) -> list[str]:
    read_paths: list[str] = []
    index = 0
    end_of_options = False
    while index < len(arguments):
        token = arguments[index]
        if end_of_options:
            read_paths.append(token)
            index += 1
            continue
        if token == "--":
            end_of_options = True
            index += 1
            continue
        if token in value_flags:
            index += 2
            continue
        if token.startswith("-") and token != "-":
            index += 1
            continue
        read_paths.append(token)
        index += 1
    return read_paths


def _has_bundled_filename_only_short_flag(
    token: str,
    value_flags: frozenset[str],
    filename_only_short_flags: frozenset[str],
) -> bool:
    if not filename_only_short_flags or not token.startswith("-") or token.startswith("--"):
        return False
    if token.startswith(("-e", "-f")):
        return False
    if any(token.startswith(flag) for flag in value_flags if len(flag) == 2):
        return False
    return any(flag_char in filename_only_short_flags for flag_char in token[1:])


def _pattern_command_read_paths(
    arguments: list[str],
    value_flags: frozenset[str],
    two_value_flags: frozenset[str] = frozenset(),
    filename_only_flags: frozenset[str] = frozenset(),
) -> tuple[list[str], bool]:
    read_paths: list[str] = []
    has_explicit_program = False
    index = 0
    end_of_options = False
    filename_only_short_flags = frozenset(
        flag[1] for flag in filename_only_flags
        if len(flag) == 2 and flag.startswith("-")
    )
    while index < len(arguments):
        token = arguments[index]
        if end_of_options:
            if not has_explicit_program:
                has_explicit_program = True
            else:
                read_paths.append(token)
            index += 1
            continue
        if token == "--":
            end_of_options = True
            index += 1
            continue
        if token in ("-f", "--from-file") and index + 1 < len(arguments):
            read_paths.append(arguments[index + 1])
            has_explicit_program = True
            index += 2
            continue
        if token.startswith(("--file=", "--from-file=")):
            read_paths.append(token.split("=", 1)[1])
            has_explicit_program = True
            index += 1
            continue
        if token == "-e" and index + 1 < len(arguments):
            has_explicit_program = True
            index += 2
            continue
        if token.startswith("--regexp="):
            has_explicit_program = True
            index += 1
            continue
        if token in filename_only_flags:
            return [], True
        if _has_bundled_filename_only_short_flag(
            token, value_flags, filename_only_short_flags
        ):
            return [], True
        if token in two_value_flags:
            index += 3
            continue
        if token in value_flags:
            index += 2
            continue
        if token.startswith("-") and token != "-":
            index += 1
            continue
        if not has_explicit_program:
            has_explicit_program = True
        else:
            read_paths.append(token)
        index += 1
    return read_paths, False


def _exec_read_paths(arguments: dict) -> list[str]:
    command = arguments.get("command")
    if not isinstance(command, str) or not command.strip():
        return []
    read_paths: list[str] = []
    for segment in _split_shell_segments(command):
        words, input_paths = _extract_redirections(segment)
        words = _skip_env_assignments(words)
        if not words:
            read_paths.extend(input_paths)
            continue
        command_name = posixpath.basename(words[0])
        command_arguments = words[1:]
        value_flags = _VALUE_FLAGS_BY_COMMAND.get(command_name, frozenset())
        if command_name in _EXEC_READ_COMMANDS:
            read_paths.extend(input_paths)
            read_paths.extend(_simple_command_read_paths(command_arguments, value_flags))
        elif command_name in _EXEC_PATTERN_READ_COMMANDS:
            two_value_flags = _TWO_VALUE_FLAGS_BY_COMMAND.get(command_name, frozenset())
            filename_only_flags = _FILENAME_ONLY_FLAGS_BY_COMMAND.get(command_name, frozenset())
            segment_paths, is_filename_only = _pattern_command_read_paths(
                command_arguments, value_flags, two_value_flags, filename_only_flags
            )
            if not is_filename_only:
                read_paths.extend(input_paths)
                read_paths.extend(segment_paths)
        else:
            read_paths.extend(input_paths)
    return read_paths


def _string_constant(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _is_read_mode(mode_node: ast.expr | None) -> bool:
    if mode_node is None:
        return True
    mode_value = _string_constant(mode_node)
    if mode_value is None:
        return False
    return "r" in mode_value


def _keyword_arg(call: ast.Call, name: str) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _is_path_constructor_call(node: ast.expr) -> str | None:
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    is_path_ctor = (
        (isinstance(func, ast.Name) and func.id == "Path")
        or (isinstance(func, ast.Attribute) and func.attr == "Path"
            and isinstance(func.value, ast.Name) and func.value.id == "pathlib")
    )
    if not is_path_ctor or not node.args:
        return None
    return _string_constant(node.args[0])


def _is_open_call(func: ast.expr) -> bool:
    if isinstance(func, ast.Name) and func.id in _OPEN_CALL_NAMES:
        return True
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return (func.value.id, func.attr) in _OPEN_MODULE_ATTRS
    return False


def _run_code_read_paths(arguments: dict) -> list[str]:
    code = arguments.get("code")
    if not isinstance(code, str) or not code.strip():
        return []
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    read_paths: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _is_open_call(node.func):
            path_node = node.args[0] if node.args else _keyword_arg(node, "file")
            mode_node = node.args[1] if len(node.args) > 1 else _keyword_arg(node, "mode")
            path_value = _string_constant(path_node)
            if path_value and _is_read_mode(mode_node):
                read_paths.append(path_value)
            continue
        if isinstance(node.func, ast.Attribute):
            receiver_path = _is_path_constructor_call(node.func.value)
            if not receiver_path:
                continue
            if node.func.attr in _PATH_READ_METHODS:
                read_paths.append(receiver_path)
            elif node.func.attr == "open":
                mode_node = node.args[0] if node.args else _keyword_arg(node, "mode")
                if _is_read_mode(mode_node):
                    read_paths.append(receiver_path)
    return read_paths


_TOOL_READ_EXTRACTORS = {
    "read_file": _read_file_paths,
    "exec": _exec_read_paths,
    "run_code": _run_code_read_paths,
}


def extract_read_paths(tool_name: str, arguments: object) -> list[str]:
    """Return workspace paths actually read by a tool call."""
    if not isinstance(arguments, dict):
        return []
    extractor = _TOOL_READ_EXTRACTORS.get(tool_name)
    if extractor is None:
        return []
    return extractor(arguments)


def read_paths_from_touched_arg(entry: str) -> list[str]:
    """Extract read paths from one serialized PlanStep.touched_args entry."""
    try:
        parsed = json.loads(entry)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, dict):
        return []
    tool_name = parsed.get("tool")
    tool_arguments = parsed.get("args")
    if isinstance(tool_name, str) and isinstance(tool_arguments, dict):
        return extract_read_paths(tool_name, tool_arguments)
    if set(parsed.keys()) == {"path"} and isinstance(parsed["path"], str):
        return [parsed["path"]]
    return []
