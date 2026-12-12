#!/usr/bin/env python3
"""Tests for plan_carries_completeness_check (runner review fix).

Field evidence, post-landing v0.8.9 check, Dec 7, 2026: Priya's
audit-index plan carries the Then clause '"audit-index.md" has one
entry for each file from step 1, and each entry gives the exact
filename and a one-line description of what it contains', which the
harness parses as a genuine indexes check and badges
"[checks itself: indexes]". The daily runner's review rejected the
plan anyway: its literal-word regex looked for the words covers or
indexes in the plan text, and the clause uses neither word. The
review now asks the harness's own parser instead: a plan carries a
completeness check when any Then clause parses to the indexes or
accounts_for verifier.

The regex was also loose in the other direction: a plan that merely
mentions the word in prose, with every Then on trust, passed the
review. The parser rejects that shape.

Run: python3 tests/test_plan_completeness.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.plan_completeness import plan_carries_completeness_check

# Exact Priya plan from the post-landing v0.8.9 run, Dec 7, 2026,
# runs/2026-12-07-post-landing-v0.8.9/priya-nair/plan.feature.
# The runner rejected it; the harness parses its step 2 Then as
# ('indexes', 'audit-index.md', None).
PRIYA_PLAN = """Feature: Audit index creation
  Scenario: Step 1 - List all files
    Intent: know exactly which files the index must cover
    When I list the files in the workspace
    Then the output lists "alpha-policy.txt", "beta-invoice.csv", "delta-meeting.txt", "epsilon-reading.md", "gamma-recipe.txt", and "zeta-travel.txt"
  Scenario: Step 2 - Create the audit index
    Intent: create audit-index.md listing every file with its exact filename and a one-line description of what it actually contains, do not omit any file
    When I read each file from step 1 and write audit-index.md with the filename and a one-line description of its content
    Then "audit-index.md" has one entry for each file from step 1, and each entry gives the exact filename and a one-line description of what it contains
"""

# The same Priya plan with a literal indexes clause: the old regex
# accepted this one, and the parser must keep accepting it.
PRIYA_LITERAL_PLAN = PRIYA_PLAN.replace(
    'Then "audit-index.md" has one entry for each file from step 1, and each entry gives the exact filename and a one-line description of what it contains',
    'Then "audit-index.md" indexes the files from step 1')

# Exact Nov 2 Maya step 2 Then: one aggregate count clause, no parsed
# verifier. No completeness check, so the review still rejects it.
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

# A filenames-only completeness clause: accounts_for is the other
# completeness verifier.
ACCOUNTS_PLAN = """Feature: Docs index
  Scenario: Step 1 - List the documents
    Intent: know exactly which documents must be included in the index
    When I list the files in the workspace
    Then the output lists api-notes.md and deploy.md
  Scenario: Step 2 - Write the docs index
    Intent: write docs-index.md with one entry per document
    When I write docs-index.md with one entry for each file from step 1
    Then "docs-index.md" accounts for the files from step 1
"""

# Every Then on trust, but the Intent mentions the word "indexes":
# the old regex accepted this shape, the parser must not.
WORD_ONLY_PLAN = """Feature: Build the indexes list
  Scenario: Step 1 - Write the note
    Intent: write the indexes list to note.txt
    When I write the note to note.txt
    Then "note.txt" contains the note
"""

# Retired covers clause: the old runner regex accepted "covers", while
# the harness parser treats it as unparsed (on trust), so it never counts.
RETIRED_COVERS_PLAN = PRIYA_PLAN.replace(
    'Then "audit-index.md" has one entry for each file from step 1, and each entry gives the exact filename and a one-line description of what it contains',
    'Then "audit-index.md" covers the files from step 1')

# Unparsed Then clause containing literal "indexes" or "accounts" prose:
# proves the Then-clause parser boundary rather than just Intent/Feature prose.
PROSE_IN_THEN_INDEXES_PLAN = """Feature: Note creation
  Scenario: Step 1 - Write the note
    Intent: save note.txt
    When I write the note to note.txt
    Then "note.txt" lists the indexes
"""

PROSE_IN_THEN_ACCOUNTS_PLAN = """Feature: Note creation
  Scenario: Step 1 - Write the note
    Intent: save note.txt
    When I write the note to note.txt
    Then "note.txt" lists the accounts
"""

# Completeness check written as an And continuation after another Then clause.
AND_CONTINUATION_PLAN = PRIYA_PLAN.replace(
    'Then "audit-index.md" has one entry for each file from step 1, and each entry gives the exact filename and a one-line description of what it contains',
    'Then "audit-index.md" exists\n    And "audit-index.md" indexes the files from step 1')


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (f" -- {detail}" if detail and not cond else ""))
    if not cond:
        raise AssertionError(name)


def t_priya_post_landing_plan_carries_a_check():
    check("the exact Priya post-landing plan carries a check",
          plan_carries_completeness_check(PRIYA_PLAN) is True)


def t_literal_indexes_clause_carries_a_check():
    check("a literal indexes clause carries a check",
          plan_carries_completeness_check(PRIYA_LITERAL_PLAN) is True)


def t_accounts_for_clause_carries_a_check():
    check("an accounts_for clause carries a check",
          plan_carries_completeness_check(ACCOUNTS_PLAN) is True)


def t_maya_nov2_plan_carries_no_check():
    check("the Nov 2 Maya aggregate-count plan carries no check",
          plan_carries_completeness_check(MAYA_PLAN) is False)


def t_word_in_prose_with_attested_thens_carries_no_check():
    check("the literal word in prose with attested Thens carries no check",
          plan_carries_completeness_check(WORD_ONLY_PLAN) is False)


def t_unparseable_text_carries_no_check():
    check("unparseable text carries no check and does not raise",
          plan_carries_completeness_check("not gherkin at all") is False)
    check("empty text carries no check",
          plan_carries_completeness_check("") is False)


def t_retired_covers_clause_carries_no_check():
    check("retired covers clause carries no check",
          plan_carries_completeness_check(RETIRED_COVERS_PLAN) is False)


def t_prose_keyword_inside_unparsed_then_carries_no_check():
    check("literal indexes in an unparsed Then clause carries no check",
          plan_carries_completeness_check(PROSE_IN_THEN_INDEXES_PLAN) is False)
    check("literal accounts in an unparsed Then clause carries no check",
          plan_carries_completeness_check(PROSE_IN_THEN_ACCOUNTS_PLAN) is False)


def t_and_continuation_completeness_clause_carries_a_check():
    check("completeness clause on an And continuation carries a check",
          plan_carries_completeness_check(AND_CONTINUATION_PLAN) is True)


def main():
    t_priya_post_landing_plan_carries_a_check()
    t_literal_indexes_clause_carries_a_check()
    t_accounts_for_clause_carries_a_check()
    t_maya_nov2_plan_carries_no_check()
    t_word_in_prose_with_attested_thens_carries_no_check()
    t_unparseable_text_carries_no_check()
    t_retired_covers_clause_carries_no_check()
    t_prose_keyword_inside_unparsed_then_carries_no_check()
    t_and_continuation_completeness_clause_carries_a_check()
    print("\nAll plan-completeness tests passed.")


if __name__ == "__main__":
    main()
