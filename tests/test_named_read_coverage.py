#!/usr/bin/env python3
"""Tests for named-read coverage in the DONE gate (issue 79).

Field failure, daily persona run 2026-12-03 (Marcus, parts order): the
plan's step 1 named three files in its When and carried only an attested
Then. The model read one file, answered DONE, and the step passed. The
issue 17 coverage stage never engaged because it only compares files
for steps carrying a covers clause, and no gate was even built for
step 1 because the gate required a completed prior step.

The fix extends the same coverage stage: a step whose When names the
files it reads, and which produces nothing itself, must have every
named file appear in the run's tool calls before DONE is accepted.
The pushback names the unread files, and the loop's existing pushback
cap keeps the escape hatch for a file that genuinely is not a source.

Run: python3 tests/test_named_read_coverage.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import gherkin, loop, planner
from harness.config import Config

MARCUS_READ_STEP = planner.PlanStep(
    id=1,
    instruction=('I read "repair-mackie-mixer.txt", '
                 '"repair-yamaha-keyboard.txt", and "parts-inventory.csv"'),
    done_when="the output shows the contents of the three files",
    output_path=".harness/runs/X/step-01.md",
)

MARCUS_PLAN = """Feature: Parts order list
  Scenario: Step 1 - Read the job records and stock
    When I read "repair-mackie-mixer.txt", "repair-yamaha-keyboard.txt", and "parts-inventory.csv"
    Then the output shows the contents of the three files
  Scenario: Step 2 - Write the order list
    When I write parts-order-list.txt from what step 1 gathered
    Then "parts-order-list.txt" exists
"""


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name
          + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        raise AssertionError(name)


def read_call(file_name):
    return loop.Step(n=1, thought="", tool="read_file",
                     args={"path": file_name},
                     result="contents", path="native")


def t_under_read_first_step_is_pushed_back_naming_unread_files():
    gate = planner._grounding_gate(MARCUS_READ_STEP, [MARCUS_READ_STEP])
    check("a gate is built for a first step that names its reads",
          gate is not None)
    feedback = gate([read_call("repair-mackie-mixer.txt")])
    check("reading one of three named files draws pushback",
          feedback is not None)
    check("pushback names the unread keyboard record",
          "repair-yamaha-keyboard.txt" in feedback, feedback or "")
    check("pushback names the unread stock file",
          "parts-inventory.csv" in feedback, feedback or "")
    check("pushback does not name the file already read",
          "repair-mackie-mixer.txt" not in feedback, feedback or "")


def t_reading_every_named_file_clears_the_gate():
    gate = planner._grounding_gate(MARCUS_READ_STEP, [MARCUS_READ_STEP])
    feedback = gate([
        read_call("repair-mackie-mixer.txt"),
        read_call("repair-yamaha-keyboard.txt"),
        read_call("parts-inventory.csv"),
    ])
    check("reading all three named files is accepted", feedback is None,
          feedback or "")


def t_named_file_read_through_any_tool_counts():
    gate = planner._grounding_gate(MARCUS_READ_STEP, [MARCUS_READ_STEP])
    stock_via_exec = loop.Step(
        n=3, thought="", tool="exec",
        args={"command": "cat parts-inventory.csv"},
        result="part,quantity", path="native")
    feedback = gate([
        read_call("repair-mackie-mixer.txt"),
        read_call("repair-yamaha-keyboard.txt"),
        stock_via_exec,
    ])
    check("a named file opened through exec counts as read",
          feedback is None, feedback or "")


def t_named_file_read_by_an_earlier_step_counts():
    earlier_step = planner.PlanStep(
        id=1, instruction='I read "repair-yamaha-keyboard.txt"',
        done_when="the output shows the keyboard record", status="done",
        output_path=".harness/runs/X/step-01.md",
        touched_args={'{"path": "repair-yamaha-keyboard.txt"}'})
    later_read_step = planner.PlanStep(
        id=2,
        instruction=('I read "repair-mackie-mixer.txt", '
                     '"repair-yamaha-keyboard.txt", and "parts-inventory.csv"'),
        done_when="the output shows the contents of the three files",
        output_path=".harness/runs/X/step-02.md")
    gate = planner._grounding_gate(later_read_step,
                                   [earlier_step, later_read_step])
    feedback = gate([
        read_call(".harness/runs/X/step-01.md"),
        read_call("repair-mackie-mixer.txt"),
        read_call("parts-inventory.csv"),
    ])
    check("a named file an earlier step read needs no second read",
          feedback is None, feedback or "")


def t_producing_step_keeps_its_existing_gate_only():
    producing_step = planner.PlanStep(
        id=1,
        instruction=('I read "repair-mackie-mixer.txt" and '
                     '"repair-yamaha-keyboard.txt" and write parts-order-list.txt'),
        done_when="the order list is written",
        output_path=".harness/runs/X/step-01.md")
    gate = planner._grounding_gate(producing_step, [producing_step])
    check("a step that produces a deliverable gets no named-read gate",
          gate is None)


def t_listing_step_gets_no_named_read_gate():
    listing_step = planner.PlanStep(
        id=1, instruction="I list the files in the workspace",
        done_when="the list is recorded",
        output_path=".harness/runs/X/step-01.md")
    gate = planner._grounding_gate(listing_step, [listing_step])
    check("a listing step with no priors still has no gate", gate is None)


class UnderReadingActor:
    """Step 1 reads one named file and answers DONE; after the gate
    pushback it reads the two files the pushback named. Step 2 writes
    the order list. Records whether the pushback reached the model."""

    def __init__(self):
        self.pushback_seen = False
        self.files_read = []

    def __call__(self, messages, tool_defs):
        if tool_defs is None:
            return {"role": "assistant", "content": "DONE: ok."}
        conversation_text = "\n".join(
            message.get("content") or "" for message in messages)
        if "have not been read" in conversation_text:
            self.pushback_seen = True
        task_message = messages[1]["content"] if len(messages) > 1 else ""
        if "You are executing step 1" in task_message:
            return self._read_step_reply()
        if "parts-order-list.txt" not in self.files_read:
            self.files_read.append("parts-order-list.txt")
            return {"role": "assistant", "content": "Writing the order list.",
                    "tool_calls": [{"function": {
                        "name": "write_file",
                        "arguments": {"path": "parts-order-list.txt",
                                      "content": "keybed assembly for the Yamaha keyboard"}}}] }
        return {"role": "assistant", "content": "DONE: order list written."}

    def _read_step_reply(self):
        if not self.files_read:
            self.files_read.append("repair-mackie-mixer.txt")
            return self._read_reply("repair-mackie-mixer.txt")
        if not self.pushback_seen:
            return {"role": "assistant",
                    "content": "DONE: the contents are shown."}
        for file_name in ("repair-yamaha-keyboard.txt", "parts-inventory.csv"):
            if file_name not in self.files_read:
                self.files_read.append(file_name)
                return self._read_reply(file_name)
        return {"role": "assistant", "content": "DONE: all three files read."}

    def _read_reply(self, file_name):
        return {"role": "assistant", "content": f"Reading {file_name}.",
                "tool_calls": [{"function": {
                    "name": "read_file",
                    "arguments": {"path": file_name}}}]}


def t_marcus_plan_recovers_after_the_pushback():
    workspace_directory = tempfile.mkdtemp(prefix="named-read-test-")
    try:
        for file_name in ("repair-mackie-mixer.txt",
                          "repair-yamaha-keyboard.txt",
                          "parts-inventory.csv"):
            Path(workspace_directory, file_name).write_text("record\n")
        parsed_plan, parse_error = gherkin.parse_feature(MARCUS_PLAN)
        check("the Marcus plan parses", parsed_plan is not None,
              str(parse_error))
        plan_steps = planner.to_plan_steps(parsed_plan)
        actor = UnderReadingActor()
        config = Config(workspace=workspace_directory, max_steps=12,
                        step_max_steps=8, max_consecutive_errors=3)
        planned_run = planner.execute_plan(
            "make a parts order list", plan_steps, config, chat_fn=actor)
        check("the pushback reached the model", actor.pushback_seen)
        check("step 1 eventually read every named file",
              all(file_name in actor.files_read for file_name in
                  ("repair-mackie-mixer.txt", "repair-yamaha-keyboard.txt",
                   "parts-inventory.csv")),
              str(actor.files_read))
        check("the plan completes", planned_run.status == "done",
              planned_run.status)
    finally:
        shutil.rmtree(workspace_directory)


if __name__ == "__main__":
    for test_function in [
            t_under_read_first_step_is_pushed_back_naming_unread_files,
            t_reading_every_named_file_clears_the_gate,
            t_named_file_read_through_any_tool_counts,
            t_named_file_read_by_an_earlier_step_counts,
            t_producing_step_keeps_its_existing_gate_only,
            t_listing_step_gets_no_named_read_gate,
            t_marcus_plan_recovers_after_the_pushback]:
        test_function()
    print("\nAll named-read coverage tests passed.")
