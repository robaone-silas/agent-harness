"""Shared text, path, and clause extraction helpers for plan lint."""
from __future__ import annotations

import os
import posixpath
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

from . import verify as _verify

_QUOTED = re.compile(r"""["'`]([^"'`]+)["'`]""")
_BARE_PATH = re.compile(r"(?<![\w./-])([\w-]+(?:[./][\w.-]+)+)(?![\w.-])")
_CHECKY = re.compile(
    r"""contains?\s+(exactly\s+)?["'`]|\bexists?\s*[.!]*$|does\s+not\s+exist|"""
    r"""has\s+\d+\s+lines?|covers?\s+the\s+files""",
    re.IGNORECASE,
)

# Leading target file: quoted anything, or a bare path token containing
# a dot or slash so plain prose subjects ("output") never match.
_TARGET_FILE = r"""(?:["'`]([^"'`]+)["'`]|([\w-]+(?:[./][\w.-]+)+))"""
_ITEM_FILE = r"""(?:["'`][^"'`]+["'`]|[\w-]+(?:[./][\w.-]+)+)"""

_PER_ITEM_CONTAINS = re.compile(
    rf"""^\s*(?:the\s+file\s+)?{_TARGET_FILE}\s+(?:should\s+)?"""
    r"""contains?\b.*(?:["'`][^"'`]+["'`])""",
    re.IGNORECASE,
)
_PER_ITEM_HAS_ENTRY = re.compile(
    rf"""^\s*(?:the\s+file\s+)?{_TARGET_FILE}\s+"""
    rf"""has\s+(?:one|an)\s+entry\s+for\s+{_ITEM_FILE}""",
    re.IGNORECASE,
)
_ENTRY_FOR_ITEM = re.compile(
    rf"\b(?:one|an)\s+entry\s+for\s+{_ITEM_FILE}",
    re.IGNORECASE,
)
_LISTED_FILENAME = (
    r"""(?:["'`][^"'`\s]+\.[A-Za-z][\w-]*["'`]"""
    r"""|[\w-]+(?:[./][\w-]+)*\.[A-Za-z][\w-]*(?![\w.-]))"""
)
_ENTRY_LIST_CONTINUATION = re.compile(
    rf"\s*(?:,\s*(?:and\s+)?|\s+and\s+){_LISTED_FILENAME}",
    re.IGNORECASE,
)

_LISTING = re.compile(r"\blist(?:s|ing|ed)?\b", re.IGNORECASE)
_GENERIC_LISTING = re.compile(
    r"\blist(?:s|ing|ed)?\b[^.\n]{0,25}\b(?:files?|workspace|folder|"
    r"director\w+|contents)\b|\blist_dir\b",
    re.IGNORECASE,
)
_EXHAUSTIVE_TASK = re.compile(
    r"\b(?:list|listing|inventory|index|catalogue|catalog)\b|"
    r"\b(?:all|every|each)\b[^.\n]{0,40}"
    r"\b(?:files?|documents?|papers?|records?)\b",
    re.IGNORECASE,
)
_DELIVERABLE_TASK = re.compile(
    r"\b(?:list|listing|inventory|inventories|report|reports|index|"
    r"indexes|indexing)\b",
    re.IGNORECASE,
)
_ANSWER_ONLY = re.compile(
    r"answer[- ]only|in (?:your|the) (?:answer|reply|response)\b|"
    r"\bno (?:output )?file\b|without (?:creating|writing|making) a file|"
    r"do(?:es)? not (?:create|write) a file|"
    r"don['’]t (?:create|write) a file",
    re.IGNORECASE,
)
_FILE_PRODUCING_VERBS = (
    r"writ\w*|creat\w*|sav\w*|produc\w*|compil\w*|generat\w*|draft\w*|append\w*"
)
_WRITE_VERB = re.compile(
    r"\b(?:writ\w*|creat\w*|sav\w*|produc\w*|compil\w*|generat\w*|"
    r"draft\w*)\b",
    re.IGNORECASE,
)
_PRODUCE_VERB = re.compile(
    rf"\b(?:{_FILE_PRODUCING_VERBS}|runs?|running|execut\w*)\b",
    re.IGNORECASE,
)
_STEP_REF = re.compile(r"\bstep\s+(\d+)\b", re.IGNORECASE)
_READ_VERB = re.compile(r"\bread\w*\b", re.IGNORECASE)
_CONTENT_CHECKS = {
    "contains",
    "contains_exactly",
    "has_lines",
    "indexes",
    "accounts_for",
    "preserves",
}
_EXHAUSTIVE_SCOPE = re.compile(
    r"\b(?:for\s+each|each|every|all)\s+([a-z_-]+)",
    re.IGNORECASE,
)
_EXTREMUM_WORDS = re.compile(
    r"\b(?:oldest|newest|latest|earliest|highest|lowest|minimum|maximum|"
    r"cheapest|most|least|best|worst|first|last|single|only|corresponding)\b",
    re.IGNORECASE,
)
_RETAINS_SCOPE = re.compile(
    r"\b(?:each|every|all|preserves|indexes|accounts_for|accounts)\b",
    re.IGNORECASE,
)
_MOVE_CMD = re.compile(r"\b(?:mv|cp)\s+([^;&\n]+)", re.IGNORECASE)
_SPEC_STEMS = ("descri", "summar", "caption", "one-line", "one-sentence")


@dataclass
class LintFinding:
    step_id: int
    level: str  # "error" | "warn"
    code: str
    detail: str

    def as_dict(self) -> dict:
        return {
            "step_id": self.step_id,
            "level": self.level,
            "code": self.code,
            "detail": self.detail,
        }


def _mentions(text: str) -> set[str]:
    """File-ish mentions in free text (over-approximates; lenient by design)."""
    out = {
        match.group(1).strip()
        for match in _QUOTED.finditer(text or "")
        if match.group(1).strip()
    }
    out |= {
        match.group(1).rstrip(".")
        for match in _BARE_PATH.finditer(text or "")
    }
    return {path for path in out if path}


def _move_command_destinations(command_text: str) -> set[str]:
    try:
        tokens = shlex.split(command_text)
    except ValueError:
        tokens = command_text.split()
    tokens = [token for token in tokens if not token.startswith("-")]
    if len(tokens) < 2:
        return set()
    sources, target = tokens[:-1], tokens[-1].rstrip(",.")
    if not (target.endswith("/") or len(sources) > 1):
        return {target}
    folder = target.rstrip("/")
    destinations: set[str] = set()
    for source in sources:
        base = posixpath.basename(source.rstrip("/"))
        if base:
            destinations.add(f"{folder}/{base}" if folder else base)
    return destinations


def _move_destinations(text: str) -> set[str]:
    """Paths an mv/cp command in a When creates (v0.8.1 lint fix)."""
    out: set[str] = set()
    for match in _MOVE_CMD.finditer(text or ""):
        out |= _move_command_destinations(match.group(1))
    return out


def _per_item_target(clause: str) -> str | None:
    """The deliverable target of a per-item containment clause, if any.

    Two phrasings count: the issue #5 "contains an entry for" form
    and the issue #76 "has one/an entry for" form, with quoted or
    bare-path targets and filenames. A clause in neither phrasing is not
    a per-item clause, whatever else it says.
    """
    for pattern in (_PER_ITEM_CONTAINS, _PER_ITEM_HAS_ENTRY):
        match = pattern.match(clause)
        if match:
            target = (match.group(1) or match.group(2)).strip()
            return target or None
    return None


def _packed_entry_file_count(clause: str, first_entry_match) -> int:
    """Files named by one entry segment and its comma/and list tail.

    "has one entry for api-notes.md, deploy.md, and setup.md, and each
    entry contains ..." packs three files into one segment; the list
    tail stops at the first item that is not filename-shaped (a bare
    path or a space-free quoted name ending in a letter-led extension),
    so "e.g.", version numbers, and quoted prose never count as files.
    """
    file_count = 1
    list_position = first_entry_match.end()
    while True:
        continuation = _ENTRY_LIST_CONTINUATION.match(clause, list_position)
        if continuation is None:
            return file_count
        file_count += 1
        list_position = continuation.end()


def _per_item_segment_count(clause: str) -> tuple[str, int] | None:
    """The target and per-item segment count of one Then clause, if any.

    The planner can join per-item segments into a single clause (issue
    #89: "has one entry for api-notes.md, one entry for deploy.md, and
    one entry for setup.md"), or pack every file into one segment's
    list ("has one entry for api-notes.md, deploy.md, and setup.md").
    Counting clauses alone lets both shapes stay under the rule's
    threshold, so count the segments and packed files inside the
    clause. A clause with no entry segment, such as the aggregate
    "has three entries, one for each file from step 1", is not a
    per-item clause at all, and a plain "contains" clause with no
    entry segment still counts as the single segment it always was.
    """
    target = _per_item_target(clause)
    if target is None:
        return None
    entry_matches = list(_ENTRY_FOR_ITEM.finditer(clause))
    if not entry_matches:
        return target, 1
    segment_count = max(
        len(entry_matches),
        _packed_entry_file_count(clause, entry_matches[0]),
    )
    return target, segment_count


def _reads_named_sources(step) -> bool:
    """A step that reads named source files into the run."""
    when = step.instruction or ""
    return bool(_READ_VERB.search(when) and _mentions(when))


def _lists_sources(step) -> bool:
    """A step that lists the workspace without naming source files."""
    return bool(_GENERIC_LISTING.search(step.instruction or ""))


def _gathers_sources(step) -> bool:
    """A step that reads source material into the run."""
    return _reads_named_sources(step) or _lists_sources(step)


def _then_clauses(step) -> list[str]:
    """Non-empty, stripped Then clauses for a step."""
    return [clause.strip() for clause in (step.done_when or "").split("\n") if clause.strip()]


def _is_deliverable_clause(clause: str) -> bool:
    """True when a Then clause concerns a deliverable rather than an absent or preserved file."""
    return not (_verify.absence_intent(clause) or _verify.preservation_intent(clause))


def _then_targets(step) -> set[str]:
    """Deliverable files a step's Then clauses name."""
    targets: set[str] = set()
    for clause in _then_clauses(step):
        subject = _verify.then_subject_file(clause)
        if subject and _is_deliverable_clause(clause):
            targets.add(subject)
    return targets


def _root_files_in_dir(directory_path: Path) -> set[str]:
    if not directory_path.is_dir():
        return set()
    try:
        entries = list(directory_path.iterdir())
    except OSError:
        return set()
    return {entry.name for entry in entries if entry.name != ".harness" and entry.is_file()}


def _normalize_workspace_names(workspace_files) -> set[str]:
    names: set[str] = set()
    for item in workspace_files:
        name = str(item).replace("\\", "/").rstrip("/")
        name = name.rsplit("/", 1)[-1] if "/" in name else name
        if name and name != ".harness":
            names.add(name)
    return names


def _workspace_file_set(workspace_files) -> set[str] | None:
    """Normalize the optional workspace root file set for lint_plan."""
    if workspace_files is None:
        return None
    if isinstance(workspace_files, (str, os.PathLike)):
        return _root_files_in_dir(Path(workspace_files))
    return _normalize_workspace_names(workspace_files)


def _plan_text(task: str, steps: list) -> str:
    """Everything the task and plan say, for mention searches."""
    parts = [task or ""]
    for step in steps:
        fields = [
            getattr(step, "instruction", "") or "",
            getattr(step, "done_when", "") or "",
            getattr(step, "given", "") or "",
            getattr(step, "title", "") or "",
            getattr(step, "intent", "") or "",
        ]
        parts.append("\n".join(fields))
    return "\n".join(parts)
