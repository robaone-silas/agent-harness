#!/usr/bin/env python3
"""Tests for read-each coverage in the DONE gate.

Persona run 2026-12-22 (Tomas, house papers): step 2 said "I read each
house paper from step 1 and write house-inventory.txt". The model read
only the step 1 record, ran code over the file names, and wrote purposes
guessed from the names ("Local county bill information" for a property
tax bill). Its accounts_for Then passed on mentions alone. The gate now
holds such a step to the listing step's files, the way a covers clause
already does.

Run: python3 tests/test_read_each_coverage.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import loop, planner
from harness.grounding import _read_each_listed_sources

HOUSE_PAPERS = ["county-bill-2026.txt", "first-federal-statement.txt",
                "furnace-paperwork.txt"]
LISTING_STEP = planner.PlanStep(
    id=1, instruction="I list the files in the folder",
    done_when="the output lists the house paper files", status="done",
    output_path=".harness/runs/X/step-01.md",
    source_items=HOUSE_PAPERS + [".harness", ".env", "archive"])


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name
          + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        raise AssertionError(name)


def read_call(file_name):
    return loop.Step(n=1, thought="", tool="read_file", args={"path": file_name},
                     result="contents", path="native")


def write_step(instruction):
    return planner.PlanStep(
        id=2, instruction=instruction,
        done_when='"house-inventory.txt" accounts for the files from step 1',
        output_path=".harness/runs/X/step-02.md")


TOMAS_STEP = write_step("I read each house paper from step 1 and write "
                        "house-inventory.txt with the paper name and its purpose")


def t_names_only_write_is_pushed_back_naming_unread_papers():
    gate = planner._grounding_gate(TOMAS_STEP, [LISTING_STEP, TOMAS_STEP])
    feedback = gate([read_call(".harness/runs/X/step-01.md"),
                     read_call("county-bill-2026.txt")])
    check("unread listed papers draw pushback", feedback is not None)
    check("pushback names an unread paper",
          "first-federal-statement.txt" in (feedback or ""), feedback or "")
    check("pushback skips the paper already read",
          "county-bill-2026.txt" not in (feedback or ""), feedback or "")
    demanded = _read_each_listed_sources(TOMAS_STEP, [LISTING_STEP, TOMAS_STEP])
    check("only the listed papers are demanded, no folder or dotfile",
          demanded == HOUSE_PAPERS, str(demanded))


def t_reading_every_listed_paper_clears_the_coverage_stage():
    gate = planner._grounding_gate(TOMAS_STEP, [LISTING_STEP, TOMAS_STEP])
    sub_steps = [read_call(".harness/runs/X/step-01.md")]
    sub_steps += [read_call(name) for name in HOUSE_PAPERS]
    sub_steps.append(loop.Step(n=9, thought="", tool="write_file",
                               args={"path": "house-inventory.txt", "content": "x"},
                               result="wrote", path="native"))
    check("reading each listed paper is accepted", gate(sub_steps) is None)


def t_step_without_read_each_wording_is_unchanged():
    step = write_step("I write house-inventory.txt from the files in step 1")
    gate = planner._grounding_gate(step, [LISTING_STEP, step])
    feedback = gate([read_call(".harness/runs/X/step-01.md"),
                     loop.Step(n=2, thought="", tool="write_file",
                               args={"path": "house-inventory.txt", "content": "x"},
                               result="wrote", path="native")])
    check("no read-each wording keeps the old gate result", feedback is None,
          feedback or "")


def t_read_all_and_every_wordings_count():
    for instruction in ("I read all the papers listed in step 1 and write house-inventory.txt",
                        "I read every file from step 1, then write house-inventory.txt"):
        step = write_step(instruction)
        gate = planner._grounding_gate(step, [LISTING_STEP, step])
        feedback = gate([read_call(".harness/runs/X/step-01.md")])
        check(f"wording counts: {instruction[:30]}",
              feedback is not None and "furnace-paperwork.txt" in feedback, feedback or "")


def t_ready_is_not_a_read_verb():
    step = write_step("I get ready to summarize every paper from step 1 into house-inventory.txt")
    check("'ready' does not promise reads",
          _read_each_listed_sources(step, [LISTING_STEP, step]) == [])


def t_refused_call_naming_a_paper_is_not_a_read():
    gate = planner._grounding_gate(TOMAS_STEP, [LISTING_STEP, TOMAS_STEP])
    refused = loop.Step(n=2, thought="", tool="run_code",
                        args={"code": "open('county-bill-2026.txt')\nopen('first-federal-statement.txt')\nopen('furnace-paperwork.txt')"},
                        result="ERROR: run_code did not run", path="native")
    feedback = gate([read_call(".harness/runs/X/step-01.md"), refused])
    check("a failed call that names the papers does not count as reading them",
          feedback is not None and "county-bill-2026.txt" in feedback, feedback or "")


if __name__ == "__main__":
    for test_function in [
            t_names_only_write_is_pushed_back_naming_unread_papers,
            t_reading_every_listed_paper_clears_the_coverage_stage,
            t_step_without_read_each_wording_is_unchanged,
            t_read_all_and_every_wordings_count,
            t_ready_is_not_a_read_verb,
            t_refused_call_naming_a_paper_is_not_a_read]:
        test_function()
    print("\nAll read-each coverage tests passed.")
