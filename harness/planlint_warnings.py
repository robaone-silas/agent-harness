"""Advisory plan-level lint warnings and aggregate findings."""
from __future__ import annotations

import re

from . import verify as _verify
from .planlint_fields import _is_filenames_only_task, _preserves_fields_for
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
    _lists_sources,
    _mentions,
    _plan_text,
    _reads_named_sources,
    _then_clauses,
    _then_targets,
)


def _listing_clause_to_copy(
    target: str,
    listing_id: int,
    task: str = "",
    step=None,
) -> str:
    if _is_filenames_only_task(task, step):
        return f'"{target}" accounts for the files from step {listing_id}'
    return f'"{target}" indexes the files from step {listing_id}'


def _build_per_item_finding(
    step_id: int,
    listing_id: int,
    target: str,
    count: int,
    task: str = "",
    step=None,
) -> LintFinding:
    exact_clause = _listing_clause_to_copy(target, listing_id, task, step)
    detail = (
        f"Step {step_id}: {count} Then clauses check "
        f'"{target}" one file at a time, but none of them '
        f"matches a verifier, so completeness would be taken "
        f"on trust. Fix only this step: replace those per-item "
        f"clauses with exactly this clause: "
        f"Then {exact_clause}. Keep every other step and clause "
        f"exactly as written."
    )
    return LintFinding(step_id, "error", "per_item_instead_of_indexes", detail)


def _per_item_finding(
    step_id: int,
    listing_id: int,
    per_item_counts: dict,
    completeness_targets: set,
    task: str = "",
    step=None,
):
    """The issue #5 aggregate near miss, as a retryable ERROR."""
    for target, count in per_item_counts.items():
        if count >= 2 and target not in completeness_targets:
            return _build_per_item_finding(step_id, listing_id, target, count, task, step)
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


def _step_attested_deliverables(
    step,
    source_step_id: int | None,
    checked_targets: set[str],
) -> set[str]:
    when = step.instruction or ""
    if source_step_id is None or not _PRODUCE_VERB.search(when):
        return set()
    clauses = _then_clauses(step)
    if not clauses or not all(_verify.parse_then(clause) is None for clause in clauses):
        return set()
    return _attested_deliverables(step, checked_targets)


def _attested_compile_candidates(steps: list) -> list[tuple[object, int, set[str]]]:
    checked_targets = _content_checked_targets(steps)
    candidates: list[tuple[object, int, set[str]]] = []
    source_step_id: int | None = None
    for step in steps:
        deliverables = _step_attested_deliverables(step, source_step_id, checked_targets)
        if deliverables and source_step_id is not None:
            candidates.append((step, source_step_id, deliverables))
        if _gathers_sources(step):
            source_step_id = step.id
    return candidates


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


def _attested_compile_warnings(steps: list) -> list[LintFinding]:
    """The read-then-compile trust warning (issue #37)."""
    return [
        _attested_compile_finding(step.id, sorted(deliverables)[0])
        for step, _source_step_id, deliverables in _attested_compile_candidates(steps)
    ]


def _gather_shape_before(
    steps: list,
    compile_step_id: int,
) -> tuple[list[int], int | None]:
    """How the steps before the compile step gathered their sources.

    Returns every named-read step ID in order and the most recent
    listing step ID before the compile step. The shape picks the one
    exact clause the feedback tells the model to copy: named-record
    reads carry labeled fields, so preserves; a bare listing carries
    filenames, so indexes."""
    named_read_step_ids: list[int] = []
    listing_step_id: int | None = None
    for step in steps:
        if step.id >= compile_step_id:
            break
        if _reads_named_sources(step):
            named_read_step_ids.append(step.id)
        if _lists_sources(step):
            listing_step_id = step.id
    return named_read_step_ids, listing_step_id


def _is_contiguous_range(step_ids: list[int]) -> bool:
    return len(step_ids) >= 3 and step_ids == list(range(step_ids[0], step_ids[-1] + 1))


def _format_step_references(step_ids: list[int]) -> str:
    if len(step_ids) == 1:
        return f"step {step_ids[0]}"
    if len(step_ids) == 2:
        return f"steps {step_ids[0]} and {step_ids[1]}"
    if _is_contiguous_range(step_ids):
        return f"steps {step_ids[0]} through {step_ids[-1]}"
    leading = ", ".join(str(step_id) for step_id in step_ids[:-1])
    return f"steps {leading}, and {step_ids[-1]}"


def _exact_clause_to_copy(
    target: str,
    gather_shape: tuple[list[int], int | None],
    task: str = "",
    compile_step=None,
    read_steps: list | None = None,
) -> str:
    named_read_step_ids, listing_step_id = gather_shape
    if listing_step_id is not None and _is_filenames_only_task(task, compile_step):
        return _listing_clause_to_copy(target, listing_step_id, task, compile_step)
    if named_read_step_ids:
        source_steps = _format_step_references(named_read_step_ids)
        fields = _preserves_fields_for(task, compile_step, read_steps or [])
        return f'"{target}" preserves {fields} from {source_steps}'
    if listing_step_id is None:
        raise ValueError(
            f'Compile target "{target}" requires a prior gathering step'
        )
    return _listing_clause_to_copy(target, listing_step_id, task, compile_step)


def _unverified_deliverable_finding(
    step_id: int,
    target: str,
    exact_clause: str,
) -> LintFinding:
    detail = (
        f'Step {step_id}: this step produces "{target}" from what '
        f"earlier steps gathered, but every Then clause guarding it "
        f"is on trust, so no machine check verifies what the "
        f"deliverable keeps. Fix only this step: replace the Then "
        f'clause(s) for "{target}" with exactly this clause: '
        f"Then {exact_clause}. Keep every other step and clause "
        f"exactly as written."
    )
    return LintFinding(step_id, "error", "unverified_deliverable", detail)


def _unverified_deliverable_warnings(
    steps: list,
    per_item_fired: set[tuple[int, str]],
    task: str = "",
) -> list[LintFinding]:
    """The unverifiable-deliverable blocking error (verifiable plans).

    Same shape as the attested-compile warning, promoted to ERROR:
    a step that produces a deliverable from what earlier steps
    gathered, with every Then clause on trust. The per-item error
    already names the flaw when it fires for the same step and
    target, so those pairs are suppressed here and one flaw gets
    one finding."""
    findings: list[LintFinding] = []
    step_by_id = {step.id: step for step in steps}
    for step, _source_step_id, deliverables in _attested_compile_candidates(steps):
        if any((step.id, deliverable) in per_item_fired for deliverable in deliverables):
            continue
        target = sorted(deliverables)[0]
        gather_shape = _gather_shape_before(steps, step.id)
        read_steps = [step_by_id[step_id] for step_id in gather_shape[0] if step_id in step_by_id]
        exact_clause = _exact_clause_to_copy(
            target, gather_shape, task=task, compile_step=step, read_steps=read_steps)
        findings.append(
            _unverified_deliverable_finding(step.id, target, exact_clause))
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
