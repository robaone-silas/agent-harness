"""Task/Intent field extraction and constraint checks for plan lint."""
from __future__ import annotations

import re

_FORBIDS_READING = re.compile(
    r"\b(?:do\s+not|don['’]t|never|must\s+not|cannot|can['’]t)\s+"
    r"(?:read|open)\b|\bwithout\s+(?:reading|opening)\b",
    re.IGNORECASE,
)
_FILENAMES_ONLY = re.compile(
    r"\b(?:based\s+)?only\s+(?:on|from)\s+(?:the\s+)?(?:file\s*names?|names?)\b|"
    r"\bfrom\s+(?:the\s+)?(?:file\s*names?|names?)\s+(?:alone|only)\b|"
    r"\b(?:file\s*names?|names?)\s+(?:alone|only)\b",
    re.IGNORECASE,
)
_EXCLUSION_TAIL = re.compile(
    r"\b(?:but\s+no|with\s+no|without|exclud(?:e|es|ing)|except|"
    r"rather\s+than|do\s+not|don['’]t|never)\b",
    re.IGNORECASE,
)
_FIELD_INTRODUCER = re.compile(
    r"(?:"
    r"each\s+(?:entry|item|record|row|line|person|job)\s+"
    r"(?:gives?|has|includes?|lists?|shows?|contains?|carries?|keeps?)|"
    r"for\s+each\s+[a-z][a-z0-9 -]{0,25}?[,:]|"
    r"with\s+each\s+[a-z][a-z0-9 -]{0,20}?['’]s|"
    r"\b(?:preserv(?:e|es|ing)|gather(?:s|ing)?|includ(?:e|es|ing)|"
    r"giv(?:e|es|ing)|with)"
    r")\s+",
    re.IGNORECASE,
)
_TRAILING_EACH = re.compile(r"\s+(?:for|of)\s+each\b.*$", re.IGNORECASE)
_TRAILING_MODIFIER = re.compile(
    r"(?:,?\s+\b(?:sorted|ordered|grouped|ranked|filtered|arranged)\s+by\b.*$|"
    r",\s*(?:written|saved|stored|formatted|based|using|in\s+[a-z]+\s+order)\b.*$)",
    re.IGNORECASE,
)
_BEFORE_EACH = re.compile(r"(.+?)\s+(?:for|of)\s+each\b", re.IGNORECASE)
_EACH_BOUNDARY = re.compile(
    r"(?:^|[,;:]|\b(?:and|with|know|shows?|notes?|reads?|keep|include|"
    r"list|listing|gather|find|determine|record|write)\b)\s*",
    re.IGNORECASE,
)
_LEADING_DETERMINER = re.compile(
    r"^(?:the|a|an|its|their|each|every|all|my|our)\s+",
    re.IGNORECASE,
)
_NON_FIELD_WORDS = frozenset({
    "file", "files", "filename", "filenames", "document", "documents",
    "content", "contents", "summary", "description", "list", "answer",
    "result", "output", "report", "roster", "index", "inventory",
    "catalog", "catalogue", "note", "notes", "detail", "details",
    "info", "information", "value", "values", "field", "fields",
    "text", "one", "everything", "all", "rest", "other", "others",
    "step", "steps", "entry", "entries", "record", "records", "work",
    "workspace", "folder", "directory", "it", "them", "this", "that",
    "what", "which", "there", "here", "same", "both",
})
_QUALIFIER_WORDS = frozenset({
    "oldest", "newest", "latest", "earliest", "highest", "lowest",
    "minimum", "maximum", "cheapest", "most", "least", "best", "worst",
    "single", "only", "corresponding",
})
_NON_FIELD_STARTERS = frozenset({
    "in", "by", "for", "with", "without", "from", "to", "into", "on",
    "at", "as", "via", "using", "based", "sorted", "ordered", "grouped",
    "ranked", "filtered", "arranged", "written", "saved", "stored",
    "including", "excluding",
})
_COGNITION_VERBS = frozenset({
    "know", "knowing", "see", "find", "get", "learn", "understand",
    "determine", "identify", "capture", "gather", "show", "read",
})
_NOUN_AMBIGUOUS_VERBS = frozenset({"check", "list", "note", "record"})
_LEADING_ARTICLES = frozenset({
    "the", "a", "an", "its", "their", "each", "every", "all", "my", "our",
})


def _is_filenames_only_task(task: str, step=None) -> bool:
    """True when the task or step Intent restricts work to filenames without reading contents."""
    intent = getattr(step, "intent", "") or ""
    combined = f"{task or ''}\n{intent}"
    return bool(_FORBIDS_READING.search(combined) or _FILENAMES_ONLY.search(combined))


def _listing_clause_to_copy(
    target: str,
    listing_id: int,
    task: str = "",
    step=None,
) -> str:
    if _is_filenames_only_task(task, step):
        return f'"{target}" accounts for the files from step {listing_id}'
    return f'"{target}" indexes the files from step {listing_id}'


def _normalize_candidate_words(chunk: str) -> list[str] | None:
    field = re.sub(r"\s+", " ", (chunk or "").strip(" \t\r\n:;-"))
    while True:
        stripped = _LEADING_DETERMINER.sub("", field)
        if stripped == field:
            break
        field = stripped
    field = field.lower()
    if not field or not re.fullmatch(r"[a-z][a-z -]*", field):
        return None
    words = field.split()
    if not 1 <= len(words) <= 3:
        return None
    if words[0] in _NON_FIELD_STARTERS or words[0] in _COGNITION_VERBS:
        return None
    if words[0] in _NOUN_AMBIGUOUS_VERBS and len(words) >= 2 and words[1] in _LEADING_ARTICLES:
        return None
    if any(word in _QUALIFIER_WORDS for word in words):
        return None
    return words


def _classify_field_chunk(chunk: str) -> tuple[str, str | None]:
    words = _normalize_candidate_words(chunk)
    if words is None:
        return "invalid", None
    if words[-1] in _NON_FIELD_WORDS:
        return "skip", None
    return "field", " ".join(words)


def _parse_field_candidates(raw_text: str, min_fields: int) -> list[str]:
    fields: list[str] = []
    for chunk in re.split(r",|\band\b", raw_text or "", flags=re.IGNORECASE):
        if not chunk.strip():
            continue
        kind, candidate = _classify_field_chunk(chunk)
        if kind == "invalid":
            return fields if len(fields) >= min_fields else []
        if kind == "field" and candidate not in fields:
            fields.append(candidate)
    return fields if len(fields) >= min_fields else []


def _fields_before_each(clause: str) -> list[str]:
    match = _BEFORE_EACH.search(clause)
    if not match:
        return []
    prefix = match.group(1)
    for boundary in _EACH_BOUNDARY.finditer(prefix):
        fields = _parse_field_candidates(prefix[boundary.end():], min_fields=1)
        if fields:
            return fields
    return []


def _fields_from_introducer(clause: str) -> list[str]:
    for match in _FIELD_INTRODUCER.finditer(clause):
        head = match.group(0).lower()
        tail = clause[match.end():]
        has_trailing_each = bool(_TRAILING_EACH.search(tail))
        tail = _TRAILING_EACH.sub("", tail)
        tail = _TRAILING_MODIFIER.sub("", tail)
        specific_intro = head.startswith(("each ", "for each", "with each", "preserv")) or has_trailing_each
        fields = _parse_field_candidates(tail, min_fields=1 if specific_intro else 2)
        if fields:
            return fields
    return []


def _extract_fields_from_text(text: str) -> list[str]:
    for sentence in re.split(r"[.!?\n;]+", text or ""):
        clause = _EXCLUSION_TAIL.split(sentence, maxsplit=1)[0].strip()
        if not clause:
            continue
        fields = _fields_from_introducer(clause) or _fields_before_each(clause)
        if fields:
            return fields
    return []


def _format_field_list(fields: list[str]) -> str:
    if len(fields) == 1:
        return fields[0]
    if len(fields) == 2:
        return f"{fields[0]} and {fields[1]}"
    return ", ".join(fields[:-1]) + f", and {fields[-1]}"


def _preserves_fields_for(task: str, compile_step, read_steps: list) -> str | None:
    """Actual field list from Intent/task text, or None when none is named.

    There is no fallback list. A default such as "customer, item, and
    status" made every unnamed-field compile carry fields the task never
    asked for: the Marcus parts order (2026-12-21) was required to keep
    every customer in an order list, failed that check on correct lists,
    and passed only when the failure was waived."""
    candidates = [
        getattr(compile_step, "intent", "") or "",
        task or "",
        *(getattr(step, "intent", "") or "" for step in read_steps),
    ]
    for text in candidates:
        fields = _extract_fields_from_text(text)
        if fields:
            return _format_field_list(fields)
    return None
