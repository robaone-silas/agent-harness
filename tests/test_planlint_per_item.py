"""Unit tests for the per-item aggregate lint rule in harness/planlint.py.

Run: python3 tests/test_planlint_per_item.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import planlint
from harness.planner import PlanStep


_PER_ITEM_TASK = (
    "Create an audit index of the files in the workspace, listing every "
    "file with its exact filename and a one-line description of what it "
    "contains."
)


def _steps(pairs):
    return [
        PlanStep(id=index + 1, instruction=instruction, done_when=done_when)
        for index, (instruction, done_when) in enumerate(pairs)
    ]


def check(name, condition, info=""):
    status = "PASS " if condition else "FAIL "
    suffix = f" -- {info}" if info and not condition else ""
    print(status + name + suffix)
    assert condition, f"{name}: {info}"


def _per_item_hits(findings):
    return [
        finding for finding in findings
        if finding.code == "per_item_instead_of_indexes"
    ]


def t_per_item_clauses_error_with_exact_replacement_clause():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I read each file from step 1 and write audit-index.md",
         '"audit-index.md" contains an entry for "a.txt"\n'
         '"audit-index.md" contains an entry for "b.txt"\n'
         '"audit-index.md" contains an entry for "c.txt"'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    hits = _per_item_hits(findings)
    detail_summary = f"{[(finding.code, finding.detail) for finding in findings]}"
    check("per-item aggregate fires once", len(hits) == 1, detail_summary)
    check("per-item aggregate is a retryable error",
          hits[0].level == "error", hits[0].level)
    check("per-item aggregate is on step 2", hits[0].step_id == 2,
          str(hits[0].step_id))
    check("feedback gives one exact indexes clause to copy",
          'Then "audit-index.md" indexes the files from step 1'
          in hits[0].detail, hits[0].detail)
    check("feedback offers no menu of clause forms",
          "accounts for" not in hits[0].detail, hits[0].detail)
    check("feedback scopes the fix to this step",
          "Fix only this step" in hits[0].detail, hits[0].detail)


def t_per_item_suppressed_by_completeness_clause():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I read each file from step 1 and write audit-index.md",
         '"audit-index.md" contains an entry for "a.txt"\n'
         '"audit-index.md" contains an entry for "b.txt"\n'
         '"audit-index.md" indexes the files from step 1'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    check("completeness clause present: rule silent",
          _per_item_hits(findings) == [],
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_single_per_item_clause_no_fire():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I write audit-index.md",
         '"audit-index.md" contains an entry for "a.txt"'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    check("one per-item clause: rule silent",
          _per_item_hits(findings) == [],
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_per_item_has_one_entry_phrasing_errors():
    task = (
        "Create docs-index.md with one entry per document in this workspace: "
        "the exact filename and a one-line description of what the document "
        "is about. Do not change the source documents."
    )
    steps = _steps([
        ("I list the files in the workspace",
         "the output lists api-notes.md, deploy.md, and setup.md"),
        ("I read api-notes.md, deploy.md, and setup.md and write "
         "docs-index.md with one entry per document",
         '"docs-index.md" has one entry for api-notes.md and one-line '
         'description of what the document is about\n'
         '"docs-index.md" has one entry for deploy.md and one-line '
         'description of what the document is about\n'
         '"docs-index.md" has one entry for setup.md and one-line '
         'description of what the document is about'),
    ])
    findings = planlint.lint_plan(task, steps)
    hits = _per_item_hits(findings)
    detail_summary = f"{[(finding.code, finding.detail) for finding in findings]}"
    check("has-one-entry phrasing fires once", len(hits) == 1, detail_summary)
    check("has-one-entry phrasing is a retryable error",
          hits[0].level == "error", hits[0].level)
    check("has-one-entry phrasing is on step 2", hits[0].step_id == 2,
          str(hits[0].step_id))
    check("has-one-entry feedback names the indexes replacement",
          '"docs-index.md" indexes the files from step 1' in hits[0].detail,
          hits[0].detail)


def t_per_item_has_one_entry_quoted_filename_errors():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I read each file from step 1 and write audit-index.md",
         '"audit-index.md" has one entry for "a.txt"\n'
         '"audit-index.md" has one entry for "b.txt"'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    hits = _per_item_hits(findings)
    check("quoted has-one-entry phrasing fires once", len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_per_item_has_one_entry_unquoted_target_errors():
    task = "Create docs-index.md with one entry per document in this workspace."
    steps = _steps([
        ("I list the files in the workspace",
         "the output lists api-notes.md and deploy.md"),
        ("I read api-notes.md and deploy.md and write docs-index.md",
         "docs-index.md has one entry for api-notes.md\n"
         "docs-index.md has one entry for deploy.md"),
    ])
    findings = planlint.lint_plan(task, steps)
    hits = _per_item_hits(findings)
    check("unquoted-target has-one-entry phrasing fires once",
          len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")
    check("unquoted-target feedback names docs-index.md",
          '"docs-index.md" indexes the files from step 1' in hits[0].detail,
          hits[0].detail)


def t_per_item_contains_unquoted_target_errors():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I read each file from step 1 and write audit-index.md",
         'audit-index.md contains an entry for "a.txt"\n'
         'audit-index.md contains an entry for "b.txt"'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    hits = _per_item_hits(findings)
    check("unquoted-target contains phrasing fires once",
          len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")
    check("unquoted-target contains feedback names audit-index.md",
          '"audit-index.md" indexes the files from step 1' in hits[0].detail,
          hits[0].detail)


def t_per_item_has_an_entry_phrasing_errors():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I read each file from step 1 and write audit-index.md",
         '"audit-index.md" has an entry for a.txt\n'
         '"audit-index.md" has an entry for b.txt'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    hits = _per_item_hits(findings)
    check("has-an-entry phrasing fires once", len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")
    check("_PER_ITEM_HAS_ENTRY has only the two target capture groups",
          planlint._PER_ITEM_HAS_ENTRY.groups == 2,
          str(planlint._PER_ITEM_HAS_ENTRY.groups))


def t_per_item_has_one_entry_for_each_without_step_ref_no_fire():
    task = "Create docs-index.md with one entry per document in this workspace."
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I write docs-index.md",
         '"docs-index.md" has one entry for each document\n'
         '"docs-index.md" has one entry for each document'),
    ])
    findings = planlint.lint_plan(task, steps)
    check("aggregate 'for each document' without step ref stays silent",
          _per_item_hits(findings) == [],
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_single_has_one_entry_clause_no_fire():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I write audit-index.md",
         '"audit-index.md" has one entry for a.txt'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    check("one has-one-entry clause: rule silent",
          _per_item_hits(findings) == [],
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_per_item_no_listing_step_no_fire():
    steps = _steps([
        ("I read the files I need", "the output shows the values"),
        ("I write audit-index.md",
         '"audit-index.md" contains an entry for "a.txt"\n'
         '"audit-index.md" contains an entry for "b.txt"'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    check("no listing step: rule silent",
          _per_item_hits(findings) == [],
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_per_item_segments_joined_into_one_clause_error():
    # Issue #89 field shape: three per-item segments joined into one
    # Then clause counted as one clause and stayed under the threshold.
    task = (
        "Create docs-index.md with one entry per document in this workspace: "
        "the exact filename and a one-line description of what the document "
        "is about. Do not change the source documents."
    )
    steps = _steps([
        ("I list the files in the workspace",
         "the output lists api-notes.md, deploy.md, and setup.md"),
        ("I read api-notes.md, deploy.md, and setup.md and write "
         "docs-index.md with one entry per document",
         '"docs-index.md" has one entry for api-notes.md, one entry for '
         'deploy.md, and one entry for setup.md'),
    ])
    findings = planlint.lint_plan(task, steps)
    hits = _per_item_hits(findings)
    check("joined per-item segments fire once", len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")
    check("joined per-item segments are a retryable error",
          hits[0].level == "error", hits[0].level)
    check("joined per-item feedback names the indexes replacement",
          '"docs-index.md" indexes the files from step 1' in hits[0].detail,
          hits[0].detail)


def t_per_item_files_packed_into_one_entry_clause_error():
    # Issue #89, the other step of the same field plan: one "has one
    # entry for" segment whose file list names all three documents.
    task = (
        "Create docs-index.md with one entry per document in this workspace: "
        "the exact filename and a one-line description of what the document "
        "is about. Do not change the source documents."
    )
    steps = _steps([
        ("I list the files in the workspace",
         "the output lists api-notes.md, deploy.md, and setup.md"),
        ("I read api-notes.md, deploy.md, and setup.md and write "
         "docs-index.md with one entry per document",
         '"docs-index.md" has one entry for api-notes.md, deploy.md, and '
         'setup.md, and each entry contains the exact filename and a '
         'one-line description of what the document is about'),
    ])
    findings = planlint.lint_plan(task, steps)
    hits = _per_item_hits(findings)
    check("files packed into one entry clause fire once", len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")
    check("packed-files feedback names the indexes replacement",
          '"docs-index.md" indexes the files from step 1' in hits[0].detail,
          hits[0].detail)


def t_per_item_contains_segments_joined_into_one_clause_error():
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I read each file from step 1 and write audit-index.md",
         '"audit-index.md" contains an entry for "a.txt", an entry for '
         '"b.txt", and an entry for "c.txt"'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    hits = _per_item_hits(findings)
    check("joined contains-entry segments fire once", len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_aggregate_count_clause_no_fire():
    # The aggregate count claim recorded before issue #89 stays below
    # the threshold: it names no file per item, joined or otherwise.
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I read each file from step 1 and write audit-index.md",
         '"audit-index.md" has three entries, one for each file from step 1'),
    ])
    findings = planlint.lint_plan(_PER_ITEM_TASK, steps)
    check("aggregate count clause: rule silent",
          _per_item_hits(findings) == [],
          f"{[(finding.code, finding.detail) for finding in findings]}")


def t_per_item_filenames_only_task_suggests_accounts_for():
    task = (
        "Suggest an organization strategy for these documents based only on "
        "the filenames. Do not read the contents of the files. Write it to org.md."
    )
    steps = _steps([
        ("I list the files in the workspace", "the output lists the files"),
        ("I write org.md from the filenames in step 1",
         '"org.md" has one entry for a.txt\n'
         '"org.md" has one entry for b.txt'),
    ])
    findings = planlint.lint_plan(task, steps)
    hits = _per_item_hits(findings)
    check("filenames-only per-item plan fires once", len(hits) == 1,
          f"{[(finding.code, finding.detail) for finding in findings]}")
    check("filenames-only per-item feedback gives accounts for clause",
          'Then "org.md" accounts for the files from step 1' in hits[0].detail,
          hits[0].detail)
    check("filenames-only per-item feedback does not suggest indexes",
          "indexes" not in hits[0].detail, hits[0].detail)


def t_entry_list_tail_counts_only_filenames():
    task = (
        "Create docs-index.md with one entry per document in this workspace: "
        "the exact filename and a one-line description of what the document "
        "is about."
    )
    non_file_tails = [
        ("abbreviation", '"docs-index.md" has one entry for api-notes.md, '
                         'e.g. a summary of the endpoints'),
        ("quoted prose", '"docs-index.md" has one entry for api-notes.md, '
                         '"a one-line description"'),
        ("version number", '"docs-index.md" has one entry for api-notes.md '
                           'and v1.2 release notes'),
    ]
    for label, clause in non_file_tails:
        steps = _steps([
            ("I list the files in the workspace",
             "the output lists api-notes.md, deploy.md, and setup.md"),
            ("I read api-notes.md and write docs-index.md", clause),
        ])
        findings = planlint.lint_plan(task, steps)
        check(f"list tail {label} is not a second file: rule silent",
              _per_item_hits(findings) == [],
              f"{[(finding.code, finding.detail) for finding in findings]}")

    packed_file_tails = [
        ("bare paths", '"docs-index.md" has one entry for api-notes.md, '
                       'docs/deploy.md, and setup.md'),
        ("quoted filenames", '"docs-index.md" has one entry for "api-notes.md" '
                             'and "deploy.md"'),
    ]
    for label, clause in packed_file_tails:
        steps = _steps([
            ("I list the files in the workspace",
             "the output lists api-notes.md, deploy.md, and setup.md"),
            ("I read each file from step 1 and write docs-index.md", clause),
        ])
        findings = planlint.lint_plan(task, steps)
        check(f"list tail of {label} still counts each file: rule fires",
              len(_per_item_hits(findings)) == 1,
              f"{[(finding.code, finding.detail) for finding in findings]}")


if __name__ == "__main__":
    for test_fn in [
        t_per_item_clauses_error_with_exact_replacement_clause,
        t_per_item_suppressed_by_completeness_clause,
        t_single_per_item_clause_no_fire,
        t_per_item_has_one_entry_phrasing_errors,
        t_per_item_has_one_entry_quoted_filename_errors,
        t_per_item_has_one_entry_unquoted_target_errors,
        t_per_item_contains_unquoted_target_errors,
        t_per_item_has_an_entry_phrasing_errors,
        t_per_item_has_one_entry_for_each_without_step_ref_no_fire,
        t_single_has_one_entry_clause_no_fire,
        t_per_item_no_listing_step_no_fire,
        t_per_item_segments_joined_into_one_clause_error,
        t_per_item_files_packed_into_one_entry_clause_error,
        t_per_item_contains_segments_joined_into_one_clause_error,
        t_aggregate_count_clause_no_fire,
        t_per_item_filenames_only_task_suggests_accounts_for,
        t_entry_list_tail_counts_only_filenames,
    ]:
        test_fn()
    print("\nAll per-item planlint tests passed.")
