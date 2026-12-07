#!/usr/bin/env python3
"""Tests for the attested-compile warning (issue #37, warning first).

Field failure, daily persona run 2026-10-06: Marcus Bennett's plan
read three repair records in steps 1 and 2, then step 3 compiled
them into work_list.txt under a single generic Then,
`"work_list.txt" contains the compiled work list`, which matches no
verifier and is taken on trust. The compilation dropped every
customer and every status the task explicitly required, the run
reported done, and nothing anywhere flagged that the deliverable's
completeness rested entirely on attestation. The existence floor
(issue #22) passed because the file exists; covers/indexes could
not apply because there is no listing step and filename coverage
cannot express per-record field preservation anyway.

The warning solution, implemented first per the maintainer's
direction: a planlint WARN, attested_compile, when a step writes a
deliverable out of what earlier read steps gathered and every Then
clause guarding that deliverable is attested, so content
completeness resting entirely on trust is visible at approval.
Warnings never block and never trigger a planner retry; the
stronger field-preservation check is a separate, later decision.

Run: python3 tests/test_attested_compile_lint.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import gherkin, planlint, planner

MARCUS_TASK = ("Make a work list for my business: for each repair "
               "job, the customer, the item, and its status. Also "
               "list the music gear that needs attention before "
               "Saturday. Write it in a file I can keep, and do not "
               "change the original records.")

MARCUS_PLAN = """Feature: Business Work List Generation
  Scenario: Step 1 - Extract repair job details
    Intent: gather the customer, item, and status for each repair job
    When I read "repair-fender-amp.txt", "repair-mackie-mixer.txt", and "repair-yamaha-keyboard.txt"
    Then the output shows the content of the three repair files
  Scenario: Step 2 - Extract music gear attention list
    Intent: gather the music gear that needs attention before Saturday
    When I read "gig-gear-notes.txt"
    Then the output shows the content of the gig gear notes
  Scenario: Step 3 - Write the final work list
    Intent: write a single file containing all repair job details and music gear needing attention
    When I compile the repair job details and music gear notes and write the work list to work_list.txt
    Then "work_list.txt" contains the compiled work list
"""

TOMAS_TASK = "Make a list of my house papers and what each one is for."

TOMAS_PLAN = """Feature: House paper inventory
  Scenario: Step 1 - Read house insurance policy
    Intent: know the details of the house insurance policy for the inventory
    When I read "house-insurance-policy.txt"
    Then I know the details contained within the house insurance policy
  Scenario: Step 2 - Read property tax bill
    Intent: know the details of the property tax bill for the inventory
    When I read "property-tax-bill.txt"
    Then I know the details contained within the property tax bill
  Scenario: Step 3 - Read roof warranty
    Intent: know the details of the roof warranty for the inventory
    When I read "roof-warranty.txt"
    Then I know the details contained within the roof warranty
  Scenario: Step 4 - Read furnace receipt
    Intent: know the details of the furnace receipt for the inventory
    When I read "furnace-receipt.txt"
    Then I know the details contained within the furnace receipt
  Scenario: Step 5 - Read water heater manual
    Intent: know the details of the water heater manual for the inventory
    When I read "water-heater-manual.txt"
    Then I know the details contained within the water heater manual
  Scenario: Step 6 - Compile the house paper list
    Intent: make a list of my house papers and what each one is for
    When I compile a list of all house papers and their purposes from steps 1 through 5 and write the result to house_papers_list.txt
    Then "house_papers_list.txt" contains a list of all house papers and their purposes
"""

PRIYA_PLAN = """Feature: Create file audit index
  Scenario: Step 1 - List all files
    Intent: know exactly which files must be included in the audit index
    When I list the files in the workspace
    Then the output lists all files in the workspace
  Scenario: Step 2 - Create the audit index
    Intent: create audit-index.md listing every file with its exact filename and one-line description
    When I read each file listed in step 1 and write audit-index.md with each filename and a one-line description
    Then "audit-index.md" indexes the files from step 1
"""

# Issue #77: Daniel Okafor, daily user test 2026-11-25, board-pack
# contents scenario, on main 683870b. The compile step's Then names
# the deliverable first and then enumerates the six source files it
# describes, so the warning must name the deliverable, not the
# alphabetically-first source file.
DANIEL_TASK = ("List what is in this board pack based only on the "
               "filenames, with what each document appears to be for. "
               "Do not read the contents of the files. Write the list "
               "to pack-contents.md.")

DANIEL_PLAN = """Feature: Board Pack Inventory
  Scenario: Step 1 - List all board pack files
    Intent: know exactly which documents must be included in the inventory
    When I list the files in the current directory
    Then the output lists appendix-a-financials.pdf, appendix-b-rosters.pdf, board-agenda-may.pdf, budget-summary-2026.xlsx, chair-briefing.docx, and minutes-april.pdf
  Scenario: Step 2 - Compile the contents list
    Intent: list what is in this board pack based only on the filenames, with what each document appears to be for, without reading contents
    When I read the files listed in step 1 and write pack-contents.md with a description for each file based on its name
    Then "pack-contents.md" lists descriptions for appendix-a-financials.pdf, appendix-b-rosters.pdf, board-agenda-may.pdf, budget-summary-2026.xlsx, chair-briefing.docx, and minutes-april.pdf
  Scenario: Step 3 - Verify the final list
    Intent: ensure the final deliverable contains the required list of documents and their descriptions
    When I read "pack-contents.md"
    Then "pack-contents.md" contains entries for all six files listed in step 1
"""


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (f" -- {detail}" if detail and not cond else ""))
    if not cond:
        raise AssertionError(name)


def parse(text):
    parsed_plan, parse_error = gherkin.parse_feature(text)
    assert parsed_plan is not None, parse_error
    return planner.to_plan_steps(parsed_plan)


def warnings_for(task, plan_text):
    findings = planlint.lint_plan(task, parse(plan_text))
    return [finding for finding in findings if finding.code == "attested_compile"]


def t_marcus_plan_warns_on_the_compile_step():
    warnings = warnings_for(MARCUS_TASK, MARCUS_PLAN)
    check("exactly one attested-compile warning", len(warnings) == 1,
          str([(finding.step_id, finding.detail) for finding in warnings]))
    check("the warning is on the compile step", warnings[0].step_id == 3,
          str(warnings[0].step_id))
    check("the warning is warn level, never an error",
          warnings[0].level == "warn", warnings[0].level)
    check("the warning names the deliverable",
          "work_list.txt" in warnings[0].detail, warnings[0].detail)


def t_tomas_plan_warns_on_the_compile_step():
    warnings = warnings_for(TOMAS_TASK, TOMAS_PLAN)
    check("tomas compile step warns", len(warnings) == 1
          and warnings[0].step_id == 6,
          str([(finding.step_id, finding.code) for finding in warnings]))


def t_machine_checked_compile_does_not_warn():
    warnings = warnings_for("Create an audit index of the files.",
                            PRIYA_PLAN)
    check("indexes-guarded compile does not warn", warnings == [],
          str([(finding.step_id, finding.detail) for finding in warnings]))
    checked_plan = MARCUS_PLAN.replace(
        'Then "work_list.txt" contains the compiled work list',
        'Then "work_list.txt" contains "Repair Job Details"')
    warnings = warnings_for(MARCUS_TASK, checked_plan)
    check("a content-bearing clause on the deliverable silences it",
          warnings == [],
          str([(finding.step_id, finding.detail) for finding in warnings]))


def t_daniel_plan_names_the_deliverable_not_a_source():
    warnings = warnings_for(DANIEL_TASK, DANIEL_PLAN)
    check("daniel compile step warns once", len(warnings) == 1
          and warnings[0].step_id == 2,
          str([(finding.step_id, finding.code) for finding in warnings]))
    check("the warning names the deliverable pack-contents.md",
          "pack-contents.md" in warnings[0].detail, warnings[0].detail)
    check("the warning does not name a must-not-change source file",
          "appendix-a-financials.pdf" not in warnings[0].detail,
          warnings[0].detail)


def t_checked_deliverable_does_not_fall_back_to_source_files():
    contains_checked_plan = DANIEL_PLAN.replace(
        'Then "pack-contents.md" contains entries for all six files listed in step 1',
        'Then "pack-contents.md" contains "appendix-a-financials.pdf"')
    warnings = warnings_for(DANIEL_TASK, contains_checked_plan)
    check("contains-checked deliverable does not fall back to source files",
          warnings == [],
          str([(finding.step_id, finding.detail) for finding in warnings]))

    indexes_checked_plan = DANIEL_PLAN.replace(
        'Then "pack-contents.md" contains entries for all six files listed in step 1',
        'Then "pack-contents.md" indexes the files from step 1')
    warnings = warnings_for(DANIEL_TASK, indexes_checked_plan)
    check("indexes-checked deliverable does not fall back to source files",
          warnings == [],
          str([(finding.step_id, finding.detail) for finding in warnings]))


def t_fallback_to_done_when_mentions_when_no_leading_quoted_subject():
    unquoted_then_plan = """Feature: Summarize notes
  Scenario: Step 1 - Read notes
    When I read "alpha.txt" and "beta.txt"
    Then the output shows the note contents
  Scenario: Step 2 - Compile summary
    When I compile "alpha.txt" and "beta.txt" and write summary.txt
    Then summary.txt lists descriptions for alpha.txt and beta.txt
"""
    warnings = warnings_for("Summarize alpha.txt and beta.txt to summary.txt.",
                            unquoted_then_plan)
    check("unquoted prose Then falls back to done_when mentions",
          len(warnings) == 1 and warnings[0].step_id == 2,
          str([(finding.step_id, finding.detail) for finding in warnings]))
    check("done_when fallback warns on alphabetically-first mention",
          "alpha.txt" in warnings[0].detail,
          warnings[0].detail)

    unquoted_deliverable_only_plan = """Feature: Summarize notes
  Scenario: Step 1 - Read notes
    When I read "alpha.txt" and "beta.txt"
    Then the output shows the note contents
  Scenario: Step 2 - Compile summary
    When I compile "alpha.txt" and "beta.txt" and write summary.txt
    Then summary.txt lists descriptions for the files from step 1
"""
    warnings = warnings_for("Summarize notes to summary.txt.",
                            unquoted_deliverable_only_plan)
    check("unquoted Then naming only deliverable warns on summary.txt",
          len(warnings) == 1 and "summary.txt" in warnings[0].detail,
          str([(finding.step_id, finding.detail) for finding in warnings]))

    checked_deliverable_plan = unquoted_deliverable_only_plan + """  Scenario: Step 3 - Verify summary
    When I read "summary.txt"
    Then "summary.txt" contains "Summary"
"""
    warnings = warnings_for("Summarize notes to summary.txt.",
                            checked_deliverable_plan)
    check("checked done_when fallback does not fall through to When source mentions",
          warnings == [],
          str([(finding.step_id, finding.detail) for finding in warnings]))


def t_fallback_to_when_mentions_when_then_names_no_files():
    no_file_in_then_plan = """Feature: Compile report
  Scenario: Step 1 - Read source
    When I read "source-a.txt"
    Then the output shows the source contents
  Scenario: Step 2 - Write report
    When I compile the records from step 1 into report.md
    Then the compiled report is complete
"""
    warnings = warnings_for("Compile report.md from source-a.txt.",
                            no_file_in_then_plan)
    check("Then without file mentions falls back to When mentions",
          len(warnings) == 1 and warnings[0].step_id == 2
          and "report.md" in warnings[0].detail,
          str([(finding.step_id, finding.detail) for finding in warnings]))


def t_preservation_clause_in_then_not_treated_as_deliverable():
    preservation_only_then_plan = """Feature: Compile report safely
  Scenario: Step 1 - Read source
    When I read "alpha-source.txt"
    Then the output shows the source contents
  Scenario: Step 2 - Write report
    When I compile the notes into z-report.md
    Then "alpha-source.txt" remains unchanged
"""
    warnings = warnings_for("Compile z-report.md without changing alpha-source.txt.",
                            preservation_only_then_plan)
    check("preservation-only Then falls back to When deliverable, not preserved source",
          len(warnings) == 1 and warnings[0].step_id == 2
          and "z-report.md" in warnings[0].detail
          and "alpha-source.txt" not in warnings[0].detail,
          str([(finding.step_id, finding.detail) for finding in warnings]))


def t_no_earlier_reads_no_warning():
    single_step_plan = """Feature: Write a note
  Scenario: Step 1 - Write the note
    When I write the note to note.txt
    Then "note.txt" contains the note
"""
    warnings = warnings_for("Write a note in a file.", single_step_plan)
    check("a lone write step does not warn", warnings == [],
          str([(finding.step_id, finding.detail) for finding in warnings]))
    no_reads_plan = """Feature: Two writes
  Scenario: Step 1 - Write the draft
    When I write the draft to draft.txt
    Then "draft.txt" exists
  Scenario: Step 2 - Write the final
    When I compile the final version and write it to final.txt
    Then "final.txt" contains the final version
"""
    warnings = warnings_for("Write the final version in a file.", no_reads_plan)
    check("no earlier read steps, no warning", warnings == [],
          str([(finding.step_id, finding.detail) for finding in warnings]))


def main():
    t_marcus_plan_warns_on_the_compile_step()
    t_tomas_plan_warns_on_the_compile_step()
    t_daniel_plan_names_the_deliverable_not_a_source()
    t_checked_deliverable_does_not_fall_back_to_source_files()
    t_fallback_to_done_when_mentions_when_no_leading_quoted_subject()
    t_fallback_to_when_mentions_when_then_names_no_files()
    t_preservation_clause_in_then_not_treated_as_deliverable()
    t_machine_checked_compile_does_not_warn()
    t_no_earlier_reads_no_warning()
    print("\nAll attested-compile warning tests passed.")


if __name__ == "__main__":
    main()
