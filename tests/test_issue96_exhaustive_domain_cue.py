#!/usr/bin/env python3
"""Tests for issue #96: exhaustive cues that name a domain noun.

Field motivation (2026-12-17, Tomas Rivera's persona run): the task
asked for "the year for each appliance". Discovery listed all three
appliance records, read only two, and the final plan named
fridge-receipt.txt nowhere. Plan lint stayed silent because the
unaccounted_file warning only turned on for file vocabulary (list,
inventory, or all/every/each of the files), and "each appliance"
matches none of it. The run reported done with the fridge year
missing.

Tomas phrases requests in domain words, not file words. A quantifier
over a domain noun (each appliance, every vehicle, all appliances)
asks for an account of every item of that kind, so it must turn on
the same protections file vocabulary does: the unaccounted_file
warning at approval, and exhaustive (not sampling) discovery
steering. Temporal quantifiers (every morning, each day) ask for no
such account and stay sampling tasks.

Run: python3 tests/test_issue96_exhaustive_domain_cue.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import planlint, planner
from harness.planner import PlanStep

TOMAS_TASK = ("Which of my appliances is the oldest? Write the answer "
              "in a file for me, with the year for each appliance.")

APPLIANCE_FILES = ["dryer-manual.txt", "fridge-receipt.txt",
                   "washer-receipt.txt"]


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (f" -- {detail}" if detail and not cond else ""))
    if not cond:
        raise AssertionError(name)


def _steps(pairs):
    return [PlanStep(id=i + 1, instruction=when, done_when=then)
            for i, (when, then) in enumerate(pairs)]


def _unaccounted(task, steps, files=APPLIANCE_FILES):
    findings = planlint.lint_plan(task, steps, workspace_files=files)
    return [finding for finding in findings
            if finding.code == "unaccounted_file"]


def _plan_that_omits_the_fridge():
    return _steps([
        ("I read `dryer-manual.txt` and `washer-receipt.txt`",
         "the output shows the year for each appliance"),
        ("I write fleet-age.txt with the oldest appliance and the "
         "year for each appliance",
         '"fleet-age.txt" exists'),
    ])


def t_domain_noun_cue_warns_on_the_omitted_file():
    unaccounted = _unaccounted(TOMAS_TASK, _plan_that_omits_the_fridge())
    check("unaccounted_file fires once for 'year for each appliance'",
          len(unaccounted) == 1,
          f"{[(f.code, f.detail) for f in unaccounted]}")
    check("the warning names the omitted fridge record",
          "fridge-receipt.txt" in unaccounted[0].detail,
          unaccounted[0].detail)
    check("the warning stays advisory",
          unaccounted[0].level == "warn", unaccounted[0].level)


def t_domain_noun_quantifier_variants_warn():
    variant_tasks = [
        "Write the year for every appliance.",
        "Write the year of each appliance.",
        "Write every appliance and its year.",
        "Write all appliances and their years.",
        "Write the mileage for each vehicle.",
        "Write the year for each of the appliances.",
        "Write the year for each one of my appliances.",
        "Write the year for all our appliances.",
        "Write the year for all of our receipts.",
        "Write the year for all their invoices.",
        "Write the year for each other appliance.",
        "Write the year for every single appliance.",
        "Write the year for every single one of my appliances.",
        "Write the year for all other appliances.",
    ]
    for task in variant_tasks:
        unaccounted = _unaccounted(task, _plan_that_omits_the_fridge())
        check(f"domain-noun cue warns: {task[:44]}",
              len(unaccounted) == 1
              and "fridge-receipt.txt" in unaccounted[0].detail,
              f"{[(f.code, f.detail) for f in unaccounted]}")


def t_discovery_steering_is_exhaustive_for_domain_nouns():
    prompt = planner.build_discovery_prompt(TOMAS_TASK)
    lowered_prompt = prompt.lower()
    check("discovery requires a listing step for 'each appliance'",
          "listing step" in lowered_prompt, prompt)
    check("discovery accounts for every root file",
          "every file at the workspace root" in lowered_prompt, prompt)
    check("discovery rules out sampling",
          "sampling is not acceptable" in lowered_prompt, prompt)
    check("the sampling instruction is gone",
          "do not read everything" not in lowered_prompt, prompt)


def t_temporal_quantifiers_stay_sampling_tasks():
    temporal_tasks = [
        "Write a note about watering the garden every morning.",
        "Write a note about what to check each day this week.",
        "Write a note about the procedure for each step.",
        "Write a note accounting for every dollar.",
        "Write a note with the total for each year.",
        "Check every single day this week.",
        "Write a note confirming all his days are clear.",
        "Write a note confirming all its mornings are clear.",
        "Suggest an organization strategy for my house papers "
        "by category.",
    ]
    for task in temporal_tasks:
        unaccounted = _unaccounted(task, _plan_that_omits_the_fridge())
        check(f"no unaccounted warning: {task[:44]}",
              unaccounted == [],
              f"{[(f.code, f.detail) for f in unaccounted]}")
        prompt = planner.build_discovery_prompt(task)
        check(f"discovery keeps sampling guidance: {task[:44]}",
              "sampling is acceptable" in prompt.lower(), prompt)


def t_non_noun_all_and_reciprocal_phrases_stay_sampling_tasks():
    non_noun_tasks = [
        "Explain all this to me.",
        "Compare all of this and recommend one.",
        "Check the roof warranty, and tell me if all is well.",
        "Write a note covering all of us.",
        "Write a note confirming all as expected.",
        "Write a note confirming all was quiet.",
        "Write a note confirming all has been done.",
        "Write a note asking if it is all yes.",
        "Write a note confirming all his.",
        "Write a note confirming all its.",
        "Compare the two quotes to each other and pick one.",
        "Compare them with each other in a summary.",
    ]
    for task in non_noun_tasks:
        unaccounted = _unaccounted(task, _plan_that_omits_the_fridge())
        check(f"no unaccounted warning: {task[:44]}",
              unaccounted == [],
              f"{[(f.code, f.detail) for f in unaccounted]}")
        prompt = planner.build_discovery_prompt(task)
        check(f"discovery keeps sampling guidance: {task[:44]}",
              "sampling is acceptable" in prompt.lower(), prompt)


def t_listing_step_still_accounts_for_unnamed_files():
    steps = _steps([
        ("I list the files in the workspace",
         "the output lists the files"),
        ("I write fleet-age.txt with the year for each appliance",
         '"fleet-age.txt" exists'),
    ])
    check("a generic listing suppresses the domain-noun warning",
          _unaccounted(TOMAS_TASK, steps) == [])


def t_named_or_excluded_file_is_accounted_for():
    steps = _steps([
        ("I read `dryer-manual.txt` and `washer-receipt.txt`",
         "the output shows their years"),
        ("I note that fridge-receipt.txt is explicitly excluded",
         "the exclusion is recorded"),
        ("I write fleet-age.txt with the year for each appliance",
         '"fleet-age.txt" exists'),
    ])
    check("an explicitly excluded file draws no warning",
          _unaccounted(TOMAS_TASK, steps) == [])


if __name__ == "__main__":
    for test_function in [
            t_domain_noun_cue_warns_on_the_omitted_file,
            t_domain_noun_quantifier_variants_warn,
            t_discovery_steering_is_exhaustive_for_domain_nouns,
            t_temporal_quantifiers_stay_sampling_tasks,
            t_non_noun_all_and_reciprocal_phrases_stay_sampling_tasks,
            t_listing_step_still_accounts_for_unnamed_files,
            t_named_or_excluded_file_is_accounted_for]:
        test_function()
    print("\nAll issue #96 exhaustive domain-cue tests passed.")
