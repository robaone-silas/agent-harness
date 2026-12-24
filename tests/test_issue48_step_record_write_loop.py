"""Tests for issue #104: a step writes to its own step record, the
.harness guard blocks every attempt, and no deliverable is created.

Mechanism: intermediate read and compile steps name no output file.
Their Then clauses attest ("the output shows..."), so the executor
built no refusal hint, and the guard's only guidance was "write to
the file your step names instead", naming a file that does not
exist. The model retried the one path that can never accept the
write until the consecutive-error budget ended the step.

Field evidence (daily persona runs on main bb97f4eb, v0.8.10):
2026-12-23 Priya and Marcus read steps looped on write_file to
their step records; 2026-12-24 Marcus's compile step looped on
run_code with output_path set to its step record. See issue #104.

Fix shape asserted here: a step that names no output file is told
plainly, in its prompt and again in blocked-write feedback, that it
writes nothing, the harness records its output, and it should
answer DONE. That feedback completes the step instead of counting
as an error, because the work it tried to store is already done.
A step that does name a deliverable keeps the existing behavior:
feedback names the deliverable and the refusal counts, so the
retry writes the real file. Honest failure is unchanged.

One scenario stays pending: repeated blocked writes to the same
step record stopping early with a named reason. The guidance above
removes the reason to repeat; an early-stop rule is separate
machinery and stays unbuilt until field evidence asks for it.

Run: python3 tests/test_issue48_step_record_write_loop.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import loop, prompts, suggestions
from harness.config import Config
from harness.plan_model import PlanStep
from harness.step_prompt import _blocked_write_guidance, _step_prompt


def check(scenario_name, condition, evidence=""):
    print(("PASS " if condition else "FAIL ") + scenario_name
          + (f" -- {evidence}" if evidence and not condition else ""))
    assert condition, f"{scenario_name}: {evidence}"


READ_STEP = PlanStep(
    id=2,
    instruction='I read "gig-gear-notes.txt"',
    done_when="the output shows the contents of the gig gear notes file",
    output_path=".harness/runs/test-run/step-02.md",
)
COMPILE_STEP = PlanStep(
    id=3,
    instruction=("I compare the requirements from step 1 against the "
                 "inventory from step 2 to determine needed parts"),
    done_when="the output is a list of parts that need to be ordered",
    output_path=".harness/runs/test-run/step-03.md",
)
WRITE_STEP = PlanStep(
    id=4,
    instruction='I write "parts-order-list.txt" with the determined order list',
    done_when='"parts-order-list.txt" preserves customer, item, and status from steps 1 and 2',
    output_path=".harness/runs/test-run/step-04.md",
)


def test_read_step_guidance_says_write_nothing_and_finish():
    guidance = _blocked_write_guidance(READ_STEP, [])
    check("read step guidance names no output file",
          "names no output file" in guidance.text, guidance.text)
    check("read step guidance says answer DONE",
          "DONE" in guidance.text, guidance.text)
    check("read step guidance completes the step",
          guidance.completes_step is True, str(guidance))


def test_compile_step_guidance_says_write_nothing_and_finish():
    guidance = _blocked_write_guidance(COMPILE_STEP, [])
    check("compile step guidance names no output file",
          "names no output file" in guidance.text, guidance.text)
    check("compile step guidance completes the step",
          guidance.completes_step is True, str(guidance))


def test_write_step_guidance_names_the_deliverable_and_counts():
    guidance = _blocked_write_guidance(WRITE_STEP, ["parts-order-list.txt"])
    check("write step guidance names the deliverable",
          "parts-order-list.txt" in guidance.text, guidance.text)
    check("write step guidance does not complete the step",
          guidance.completes_step is False, str(guidance))


def test_prompt_tells_no_output_step_it_writes_nothing():
    prompt = _step_prompt(
        "Make a work list", READ_STEP, [READ_STEP], [],
        contract="", store_active=True, feedback_message="",
        then_output_files=[])
    check("prompt says the step names no output file",
          "names no output file" in prompt, prompt)
    check("prompt says do not write any file",
          "Do not write any file" in prompt, prompt)


def _run_loop_with_queued_calls(workspace_directory, queued_calls, guidance):
    config = Config(workspace=workspace_directory, max_steps=6,
                    step_max_steps=6, max_consecutive_errors=3)
    remaining_calls = list(queued_calls)

    def fake_chat(messages, tool_definitions):
        return remaining_calls.pop(0)

    return loop.run(
        "extract the gear list", config, chat_fn=fake_chat,
        refusal_hint=guidance.text,
        refusal_hint_completes_step=guidance.completes_step)


def test_read_step_blocked_write_redirects_to_done():
    workspace_directory = tempfile.mkdtemp(prefix="issue104-read-")
    try:
        Path(workspace_directory, "gig-gear-notes.txt").write_text(
            "Gear needing attention: spare cable.\n")
        guidance = _blocked_write_guidance(READ_STEP, [])
        queued_calls = [
            {"role": "assistant", "content": "Reading.",
             "tool_calls": [{"function": {"name": "read_file", "arguments": {
                 "path": "gig-gear-notes.txt"}}}]},
            {"role": "assistant", "content": "Storing findings.",
             "tool_calls": [{"function": {"name": "write_file", "arguments": {
                 "path": ".harness/runs/test-run/step-02.md",
                 "content": "spare cable"}}}]},
            {"role": "assistant", "content": "DONE: gear list extracted."},
        ]
        run_result = _run_loop_with_queued_calls(
            workspace_directory, queued_calls, guidance)
        blocked_write_result = run_result.steps[1].result or ""
        check("blocked write feedback says write nothing, answer DONE",
              "names no output file" in blocked_write_result
              and "DONE" in blocked_write_result, blocked_write_result)
        check("read step finishes done instead of looping",
              run_result.status == "done", run_result.status)
    finally:
        shutil.rmtree(workspace_directory)


def test_compile_step_run_code_store_path_redirects_to_done():
    workspace_directory = tempfile.mkdtemp(prefix="issue104-compile-")
    try:
        guidance = _blocked_write_guidance(COMPILE_STEP, [])
        queued_calls = [
            {"role": "assistant", "content": "Computing the order.",
             "tool_calls": [{"function": {"name": "run_code", "arguments": {
                 "code": "print('keybed assembly: 1')",
                 "output_path": ".harness/runs/test-run/step-03.md"}}}]},
            {"role": "assistant", "content": "DONE: keybed assembly: 1."},
        ]
        run_result = _run_loop_with_queued_calls(
            workspace_directory, queued_calls, guidance)
        run_code_result = run_result.steps[0].result or ""
        check("run_code program still ran and stdout is recorded",
              "keybed assembly: 1" in run_code_result, run_code_result)
        check("run_code feedback says write nothing, answer DONE",
              "names no output file" in run_code_result, run_code_result)
        check("compile step finishes done instead of looping",
              run_result.status == "done", run_result.status)
    finally:
        shutil.rmtree(workspace_directory)


def test_repeat_success_nudge_does_not_declare_the_step_complete():
    # Dec 24 Marcus step 4 repeated a read of step 3's record before
    # writing anything. The nudge told it the step was complete and
    # to answer DONE, which was false: the deliverable was unwritten.
    check("repeat nudge does not claim the step is complete",
          "step is complete" not in prompts.REPEAT_SUCCESS_NUDGE,
          prompts.REPEAT_SUCCESS_NUDGE)
    check("repeat nudge says use the result and continue the step",
          "already have" in prompts.REPEAT_SUCCESS_NUDGE
          and "continue" in prompts.REPEAT_SUCCESS_NUDGE.lower(),
          prompts.REPEAT_SUCCESS_NUDGE)


def test_repeat_read_returns_the_result_the_model_asked_for():
    # Marcus step 4 re-read step 3's record five times. Withholding
    # the content behind a nudge gave it nothing new to act on; a
    # repeated successful read returns the cached result with the
    # guidance, so the model can continue from what it asked for.
    workspace_directory = tempfile.mkdtemp(prefix="issue104-repeat-")
    try:
        Path(workspace_directory, "step-03.md").write_text(
            "keybed assembly: 1 (for Yamaha keyboard job)\n")
        config = Config(workspace=workspace_directory, max_steps=6,
                        step_max_steps=6, max_consecutive_errors=3)
        queued_calls = [
            {"role": "assistant", "content": "Reading step 3.",
             "tool_calls": [{"function": {"name": "read_file", "arguments": {
                 "path": "step-03.md"}}}]},
            {"role": "assistant", "content": "Reading step 3 again.",
             "tool_calls": [{"function": {"name": "read_file", "arguments": {
                 "path": "step-03.md"}}}]},
            {"role": "assistant", "content": "DONE: order list copied."},
        ]
        remaining_calls = list(queued_calls)
        run_result = loop.run(
            "write the order list", config,
            chat_fn=lambda messages, tool_definitions: remaining_calls.pop(0))
        repeat_result = run_result.steps[1].result or ""
        check("repeat read returns the cached content",
              "Yamaha keyboard" in repeat_result, repeat_result)
        check("repeat read still carries the continue guidance",
              "already succeeded" in repeat_result, repeat_result)
        check("run finishes done", run_result.status == "done",
              run_result.status)
    finally:
        shutil.rmtree(workspace_directory)


def test_order_idiom_forbids_a_generic_job_label():
    # Marcus attempt 2026-12-24-issue48c wrote "keybed assembly,1,
    # Repair Job": the job tie present in shape, generic in content.
    rendered_idioms = suggestions.render(
        suggestions.for_task("Make a parts order list, what is in stock"))
    check("order idiom forbids a generic job label",
          "never a generic" in rendered_idioms, rendered_idioms)
    check("order idiom says copy the item name exactly",
          "exactly as its record writes it" in rendered_idioms,
          rendered_idioms)
    check("order idiom says the job is never the part itself",
          "never the part itself" in rendered_idioms, rendered_idioms)


PENDING_SCENARIOS = (
    "repeated blocked writes to one step record stop early, named reason",
)


if __name__ == "__main__":
    test_read_step_guidance_says_write_nothing_and_finish()
    test_compile_step_guidance_says_write_nothing_and_finish()
    test_write_step_guidance_names_the_deliverable_and_counts()
    test_prompt_tells_no_output_step_it_writes_nothing()
    test_read_step_blocked_write_redirects_to_done()
    test_compile_step_run_code_store_path_redirects_to_done()
    test_repeat_success_nudge_does_not_declare_the_step_complete()
    test_repeat_read_returns_the_result_the_model_asked_for()
    test_order_idiom_forbids_a_generic_job_label()
    for pending_scenario in PENDING_SCENARIOS:
        print(f"PENDING (not asserted): {pending_scenario}")
    print("all issue 104 checks passed")
