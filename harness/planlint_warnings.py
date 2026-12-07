"""Advisory plan-level lint warnings and aggregate findings."""
from __future__ import annotations

import re

from . import verify as _verify
from .planlint_text import (
    LintFinding,
    _ANSWER_ONLY,
    _CONTENT_CHECKS,
    _DELIVERABLE_TASK,
    _EXHAUSTIVE_SCOPE,
    _EXHAUSTIVE_TASK,
    _EXTREMUM_WORDS,
    _PRODUCE_VERB,
    _RETAINS_SCOPE,
    _SPEC_STEMS,
    _gathers_sources,
    _is_deliverable_clause,
    _mentions,
    _plan_text,
    _then_clauses,
    _then_targets,
)


def _build_per_item_finding(
    step_id: int,
    listing_id: int,
    target: str,
    count: int,
) -> LintFinding:
    detail = (
        f"Step {step_id}: {count} Then clauses check "
        f'"{target}" one file at a time, but none of them '
        f"matches a verifier, so completeness would be taken "
        f"on trust. Replace those per-item clauses with one "
        f"clause that answers for the whole listing: "
        f'"{target}" accounts for the files from step '
        f"{listing_id} if the step works from the filenames "
        f'alone; "{target}" indexes the files from step '
        f"{listing_id} if the entries are generic filename "
        f"and description entries; or, if each entry must "
        f"carry specific content from the files (a title, a "
        f"summary of its argument, a measured value), one "
        f"prose Then stating that contract for every file "
        f"from step {listing_id}."
    )
    return LintFinding(step_id, "error", "per_item_instead_of_indexes", detail)


def _per_item_finding(
    step_id: int,
    listing_id: int,
    per_item_counts: dict,
    completeness_targets: set,
):
    """The issue #5 aggregate near miss, as a retryable ERROR."""
    for target, count in per_item_counts.items():
        if count >= 2 and target not in completeness_targets:
            return _build_per_item_finding(step_id, listing_id, target, count)
    return None


def _intent_drift(task: str, steps: list) -> LintFinding | None:
    if not steps:
        return None
    task_lower = (task or "").lower()
    plan_lower = _plan_text("", steps).lower()
    missing: list[str] = []
    for stem in _SPEC_STEMS:
        if stem in task_lower and stem not in plan_lower:
            match = re.search(r"[\w-]*" + re.escape(stem) + r"[\w-]*", task_lower)
            missing.append(match.group(0) if match else stem)
    if not missing:
        return None
    detail = (
        f"Plan: the task asks for {', '.join(missing)}, but no step's "
        f"Intent, When, or Then mentions it — the task's intent may "
        f"have been lost in decomposition."
    )
    return LintFinding(steps[-1].id, "warn", "intent_drift", detail)


def _step_content_checked_targets(step) -> set[str]:
    targets: set[str] = set()
    for clause in _then_clauses(step):
        parsed = _verify.parse_then(clause)
        if parsed and parsed[0] in _CONTENT_CHECKS and parsed[1]:
            targets.add(parsed[1])
    return targets


def _content_checked_targets(steps: list) -> set[str]:
    checked_targets: set[str] = set()
    for step in steps:
        checked_targets |= _step_content_checked_targets(step)
    return checked_targets


def _done_when_mentions(step) -> set[str]:
    mentions: set[str] = set()
    for clause in _then_clauses(step):
        if _is_deliverable_clause(clause):
            mentions |= _mentions(clause)
    return mentions


def _attested_deliverables(step, checked_targets: set[str]) -> set[str]:
    candidates = (
        _then_targets(step)
        or _done_when_mentions(step)
        or _mentions(step.instruction or "")
    )
    return {candidate for candidate in candidates if candidate not in checked_targets}


def _attested_compile_finding(step_id: int, target: str) -> LintFinding:
    detail = (
        f'Step {step_id}: this step compiles "{target}" '
        f"from what earlier steps read, but every Then "
        f"clause guarding it is on trust, so nothing "
        f"checks that the compiled file keeps what those "
        f"steps gathered (the details and fields in the "
        f"source records). The completeness of "
        f'"{target}" rests entirely on the model\'s '
        f"word; approve knowing that, or ask for a "
        f"machine-checkable clause where the content is "
        f"known ahead of time."
    )
    return LintFinding(step_id, "warn", "attested_compile", detail)


def _maybe_attested_compile_finding(
    step,
    gathered_sources: bool,
    checked_targets: set[str],
) -> LintFinding | None:
    when = step.instruction or ""
    if not (gathered_sources and _PRODUCE_VERB.search(when)):
        return None
    clauses = _then_clauses(step)
    if not clauses or not all(_verify.parse_then(clause) is None for clause in clauses):
        return None
    deliverables = _attested_deliverables(step, checked_targets)
    if not deliverables:
        return None
    return _attested_compile_finding(step.id, sorted(deliverables)[0])


def _attested_compile_warnings(steps: list) -> list[LintFinding]:
    """The read-then-compile trust warning (issue #37)."""
    checked_targets = _content_checked_targets(steps)
    findings: list[LintFinding] = []
    gathered_sources = False
    for step in steps:
        finding = _maybe_attested_compile_finding(step, gathered_sources, checked_targets)
        if finding is not None:
            findings.append(finding)
        if _gathers_sources(step):
            gathered_sources = True
    return findings


def _unverified_deliverable_finding(step_id: int, target: str) -> LintFinding:
    detail = (
        f'Step {step_id}: this step produces "{target}" from what '
        f"earlier steps gathered, but every Then clause guarding it "
        f"is on trust, so no machine check verifies what the "
        f'deliverable keeps. Give the step a checkable clause: '
        f'"{target}" accounts for the files from the earlier steps '
        f"if the step works from the filenames alone; "
        f'"{target}" indexes the files from the earlier steps if the '
        f"entries are generic filename and description entries; a "
        f"contains_exactly clause when the task names an exact value "
        f"the deliverable must keep; or a preserves clause when "
        f"fields must carry over from named source files."
    )
    return LintFinding(step_id, "error", "unverified_deliverable", detail)


def _maybe_unverified_deliverable_finding(
    step,
    gathered_sources: bool,
    checked_targets: set[str],
    per_item_fired: set[tuple[int, str]],
) -> LintFinding | None:
    when = step.instruction or ""
    if not (gathered_sources and _PRODUCE_VERB.search(when)):
        return None
    clauses = _then_clauses(step)
    if not clauses or not all(_verify.parse_then(clause) is None for clause in clauses):
        return None
    deliverables = _attested_deliverables(step, checked_targets)
    if not deliverables:
        return None
    target = sorted(deliverables)[0]
    if (step.id, target) in per_item_fired:
        return None
    return _unverified_deliverable_finding(step.id, target)


def _unverified_deliverable_warnings(
    steps: list,
    per_item_fired: set[tuple[int, str]],
) -> list[LintFinding]:
    """The unverifiable-deliverable blocking error (verifiable plans).

    Same shape as the attested-compile warning, promoted to ERROR:
    a step that produces a deliverable from what earlier steps
    gathered, with every Then clause on trust. The per-item error
    already names the flaw when it fires for the same step and
    target, so those pairs are suppressed here and one flaw gets
    one finding."""
    checked_targets = _content_checked_targets(steps)
    findings: list[LintFinding] = []
    gathered_sources = False
    for step in steps:
        finding = _maybe_unverified_deliverable_finding(
            step, gathered_sources, checked_targets, per_item_fired)
        if finding is not None:
            findings.append(finding)
        if _gathers_sources(step):
            gathered_sources = True
    return findings


def _duplicate_deliverable_finding(step_id: int, target: str, first_step: int) -> LintFinding:
    detail = (
        f'Step {step_id}: this step produces "{target}", '
        f"which step {first_step} already produced. A "
        f"later step that only copies the earlier step's "
        f"output is likely to copy it back through the "
        f"step record, which can overwrite a correct "
        f"deliverable with record text, so check that "
        f"this step adds work step {first_step} does not "
        f"already claim, or fold it into step "
        f"{first_step}."
    )
    return LintFinding(step_id, "warn", "duplicate_deliverable", detail)


def _record_step_deliverables(step, produced_by: dict[str, int], findings: list[LintFinding]) -> None:
    if not _PRODUCE_VERB.search(step.instruction or ""):
        return
    for target in sorted(_then_targets(step)):
        first_step = produced_by.get(target)
        if first_step is None:
            produced_by[target] = step.id
            continue
        findings.append(_duplicate_deliverable_finding(step.id, target, first_step))


def _duplicate_deliverable_warnings(steps: list) -> list[LintFinding]:
    """The duplicate-deliverable warning (issue #49)."""
    produced_by: dict[str, int] = {}
    findings: list[LintFinding] = []
    for step in steps:
        _record_step_deliverables(step, produced_by, findings)
    return findings


def _unaccounted_file_warnings(
    task: str,
    steps: list,
    workspace_set,
    generic_listing: bool,
    indexes_any: bool,
) -> list[LintFinding]:
    if not workspace_set or generic_listing or indexes_any:
        return []
    if not _EXHAUSTIVE_TASK.search(task or ""):
        return []
    last_id = steps[-1].id
    corpus = _plan_text(task, steps)
    findings: list[LintFinding] = []
    for name in sorted(workspace_set):
        if name not in corpus:
            detail = (
                f"Plan: the workspace file '{name}' is mentioned "
                f"nowhere in the task or the plan, and the plan "
                f"neither lists the workspace nor uses an indexes "
                f"clause. Under this task every root file is "
                f"potentially in scope, so '{name}' is "
                f"unaccounted for: include it, or exclude it "
                f"explicitly."
            )
            findings.append(LintFinding(last_id, "warn", "unaccounted_file", detail))
    return findings


def _deliverable_clarity_warning(
    task: str,
    steps: list,
    output_files: set,
) -> LintFinding | None:
    cue = _DELIVERABLE_TASK.search(task or "")
    if not cue or output_files or _ANSWER_ONLY.search(_plan_text(task, steps)):
        return None
    detail = (
        f"Plan: the task asks for a {cue.group(0).lower()}, but "
        f"no step names an output file and the plan does not "
        f"declare an answer-only result. Name the deliverable "
        f"file the user should open, or state explicitly that "
        f"the result is answer-only."
    )
    return LintFinding(steps[-1].id, "warn", "deliverable_clarity", detail)


def _workspace_warnings(
    task: str,
    steps: list,
    workspace_set,
    generic_listing: bool,
    indexes_any: bool,
    output_files: set,
) -> list[LintFinding]:
    """The two workspace-aware warnings (issue #6, repair step 5)."""
    if not steps:
        return []
    findings = _unaccounted_file_warnings(
        task, steps, workspace_set, generic_listing, indexes_any
    )
    clarity = _deliverable_clarity_warning(task, steps, output_files)
    if clarity is not None:
        findings.append(clarity)
    return findings


def _step_narrows_intent(step) -> LintFinding | None:
    intent = getattr(step, "intent", "") or ""
    scope_match = _EXHAUSTIVE_SCOPE.search(intent)
    if not scope_match:
        return None
    when = step.instruction or ""
    then = step.done_when or ""
    when_then = f"{when}\n{then}"
    if _RETAINS_SCOPE.search(when_then) or not _EXTREMUM_WORDS.search(when_then):
        return None
    if not (_PRODUCE_VERB.search(when) or _mentions(then)):
        return None
    detail = (
        f"Step {step.id}: Intent promises {scope_match.group(0)}, but When and Then "
        f"narrow the deliverable to a single item — plan narrowing drops "
        f"the remaining items from the deliverable."
    )
    return LintFinding(step.id, "warn", "plan_narrowing", detail)


def _step_narrows_task_scope(task: str, step) -> LintFinding | None:
    task_scope = _EXHAUSTIVE_SCOPE.search(task or "")
    if not task_scope:
        return None
    when = step.instruction or ""
    then = step.done_when or ""
    intent = getattr(step, "intent", "") or ""
    if _RETAINS_SCOPE.search(f"{intent}\n{when}\n{then}"):
        return None
    if not _EXTREMUM_WORDS.search(f"{when}\n{then}"):
        return None
    if not (_PRODUCE_VERB.search(when) or _mentions(then)):
        return None
    detail = (
        f"Step {step.id}: the task and earlier read steps require "
        f"{task_scope.group(0)}, but When and Then narrow the deliverable to "
        f"a single item — plan narrowing drops the remaining items from "
        f"the deliverable."
    )
    return LintFinding(step.id, "warn", "plan_narrowing", detail)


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
