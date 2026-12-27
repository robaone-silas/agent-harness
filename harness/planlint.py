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
                     containment segments against the same target
                     and no indexes or accounts_for clause for that
                     target (field, issue #5: Priya's
                     `"audit-index.md" contains an entry for "<file>"`
                     times six; field, issue #76: the same shape in
                     the planner's `"docs-index.md" has one entry
                     for <file>` phrasing, verb "has", filename
                     unquoted; field, issue #89: the segments joined
                     into one Then clause, or every file packed into
                     one segment's list, count the same as separate
                     clauses). Completeness expressed that way
                     matches no verifier and rests entirely on trust.
                     The feedback names the one-clause forms and when
                     each applies: accounts_for for filenames alone,
                     indexes for generic filename and description
                     entries, and a prose Then stating the entry
                     contract when entries must carry specific content.
  unaccounted_file   (WARN, workspace-aware): under exhaustive cues
                     (a list, inventory, index, or catalogue task,
                     all/every/each of the files, or a quantifier over
                     a domain noun such as "the year for each
                     appliance", issue #96), a workspace root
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
  unverified_deliverable (ERROR): the same shape as
                     attested_compile, promoted to a blocking error:
                     a step produces a deliverable from what earlier
                     steps gathered and every Then clause guarding it
                     is on trust, so no machine check verifies what
                     the deliverable keeps (field, verifiable plans:
                     Maya's docs-index plan with a single aggregate
                     count clause, and Priya's audit-index plan the
                     same way, both rejected by the daily runner's
                     review while the harness accepted them). The
                     error triggers one planner retry with feedback
                     naming the clause form to use, and a plan that
                     still carries it on the second attempt is
                     rejected outright. Suppressed when the
                     per-item error already names the same step and
                     target, so one flaw gets one finding, and skipped
                     when the step derives a filtered/computed result
                     or neither the task nor any Intent names fields
                     to preserve (attested_compile still warns).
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

from dataclasses import dataclass, field

from . import verify as _verify
from .planlint_text import (  # noqa: F401
    LintFinding,
    _ANSWER_ONLY,
    _BARE_PATH,
    _CHECKY,
    _CONTENT_CHECKS,
    _DELIVERABLE_TASK,
    _EXHAUSTIVE_SCOPE,
    _EXTREMUM_WORDS,
    _GENERIC_LISTING,
    _ITEM_FILE,
    _LISTING,
    _MOVE_CMD,
    _PER_ITEM_CONTAINS,
    _PER_ITEM_HAS_ENTRY,
    _PRODUCE_VERB,
    _QUOTED,
    _READ_VERB,
    _RETAINS_SCOPE,
    _SPEC_STEMS,
    _STEP_REF,
    _TARGET_FILE,
    _WRITE_VERB,
    _gathers_sources,
    _is_deliverable_clause,
    _mentions,
    _move_destinations,
    _per_item_segment_count,
    _per_item_target,
    _plan_text,
    _then_clauses,
    _then_targets,
    _workspace_file_set,
)
from .planlint_warnings import (  # noqa: F401
    _attested_compile_warnings,
    _check_step_narrowing,
    _deliverable_clarity_warning,
    _duplicate_deliverable_warnings,
    _intent_drift,
    _per_item_finding,
    _plan_narrowing_warnings,
    _step_narrows_intent,
    _step_narrows_task_scope,
    _unaccounted_file_warnings,
    _unverified_deliverable_warnings,
    _workspace_warnings,
)


@dataclass
class _LintState:
    workspace_set: set[str] | None
    known: set[str]
    whens: list[str]
    task: str = ""
    findings: list[LintFinding] = field(default_factory=list)
    listing_ids: list[int] = field(default_factory=list)
    generic_listing: bool = False
    indexes_any: bool = False
    output_files: set[str] = field(default_factory=set)
    per_item_fired: set[tuple[int, str]] = field(default_factory=set)


def _record_step_inputs(step, state: _LintState) -> None:
    instruction = step.instruction or ""
    destinations = _move_destinations(instruction)
    state.known |= _mentions(instruction)
    state.known |= destinations
    state.output_files |= destinations
    if _WRITE_VERB.search(instruction):
        mentioned = _mentions(instruction)
        if state.workspace_set is not None:
            mentioned -= state.workspace_set
        state.output_files |= mentioned
    state.known |= _mentions(step.given)
    state.whens.append(instruction)
    if _GENERIC_LISTING.search(instruction) or _GENERIC_LISTING.search(step.done_when or ""):
        state.generic_listing = True


def _lint_unparsed_clause(
    step_id: int,
    clause: str,
    state: _LintState,
    per_item_counts: dict[str, int],
) -> None:
    target_and_segment_count = _per_item_segment_count(clause)
    if target_and_segment_count is not None:
        target, segment_count = target_and_segment_count
        per_item_counts[target] = per_item_counts.get(target, 0) + segment_count
    if _CHECKY.search(clause):
        detail = f"Step {step_id}: Then reads like a check but matches no verifier — it will be taken on trust: {clause[:80]}"
        state.findings.append(LintFinding(step_id, "warn", "unparseable_check", detail))
    subject = _verify.then_subject_file(clause)
    if not subject or not _is_deliverable_clause(clause):
        return
    state.output_files.add(subject)
    if subject not in state.known:
        detail = (
            f"Step {step_id}: Then refers to '{subject}', which no step creates and the task "
            f"doesn't mention. The file is named only in this Then; name it in the step's "
            f"When as the file the step writes, so the executing step knows where to write."
        )
        state.findings.append(LintFinding(step_id, "error", "dangling_file", detail))


def _lint_parsed_clause(
    step_id: int,
    parsed: tuple[str, str | None, str | None],
    state: _LintState,
    completeness_targets: set[str],
) -> None:
    verb, path, value = parsed
    if verb in _verify.COMPLETENESS_VERIFIERS and path:
        completeness_targets.add(path)
        state.indexes_any = True
    if path:
        state.output_files.add(path)
    if path and path not in state.known:
        detail = f"Step {step_id}: Then refers to '{path}', which no step creates and the task doesn't mention."
        state.findings.append(LintFinding(step_id, "error", "dangling_file", detail))
    asserted = value.strip() if value else ""
    if asserted and not any(asserted in when for when in state.whens):
        detail = (
            f"Step {step_id}: Then asserts exact value '{asserted[:60]}', which appears nowhere in "
            f"the task or prior steps — computed or invented?"
        )
        state.findings.append(LintFinding(step_id, "warn", "value_from_nowhere", detail))


def _record_per_item_findings(
    step,
    state: _LintState,
    per_item_counts: dict[str, int],
    completeness_targets: set[str],
) -> None:
    if not state.listing_ids:
        return
    aggregate = _per_item_finding(
        step.id,
        state.listing_ids[-1],
        per_item_counts,
        completeness_targets,
        task=state.task,
        step=step,
    )
    if aggregate is not None:
        state.findings.append(aggregate)
    for target, count in per_item_counts.items():
        if count >= 2 and target not in completeness_targets:
            state.per_item_fired.add((step.id, target))


def _lint_step(step, state: _LintState) -> None:
    _record_step_inputs(step, state)
    per_item_counts: dict[str, int] = {}
    completeness_targets: set[str] = set()
    for clause in _then_clauses(step):
        parsed = _verify.parse_then(clause)
        if parsed is None:
            _lint_unparsed_clause(step.id, clause, state, per_item_counts)
        else:
            _lint_parsed_clause(step.id, parsed, state, completeness_targets)
    _record_per_item_findings(step, state, per_item_counts, completeness_targets)
    if _LISTING.search(step.instruction or ""):
        state.listing_ids.append(step.id)


def lint_plan(task: str, steps: list, workspace_files=None) -> list[LintFinding]:
    """Lint a proposed plan. `steps` are PlanStep (id, instruction, done_when)."""
    state = _LintState(
        workspace_set=_workspace_file_set(workspace_files),
        known=set(_mentions(task)),
        whens=[task or ""],
        task=task or "",
    )
    for step in steps:
        _lint_step(step, state)
    drift = _intent_drift(task, steps)
    if drift is not None:
        state.findings.append(drift)
    state.findings.extend(_attested_compile_warnings(steps))
    state.findings.extend(_unverified_deliverable_warnings(steps, state.per_item_fired, task=state.task))
    state.findings.extend(_plan_narrowing_warnings(task, steps))
    state.findings.extend(_duplicate_deliverable_warnings(steps))
    state.findings.extend(_workspace_warnings(
        task, steps, state.workspace_set, state.generic_listing, state.indexes_any, state.output_files
    ))
    return state.findings
