"""Advisory plan-level lint warnings and aggregate findings."""
from __future__ import annotations

import re

from .exhaustive_task import task_asks_for_exhaustive_account
from .planlint_compile import (  # noqa: F401
    _attested_compile_warnings,
    _exact_clause_to_copy,
    _gather_shape_before,
    _unverified_deliverable_warnings,
)
from .planlint_fields import _listing_clause_to_copy
from .planlint_text import (
    LintFinding,
    _ANSWER_ONLY,
    _DELIVERABLE_TASK,
    _EXHAUSTIVE_SCOPE,
    _EXTREMUM_WORDS,
    _PRODUCE_VERB,
    _RETAINS_SCOPE,
    _SPEC_STEMS,
    _gathers_sources,
    _mentions,
    _plan_text,
    _then_targets,
)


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
        f"Step {step_id}: {count} per-item entry checks name files "
        f'for "{target}" one at a time, but none of them '
        f"matches a verifier, so completeness would be taken "
        f"on trust. Fix only this step: replace those per-item "
        f"checks with exactly this clause: "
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
    if not task_asks_for_exhaustive_account(task):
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
