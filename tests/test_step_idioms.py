#!/usr/bin/env python3
"""Tests for known idioms reaching the executing step.

Field failure, Marcus parts order (2026-12-21, gemma4:e2b): the compare
step wrote correct-looking code with the condition inverted, ordering
every part that WAS in stock (`if inventory[part] > 0`) and skipping the
out-of-stock keybed. The suggestion library already fed idioms to the
planner, but the step that writes the code never saw them. Idioms that
match the task now reach steps that compute or write, and stay out of
pure read steps.

Run: python3 tests/test_step_idioms.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import step_prompt, suggestions
from harness.plan_model import PlanStep

PARTS_ORDER_TASK = (
    "Make a parts order list for my current repair jobs: what I need to "
    "order, based on what each job needs and what is already in stock. "
    "Write it in a file I can keep, and do not change the original records.")


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name
          + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        raise AssertionError(name)


def t_parts_order_task_matches_the_shortfall_idiom():
    matched_ids = [found["id"] for found in suggestions.for_task(PARTS_ORDER_TASK)]
    check("the parts order task matches the shortfall idiom",
          "order-only-the-shortfall" in matched_ids, str(matched_ids))


def t_shortfall_idiom_names_the_comparison_and_the_in_stock_case():
    idiom = next(
        found for found in suggestions.SUGGESTIONS
        if found["id"] == "order-only-the-shortfall"
    )
    check("the idiom gives the right comparison",
        "needed > in_stock" in idiom["body"], idiom["body"])
    check("the idiom names the inverted comparison to avoid",
        "never `in_stock > 0`" in idiom["body"], idiom["body"])


def t_compare_step_prompt_carries_the_idiom():
    compare_step = PlanStep(
        id=3,
        instruction="I compare the needs from step 1 against the stock from step 2 and write parts-order-list.txt",
        done_when='"parts-order-list.txt" exists',
    )
    prompt = step_prompt._step_prompt(
        PARTS_ORDER_TASK, compare_step, [compare_step], ["parts-order-list.txt"], "", False, ""
    )
    check("the compare step's prompt carries the shortfall idiom",
        "order only what stock cannot cover" in prompt, prompt[-1200:])


def t_read_step_prompt_has_no_idiom():
    read_step = PlanStep(
        id=1,
        instruction='I read "parts-inventory.csv"',
        done_when="the output shows the stock",
    )
    prompt = step_prompt._step_prompt(
        PARTS_ORDER_TASK, read_step, [read_step], [], "", False, ""
    )
    check("a pure read step gets no idiom block",
        "Known idioms" not in prompt, prompt[-600:])


def t_unrelated_to_order_phrase_does_not_match():
    matches = suggestions.for_task(
        "Sort the sections to order them by date and explain how to order files."
    )
    matched_ids = [found["id"] for found in matches]
    check("generic 'to order' phrasing does not trigger the shortfall idiom",
        "order-only-the-shortfall" not in matched_ids, str(matched_ids))


def t_domain_shortfall_phrases_match():
    for phrase in ("parts to order", "items to order", "need to order", "order list"):
        matches = suggestions.for_task(f"Write a file showing the {phrase}.")
        matched_ids = [found["id"] for found in matches]
        check(f"domain phrase {phrase!r} matches shortfall idiom",
            "order-only-the-shortfall" in matched_ids, str(matched_ids))


def t_shortfall_idiom_does_not_hardcode_repair_job_layout():
    idiom = next(
        found for found in suggestions.SUGGESTIONS
        if found["id"] == "order-only-the-shortfall"
    )
    check("the idiom does not hardcode per-job rows",
        "Write every job with its part" not in idiom["body"], idiom["body"])


def t_shortfall_idiom_ties_each_ordered_part_to_its_job():
    idiom = next(
        found for found in suggestions.SUGGESTIONS
        if found["id"] == "order-only-the-shortfall"
    )
    check("the idiom asks for the job beside each ordered part",
        "the job it is for" in idiom["body"], idiom["body"])
    check("the job tie applies only when the needs come from jobs",
        "When the needs come from jobs" in idiom["body"], idiom["body"])
    check("the idiom no longer assumes every need is a repair",
        "item being repaired" not in idiom["body"], idiom["body"])


def t_shortfall_idiom_forbids_generic_or_self_referential_job_labels():
    rendered_idioms = suggestions.render(
        suggestions.for_task("Make a parts order list, what is in stock"))
    check("order idiom forbids a generic job label",
          "never a generic" in rendered_idioms, rendered_idioms)
    check("order idiom says copy the item name exactly",
          "exactly as its record writes it" in rendered_idioms,
          rendered_idioms)
    check("order idiom says the job is never the part itself",
          "never the part itself" in rendered_idioms, rendered_idioms)


def t_unrelated_task_adds_nothing():
    write_step = PlanStep(
        id=1,
        instruction='I write "hello.txt"',
        done_when='"hello.txt" exists',
    )
    prompt = step_prompt._step_prompt(
        "Write hello to hello.txt", write_step, [write_step], ["hello.txt"], "", False, ""
    )
    check("a task matching no idiom gets no idiom block",
        "Known idioms" not in prompt, prompt[-600:])


if __name__ == "__main__":
    for test_function in [
            t_parts_order_task_matches_the_shortfall_idiom,
            t_shortfall_idiom_names_the_comparison_and_the_in_stock_case,
            t_compare_step_prompt_carries_the_idiom,
            t_read_step_prompt_has_no_idiom,
            t_unrelated_to_order_phrase_does_not_match,
            t_domain_shortfall_phrases_match,
            t_shortfall_idiom_does_not_hardcode_repair_job_layout,
            t_shortfall_idiom_ties_each_ordered_part_to_its_job,
            t_shortfall_idiom_forbids_generic_or_self_referential_job_labels,
            t_unrelated_task_adds_nothing]:
        test_function()
    print("\nAll step idiom tests passed.")
