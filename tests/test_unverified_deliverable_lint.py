#!/usr/bin/env python3
"""Tests for the unverified-deliverable blocking error (verifiable plans).

Field evidence, daily persona runs and the v0.8.9 evaluation, Dec 2026:
the model can write verifiable plans and sometimes does (Maya and Priya
both passed genuinely verified in the Dec 7 re-run evaluation), but the
same scenarios flip day to day. Maya's docs-index plan carries a
verifiable completeness check on some days and only attested prose on
others: attested prose such as Priya's single aggregate count clause,
"has three entries, one for each file from step 1", which matches no
verifier and rests entirely on trust. (Maya's joined per-item clause
is the per-item error's shape since issue #89.) The daily runner's
review refuses such plans, but the production harness has no
equivalent gate: a plan that parses is accepted on the second
attempt even with ERROR findings, and the
attested_compile finding is only a WARN.

The gate, Slice 1 of the verifiable-plans plan: a planlint ERROR,
unverified_deliverable, when a step produces a deliverable file from
what earlier steps gathered and every Then clause guarding it is on
trust. The error triggers the one planner retry with feedback naming
the clause form to use, and a plan that still carries it on attempt 2
is rejected instead of accepted.

Field evidence, Dec 12, 2026: the first feedback wording offered a
menu of four clause forms with conditionals, and the model repaired
0 of 9 Marcus parts-order plans under it (8 rejected on attempt 2,
1 accepted with a vacuous preserves clause). Replacing the menu with
one exact clause to copy, chosen by how the sources were gathered,
produced 7 proper plans in 9 trials. Listing-shaped gathers get an
indexes clause; named-record reads get a preserves clause naming
the record fields the planner prompt teaches. The feedback tells
the model to fix only the compile step and keep every other step
and clause exactly as written.

Run: python3 tests/test_unverified_deliverable_lint.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import gherkin, planlint, planner, verify
from harness.config import Config

MAYA_TASK = ("Make a docs index: for each of api-notes.md, deploy.md, "
             "and setup.md, an entry with the exact filename and a "
             "one-line description of what the document is about. "
             "Write it to docs-index.md.")

# Exact Nov 2 Maya step 2 Then: three per-item entry segments joined
# into one clause, no parsed verifier. Counting clauses put it below
# the per-item threshold (issue #89); counting segments fires the
# per-item error, which suppresses this gate's error for the same
# step and target, one flaw one finding.
MAYA_PLAN = """Feature: Docs index
  Scenario: Step 1 - List the documents
    Intent: know exactly which documents must be included in the index
    When I list the files in the workspace
    Then the output lists api-notes.md, deploy.md, and setup.md
  Scenario: Step 2 - Write the docs index
    Intent: write docs-index.md with one entry per document
    When I write docs-index.md with one entry for each file from step 1
    Then "docs-index.md" has one entry for api-notes.md and one entry for deploy.md and one entry for setup.md, where each entry contains the exact filename and a one-line description of what the document is about
"""

PRIYA_TASK = ("Create an audit index of the files, listing every file "
              "with its exact filename and one-line description. "
              "Write it to audit-index.md.")

# Priya's single attested count clause, recorded since Oct 30: the plan
# carries only an attested count clause and is rejected by the daily
# runner's review.
PRIYA_ATTESTED_PLAN = """Feature: Create file audit index
  Scenario: Step 1 - List all files
    Intent: know exactly which files must be included in the audit index
    When I list the files in the workspace
    Then the output lists all files in the workspace
  Scenario: Step 2 - Create the audit index
    Intent: create audit-index.md listing every file with its exact filename and one-line description
    When I read each file listed in step 1 and write audit-index.md with each filename and a one-line description
    Then "audit-index.md" has three entries, one for each file from step 1
"""

# The same Priya plan with a genuine indexes clause: machine-checked,
# so the gate stays silent.
PRIYA_CHECKED_PLAN = PRIYA_ATTESTED_PLAN.replace(
    'Then "audit-index.md" has three entries, one for each file from step 1',
    'Then "audit-index.md" indexes the files from step 1')

# Two per-item clauses against one target: the per-item ERROR fires,
# and the new error must not double-report the same flaw.
PER_ITEM_PLAN = """Feature: Docs index
  Scenario: Step 1 - List the documents
    Intent: know exactly which documents must be included in the index
    When I list the files in the workspace
    Then the output lists api-notes.md and deploy.md
  Scenario: Step 2 - Write the docs index
    Intent: write docs-index.md with one entry per document
    When I write docs-index.md with one entry for each file from step 1
    Then "docs-index.md" has one entry for api-notes.md
    Then "docs-index.md" has one entry for deploy.md
"""

COMPILE_TASK = ("Compile alpha.txt and beta.txt into compiled-list.txt with "
                "the customer, item, and status of each record.")

COMPILE_PLAN = """Feature: Compile a list
  Scenario: Step 1 - Read the sources
    When I read "alpha.txt" and "beta.txt"
    Then the output shows the contents of alpha.txt and beta.txt
  Scenario: Step 2 - Compile the list
    When I compile the contents and write the list to compiled-list.txt
    Then "compiled-list.txt" contains the compiled list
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


def findings_for(task, plan_text, code):
    findings = planlint.lint_plan(task, parse(plan_text))
    return [finding for finding in findings if finding.code == code]


def t_maya_single_clause_plan_is_an_error():
    errors = findings_for(MAYA_TASK, MAYA_PLAN,
                          "per_item_instead_of_indexes")
    check("maya joined-segment plan fires the per-item error once",
          len(errors) == 1,
          str([(finding.step_id, finding.detail) for finding in errors]))
    check("maya joined-segment plan does not double-report unverified",
          findings_for(MAYA_TASK, MAYA_PLAN,
                       "unverified_deliverable") == [])
    check("the error is on the compile step", errors[0].step_id == 2,
          str(errors[0].step_id))
    check("the error is error level, it blocks",
          errors[0].level == "error", errors[0].level)
    check("the error names the deliverable",
          "docs-index.md" in errors[0].detail, errors[0].detail)
    check("the feedback gives one exact indexes clause to copy",
          'Then "docs-index.md" indexes the files from step 1'
          in errors[0].detail, errors[0].detail)
    check("the feedback offers no menu of clause forms",
          "accounts for" not in errors[0].detail
          and "preserves" not in errors[0].detail, errors[0].detail)
    check("the feedback scopes the fix to this step",
          "Fix only this step" in errors[0].detail, errors[0].detail)


def t_priya_single_count_clause_plan_is_an_error():
    errors = findings_for(PRIYA_TASK, PRIYA_ATTESTED_PLAN,
                          "unverified_deliverable")
    check("priya single-clause plan fires once", len(errors) == 1
          and errors[0].step_id == 2,
          str([(finding.step_id, finding.code) for finding in errors]))
    check("the error names audit-index.md",
          "audit-index.md" in errors[0].detail, errors[0].detail)


def t_compile_step_with_all_attested_thens_is_an_error():
    errors = findings_for(COMPILE_TASK, COMPILE_PLAN,
                          "unverified_deliverable")
    check("compile step fires once", len(errors) == 1
          and errors[0].step_id == 2,
          str([(finding.step_id, finding.code) for finding in errors]))
    check("the error names compiled-list.txt",
          "compiled-list.txt" in errors[0].detail, errors[0].detail)
    check("named-record reads get one exact preserves clause to copy",
          'Then "compiled-list.txt" preserves customer, item, and '
          'status from step 1' in errors[0].detail, errors[0].detail)


def t_machine_checked_compile_does_not_fire():
    errors = findings_for(PRIYA_TASK, PRIYA_CHECKED_PLAN,
                          "unverified_deliverable")
    check("indexes-guarded compile does not fire", errors == [],
          str([(finding.step_id, finding.detail) for finding in errors]))
    checked_plan = COMPILE_PLAN.replace(
        'Then "compiled-list.txt" contains the compiled list',
        'Then "compiled-list.txt" contains "alpha.txt"')
    errors = findings_for(COMPILE_TASK, checked_plan,
                          "unverified_deliverable")
    check("a content-bearing clause on the deliverable silences it",
          errors == [],
          str([(finding.step_id, finding.detail) for finding in errors]))


def t_prose_only_step_with_no_gathered_sources_does_not_fire():
    single_step_plan = """Feature: Write a note
  Scenario: Step 1 - Write the note
    When I write the note to note.txt
    Then "note.txt" contains the note
"""
    errors = findings_for("Write a note in a file.", single_step_plan,
                          "unverified_deliverable")
    check("a lone write step does not fire", errors == [],
          str([(finding.step_id, finding.detail) for finding in errors]))
    no_reads_plan = """Feature: Two writes
  Scenario: Step 1 - Write the draft
    When I write the draft to draft.txt
    Then "draft.txt" exists
  Scenario: Step 2 - Write the final
    When I compile the final version and write it to final.txt
    Then "final.txt" contains the final version
"""
    errors = findings_for("Write the final version in a file.",
                          no_reads_plan, "unverified_deliverable")
    check("no earlier read steps, no error", errors == [],
          str([(finding.step_id, finding.detail) for finding in errors]))


def t_per_item_plan_fires_only_the_per_item_error():
    errors = findings_for(MAYA_TASK, PER_ITEM_PLAN,
                          "unverified_deliverable")
    check("per-item plan does not fire the new error", errors == [],
          str([(finding.step_id, finding.detail) for finding in errors]))
    per_item = findings_for(MAYA_TASK, PER_ITEM_PLAN,
                            "per_item_instead_of_indexes")
    check("per-item plan still fires the per-item error",
          len(per_item) == 1 and per_item[0].step_id == 2,
          str([(finding.step_id, finding.code) for finding in per_item]))


def t_retry_feedback_gives_one_exact_clause_to_copy():
    errors = findings_for(PRIYA_TASK, PRIYA_ATTESTED_PLAN,
                          "unverified_deliverable")
    detail = errors[0].detail
    indexes_clause = '"audit-index.md" indexes the files from step 1'
    check("listing-shaped gather gets the exact indexes clause",
          f"Then {indexes_clause}" in detail
          and verify.parse_then(indexes_clause)
          == ("indexes", "audit-index.md", None),
          detail)
    check("feedback keeps every other step untouched",
          "Keep every other step and clause exactly as written"
          in detail, detail)

    three_step_plan = """Feature: Multi-step gather then compile
  Scenario: Step 1 - List files
    When I list the files in the workspace
    Then the output lists alpha.txt and beta.txt
  Scenario: Step 2 - Read files
    When I read "alpha.txt" and "beta.txt"
    Then the output shows the contents
  Scenario: Step 3 - Compile summary
    When I compile the notes and write summary.md
    Then "summary.md" contains the compiled summary
"""
    step3_errors = findings_for("Compile alpha.txt and beta.txt into summary.md with the customer, item, and status of each record.",
                                three_step_plan, "unverified_deliverable")
    preserves_clause = ('"summary.md" preserves customer, item, and '
                        'status from step 2')
    check("named-record reads win over the listing for the clause form",
          len(step3_errors) == 1
          and f"Then {preserves_clause}" in step3_errors[0].detail
          and verify.parse_then(preserves_clause)
          == ("preserves", "summary.md", None),
          str([finding.detail for finding in step3_errors]))


def t_multi_step_reads_preserve_all_read_steps():
    two_read_plan = """Feature: Work list
  Scenario: Step 1 - Read repair notes
    When I read "repair-amp.txt" and "repair-mixer.txt"
    Then the output shows the repair notes
  Scenario: Step 2 - Read gear notes
    When I read "gig-gear.txt"
    Then the output shows the gear notes
  Scenario: Step 3 - Write work list
    When I compile the notes and write work_list.txt
    Then "work_list.txt" contains the work list
"""
    errors = findings_for("Compile work_list.txt with the customer, item, and status of each job.",
                          two_read_plan, "unverified_deliverable")
    two_clause = '"work_list.txt" preserves customer, item, and status from steps 1 and 2'
    check("two read steps emit steps 1 and 2",
          len(errors) == 1 and f"Then {two_clause}" in errors[0].detail
          and verify.parse_then(two_clause) == ("preserves", "work_list.txt", None)
          and verify._refs_in(two_clause) == [1, 2],
          str([finding.detail for finding in errors]))

    five_read_plan = """Feature: House paper inventory
  Scenario: Step 1 - Read policy
    When I read "house-insurance-policy.txt"
    Then I know the policy details
  Scenario: Step 2 - Read tax bill
    When I read "property-tax-bill.txt"
    Then I know the tax details
  Scenario: Step 3 - Read roof warranty
    When I read "roof-warranty.txt"
    Then I know the roof details
  Scenario: Step 4 - Read furnace receipt
    When I read "furnace-receipt.txt"
    Then I know the furnace details
  Scenario: Step 5 - Read water heater manual
    When I read "water-heater-manual.txt"
    Then I know the manual details
  Scenario: Step 6 - Compile inventory
    When I compile all details and write house_papers_list.txt
    Then "house_papers_list.txt" contains the inventory
"""
    five_errors = findings_for("Inventory house papers with the name, date, and amount of each paper.",
                               five_read_plan, "unverified_deliverable")
    five_clause = '"house_papers_list.txt" preserves name, date, and amount from steps 1 through 5'
    check("five read steps keep all intermediate steps via steps 1 through 5",
          len(five_errors) == 1 and f"Then {five_clause}" in five_errors[0].detail
          and verify.parse_then(five_clause) == ("preserves", "house_papers_list.txt", None)
          and verify._refs_in(five_clause) == [1, 2, 3, 4, 5],
          str([finding.detail for finding in five_errors]))

    list_then_two_reads_plan = """Feature: Multi-step list then reads
  Scenario: Step 1 - List files
    When I list the files in the workspace
    Then the output lists alpha.txt and beta.txt
  Scenario: Step 2 - Read alpha
    When I read "alpha.txt"
    Then the output shows alpha
  Scenario: Step 3 - Read beta
    When I read "beta.txt"
    Then the output shows beta
  Scenario: Step 4 - Compile summary
    When I compile the notes and write summary.md
    Then "summary.md" contains the compiled summary
"""
    list_read_errors = findings_for("Compile alpha.txt and beta.txt into summary.md with the customer, item, and status of each record.",
                                    list_then_two_reads_plan, "unverified_deliverable")
    list_read_clause = '"summary.md" preserves customer, item, and status from steps 2 and 3'
    check("list-then-multi-read points only to the read steps",
          len(list_read_errors) == 1 and f"Then {list_read_clause}" in list_read_errors[0].detail
          and verify._refs_in(list_read_clause) == [2, 3],
          str([finding.detail for finding in list_read_errors]))

    non_contiguous_plan = """Feature: Non-contiguous reads
  Scenario: Step 1 - Read alpha
    When I read "alpha.txt"
    Then the output shows alpha
  Scenario: Step 2 - Create folder
    When I create the folder "out"
    Then "out" exists
  Scenario: Step 3 - Read beta
    When I read "beta.txt"
    Then the output shows beta
  Scenario: Step 4 - Read gamma
    When I read "gamma.txt"
    Then the output shows gamma
  Scenario: Step 5 - Compile summary
    When I compile the notes and write out/summary.md
    Then "out/summary.md" contains the summary
"""
    gap_errors = findings_for("Compile a summary with the customer, item, and status of each record.",
                              non_contiguous_plan, "unverified_deliverable")
    gap_clause = '"out/summary.md" preserves customer, item, and status from steps 1, 3, and 4'
    check("non-contiguous read steps format as Oxford comma list",
          len(gap_errors) == 1 and f"Then {gap_clause}" in gap_errors[0].detail
          and verify._refs_in(gap_clause) == [1, 3, 4],
          str([finding.detail for finding in gap_errors]))


def t_multi_clause_compile_step_scopes_replacement_to_target():
    multi_clause_plan = """Feature: Work list
  Scenario: Step 1 - Read repair note
    When I read "repair-amp.txt"
    Then the output shows the repair note
  Scenario: Step 2 - Write work list without changing source
    When I compile the repair note and write work_list.txt
    Then "work_list.txt" contains the work list
    Then "repair-amp.txt" remains unchanged
"""
    errors = findings_for("Write work_list.txt with the customer, item, and status of each job, without changing repair-amp.txt.",
                          multi_clause_plan, "unverified_deliverable")
    check("feedback scopes replacement to the target deliverable Then clause(s)",
          len(errors) == 1
          and 'replace the Then clause(s) for "work_list.txt"' in errors[0].detail,
          str([finding.detail for finding in errors]))


def t_per_item_unquoted_target_and_multi_mention_suppress():
    unquoted_target_plan = """Feature: Docs index
  Scenario: Step 1 - List the documents
    When I list the files in the workspace
    Then the output lists api-notes.md and deploy.md
  Scenario: Step 2 - Write the docs index
    When I write docs-index.md with one entry for each file from step 1
    Then docs-index.md has one entry for api-notes.md
    Then docs-index.md has one entry for deploy.md
"""
    check("unquoted per-item plan suppresses unverified_deliverable",
          findings_for(MAYA_TASK, unquoted_target_plan, "unverified_deliverable") == [],
          str([finding.detail for finding in findings_for(
              MAYA_TASK, unquoted_target_plan, "unverified_deliverable")]))
    check("unquoted per-item plan fires per_item_instead_of_indexes",
          len(findings_for(MAYA_TASK, unquoted_target_plan, "per_item_instead_of_indexes")) == 1)

    multi_mention_plan = """Feature: Docs index
  Scenario: Step 1 - List the documents
    When I list the files in the workspace
    Then the output lists api-notes.md and deploy.md
  Scenario: Step 2 - Write the docs index
    When I write docs-index.md with one entry for each file from step 1
    Then "docs-index.md" has one entry for api-notes.md
    Then "docs-index.md" has one entry for deploy.md
    Then "api-notes.md" is summarized inside "docs-index.md"
"""
    check("multi-mention per-item plan suppresses unverified_deliverable",
          findings_for(MAYA_TASK, multi_mention_plan, "unverified_deliverable") == [],
          str([finding.detail for finding in findings_for(
              MAYA_TASK, multi_mention_plan, "unverified_deliverable")]))
    check("multi-mention per-item plan fires per_item_instead_of_indexes",
          len(findings_for(MAYA_TASK, multi_mention_plan, "per_item_instead_of_indexes")) == 1)


def t_later_preserves_clause_silences_unverified_deliverable():
    later_preserves_plan = """Feature: Work list
  Scenario: Step 1 - Read repair notes
    When I read "repair-amp.txt"
    Then the output shows the repair fields
  Scenario: Step 2 - Write work list
    When I compile the repair fields and write work_list.txt
    Then "work_list.txt" contains the compiled work list
  Scenario: Step 3 - Verify preserved fields
    When I inspect "work_list.txt"
    Then "work_list.txt" preserves customer, item, and status from step 1
"""
    errors = findings_for("Compile repair-amp.txt into work_list.txt preserving customer, item, and status.",
                          later_preserves_plan, "unverified_deliverable")
    check("later-step preserves clause silences unverified_deliverable",
          errors == [],
          str([(finding.step_id, finding.detail) for finding in errors]))


def t_preserves_extracts_fields_from_task_and_intent():
    volunteer_plan = """Feature: Volunteer roster
  Scenario: Step 1 - Read sign-up sheets
    When I read "signup-a.txt" and "signup-b.txt"
    Then the output shows the sign-up records
  Scenario: Step 2 - Write roster
    When I write roster.txt with one entry per volunteer from step 1
    Then "roster.txt" contains the volunteer roster
"""
    volunteer_task = (
        "Make a volunteer roster from the sign-up sheets: each entry gives "
        "the volunteer, the role, and the shift, but no phone numbers"
    )
    volunteer_errors = findings_for(volunteer_task, volunteer_plan, "unverified_deliverable")
    volunteer_clause = '"roster.txt" preserves volunteer, role, and shift from step 1'
    check("volunteer task extracts volunteer, role, and shift (excluding phone numbers)",
          len(volunteer_errors) == 1
          and f"Then {volunteer_clause}" in volunteer_errors[0].detail
          and "phone" not in volunteer_errors[0].detail.lower()
          and verify.parse_then(volunteer_clause) == ("preserves", "roster.txt", None),
          str([finding.detail for finding in volunteer_errors]))

    appliance_plan = """Feature: Oldest appliance
  Scenario: Step 1 - Read manuals
    When I read "dryer-manual.txt" and "fridge-receipt.txt"
    Then the output shows the appliance years
  Scenario: Step 2 - Write summary
    When I write oldest-appliance.txt with the oldest appliance and each year
    Then "oldest-appliance.txt" contains the summary
"""
    appliance_task = (
        "Which of my appliances is the oldest? Write the answer in a file "
        "for me, with the year for each appliance."
    )
    appliance_errors = findings_for(appliance_task, appliance_plan, "unverified_deliverable")
    appliance_clause = '"oldest-appliance.txt" preserves year from step 1'
    check("appliance task extracts year",
          len(appliance_errors) == 1
          and f"Then {appliance_clause}" in appliance_errors[0].detail
          and verify.parse_then(appliance_clause) == ("preserves", "oldest-appliance.txt", None),
          str([finding.detail for finding in appliance_errors]))

    mileage_plan = """Feature: Fleet mileage
  Scenario: Step 1 - Read vehicle logs
    When I read "van-log.txt" and "truck-log.txt"
    Then the output shows the mileage for each vehicle
  Scenario: Step 2 - Write report
    Intent: write the vehicle with the highest mileage and the mileage for each vehicle to a file
    When I write fleet-mileage.txt with the report
    Then "fleet-mileage.txt" contains the fleet report
"""
    mileage_task = (
        "Which vehicle in this fleet has the highest mileage? Write the answer "
        "in a file, with the mileage for each vehicle"
    )
    mileage_errors = findings_for(mileage_task, mileage_plan, "unverified_deliverable")
    mileage_clause = '"fleet-mileage.txt" preserves mileage from step 1'
    check("fleet mileage task extracts mileage",
          len(mileage_errors) == 1
          and f"Then {mileage_clause}" in mileage_errors[0].detail
          and verify.parse_then(mileage_clause) == ("preserves", "fleet-mileage.txt", None),
          str([finding.detail for finding in mileage_errors]))

    intent_only_plan = """Feature: Onboarding roster
  Scenario: Step 1 - Read forms
    Intent: gather the employee, department, and start date for each person
    When I read "form-a.txt" and "form-b.txt"
    Then the output shows the onboarding details
  Scenario: Step 2 - Write roster
    When I compile the details into roster.txt
    Then "roster.txt" contains the onboarding roster
"""
    intent_errors = findings_for("Compile the onboarding forms into roster.txt.",
                                 intent_only_plan, "unverified_deliverable")
    intent_clause = '"roster.txt" preserves employee, department, and start date from step 1'
    check("read-step Intent supplies fields when task names none",
          len(intent_errors) == 1
          and f"Then {intent_clause}" in intent_errors[0].detail
          and verify.parse_then(intent_clause) == ("preserves", "roster.txt", None),
          str([finding.detail for finding in intent_errors]))


def t_preserves_handles_multiple_introducers_modifiers_and_non_field_nouns():
    later_intro_plan = """Feature: Volunteer roster
  Scenario: Step 1 - Read sign-up sheets
    When I read "signup-a.txt" and "signup-b.txt"
    Then the output shows the sign-up records
  Scenario: Step 2 - Write roster
    When I write roster.txt from step 1
    Then "roster.txt" contains the volunteer roster
"""
    later_intro_task = (
        "Write a file with a summary: each entry gives volunteer, role, and shift."
    )
    later_errors = findings_for(later_intro_task, later_intro_plan, "unverified_deliverable")
    later_clause = '"roster.txt" preserves volunteer, role, and shift from step 1'
    check("later introducer succeeds when earlier 'with' introducer fails",
          len(later_errors) == 1
          and f"Then {later_clause}" in later_errors[0].detail,
          str([finding.detail for finding in later_errors]))

    trailing_modifier_plan = """Feature: Invoice summary
  Scenario: Step 1 - Read invoices
    When I read "inv-1.txt" and "inv-2.txt"
    Then the output shows the invoices
  Scenario: Step 2 - Write summary
    When I write invoices.txt from step 1
    Then "invoices.txt" contains the invoice summary
"""
    trailing_modifier_task = (
        "Compile invoices.txt: each entry gives name, amount, and due date, "
        "sorted by date, in chronological order."
    )
    modifier_errors = findings_for(trailing_modifier_task, trailing_modifier_plan, "unverified_deliverable")
    modifier_clause = '"invoices.txt" preserves name, amount, and due date from step 1'
    check("trailing sort/order phrasing preserves leading fields",
          len(modifier_errors) == 1
          and f"Then {modifier_clause}" in modifier_errors[0].detail,
          str([finding.detail for finding in modifier_errors]))

    mixed_non_field_plan = """Feature: Book list
  Scenario: Step 1 - Read books
    When I read "book-1.txt" and "book-2.txt"
    Then the output shows the book records
  Scenario: Step 2 - Write book list
    When I write books.txt from step 1
    Then "books.txt" contains the book list
"""
    mixed_non_field_task = (
        "Write books.txt: each entry gives title, summary, and author."
    )
    mixed_errors = findings_for(mixed_non_field_task, mixed_non_field_plan, "unverified_deliverable")
    mixed_clause = '"books.txt" preserves title and author from step 1'
    check("non-field noun in list is skipped instead of dropping valid fields",
          len(mixed_errors) == 1
          and f"Then {mixed_clause}" in mixed_errors[0].detail,
          str([finding.detail for finding in mixed_errors]))


def t_filenames_only_constraint_suggests_accounts_for_instead_of_indexes():
    daniel_task = (
        "List what is in this board pack based only on the filenames, with "
        "what each document appears to be for. Do not read the contents of "
        "the files. Write the list to pack-contents.md."
    )
    daniel_plan = """Feature: Board Pack Inventory
  Scenario: Step 1 - List files
    When I list the files in the current directory
    Then the output lists appendix-a.pdf and minutes-april.pdf
  Scenario: Step 2 - Write pack contents
    Intent: list what is in this board pack based only on the filenames, without reading contents
    When I write pack-contents.md from the names in step 1
    Then "pack-contents.md" lists descriptions for all files
"""
    daniel_errors = findings_for(daniel_task, daniel_plan, "unverified_deliverable")
    accounts_clause = '"pack-contents.md" accounts for the files from step 1'
    check("do-not-read task suggests accounts for instead of indexes",
          len(daniel_errors) == 1
          and f"Then {accounts_clause}" in daniel_errors[0].detail
          and "indexes" not in daniel_errors[0].detail
          and verify.parse_then(accounts_clause) == ("accounts_for", "pack-contents.md", None),
          str([finding.detail for finding in daniel_errors]))

    without_reading_task = (
        "Suggest an organization strategy for these documents without reading "
        "their contents. Write it to org.md."
    )
    org_plan = """Feature: Organization strategy
  Scenario: Step 1 - List files
    When I list the files in the folder
    Then the output lists the documents
  Scenario: Step 2 - Write strategy
    When I write org.md from the filenames in step 1
    Then "org.md" contains the organization strategy
"""
    org_errors = findings_for(without_reading_task, org_plan, "unverified_deliverable")
    check("without-reading task suggests accounts for",
          len(org_errors) == 1
          and 'Then "org.md" accounts for the files from step 1' in org_errors[0].detail
          and "indexes" not in org_errors[0].detail,
          str([finding.detail for finding in org_errors]))

    intent_constrained_plan = """Feature: Organization strategy
  Scenario: Step 1 - List files
    When I list the files in the folder
    Then the output lists the documents
  Scenario: Step 2 - Write strategy
    Intent: organize based only on the filenames, without reading contents
    When I write org.md from step 1
    Then "org.md" contains the organization strategy
"""
    intent_errors = findings_for("Create org.md for these documents.",
                                 intent_constrained_plan, "unverified_deliverable")
    check("compile-step Intent constraint suggests accounts for",
          len(intent_errors) == 1
          and 'Then "org.md" accounts for the files from step 1' in intent_errors[0].detail,
          str([finding.detail for finding in intent_errors]))


def _scripted(responses):
    seen_messages = []

    def fake(messages, tool_defs):
        seen_messages.append(list(messages))
        return responses[len(seen_messages) - 1]
    return fake, seen_messages


def t_request_plan_rejects_the_flawed_plan_on_attempt_two():
    workspace = tempfile.mkdtemp(prefix="unverified-deliverable-test-")
    try:
        config = Config(workspace=workspace)
        fake, seen_messages = _scripted([
            {"role": "assistant", "content": PRIYA_ATTESTED_PLAN},
            {"role": "assistant", "content": PRIYA_ATTESTED_PLAN},
        ])
        text, error = planner.request_plan(
            PRIYA_TASK, ["list_dir", "write_file"], fake, config)
        check("the flawed plan is rejected", text is None and error,
              str(text))
        check("the rejection names the step", "Step 2" in error, error)
        check("the rejection names the deliverable",
              "audit-index.md" in error, error)
        check("the rejection names verifiability",
              "machine-checkable" in error or "on trust" in error, error)
        check("the model was asked twice", len(seen_messages) == 2,
              str(len(seen_messages)))
        retry_feedback = seen_messages[1][-1]["content"]
        check("the retry feedback gives the exact clause to copy",
              'Then "audit-index.md" indexes the files from step 1'
              in retry_feedback, retry_feedback[:400])
    finally:
        shutil.rmtree(workspace)


def t_request_plan_accepts_the_corrected_plan():
    workspace = tempfile.mkdtemp(prefix="unverified-deliverable-test-")
    try:
        config = Config(workspace=workspace)
        fake, seen_messages = _scripted([
            {"role": "assistant", "content": MAYA_PLAN},
            {"role": "assistant", "content": PRIYA_CHECKED_PLAN.replace(
                "audit-index.md", "docs-index.md").replace(
                "audit index", "docs index")},
        ])
        text, steps = planner.request_plan(
            MAYA_TASK, ["list_dir", "write_file"], fake, config)
        check("the corrected plan is accepted",
              text is not None and isinstance(steps, list), str(steps))
        check("the retry happened", len(seen_messages) == 2,
              str(len(seen_messages)))
    finally:
        shutil.rmtree(workspace)


def t_request_plan_still_accepts_other_errors_on_attempt_two():
    dangling_plan = """Feature: Greeting
  Scenario: Step 1 - Write greeting
    When I write "Hello" to hello.txt
    Then the file "greeting.txt" contains exactly "Hello"
"""
    workspace = tempfile.mkdtemp(prefix="unverified-other-errors-test-")
    try:
        config = Config(workspace=workspace)
        fake, seen_messages = _scripted([
            {"role": "assistant", "content": dangling_plan},
            {"role": "assistant", "content": dangling_plan},
        ])
        text, steps = planner.request_plan(
            'Write "Hello" to hello.txt', ["write_file"], fake, config)
        check("request_plan still accepts dangling_file on attempt 2",
              text is not None and isinstance(steps, list) and len(seen_messages) == 2,
              str(steps))

    finally:
        shutil.rmtree(workspace)


def _assert_per_item_plan_rejected_on_attempt_two(name, plan_text):
    workspace = tempfile.mkdtemp(prefix="per-item-gate-test-")
    try:
        config = Config(workspace=workspace)
        fake, seen_messages = _scripted([
            {"role": "assistant", "content": plan_text},
            {"role": "assistant", "content": plan_text},
        ])
        text, error = planner.request_plan(
            MAYA_TASK, ["list_dir", "write_file"], fake, config)
        check(f"{name}: rejected on attempt 2", text is None and error,
              str(text))
        check(f"{name}: rejection names the deliverable",
              "docs-index.md" in error, error)
        check(f"{name}: rejection names verifiability",
              "on trust" in error, error)
        check(f"{name}: the model was asked twice",
              len(seen_messages) == 2, str(len(seen_messages)))
    finally:
        shutil.rmtree(workspace)


def t_request_plan_rejects_the_maya_joined_segment_plan_on_attempt_two():
    _assert_per_item_plan_rejected_on_attempt_two(
        "maya joined-segment plan", MAYA_PLAN)


def t_request_plan_rejects_per_item_plan_on_attempt_two():
    _assert_per_item_plan_rejected_on_attempt_two(
        "separate-clause per-item plan", PER_ITEM_PLAN)


PARTS_ORDER_TASK = ("Make a parts order list for my current repair jobs: what I "
                    "need to order, based on what each job needs and what is "
                    "already in stock. Write it in a file I can keep, and do "
                    "not change the original records.")

PARTS_ORDER_PLAN = """Feature: Parts order list
  Scenario: Step 1 - Read the repair records
    Intent: know exactly what parts are needed for all current repair jobs
    When I read "repair-mackie-mixer.txt" and "repair-yamaha-keyboard.txt"
    Then the output shows the parts each job needs
  Scenario: Step 2 - Read the stock
    Intent: know the quantity of each part currently in stock
    When I read "parts-inventory.csv"
    Then the output shows the stock levels
  Scenario: Step 3 - Write the order list
    When I compare the needs from step 1 against the stock from step 2 and write parts-order-list.txt
    Then "parts-order-list.txt" contains the parts to order
"""


def t_unnamed_fields_draw_no_invented_preserves_clause():
    """Field failure, Marcus parts order (2026-12-21): the task names no
    fields, so the gate fell back to "customer, item, and status" and
    demanded every customer in an order list. Correct lists failed that
    check (one run reported failure) or passed only when it was waived.
    With no named fields there is no clause to copy, so no blocking
    error; the advisory attested_compile warning still names the trust."""
    unverified = findings_for(PARTS_ORDER_TASK, PARTS_ORDER_PLAN, "unverified_deliverable")
    check("no blocking error when no fields are named", unverified == [],
          str([finding.detail for finding in unverified]))
    attested = findings_for(PARTS_ORDER_TASK, PARTS_ORDER_PLAN, "attested_compile")
    check("the advisory attested_compile warning still fires",
          len(attested) == 1 and attested[0].step_id == 3,
          str([(finding.step_id, finding.detail) for finding in attested]))



def t_result_deriving_step_draws_no_preserves_clause_even_with_fields():
    """preserves means every source value survives. A step that
    compares, calculates, or determines its result keeps only what the
    computation selects, so the gate must not demand it, whatever
    fields the task names."""
    task_with_fields = ("Make an order list with the customer and part of each "
                        "job that stock cannot cover.")
    errors = findings_for(task_with_fields, PARTS_ORDER_PLAN, "unverified_deliverable")
    check("a compare step gets no preserves demand", errors == [],
          str([finding.detail for finding in errors]))
    compile_plan = PARTS_ORDER_PLAN.replace(
        "When I compare the needs from step 1 against the stock from step 2 and write parts-order-list.txt",
        "When I compile the needs from step 1 and the stock from step 2 into parts-order-list.txt")
    compile_errors = findings_for(task_with_fields, compile_plan, "unverified_deliverable")
    check("a plain compile step with named fields still gets the preserves clause",
          len(compile_errors) == 1
          and "preserves customer and part from steps 1 and 2" in compile_errors[0].detail,
          str([finding.detail for finding in compile_errors]))

def t_verb_phrase_in_intent_is_not_a_field():
    """The step 2 Intent "know the quantity of each part currently in
    stock" produced the field "know the quantity" and the clause
    "preserves know the quantity from steps 1 and 2"."""
    from harness.planlint_fields import _extract_fields_from_text
    fields = _extract_fields_from_text(
        "know the quantity of each part currently in stock")
    check("a leading cognition verb is not part of a field",
          "know the quantity" not in fields, str(fields))


def t_noun_ambiguous_field_words_are_preserved():
    from harness.planlint_fields import _extract_fields_from_text
    fields = _extract_fields_from_text(
        "with the record id and check amount of each item")
    check("noun-ambiguous field names survive intact",
          fields == ["record id", "check amount"], str(fields))
    verb_fields = _extract_fields_from_text(
        "check the status of each repair")
    check("verb + article phrase is still rejected as a field",
          "check the status" not in verb_fields, str(verb_fields))


def t_non_deriving_compile_words_do_not_bypass_gate():
    task_with_fields = ("Make an inventory with the customer and item of each record.")
    for when_clause in (
        "When I compile the computer inventory from step 1 into inventory.txt",
        "When I compile the totally unsorted items from step 1 into inventory.txt",
    ):
        plan = PARTS_ORDER_PLAN.replace(
            "When I compare the needs from step 1 against the stock from step 2 and write parts-order-list.txt",
            when_clause,
        ).replace("parts-order-list.txt", "inventory.txt")
        errors = findings_for(task_with_fields, plan, "unverified_deliverable")
        check(f"non-deriving phrase still draws unverified_deliverable: {when_clause}",
              len(errors) == 1, str([finding.detail for finding in errors]))

    determine_intent_plan = PARTS_ORDER_PLAN.replace(
        "When I compare the needs from step 1 against the stock from step 2 and write parts-order-list.txt",
        "    Intent: determine the customer, item, and status of each record\n"
        "    When I compile the records from step 1 and step 2 into inventory.txt",
    ).replace("parts-order-list.txt", "inventory.txt")
    errors = findings_for(task_with_fields, determine_intent_plan, "unverified_deliverable")
    check("determine in Intent on a compile step does not bypass unverified_deliverable",
          len(errors) == 1, str([finding.detail for finding in errors]))


def main():
    t_maya_single_clause_plan_is_an_error()
    t_priya_single_count_clause_plan_is_an_error()
    t_compile_step_with_all_attested_thens_is_an_error()
    t_machine_checked_compile_does_not_fire()
    t_prose_only_step_with_no_gathered_sources_does_not_fire()
    t_per_item_plan_fires_only_the_per_item_error()
    t_retry_feedback_gives_one_exact_clause_to_copy()
    t_multi_step_reads_preserve_all_read_steps()
    t_multi_clause_compile_step_scopes_replacement_to_target()
    t_per_item_unquoted_target_and_multi_mention_suppress()
    t_later_preserves_clause_silences_unverified_deliverable()
    t_preserves_extracts_fields_from_task_and_intent()
    t_preserves_handles_multiple_introducers_modifiers_and_non_field_nouns()
    t_filenames_only_constraint_suggests_accounts_for_instead_of_indexes()
    t_request_plan_rejects_the_flawed_plan_on_attempt_two()
    t_request_plan_accepts_the_corrected_plan()
    t_request_plan_still_accepts_other_errors_on_attempt_two()
    t_request_plan_rejects_the_maya_joined_segment_plan_on_attempt_two()
    t_request_plan_rejects_per_item_plan_on_attempt_two()
    t_unnamed_fields_draw_no_invented_preserves_clause()
    t_result_deriving_step_draws_no_preserves_clause_even_with_fields()
    t_verb_phrase_in_intent_is_not_a_field()
    t_noun_ambiguous_field_words_are_preserved()
    t_non_deriving_compile_words_do_not_bypass_gate()
    print("\nAll unverified-deliverable gate tests passed.")


if __name__ == "__main__":
    main()
