"""Compile-step deliverable lint checks (attested_compile and unverified_deliverable)."""
from __future__ import annotations

import re

from . import verify as _verify
from .planlint_fields import (
    _is_filenames_only_task,
    _listing_clause_to_copy,
    _preserves_fields_for,
)
from .planlint_text import (
    LintFinding,
    _CONTENT_CHECKS,
    _PRODUCE_VERB,
    _gathers_sources,
    _is_deliverable_clause,
    _lists_sources,
    _mentions,
    _reads_named_sources,
    _then_clauses,
    _then_targets,
)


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


_DERIVES_RESULT = re.compile(
    r"\b(?:compar(?:e|es|ed|ing)|calculat(?:e|es|ed|ing|ion)|"
    r"comput(?:e|es|ed|ing|ation)|determin(?:e|es|ed|ing)|"
    r"reconcil(?:e|es|ed|ing)|subtract(?:s|ed|ing)?|"
    r"total(?:s|ed|ing)?|sum|sums|summing|shortfall)\b",
    re.IGNORECASE,
)
_DERIVES_INTENT = re.compile(
    r"\b(?:compar(?:e|es|ed|ing)|calculat(?:e|es|ed|ing|ion)|"
    r"comput(?:e|es|ed|ing|ation)|reconcil(?:e|es|ed|ing)|"
    r"subtract(?:s|ed|ing)?|sum|sums|summing|shortfall)\b",
    re.IGNORECASE,
)


def _derives_a_result(compile_step) -> bool:
    """A step that computes its deliverable from the sources (compare,
    calculate, determine) keeps only what the computation selects, so
    "every source value survives" is the wrong check for it."""
    instruction = getattr(compile_step, "instruction", "") or ""
    intent = getattr(compile_step, "intent", "") or ""
    return bool(_DERIVES_RESULT.search(instruction) or _DERIVES_INTENT.search(intent))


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
) -> str | None:
    """The one machine-checkable clause to copy, or None when a step
    building on named reads has no honest preserves clause: it derives
    its result (Marcus parts order, 2026-12-21: an order list keeps
    only what stock cannot cover), or neither the task nor any Intent
    names the fields to keep. Inventing one would check the wrong
    thing."""
    named_read_step_ids, listing_step_id = gather_shape
    if listing_step_id is not None and _is_filenames_only_task(task, compile_step):
        return _listing_clause_to_copy(target, listing_step_id, task, compile_step)
    if named_read_step_ids:
        if _derives_a_result(compile_step):
            return None
        fields = _preserves_fields_for(task, compile_step, read_steps or [])
        if fields is None:
            return None
        source_steps = _format_step_references(named_read_step_ids)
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
        if exact_clause is None:
            continue
        findings.append(
            _unverified_deliverable_finding(step.id, target, exact_clause))
    return findings
