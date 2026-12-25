"""DONE-gate grounding (issue #62).

Split out of planner.py: the gate that checks a finishing step
actually read the earlier steps' stored outputs before it claims
DONE, plus the covers-coverage stage and the Then-named-outputs
bridge (issue #48). planner.py re-exports _grounding_gate and
_then_named_outputs, so existing imports keep working.
"""
from __future__ import annotations

import logging
import re as _re

from .grounding_paths import (extract_read_paths, path_matches_item,
                              read_paths_from_touched_arg)
from .plan_model import PlanStep

logger = logging.getLogger(__name__)


def _tool_call_ran(sub_step) -> bool:
    """A tool call that reached its tool and ran. A refused or failed
    call (its result starts with ERROR:) opened nothing, so it never
    counts as reading the files its arguments name."""
    if not (sub_step.tool and sub_step.args):
        return False
    return not str(getattr(sub_step, "result", "") or "").startswith("ERROR:")


def _sub_step_names_prior(sub_step, prior_output_paths: list[str]) -> bool:
    import json as _json
    if not _tool_call_ran(sub_step):
        return False
    dumped_arguments = _json.dumps(sub_step.args, default=str)
    return any(prior_output_path in dumped_arguments for prior_output_path in prior_output_paths)


def _find_prior_read_index(sub_steps, prior_output_paths: list[str]) -> int | None:
    for step_index, sub_step in enumerate(sub_steps):
        if _sub_step_names_prior(sub_step, prior_output_paths):
            return step_index
    return None


def _unreferenced_priors_feedback(step: PlanStep, prior_output_paths: list[str]) -> str:
    return (f"HARNESS: you are finishing step {step.id} without having read "
            f"the output of the earlier step(s) this plan builds on: "
            f"{', '.join(prior_output_paths)}. Those files are the record of what the "
            f"earlier steps actually produced. Read the file now with "
            f"read_file and redo this step using its real contents. If this "
            f"step genuinely does not depend on that output, answer DONE: "
            f"again and say why in one sentence. Your own step's output "
            f"file ({step.output_path}) is not one of these sources: the "
            f"harness writes it after you finish, it does not exist yet, "
            f"so do not try to read it.")


def _accumulate_covers_clause(then_clause: str, steps_by_id: dict,
                              target_names: list[str],
                              covered_items: list[str]) -> None:
    """Fold one Then clause into the covers targets/items, when it
    is a covers clause naming a known source step."""
    from . import verify as _verify
    then_clause = then_clause.strip()
    if not then_clause or _verify.match_verifier(then_clause) != "covers":
        return
    step_match = _re.search(r"step\s+(\d+)", then_clause)
    if not step_match:
        return
    source_step = steps_by_id.get(int(step_match.group(1)))
    if source_step is None:
        return
    parsed_clause = _verify.parse_then(then_clause)
    if parsed_clause and parsed_clause[1]:
        target_names.append(parsed_clause[1])
    for item in source_step.source_items or []:
        if item not in covered_items:
            covered_items.append(item)


def _collect_covers_targets_and_items(step: PlanStep, steps: list[PlanStep]) -> tuple[list[str], list[str]]:
    steps_by_id = {plan_step.id: plan_step for plan_step in steps}
    covered_items: list[str] = []
    target_names: list[str] = []
    for then_clause in (step.done_when or "").split("\n"):
        _accumulate_covers_clause(then_clause, steps_by_id, target_names, covered_items)
    return target_names, covered_items


def _find_missing_covered_items(covered_items: list[str], steps: list[PlanStep],
                                current_step: PlanStep, sub_steps) -> list[str]:
    read_paths: set[str] = set()
    for prior_step in steps:
        if prior_step.id < current_step.id:
            for touched_entry in prior_step.touched_args or set():
                read_paths.update(read_paths_from_touched_arg(touched_entry))
    for sub_step in sub_steps:
        if _tool_call_ran(sub_step):
            read_paths.update(extract_read_paths(sub_step.tool, sub_step.args))
    return [
        item for item in covered_items
        if not any(path_matches_item(read_path, item) for read_path in read_paths)
    ]


def _missing_covers_feedback(targets: list[str], missing_items: list[str]) -> str:
    claim_prefix = f'"{targets[0]}" covers' if targets else "This step covers"
    return (f"HARNESS: {claim_prefix} the files from an earlier "
            f"listing step, but these files have not been read "
            f"yet in this run: {', '.join(missing_items)}. Work about "
            f"a file must come from its actual contents, not "
            f"from its name in a list. Read each named file now "
            f"with read_file, then redo this step from what "
            f"they contain. If a named file genuinely is not a "
            f"source for this step, answer DONE: again and say "
            f"why in one sentence.")


_FILENAME_EXTENSION = _re.compile(r"\.[A-Za-z][\w-]*$")
_DOTTED_ABBREVIATION = _re.compile(r"(?:[A-Za-z]\.)+[A-Za-z]")


def _is_filename_shaped(mention: str, quoted: bool) -> bool:
    """A mention a read_file call could open: it ends in a letter-led
    extension, and a bare one has no spaces and is not a dotted
    abbreviation such as "e.g". Quoted prose ("TODO") and version
    numbers ("v1.2") fail the extension test."""
    if not _FILENAME_EXTENSION.search(mention):
        return False
    if quoted:
        return True
    return not _DOTTED_ABBREVIATION.fullmatch(mention)


def _named_read_sources(step: PlanStep) -> list[str]:
    """Files a pure read step names in its When, sorted.

    Issue 79: a step that only reads, and names the files it reads,
    makes a checkable promise even when its Then attests. A step
    that also produces a deliverable is left to its existing checks:
    its When names the deliverable beside the sources, and telling
    the two apart from the instruction alone is guesswork. Only
    filename-shaped mentions count, because each one becomes a
    pushback demanding a read: a quoted search term or an
    abbreviation would cost a small model a turn for nothing."""
    from .planlint_text import _BARE_PATH, _PRODUCE_VERB, _QUOTED, _READ_VERB
    instruction = step.instruction or ""
    if not _READ_VERB.search(instruction):
        return []
    if _PRODUCE_VERB.search(instruction):
        return []
    quoted_names = {match.group(1).strip() for match in _QUOTED.finditer(instruction)}
    bare_names = {match.group(1).rstrip(".") for match in _BARE_PATH.finditer(instruction)}
    named_files = {name for name in quoted_names if _is_filename_shaped(name, quoted=True)}
    named_files |= {name for name in bare_names if _is_filename_shaped(name, quoted=False)}
    return sorted(named_files)


_READ_EACH_FROM_STEP = _re.compile(
    r"\bread(?:s|ing)?\b[^.]*?\b(?:each|every|all)\b[^.]*?\bsteps?\s+(\d+)", _re.IGNORECASE)


def _read_each_listed_sources(step: PlanStep, steps: list[PlanStep]) -> list[str]:
    """Files a step promises to read one by one from an earlier listing
    ("I read each house paper from step 1 and write ..."). The listing
    step's recorded items are the promise. Only file-shaped items count,
    so a listed folder draws no pushback, and hidden files (the harness
    store, .env and other dotfiles) are never demanded."""
    match = _READ_EACH_FROM_STEP.search(step.instruction or "")
    if not match:
        return []
    listing_step = next((plan_step for plan_step in steps
                         if plan_step.id == int(match.group(1)) and plan_step.id < step.id), None)
    if listing_step is None:
        return []
    return [item for item in listing_step.source_items or []
            if _is_filename_shaped(item, quoted=True) and not item.startswith(".")]


def _missing_read_each_feedback(step: PlanStep, missing_sources: list[str]) -> str:
    return (f"HARNESS: step {step.id} says to read each file from the "
            f"earlier listing, but these files have not been read yet "
            f"in this run: {', '.join(missing_sources)}. What this step "
            f"writes about a file must come from its actual contents, "
            f"not from its name. Read each of them now with read_file, "
            f"then redo this step from what they contain. If a listed "
            f"file genuinely is not a source for this step, answer "
            f"DONE: again and say why in one sentence.")


def _missing_named_reads_feedback(step: PlanStep, missing_sources: list[str]) -> str:
    return (f"HARNESS: step {step.id} names files to read, but these "
            f"named files have not been read yet in this run: "
            f"{', '.join(missing_sources)}. Work downstream of this "
            f"step can only use what this step actually opened. Read "
            f"each named file now with read_file, then answer DONE: "
            f"again. If a named file genuinely is not a source for "
            f"this step, answer DONE: again and say why in one "
            f"sentence.")


def _gate_missing_coverage(step: PlanStep, steps: list[PlanStep],
                           sub_steps) -> str | None:
    """Coverage-stage pushback for one gate call, or None.

    Issue #17: when the step carries a covers clause, the listing
    step's source items are compared against the files read so far
    in the run. Issue 79: the same comparison for the files a pure
    read step names in its When, covers clause or not. An unread
    source file draws a pushback naming it. This stage ignores
    verify_now on purpose and is evaluated before the prior-output
    stages, because "read these files" is the more specific
    instruction when both apply."""
    targets, covered_items = _collect_covers_targets_and_items(step, steps)
    if covered_items:
        missing_items = _find_missing_covered_items(covered_items, steps, step, sub_steps)
        if missing_items:
            return _missing_covers_feedback(targets, missing_items)
    listed_sources = _read_each_listed_sources(step, steps)
    if listed_sources:
        missing_sources = _find_missing_covered_items(listed_sources, steps, step, sub_steps)
        if missing_sources:
            return _missing_read_each_feedback(step, missing_sources)
    named_sources = _named_read_sources(step)
    if named_sources:
        missing_sources = _find_missing_covered_items(named_sources, steps, step, sub_steps)
        if missing_sources:
            return _missing_named_reads_feedback(step, missing_sources)
    return None


def _has_work_after_prior_read(sub_steps, read_index: int, prior_output_paths: list[str]) -> bool:
    return any(_tool_call_ran(sub_step) and not _sub_step_names_prior(sub_step, prior_output_paths)
               for sub_step in sub_steps[read_index + 1:])


def _unchanged_after_read_feedback(step: PlanStep, prior_output_paths: list[str]) -> str:
    return (f"HARNESS: you read {', '.join(prior_output_paths)} but you have not changed "
            f"anything since reading it. Redo this step now using what the "
            f"file contains: write or edit the deliverable from its real "
            f"contents. If nothing genuinely needs to change, answer DONE: "
            f"again and say why in one sentence. Your own step's output "
            f"file ({step.output_path}) is written by the harness after "
            f"you finish and does not exist yet; it is not a source to "
            f"read.")


class _GroundingGate:
    """The DONE gate for one step (v0.8.1): called with the sub-run's
    steps, it returns pushback feedback, or None to accept the DONE.

    Field failure behind it: a step wrote its deliverable without ever
    reading the previous step's stored output, and produced a placeholder.
    The frame advises reading the source; the gate checks it. Any tool call
    whose arguments name a prior step's output file counts as grounded
    (read_file, an exec cat, anything). The gate fires once per sub-run;
    a second DONE is the escape hatch for genuinely independent steps.

    verify_now (the surgical fix, 2026-10-03): stage 2 used to fire blind,
    ordering a redo of a deliverable verification had never examined; in
    the field that redo briefly overwrote a good index with a worse one.
    When verify_now is supplied, stage 2 first runs the step's own Thens
    against the workspace: if they pass on content-bearing checks
    (contains, covers, and kin; a bare exists proves nothing, the
    founding stub passed it), the suspicion is answered and the gate
    stays silent. An attested or failing Then keeps the pushback
    exactly as before.

    Coverage stage (issue #17, extended by issue 79): when the step
    carries a covers clause, the listing step's source items are
    compared against the files read so far in the run: completed
    prior steps' recorded tool calls plus this sub-run's. The same
    comparison covers the files a pure read step names in its When,
    so a first step that names three files and reads one is pushed
    back even though its Then attests and no prior step exists. Step
    scope is soft, so an earlier gather step's reads count; what
    matters is that the run has actually opened every file the step
    claims to cover or names to read. An unread source file draws a
    pushback naming it. This stage ignores verify_now on purpose: a
    deliverable can mention a file it never read, and mentions are not
    evidence. It shares the gate's existing budget of two pushbacks per
    sub-run (the loop cap is unchanged) and is evaluated before the
    prior-output stages, because "read these files" is the more
    specific instruction when both apply."""

    def __init__(self, step: PlanStep, steps: list[PlanStep],
                 prior_output_paths: list[str], verify_now=None):
        self.step = step
        self.steps = steps
        self.prior_output_paths = prior_output_paths
        self.verify_now = verify_now

    def __call__(self, sub_steps) -> str | None:
        coverage_feedback = _gate_missing_coverage(self.step, self.steps, sub_steps)
        if coverage_feedback is not None:
            return coverage_feedback
        if not self.prior_output_paths:
            return None
        read_index = _find_prior_read_index(sub_steps, self.prior_output_paths)
        if read_index is None:
            return _unreferenced_priors_feedback(self.step, self.prior_output_paths)
        if _has_work_after_prior_read(sub_steps, read_index, self.prior_output_paths):
            return None
        if self._verified_now():
            return None
        return _unchanged_after_read_feedback(self.step, self.prior_output_paths)

    def _verified_now(self) -> bool:
        """Whether verify_now answers stage 2's suspicion. Issue #62:
        a raising verifier keeps the pushback feedback (the old silent
        pass did the same), but the failure is logged instead of
        swallowed silently."""
        if self.verify_now is None:
            return False
        try:
            return bool(self.verify_now())
        except Exception:
            logger.warning("verify_now raised in grounding gate; keeping pushback feedback", exc_info=True)
            return False


def _prior_output_paths(step: PlanStep, steps: list[PlanStep]) -> list[str]:
    return [prior_step.output_path for prior_step in steps
            if prior_step.id < step.id and prior_step.status == "done" and prior_step.output_path]


def _grounding_gate(step: PlanStep, steps: list[PlanStep], verify_now=None):
    """Build the DONE gate for one step (see _GroundingGate), or None
    when the step has neither completed prior steps with stored
    outputs nor named read sources of its own (issue 79: a first
    step that names its reads still gets the coverage stage)."""
    prior_output_paths = _prior_output_paths(step, steps)
    if not prior_output_paths and not _named_read_sources(step):
        return None
    return _GroundingGate(step, steps, prior_output_paths, verify_now)


def _constrained_subjects(clauses: list[str]) -> set[str]:
    """Files the step's clauses constrain rather than produce:
    absence clauses (the file is meant to be gone) and preservation
    clauses (the file is meant to be left as it was). Collected
    across the whole step first, so an existence clause naming the
    same file cannot resurrect it as a write target."""
    from . import verify as _verify
    def is_constraint(clause: str) -> bool:
        return _verify.absence_intent(clause) or _verify.preservation_intent(clause)

    subject_files = {_verify.then_subject_file(clause) for clause in clauses if is_constraint(clause)}
    return {subject_file for subject_file in subject_files if subject_file}


def _then_deliverable_outputs(step: PlanStep) -> list[str]:
    """All non-constrained deliverable files named as subjects in a step's Thens."""
    from . import verify as _verify
    clauses = [clause.strip() for clause in (step.done_when or "").split("\n") if clause.strip()]
    constrained_subjects = _constrained_subjects(clauses)
    outputs: list[str] = []
    for clause in clauses:
        subject_file = _verify.then_subject_file(clause)
        if not subject_file or subject_file in constrained_subjects or subject_file in outputs:
            continue
        outputs.append(subject_file)
    return outputs


def _then_named_outputs(step: PlanStep) -> list[str]:
    """Files the step's Thens name as their subject that the step's
    When never names (issue #48): the deliverable exists only in the
    clause that checks the work, not in the instruction that does
    it, so the executing step has no stated place to write. The
    executor prompt and the blocked-write feedback both name these
    files explicitly, so the gap is bridged even when a plan that
    carries it reaches execution. Absence clauses name no output:
    the file they name is meant to be gone, not written. Neither
    does a preservation clause: the file it names is meant to be
    left exactly as it was. A file a step promises to leave alone
    or to remove is a constraint on the step, never its output,
    and that holds whichever clause states it: the constraint
    subjects are collected across the whole step first, so an
    existence clause naming the same file ("source.txt" exists
    beside "source.txt" remains unchanged) cannot resurrect it as
    a write target. "Named in the When" is judged on the
    When's extracted file mentions and its mv/cp destinations, not
    on substring matching: a destination like archive/<name> is
    named by the move even though the joined path never appears
    literally, and an output whose name sits inside a longer source
    name is not named at all."""
    from . import planlint as _planlint
    named_in_when = _planlint._mentions(step.instruction or "") \
        | _planlint._move_destinations(step.instruction or "")
    return [
        subject_file
        for subject_file in _then_deliverable_outputs(step)
        if subject_file not in named_in_when
    ]

