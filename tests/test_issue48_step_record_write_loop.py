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

from harness import loop, prompts, step_executor, tools
from harness.config import Config
from harness.plan_model import PlanStep
from harness.step_prompt import _blocked_write_guidance, _step_names_no_output_file, _step_prompt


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
        treat_store_refusal_as_guidance=guidance.completes_step)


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


def test_compile_step_naming_only_input_files_has_no_output_file():
    input_only_compile = PlanStep(
        id=3,
        instruction='I compile the list from "inventory.txt" and "jobs.txt"',
        done_when="the output lists the parts to order",
        output_path=".harness/runs/test-run/step-03.md",
    )
    using_only_generate = PlanStep(
        id=3,
        instruction='I generate a summary using "notes.txt"',
        done_when="the output summarizes the notes",
        output_path=".harness/runs/test-run/step-03.md",
    )
    compile_with_target = PlanStep(
        id=3,
        instruction='I compile the list from "inventory.txt" into "order.txt"',
        done_when="the order list is ready",
        output_path=".harness/runs/test-run/step-03.md",
    )
    compile_direct_target = PlanStep(
        id=3,
        instruction='I compile "order.txt" from "inventory.txt" and "jobs.txt"',
        done_when="the order list is ready",
        output_path=".harness/runs/test-run/step-03.md",
    )
    based_on_then_write = PlanStep(
        id=3,
        instruction='I create a summary based on "notes.txt" and write "out.txt"',
        done_when="the summary is ready",
        output_path=".harness/runs/test-run/step-03.md",
    )
    from_comma_and_save = PlanStep(
        id=3,
        instruction='I compile the list from "inventory.txt", and save "order.txt"',
        done_when="the order list is ready",
        output_path=".harness/runs/test-run/step-03.md",
    )
    check("compile from input files only names no output file",
          _step_names_no_output_file(input_only_compile, []) is True)
    check("generate using input file only names no output file",
          _step_names_no_output_file(using_only_generate, []) is True)
    check("compile into target file names an output file",
          _step_names_no_output_file(compile_with_target, []) is False)
    check("compile direct target file names an output file",
          _step_names_no_output_file(compile_direct_target, []) is False)
    check("input phrase followed by 'and write' names an output file",
          _step_names_no_output_file(based_on_then_write, []) is False)
    check("input phrase followed by ', and save' names an output file",
          _step_names_no_output_file(from_comma_and_save, []) is False)
    guidance = _blocked_write_guidance(input_only_compile, [])
    check("compile step reading only inputs gets no-output guidance",
          guidance.completes_step is True
          and "names no output file" in guidance.text, str(guidance))


def test_step_prompt_defaults_then_output_files_from_step():
    step_with_then_output = PlanStep(
        id=3,
        instruction="I compare step 1 and step 2",
        done_when='"order.txt" lists the parts to order',
        output_path=".harness/runs/test-run/step-03.md",
    )
    prompt = _step_prompt(
        "Make an order list", step_with_then_output, [step_with_then_output],
        [], contract="", store_active=True, feedback_message="")
    check("omitting then_output_files still recognizes Then-named deliverables",
          "names no output file" not in prompt, prompt)


def test_run_code_nonzero_exit_with_store_path_is_still_an_error():
    workspace_directory = tempfile.mkdtemp(prefix="issue104-runcode-fail-")
    try:
        guidance = _blocked_write_guidance(COMPILE_STEP, [])
        seen_user_messages = []
        queued_calls = [
            {"role": "assistant", "content": "Computing.",
             "tool_calls": [{"function": {"name": "run_code", "arguments": {
                 "code": "raise RuntimeError('boom')",
                 "output_path": ".harness/runs/test-run/step-03.md"}}}]},
            {"role": "assistant", "content": "DONE: all set."},
            {"role": "assistant", "content": "DONE: blocked by RuntimeError."},
        ]

        def fake_chat(messages, tool_definitions):
            seen_user_messages.append([
                message["content"] for message in messages
                if message["role"] == "user"
            ])
            return queued_calls.pop(0)

        run_result = loop.run(
            "compute order", Config(workspace=workspace_directory, max_steps=6,
                                    step_max_steps=6, max_consecutive_errors=3),
            chat_fn=fake_chat,
            refusal_hint=guidance.text,
            treat_store_refusal_as_guidance=guidance.completes_step)
        first_result = run_result.steps[0].result or ""
        check("crashing run_code does not get DONE guidance",
              "names no output file" not in first_result, first_result)
        check("crashing run_code store note does not claim output is recorded",
              "already recorded as this step's output" not in first_result
              and "program failed" in first_result, first_result)
        check("crashing run_code does not send SUCCESS_STEER",
              not any("that succeeded" in text for text in seen_user_messages[1]),
              str(seen_user_messages[1]))
        check("DONE after crashing run_code gets error pushback",
              sum(1 for step in run_result.steps if step.path == "nudge") == 1,
              str([step.path for step in run_result.steps]))
    finally:
        shutil.rmtree(workspace_directory)


def test_guided_store_refusal_does_not_mask_errors_or_cache_repeats():
    workspace_directory = tempfile.mkdtemp(prefix="issue104-guided-")
    try:
        guidance = _blocked_write_guidance(READ_STEP, [])
        seen_user_messages = []
        queued_calls = [
            {"role": "assistant", "content": "Reading missing file.",
             "tool_calls": [{"function": {"name": "read_file", "arguments": {
                 "path": "missing.txt"}}}]},
            {"role": "assistant", "content": "Writing step record.",
             "tool_calls": [{"function": {"name": "write_file", "arguments": {
                 "path": ".harness/runs/test-run/step-02.md",
                 "content": "notes"}}}]},
            {"role": "assistant", "content": "Writing step record again.",
             "tool_calls": [{"function": {"name": "write_file", "arguments": {
                 "path": ".harness/runs/test-run/step-02.md",
                 "content": "notes"}}}]},
            {"role": "assistant", "content": "Reading missing file again.",
             "tool_calls": [{"function": {"name": "read_file", "arguments": {
                 "path": "missing.txt"}}}]},
        ]

        def fake_chat(messages, tool_definitions):
            seen_user_messages.append([
                message["content"] for message in messages
                if message["role"] == "user"
            ])
            return queued_calls.pop(0)

        run_result = loop.run(
            "extract gear", Config(workspace=workspace_directory, max_steps=6,
                                   step_max_steps=6, max_consecutive_errors=3),
            chat_fn=fake_chat,
            refusal_hint=guidance.text,
            treat_store_refusal_as_guidance=guidance.completes_step)
        check("guided store refusal does not send SUCCESS_STEER",
              not any("that succeeded" in text for text in seen_user_messages[2]),
              str(seen_user_messages[2]))
        check("repeating the blocked write hits LOOP_BREAKER instead of cache",
              (run_result.steps[2].result or "").startswith("ERROR:")
              and "Do not repeat it" in (run_result.steps[2].result or ""),
              run_result.steps[2].result or "")
        check("prior real error was not masked by guided store refusal",
              run_result.status == "error_limit", run_result.status)
    finally:
        shutil.rmtree(workspace_directory)


def test_non_store_refusal_still_counts_as_refused():
    workspace_directory = tempfile.mkdtemp(prefix="issue104-escape-")
    try:
        jail = tools.Jail(workspace_directory)
        registry = tools.make_tools(jail, (), 10, 2000)
        result_text, outcome = loop._run_tool_once(
            registry["write_file"], "write_file",
            {"path": "../outside.txt", "content": "nope"},
            refusal_hint="HARNESS: this step names no output file.",
            treat_store_refusal_as_guidance=True)
        check("workspace escape refusal is not treated as guided",
              outcome == "refused", outcome)
        check("workspace escape refusal keeps ERROR prefix",
              result_text.startswith("ERROR:"), result_text)
        try:
            registry["write_file"]["func"]({
                "path": ".harness/runs/test-run/step-02.md", "content": "x"})
            raise AssertionError("expected HarnessStoreRefusal")
        except tools.HarnessStoreRefusal:
            pass
    finally:
        shutil.rmtree(workspace_directory)


def test_repeat_read_executes_tool_once_and_bounds_cached_replies():
    workspace_directory = tempfile.mkdtemp(prefix="issue104-repeat-bound-")
    try:
        call_count = 0
        original_make_tools = tools.make_tools

        def counting_make_tools(jail, blocked, exec_timeout, max_output_chars):
            registry = original_make_tools(jail, blocked, exec_timeout, max_output_chars)
            original_read = registry["read_file"]["func"]

            def counted_read(arguments):
                nonlocal call_count
                call_count += 1
                return original_read(arguments)

            registry["read_file"]["func"] = counted_read
            return registry

        Path(workspace_directory, "step-03.md").write_text(
            "keybed assembly: 1 (for Yamaha keyboard job)\n")
        read_turn = {"role": "assistant", "content": "Reading step 3.",
                     "tool_calls": [{"function": {"name": "read_file", "arguments": {
                         "path": "step-03.md"}}}]}
        queued_calls = [
            read_turn,
            read_turn,
            read_turn,
            read_turn,
            {"role": "assistant", "content": "DONE: order list copied."},
            {"role": "assistant", "content": "DONE: order list copied from cached read."},
        ]
        remaining_calls = list(queued_calls)
        tools.make_tools = counting_make_tools
        try:
            run_result = loop.run(
                "write the order list",
                Config(workspace=workspace_directory, max_steps=8,
                       step_max_steps=8, max_consecutive_errors=3),
                chat_fn=lambda messages, tool_definitions: remaining_calls.pop(0))
        finally:
            tools.make_tools = original_make_tools

        check("repeated read executes read_file only once",
              call_count == 1, str(call_count))
        check("first two repeats return cached content",
              "Yamaha keyboard" in (run_result.steps[1].result or "")
              and "Yamaha keyboard" in (run_result.steps[2].result or ""),
              str([run_result.steps[1].result, run_result.steps[2].result]))
        check("third consecutive repeat falls back to LOOP_BREAKER",
              (run_result.steps[3].result or "").startswith("ERROR:")
              and "Do not repeat it" in (run_result.steps[3].result or ""),
              run_result.steps[3].result or "")
        check("bounded repeats do not trip error_limit",
              run_result.status == "done", run_result.status)
    finally:
        shutil.rmtree(workspace_directory)


def test_repeat_failed_call_returns_loop_breaker_and_counts_as_error():
    result_text, outcome, counts_as_error = loop._repeat_answer(
        ("read_file", '{"path": "missing.txt"}'),
        ("read_file", '{"path": "missing.txt"}'),
        last_outcome="error",
        last_success_key=None,
        last_tool_result="ERROR: no such file",
        consecutive_repeats=0)
    check("failed repeat returns LOOP_BREAKER",
          result_text.startswith("ERROR:") and "Do not repeat it" in result_text,
          result_text)
    check("failed repeat has error outcome", outcome == "error", outcome)
    check("failed repeat counts as an error", counts_as_error is True,
          str(counts_as_error))


def test_step_run_wires_then_outputs_and_blocked_write_guidance():
    workspace_directory = tempfile.mkdtemp(prefix="issue104-steprun-")
    try:
        Path(workspace_directory, "gig-gear-notes.txt").write_text("spare cable\n")
        captured_prompts = []
        captured_messages = []
        queued_calls = [
            {"role": "assistant", "content": "Reading.",
             "tool_calls": [{"function": {"name": "read_file", "arguments": {
                 "path": "gig-gear-notes.txt"}}}]},
            {"role": "assistant", "content": "Trying step record.",
             "tool_calls": [{"function": {"name": "write_file", "arguments": {
                 "path": ".harness/runs/test-run/step-02.md",
                 "content": "spare cable"}}}]},
            {"role": "assistant", "content": "DONE: spare cable."},
        ]

        def fake_chat(messages, tool_definitions):
            if not captured_prompts:
                captured_prompts.append(messages[-1]["content"])
            captured_messages.append(list(messages))
            return queued_calls.pop(0)

        read_step = PlanStep(
            id=2,
            instruction='I read "gig-gear-notes.txt"',
            done_when="the output shows the contents of the gig gear notes file",
            output_path=".harness/runs/test-run/step-02.md",
        )
        jail = tools.Jail(workspace_directory)
        passed = step_executor._run_step_verified(
            "Make a gear list", read_step, [read_step],
            Config(workspace=workspace_directory, max_steps=6, step_max_steps=6,
                   max_consecutive_errors=3),
            fake_chat, jail, lambda *args: None)
        check("step run completes done", passed is True, str(passed))
        check("step run prompt tells no-output step it writes nothing",
              "names no output file" in captured_prompts[0], captured_prompts[0])
        check("step run blocked write does not append SUCCESS_STEER",
              captured_messages[2][-1]["role"] == "tool"
              and "names no output file" in captured_messages[2][-1]["content"],
              str(captured_messages[2][-1]))
    finally:
        shutil.rmtree(workspace_directory)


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
    test_compile_step_naming_only_input_files_has_no_output_file()
    test_step_prompt_defaults_then_output_files_from_step()
    test_run_code_nonzero_exit_with_store_path_is_still_an_error()
    test_guided_store_refusal_does_not_mask_errors_or_cache_repeats()
    test_non_store_refusal_still_counts_as_refused()
    test_repeat_read_executes_tool_once_and_bounds_cached_replies()
    test_repeat_failed_call_returns_loop_breaker_and_counts_as_error()
    test_step_run_wires_then_outputs_and_blocked_write_guidance()
    for pending_scenario in PENDING_SCENARIOS:
        print(f"PENDING (not asserted): {pending_scenario}")
    print("all issue 104 checks passed")
