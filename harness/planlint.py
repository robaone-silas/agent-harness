"""Deterministic plan lint: catch plan design errors with zero model calls.

Runs on a proposed Gherkin plan after structural validation, before the plan
reaches the user for approval (or auto-execution). Complements the v0.7
per-step verifiers: those check plan *adherence* at runtime, this checks plan
*coherence* up front.

Findings come in two severities:
  ERROR — almost certainly a bug. Triggers one planner retry with the finding
          as feedback (same shape as the Gherkin validation retry).
  WARN  — suspicious. Advisory only; shown at approval time, never blocks.

Checks:
  dangling_file      (ERROR): a Then targets a file no step creates and the
                     task doesn't mention (e.g. Then checks greeting.txt
                     while the plan writes hello.txt). mv/cp destinations
                     count as creations: `mv a.txt Dir/` creates Dir/a.txt.
  value_from_nowhere (WARN): a Then asserts an exact value appearing nowhere
                     in the task or prior steps — computed or invented?
  unparseable_check  (WARN): a Then reads like a check ("contains exactly",
                     "should exist", ...) but matches no verifier, so the
                     harness will take it on trust.
  intent_drift       (WARN): the task's outcome words (description,
                     summary, caption, one-line, ...) survive in no step's
                     Intent, When, or Then — decomposition may have
                     silently traded the task's intent for mechanics
                     (field: "a one-line description" became "the content").
  per_item_instead_of_indexes (ERROR): a listing step followed by a
                     step carrying at least two unmatched per-item
                     containment Then clauses against the same target
                     and no indexes or accounts_for clause for that
                     target (field, issue #5: Priya's
                     `"audit-index.md" contains an entry for "<file>"`
                     times six; field, issue #76: the same shape in
                     the planner's `"docs-index.md" has one entry
                     for <file>"` phrasing, verb "has", filename
                     unquoted). Completeness expressed that way
                     matches no verifier and rests entirely on trust.
                     The feedback names the one-clause forms and when
                     each applies: accounts_for for filenames alone,
                     indexes for generic filename and description
                     entries, and a prose Then stating the entry
                     contract when entries must carry specific content.
  unaccounted_file   (WARN, workspace-aware): under narrow exhaustive
                     cues (a list, inventory, index, or catalogue task,
                     or all/every/each of the files), a workspace root
                     file mentioned nowhere in the task or plan, in a
                     plan that neither generically lists the workspace
                     nor uses an indexes clause (field, issue #6: Tomas's
                     water-heater-manual.txt, named nowhere and silently
                     dropped). Needs the workspace root file set; lint
                     without it stays workspace-blind for this check.
  deliverable_clarity (WARN): list, inventory, report, or index language
                     names no output file and declares no answer-only
                     result, so nobody can tell whether the deliverable
                     is a file to open or words in an answer (field,
                     issue #6: Tomas's plan named no deliverable at all).
  attested_compile   (WARN): a step writes a deliverable out of what
                     earlier read steps gathered, and every Then clause
                     guarding that deliverable is on trust, so nothing
                     checks that the compiled file keeps what the
                     earlier steps gathered (field, issue #37: Marcus's
                     work list dropped every customer and status the
                     task required while the run reported done; the
                     existence floor passed because the file exists,
                     and indexes cannot express per-record
                     field preservation). The warning makes the trust
                     visible at approval; it never blocks.
  plan_narrowing     (WARN): a step compiles a deliverable where the
                     task or step Intent promises details for each/every
                     item (field, issue #37: Tomas's oldest appliance
                     answer dropped the fridge 2018 and washer 2021
                     years because the deliverable step narrowed its
                     contract to the oldest appliance alone). The warning
                     makes the dropped scope visible at approval.
  duplicate_deliverable (WARN): a step produces a deliverable file an
                     earlier step already produced, so the plan carries
                     two producing steps for one file (field, issue
                     #49: Marcus's parts-order plan split compile and
                     write across two steps targeting
                     parts-order-list.txt, and nothing at plan time
                     flagged it. On 2026-10-10 the redundant final
                     write step looped reading the nested step record
                     to error_limit and failed a run whose deliverable
                     was correct; on 2026-10-19 the copy step
                     overwrote the correct list with the step record's
                     own text and the run still reported done). A
                     second step that genuinely extends the same file
                     is legitimate, so the warning is advisory only:
                     it makes the redundancy visible at approval, it
                     never blocks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import verify as _verify

# Any quoted span is a candidate file/value mention in free text.
_QUOTED = re.compile(r"""["'`]([^"'`]+)["'`]""")
# Bare path-like token: must contain a dot or slash (hello.txt, src/main.py).
_BARE_PATH = re.compile(r"(?<![\w./-])([\w-]+(?:[./][\w.-]+)+)(?![\w.-])")
# Phrasing that *tries* to be a machine check.
_CHECKY = re.compile(
    r"""contains?\s+(exactly\s+)?["'`]|\bexists?\s*[.!]*$|does\s+not\s+exist|"""
    r"""has\s+\d+\s+lines?|covers?\s+the\s+files""",
    re.IGNORECASE,
)
# One per-item containment clause ('"index.md" contains an entry for
# "a.txt"'): counted per target by the per-item aggregate rule.
_PER_ITEM_CONTAINS = re.compile(
    r"""^\s*(?:the\s+file\s+)?["'`]([^"'`]+)["'`]\s+(?:should\s+)?"""
    r"""contains?\b.*["'`]([^"'`]+)["'`]""",
    re.IGNORECASE,
)
# The same per-item shape in the planner's "has one entry for <file>"
# phrasing (field, issue #76: Maya's docs-index plan): the verb is
# "has" instead of "contains" and the filename is unquoted, so the
# contains pattern above counts none of the clauses. The filename
# after "for" may be quoted or a bare path token; the aggregate
# "has one entry for each <noun> from step N" form never matches
# here because "each" carries no dot or slash, and verify.py parses
# it as an indexes clause in any case.
_PER_ITEM_HAS_ENTRY = re.compile(
    r"""^\s*(?:the\s+file\s+)?["'`]([^"'`]+)["'`]\s+"""
    r"""has\s+(?:one|an)\s+entry\s+for\s+"""
    r"""(?:["'`]([^"'`]+)["'`]|([\w-]+(?:[./][\w.-]+)+))""",
    re.IGNORECASE,
)
# A step whose When lists files (the source set a later deliverable is
# derived from).
_LISTING = re.compile(r"\blist(?:s|ing|ed)?\b", re.IGNORECASE)
# A step that generically lists the workspace itself, as opposed to a
# step that merely creates "a list" of something: the list verb must sit
# close to the thing listed (files, workspace, folder, contents), or
# the step must name the list_dir tool. Tomas's "I compile a list of
# house papers ... from the files read in step 1" is a deliverable
# step, not a listing step, and must not count here.
_GENERIC_LISTING = re.compile(
    r"\blist(?:s|ing|ed)?\b[^.\n]{0,25}\b(?:files?|workspace|folder|"
    r"director\w+|contents)\b|\blist_dir\b",
    re.IGNORECASE,
)
# Narrow exhaustive cues in the task: the same cue set the discovery
# prompt treats as exhaustive (planner._is_exhaustive_task). A list,
# inventory, index, or catalogue, or all/every/each of the files,
# documents, papers, or records, makes every root file potentially in
# scope; category, strategy, and value tasks carry none of these cues
# and keep sampling, so they never warn here.
_EXHAUSTIVE_TASK = re.compile(
    r"\b(?:list|listing|inventory|index|catalogue|catalog)\b|"
    r"\b(?:all|every|each)\b[^.\n]{0,40}"
    r"\b(?:files?|documents?|papers?|records?)\b",
    re.IGNORECASE,
)
# Task language that promises a deliverable artifact of some kind.
_DELIVERABLE_TASK = re.compile(
    r"\b(?:list|listing|inventory|inventories|report|reports|index|"
    r"indexes|indexing)\b",
    re.IGNORECASE,
)
# An explicit declaration that the result lives in the answer, not in
# a file. That is a legitimate deliverable choice; it just has to be
# stated, not left ambiguous.
_ANSWER_ONLY = re.compile(
    r"answer[- ]only|in (?:your|the) (?:answer|reply|response)\b|"
    r"\bno (?:output )?file\b|without (?:creating|writing|making) a file|"
    r"do(?:es)? not (?:create|write) a file|"
    r"don['’]t (?:create|write) a file",
    re.IGNORECASE,
)
# Verbs that produce a file in a step's When. A file a step mentions
# while writing is a candidate output; a file a step only reads is not.
_WRITE_VERB = re.compile(
    r"\b(?:writ\w*|creat\w*|sav\w*|produc\w*|compil\w*|generat\w*|"
    r"draft\w*)\b",
    re.IGNORECASE,
)
# Verbs that produce a deliverable, for the attested-compile rule:
# the write family above plus run/execute/append forms
# (a step that runs a script to build its target produces it, even
# without a literal write verb). "Prepare" and other gather verbs
# deliberately do not count: preparing entries is not producing the
# deliverable.
_PRODUCE_VERB = re.compile(
    r"\b(?:writ\w*|creat\w*|sav\w*|produc\w*|compil\w*|generat\w*|"
    r"draft\w*|append\w*|runs?|running|execut\w*)\b",
    re.IGNORECASE,
)
_STEP_REF = re.compile(r"\bstep\s+(\d+)\b", re.IGNORECASE)
# A step that reads source material (as opposed to listing it or
# writing): the gather half of a read-then-compile plan.
_READ_VERB = re.compile(r"\bread\w*\b", re.IGNORECASE)
# Verifiers that machine-check a file's content (as opposed to its
# mere existence): a deliverable guarded by one of these does not
# rest entirely on trust.
_CONTENT_CHECKS = {"contains", "contains_exactly", "has_lines",
                   "indexes", "accounts_for"}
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


@dataclass
class LintFinding:
    step_id: int
    level: str  # "error" | "warn"
    code: str
    detail: str

    def as_dict(self) -> dict:
        return {"step_id": self.step_id, "level": self.level,
                "code": self.code, "detail": self.detail}


def _mentions(text: str) -> set[str]:
    """File-ish mentions in free text (over-approximates; lenient by design).

    Quoted spans plus bare path-like tokens (must contain a dot or slash,
    so prose words like 'output' never count as files).
    """
    out = {m.group(1).strip() for m in _QUOTED.finditer(text or "")
           if m.group(1).strip()}
    out |= {m.group(1).rstrip(".") for m in _BARE_PATH.finditer(text or "")}
    return {p for p in out if p}


_MOVE_CMD = re.compile(r"\b(?:mv|cp)\s+([^;&\n]+)", re.IGNORECASE)


def _move_destinations(text: str) -> set[str]:
    """Paths an mv/cp command in a When creates (v0.8.1 lint fix).

    dangling_file worked from literal mentions, so the destination of
    `mv garden-plan.md Garden/` (namely Garden/garden-plan.md) counted
    as created by nobody, and the lint errored on the exact plan shape
    the planner prompt's own archive example teaches (field, 2026-10-03).
    Compute the destinations instead: target ending in "/" (or several
    sources) means a folder, destination is folder + source basename;
    a single source with a file target is a rename/copy, destination is
    the target itself."""
    import posixpath
    import shlex
    out: set[str] = set()
    for m in _MOVE_CMD.finditer(text or ""):
        try:
            tokens = shlex.split(m.group(1))
        except ValueError:
            tokens = m.group(1).split()
        tokens = [t for t in tokens if not t.startswith("-")]
        if len(tokens) < 2:
            continue
        sources, target = tokens[:-1], tokens[-1].rstrip(",.")
        if target.endswith("/") or len(sources) > 1:
            folder = target.rstrip("/")
            for src in sources:
                base = posixpath.basename(src.rstrip("/"))
                if base:
                    out.add(f"{folder}/{base}" if folder else base)
        else:
            out.add(target)
    return out


# Words that carry a task's qualitative specification of its deliverable.
# If the task uses one and no step does, the spec likely died in
# decomposition (intent_drift). Stems, matched case-insensitively.
_SPEC_STEMS = ("descri", "summar", "caption", "one-line", "one-sentence")


def _per_item_target(clause: str) -> str | None:
    """The deliverable target of a per-item containment clause, if any.

    Two phrasings count: the issue #5 "contains an entry for" form
    and the issue #76 "has one entry for" form, whose filename may
    be unquoted. A clause in neither phrasing is not a per-item
    clause, whatever else it says."""
    contains_match = _PER_ITEM_CONTAINS.match(clause)
    if contains_match:
        return contains_match.group(1).strip()
    has_entry_match = _PER_ITEM_HAS_ENTRY.match(clause)
    if has_entry_match:
        return has_entry_match.group(1).strip()
    return None


def _per_item_finding(step_id: int, listing_id: int,
                      per_item_counts: dict, completeness_targets: set):
    """The issue #5 aggregate near miss, as a retryable ERROR.

    Fires when a deliverable step checks one target with at least two
    unmatched per-item containment clauses and carries no indexes or
    accounts_for clause for that target. The detail is the retry
    feedback, so it names the one-clause replacements and when each
    applies: accounts_for when the step works from the filenames
    alone, indexes when the entries are generic filename and
    description entries, and one prose Then stating the entry
    contract when each entry must carry specific content from the
    files (a title, a summary of its argument, a measured value),
    which the generic index cannot promise."""
    for target, count in per_item_counts.items():
        if count >= 2 and target not in completeness_targets:
            return LintFinding(
                step_id, "error", "per_item_instead_of_indexes",
                f"Step {step_id}: {count} Then clauses check "
                f"\"{target}\" one file at a time, but none of them "
                f"matches a verifier, so completeness would be taken "
                f"on trust. Replace those per-item clauses with one "
                f"clause that answers for the whole listing: "
                f"\"{target}\" accounts for the files from step "
                f"{listing_id} if the step works from the filenames "
                f"alone; \"{target}\" indexes the files from step "
                f"{listing_id} if the entries are generic filename "
                f"and description entries; or, if each entry must "
                f"carry specific content from the files (a title, a "
                f"summary of its argument, a measured value), one "
                f"prose Then stating that contract for every file "
                f"from step {listing_id}.")
    return None


def _intent_drift(task: str, steps: list) -> LintFinding | None:
    task_low = (task or "").lower()
    plan_low = "\n".join(
        " ".join([getattr(s, "intent", "") or "", s.instruction or "",
                  s.done_when or "", s.given or "",
                  getattr(s, "title", "") or ""])
        for s in steps).lower()
    missing = []
    for stem in _SPEC_STEMS:
        if stem in task_low and stem not in plan_low:
            m = re.search(r"[\w-]*" + re.escape(stem) + r"[\w-]*", task_low)
            missing.append(m.group(0) if m else stem)
    if not missing or not steps:
        return None
    return LintFinding(
        steps[-1].id, "warn", "intent_drift",
        f"Plan: the task asks for {', '.join(missing)}, but no step's "
        f"Intent, When, or Then mentions it — the task's intent may "
        f"have been lost in decomposition.")


def _gathers_sources(step) -> bool:
    """A step that reads source material into the run: a read verb
    over named files, or a generic listing of the workspace."""
    when = step.instruction or ""
    return bool((_READ_VERB.search(when) and _mentions(when))
                or _GENERIC_LISTING.search(when))


def _attested_compile_warnings(steps: list) -> list[LintFinding]:
    """The read-then-compile trust warning (issue #37).

    Fires on a step that writes a deliverable out of what earlier
    read steps gathered when every Then clause guarding that
    deliverable is attested: existence is floored by the runtime
    checks, but nothing anywhere verifies the compiled content
    preserves what the earlier steps read, and a compilation can
    drop fields (every customer, every status) while the run
    reports done. A deliverable carrying any content-bearing
    machine check (contains, has_lines, indexes) anywhere
    in the plan does not rest entirely on trust and never warns.
    Advisory only, like every warning: it makes the trust visible
    at approval, it does not block the plan."""
    checked: set[str] = set()
    for s in steps:
        for t in (s.done_when or "").split("\n"):
            parsed = _verify.parse_then(t.strip())
            if parsed and parsed[0] in _CONTENT_CHECKS and parsed[1]:
                checked.add(parsed[1])
    findings: list[LintFinding] = []
    gathered = False
    for s in steps:
        when = s.instruction or ""
        if gathered and _PRODUCE_VERB.search(when):
            deliverables = {p for p in _mentions(s.done_when or "")
                            if p not in checked}
            if not deliverables:
                deliverables = {p for p in _mentions(when)
                                if p not in checked}
            thens = [t.strip() for t in (s.done_when or "").split("\n")
                     if t.strip()]
            if deliverables and thens and all(
                    _verify.parse_then(t) is None for t in thens):
                target = sorted(deliverables)[0]
                findings.append(LintFinding(
                    s.id, "warn", "attested_compile",
                    f"Step {s.id}: this step compiles \"{target}\" "
                    f"from what earlier steps read, but every Then "
                    f"clause guarding it is on trust, so nothing "
                    f"checks that the compiled file keeps what those "
                    f"steps gathered (the details and fields in the "
                    f"source records). The completeness of "
                    f"\"{target}\" rests entirely on the model's "
                    f"word; approve knowing that, or ask for a "
                    f"machine-checkable clause where the content is "
                    f"known ahead of time."))
        if _gathers_sources(s):
            gathered = True
    return findings


def _then_targets(step) -> set[str]:
    """Deliverable files a step's Then clauses name.

    Same subject rule the main lint loop applies: a parsed clause's
    target, or a prose clause's leading quoted subject, except a file
    the clause wants gone (absence) or left as it was (preservation).
    """
    targets: set[str] = set()
    for clause in (step.done_when or "").split("\n"):
        clause = clause.strip()
        if not clause:
            continue
        subject = _verify.then_subject_file(clause)
        if subject and not _verify.absence_intent(clause) \
                and not _verify.preservation_intent(clause):
            targets.add(subject)
    return targets


def _duplicate_deliverable_warnings(steps: list) -> list[LintFinding]:
    """The duplicate-deliverable warning (issue #49).

    Fires on a step that produces a deliverable file an earlier step
    already produced. Two producing steps naming the same file is the
    plan shape behind both #49 field failures: on 2026-10-10 the
    redundant final write step looped reading the nested step record
    to error_limit and failed a run whose deliverable was correct;
    on 2026-10-19 the copy step overwrote the correct list with the
    step record's own text and the run still reported done. A second
    step that genuinely extends the same file (draft, then append)
    is legitimate, so this is advisory only: it makes the redundancy
    visible at approval, it does not block the plan. A step that
    only checks the file, with no produce verb in its When, never
    warns."""
    produced_by: dict[str, int] = {}
    findings: list[LintFinding] = []
    for s in steps:
        if not _PRODUCE_VERB.search(s.instruction or ""):
            continue
        for target in sorted(_then_targets(s)):
            first_step = produced_by.get(target)
            if first_step is None:
                produced_by[target] = s.id
            else:
                findings.append(LintFinding(
                    s.id, "warn", "duplicate_deliverable",
                    f"Step {s.id}: this step produces \"{target}\", "
                    f"which step {first_step} already produced. A "
                    f"later step that only copies the earlier step's "
                    f"output is likely to copy it back through the "
                    f"step record, which can overwrite a correct "
                    f"deliverable with record text, so check that "
                    f"this step adds work step {first_step} does not "
                    f"already claim, or fold it into step "
                    f"{first_step}."))
    return findings


def _workspace_file_set(workspace_files) -> set[str] | None:
    """Normalize the optional workspace root file set for lint_plan.

    Accepts an iterable of root file names (or paths, whose final
    component is the root name) or a single workspace directory path,
    in which case the root regular files are read from disk, matching
    the digest's view: folders and `.harness/` bookkeeping never
    count. None means the caller supplied no workspace information,
    and the workspace-aware check stays off."""
    if workspace_files is None:
        return None
    import os
    from pathlib import Path
    if isinstance(workspace_files, (str, os.PathLike)):
        p = Path(workspace_files)
        if p.is_dir():
            try:
                return {e.name for e in p.iterdir()
                        if e.name != ".harness" and e.is_file()}
            except OSError:
                return set()
        return set()
    out: set[str] = set()
    for item in workspace_files:
        name = str(item).replace("\\", "/").rstrip("/")
        name = name.rsplit("/", 1)[-1] if "/" in name else name
        if name and name != ".harness":
            out.add(name)
    return out


def _plan_text(task: str, steps: list) -> str:
    """Everything the task and plan say, for mention searches."""
    parts = [task or ""]
    for s in steps:
        parts.append("\n".join([
            getattr(s, "instruction", "") or "",
            getattr(s, "done_when", "") or "",
            getattr(s, "given", "") or "",
            getattr(s, "title", "") or "",
            getattr(s, "intent", "") or ""]))
    return "\n".join(parts)


def _workspace_warnings(task: str, steps: list, workspace_set,
                        generic_listing: bool, indexes_any: bool,
                        output_files: set) -> list[LintFinding]:
    """The two workspace-aware warnings (issue #6, repair step 5).

    Both are warnings, never errors: an unaccounted file can be
    legitimately irrelevant, and an answer-only deliverable can be
    exactly what the user wanted. The lint's job is to make the
    choice visible at approval time, not to block it."""
    if not steps:
        return []
    findings: list[LintFinding] = []
    last_id = steps[-1].id
    if workspace_set and _EXHAUSTIVE_TASK.search(task or "") \
            and not generic_listing and not indexes_any:
        corpus = _plan_text(task, steps)
        for name in sorted(workspace_set):
            if name not in corpus:
                findings.append(LintFinding(
                    last_id, "warn", "unaccounted_file",
                    f"Plan: the workspace file '{name}' is mentioned "
                    f"nowhere in the task or the plan, and the plan "
                    f"neither lists the workspace nor uses an indexes "
                    f"clause. Under this task every root file is "
                    f"potentially in scope, so '{name}' is "
                    f"unaccounted for: include it, or exclude it "
                    f"explicitly."))
    cue = _DELIVERABLE_TASK.search(task or "")
    if cue and not output_files \
            and not _ANSWER_ONLY.search(_plan_text(task, steps)):
        findings.append(LintFinding(
            last_id, "warn", "deliverable_clarity",
            f"Plan: the task asks for a {cue.group(0).lower()}, but "
            f"no step names an output file and the plan does not "
            f"declare an answer-only result. Name the deliverable "
            f"file the user should open, or state explicitly that "
            f"the result is answer-only."))
    return findings


def _step_narrows_intent(step) -> LintFinding | None:
    intent = getattr(step, "intent", "") or ""
    scope_match = _EXHAUSTIVE_SCOPE.search(intent)
    if not scope_match:
        return None
    when = step.instruction or ""
    then = step.done_when or ""
    when_then = f"{when}\n{then}"
    if _RETAINS_SCOPE.search(when_then):
        return None
    if not _EXTREMUM_WORDS.search(when_then):
        return None
    if not (_PRODUCE_VERB.search(when) or _mentions(then)):
        return None
    scope_phrase = scope_match.group(0)
    return LintFinding(
        step.id, "warn", "plan_narrowing",
        f"Step {step.id}: Intent promises {scope_phrase}, but When and Then "
        f"narrow the deliverable to a single item — plan narrowing drops "
        f"the remaining items from the deliverable.")


def _step_narrows_task_scope(task: str, step) -> LintFinding | None:
    task_scope = _EXHAUSTIVE_SCOPE.search(task or "")
    if not task_scope:
        return None
    when = step.instruction or ""
    then = step.done_when or ""
    intent = getattr(step, "intent", "") or ""
    all_step_text = f"{intent}\n{when}\n{then}"
    if _RETAINS_SCOPE.search(all_step_text):
        return None
    if not _EXTREMUM_WORDS.search(f"{when}\n{then}"):
        return None
    if not (_PRODUCE_VERB.search(when) or _mentions(then)):
        return None
    scope_phrase = task_scope.group(0)
    return LintFinding(
        step.id, "warn", "plan_narrowing",
        f"Step {step.id}: the task and earlier read steps require "
        f"{scope_phrase}, but When and Then narrow the deliverable to "
        f"a single item — plan narrowing drops the remaining items from "
        f"the deliverable.")


def _check_step_narrowing(task: str, step, earlier_gathers: bool) -> LintFinding | None:
    intent_finding = _step_narrows_intent(step)
    if intent_finding is not None:
        return intent_finding
    if not earlier_gathers:
        return None
    return _step_narrows_task_scope(task, step)


def _plan_narrowing_warnings(task: str, steps: list) -> list[LintFinding]:
    findings: list[LintFinding] = []
    earlier_gathers = False
    for step in steps:
        finding = _check_step_narrowing(task, step, earlier_gathers)
        if finding is not None:
            findings.append(finding)
        if _gathers_sources(step):
            earlier_gathers = True
    return findings


def lint_plan(task: str, steps: list,
              workspace_files=None) -> list[LintFinding]:
    """Lint a proposed plan. `steps` are PlanStep (id, instruction, done_when).

    `workspace_files` optionally gives lint the workspace root file
    set: an iterable of root file names, or a workspace directory
    path. Without it, the unaccounted_file check cannot run and lint
    stays workspace-blind, exactly as before."""
    workspace_set = _workspace_file_set(workspace_files)
    findings: list[LintFinding] = []
    known: set[str] = set(_mentions(task))  # files the task itself names
    whens: list[str] = [task or ""]
    listing_ids: list[int] = []  # earlier steps whose When lists files
    generic_listing = False  # a step generically lists the workspace
    indexes_any = False  # a step's Then uses an indexes clause
    output_files: set[str] = set()  # files the plan names as deliverables
    for idx, s in enumerate(steps):
        known |= _mentions(s.instruction)
        known |= _move_destinations(s.instruction)
        output_files |= _move_destinations(s.instruction)
        if _WRITE_VERB.search(s.instruction or ""):
            # Files a writing step mentions are candidate outputs,
            # except the workspace's own source files: reading every
            # source into a write step does not make them deliverables.
            mentioned = _mentions(s.instruction)
            if workspace_set is not None:
                mentioned -= workspace_set
            output_files |= mentioned
        known |= _mentions(s.given)
        whens.append(s.instruction or "")
        if _GENERIC_LISTING.search(s.instruction or "") \
                or _GENERIC_LISTING.search(s.done_when or ""):
            generic_listing = True
        thens = [text.strip() for text in (s.done_when or "").split("\n")
                 if text.strip()]
        per_item_counts: dict[str, int] = {}
        completeness_targets: set[str] = set()
        for clause in thens:
            parsed = _verify.parse_then(clause)
            if parsed is None:
                per_item_target = _per_item_target(clause)
                if per_item_target:
                    per_item_counts[per_item_target] = \
                        per_item_counts.get(per_item_target, 0) + 1
                if _CHECKY.search(clause):
                    findings.append(LintFinding(
                        s.id, "warn", "unparseable_check",
                        f"Step {s.id}: Then reads like a check but matches no "
                        f"verifier — it will be taken on trust: {clause[:80]}"))
                subject = _verify.then_subject_file(clause)
                if subject and not _verify.absence_intent(clause) \
                        and not _verify.preservation_intent(clause):
                    # The clause names a deliverable target even
                    # though no verifier parses it: count it as one,
                    # and give it the dangling check every parsed
                    # target gets (issue #48: a prose contains Then
                    # named urgent-gear.txt only in the Then, and
                    # lint stayed silent while the same plan's
                    # parsed preserves Then drew the ERROR). Absence
                    # and preservation subjects are not deliverables:
                    # one names a file meant to be gone, the other a
                    # file meant to be left as it was, and counting
                    # either as the plan's output would silence the
                    # deliverable_clarity warning.
                    output_files.add(subject)
                    if subject not in known:
                        findings.append(LintFinding(
                            s.id, "error", "dangling_file",
                            f"Step {s.id}: Then refers to '{subject}', "
                            f"which no step creates and the task "
                            f"doesn't mention. The file is named only "
                            f"in this Then; name it in the step's "
                            f"When as the file the step writes, so "
                            f"the executing step knows where to "
                            f"write."))
                continue
            verb, path, value = parsed
            if verb in ("indexes", "accounts_for") and path:
                # A machine-checked completeness clause for this
                # target suppresses the per-item aggregate error.
                completeness_targets.add(path)
            if verb == "indexes" and path:
                # The indexes clause is the machine-checked
                # completeness form (the harness builds the target
                # itself, one entry per source file): it accounts
                # for the listing.
                indexes_any = True
            if verb == "accounts_for" and path:
                # The accounts_for clause is the strict listing-only
                # completeness form: it accounts for the listing in
                # the same bookkeeping as indexes (its step writes
                # the target itself, from names alone).
                indexes_any = True
            if path:
                # A file a Then checks is a named deliverable target,
                # whatever the verifier: exists, contains, indexes.
                output_files.add(path)
            if path and path not in known:
                findings.append(LintFinding(
                    s.id, "error", "dangling_file",
                    f"Step {s.id}: Then refers to '{path}', which no step "
                    f"creates and the task doesn't mention."))
            if value:
                asserted = value.strip()
                if asserted and not any(asserted in w for w in whens):
                    findings.append(LintFinding(
                        s.id, "warn", "value_from_nowhere",
                        f"Step {s.id}: Then asserts exact value "
                        f"'{asserted[:60]}', which appears nowhere in "
                        f"the task or prior steps — computed or "
                        f"invented?"))
        if listing_ids:
            aggregate_finding = _per_item_finding(
                s.id, listing_ids[-1], per_item_counts,
                completeness_targets)
            if aggregate_finding is not None:
                findings.append(aggregate_finding)
        if _LISTING.search(s.instruction or ""):
            listing_ids.append(s.id)
    drift = _intent_drift(task, steps)
    if drift is not None:
        findings.append(drift)
    findings.extend(_attested_compile_warnings(steps))
    findings.extend(_plan_narrowing_warnings(task, steps))
    findings.extend(_duplicate_deliverable_warnings(steps))
    findings.extend(_workspace_warnings(
        task, steps, workspace_set, generic_listing, indexes_any,
        output_files))
    return findings
