#!/usr/bin/env python3
"""Tests for path-based read coverage matching (issue #100).

Read coverage used to check substring containment over dumped JSON for
every tool call that ran, including earlier steps' touched_args. That
allowed two false passes:

1. Substring collisions: reading data.md satisfied a named read of a.md.
2. Mentions as reads: echoing filenames in write_file content (as seen
   in the 2026-12-24 Tomas Rivera persona run, house-inventory.txt),
   in grep_files patterns, or in non-reading exec commands satisfied
   the coverage gate without opening any source file.

Run: python3 tests/test_issue100_read_coverage_paths.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import loop, planner
from harness.grounding import _find_missing_covered_items
from harness.grounding_paths import extract_read_paths
from harness.run_metrics import _collect_attempt_args


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name
          + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        raise AssertionError(name)


def tool_step(tool_name, arguments, result="ok", step_number=1):
    return loop.Step(n=step_number, thought="", tool=tool_name,
                     args=arguments, result=result, path="native")


def read_step_for(instruction, step_id=1, done_when="the output shows the contents"):
    return planner.PlanStep(
        id=step_id,
        instruction=instruction,
        done_when=done_when,
        output_path=f".harness/runs/X/step-{step_id:02d}.md",
    )


def t_substring_collision_data_md_does_not_satisfy_a_md():
    step = read_step_for('I read "a.md"')
    gate = planner._grounding_gate(step, [step])
    feedback = gate([tool_step("read_file", {"path": "data.md"})])
    check("reading data.md does not satisfy a.md",
          feedback is not None and "a.md" in feedback, feedback or "")

    backup_feedback = gate([tool_step("read_file", {"path": "a.md.bak"})])
    check("reading a.md.bak does not satisfy a.md",
          backup_feedback is not None and "a.md" in backup_feedback,
          backup_feedback or "")

    nested_collision = gate([tool_step("read_file", {"path": "sub/data.md"})])
    check("reading sub/data.md does not satisfy a.md",
          nested_collision is not None and "a.md" in nested_collision,
          nested_collision or "")

    prior_step = planner.PlanStep(
        id=1, instruction='I read "data.md"', done_when="shown", status="done",
        output_path=".harness/runs/X/step-01.md",
        touched_args={'{"path": "data.md"}'})
    later_step = read_step_for('I read "a.md"', step_id=2)
    prior_feedback = planner._grounding_gate(later_step, [prior_step, later_step])([])
    check("prior read of data.md does not satisfy a.md",
          prior_feedback is not None and "a.md" in prior_feedback,
          prior_feedback or "")


def t_normalized_and_boundary_paths_match():
    step = read_step_for('I read "a.md"')
    gate = planner._grounding_gate(step, [step])
    for matching_path in ("a.md", "./a.md", "sub/a.md", "sub/../a.md"):
        feedback = gate([tool_step("read_file", {"path": matching_path})])
        check(f"reading {matching_path} satisfies a.md",
              feedback is None, feedback or "")

    relative_item_step = read_step_for('I read "sub/a.md"')
    relative_gate = planner._grounding_gate(relative_item_step, [relative_item_step])
    check("reading sub/a.md satisfies sub/a.md",
          relative_gate([tool_step("read_file", {"path": "sub/a.md"})]) is None)
    check("reading ./sub/a.md satisfies sub/a.md",
          relative_gate([tool_step("read_file", {"path": "./sub/a.md"})]) is None)
    wrong_parent = relative_gate([tool_step("read_file", {"path": "other/sub/a.md"})])
    check("reading other/sub/a.md does not satisfy relative sub/a.md",
          wrong_parent is not None and "sub/a.md" in wrong_parent,
          wrong_parent or "")


def t_tomas_filename_echo_in_write_file_is_rejected():
    house_papers = [
        "furnace-receipt.txt",
        "house-insurance-policy.txt",
        "property-tax-bill.txt",
        "roof-warranty.txt",
        "water-heater-manual.txt",
    ]
    listing_step = planner.PlanStep(
        id=1, instruction="I list the files in the folder",
        done_when="the output lists the five house papers", status="done",
        output_path=".harness/runs/X/step-01.md",
        source_items=house_papers)
    inventory_step = planner.PlanStep(
        id=2,
        instruction=("I read each house paper from step 1 and write "
                     "house-inventory.txt with the paper name and its purpose"),
        done_when='"house-inventory.txt" accounts for the files from step 1',
        output_path=".harness/runs/X/step-02.md")
    echoed_content = "\n".join(f"{name}: For {name}" for name in house_papers)
    sub_steps = [
        tool_step("read_file", {"path": ".harness/runs/X/step-01.md"}, step_number=1),
        tool_step("write_file",
                  {"path": "house-inventory.txt", "content": echoed_content},
                  result="wrote 226 bytes to house-inventory.txt", step_number=2),
    ]
    feedback = planner._grounding_gate(inventory_step, [listing_step, inventory_step])(sub_steps)
    check("echoing filenames in write_file draws pushback", feedback is not None)
    for paper_name in house_papers:
        check(f"pushback names unread {paper_name}",
              paper_name in (feedback or ""), feedback or "")


def t_write_append_edit_list_and_grep_tools_are_not_reads():
    step = read_step_for('I read "a.md"')
    non_read_calls = [
        tool_step("write_file", {"path": "a.md", "content": "fake"}),
        tool_step("write_file", {"path": "notes.md", "content": "see a.md"}),
        tool_step("append_file", {"path": "a.md", "content": "more"}),
        tool_step("edit_file", {"path": "a.md", "old_text": "x", "new_text": "y"}),
        tool_step("edit_file", {"path": "notes.md", "old_text": "a.md", "new_text": "b.md"}),
        tool_step("list_dir", {"path": "a.md", "depth": 1}),
        tool_step("grep_files", {"pattern": "a.md", "glob": "*.md"}),
        tool_step("grep_files", {"pattern": "needle", "glob": "a.md"}),
    ]
    for call in non_read_calls:
        missing = _find_missing_covered_items(["a.md"], [step], step, [call])
        check(f"{call.tool} {call.args} does not count as reading a.md",
              missing == ["a.md"], str(missing))


def t_collect_attempt_args_ignores_non_read_calls_and_legacy_write_blobs():
    prior_step = planner.PlanStep(
        id=1, instruction="I write notes", done_when="done", status="done",
        output_path=".harness/runs/X/step-01.md")
    attempts = [{
        "sub_steps": [
            tool_step("write_file", {"path": "notes.txt", "content": "mentions secret.txt"}),
            tool_step("grep_files", {"pattern": "secret.txt", "glob": "*.txt"}),
            tool_step("read_file", {"path": "data.md"}),
        ],
        "answer": "DONE:",
        "verify_checks": [],
    }]
    _collect_attempt_args(attempts, prior_step)
    current_step = read_step_for('I read "secret.txt", "notes.txt", and "data.md"', step_id=2)
    missing = _find_missing_covered_items(
        ["secret.txt", "notes.txt", "data.md"],
        [prior_step, current_step], current_step, [])
    check("only actually read data.md carries across steps",
          missing == ["secret.txt", "notes.txt"], str(missing))

    legacy_write_step = planner.PlanStep(
        id=1, instruction="legacy", done_when="done", status="done",
        output_path=".harness/runs/X/step-01.md",
        touched_args={'{"path": "out.txt", "content": "secret.txt"}'})
    legacy_missing = _find_missing_covered_items(
        ["secret.txt", "out.txt"],
        [legacy_write_step, current_step], current_step, [])
    check("legacy write_file blob in touched_args is not treated as a read",
          legacy_missing == ["secret.txt", "out.txt"], str(legacy_missing))


def t_exec_counts_only_file_reading_commands():
    step = read_step_for('I read "a.md"')
    read_commands = [
        "cat a.md",
        "head -n 5 ./a.md",
        "cat < a.md",
        'cat "a.md" | grep foo',
        "/bin/tail -n 10 sub/a.md",
        "grep -f a.md other.txt",
        "grep -e needle a.md",
        "grep -e -l a.md",
        "sed -n '1,5p' a.md",
        "sort -o out.txt a.md",
        "jq -r '.foo' a.md",
        "jq --arg key val '.foo' a.md",
        "jq --from-file filter.jq a.md",
        "grep -l needle other.txt && cat a.md",
    ]
    for command in read_commands:
        missing = _find_missing_covered_items(
            ["a.md"], [step], step, [tool_step("exec", {"command": command})])
        check(f"exec read command counts: {command}", missing == [], str(missing))

    non_read_commands = [
        "ls a.md",
        "echo a.md",
        "stat a.md",
        "wc -l a.md",
        "touch a.md",
        "rm a.md",
        "echo hi > a.md",
        "echo hi >> a.md",
        "sort -o a.md other.txt",
        "sort --output a.md other.txt",
        "jq a.md other.json",
        "jq --arg a.md val '.foo' other.json",
        "grep a.md other.txt",
        "grep -l needle a.md",
        "grep -L needle a.md",
        "grep -rl needle a.md",
        "grep --files-with-matches needle a.md",
        "grep --files-without-match needle a.md",
        "grep -l needle < a.md",
        "rg --files a.md",
        "rg -l needle a.md",
        "find . -name a.md",
        "cat data.md",
        'cat "a.md',
    ]
    for command in non_read_commands:
        missing = _find_missing_covered_items(
            ["a.md"], [step], step, [tool_step("exec", {"command": command})])
        check(f"exec non-read command ignored: {command}",
              missing == ["a.md"], str(missing))

    heredoc_paths = extract_read_paths("exec", {"command": "cat <<EOF > other.txt\na.md\nEOF"})
    check("heredoc does not leak delimiter or operator tokens",
          heredoc_paths == [], str(heredoc_paths))
    indented_heredoc_paths = extract_read_paths("exec", {"command": "cat <<-EOF\na.md\nEOF"})
    check("indented heredoc does not leak delimiter or operator tokens",
          indented_heredoc_paths == [], str(indented_heredoc_paths))
    herestring_paths = extract_read_paths("exec", {"command": "cat <<< a.md"})
    check("here-string does not leak operator or literal word",
          herestring_paths == [], str(herestring_paths))

    jq_paths = extract_read_paths("exec", {"command": "jq -r '.foo' a.md"})
    check("jq skips filter expression and keeps input file",
          jq_paths == ["a.md"], str(jq_paths))


def t_run_code_counts_only_literal_read_opens():
    step = read_step_for('I read "a.md"')
    reading_snippets = [
        'print(open("a.md").read())',
        'with open("a.md", "r") as handle:\n    print(handle.read())',
        'with open("a.md", "r+") as handle:\n    print(handle.read())',
        'from pathlib import Path\nprint(Path("a.md").read_text())',
        'from pathlib import Path\nprint(Path("./sub/a.md").read_bytes())',
        'from pathlib import Path\nprint(Path("a.md").open(mode="rb").read())',
    ]
    for snippet in reading_snippets:
        missing = _find_missing_covered_items(
            ["a.md"], [step], step, [tool_step("run_code", {"code": snippet})])
        check(f"run_code literal read counts: {snippet.splitlines()[-1]}",
              missing == [], str(missing))

    non_reading_snippets = [
        ('print("a.md: guessed purpose")', None),
        ('files = ["a.md"]\nprint(files)', None),
        ('open("a.md", "w").write("fake")', None),
        ('open("a.md", "w+").read()', None),
        ('open("a.md", "x+").read()', None),
        ('open("a.md", "a+").read()', None),
        ('open("a.md", mode="a").write("fake")', None),
        ('from pathlib import Path\nPath("a.md").open("w+").read()', None),
        ('from pathlib import Path\nPath("a.md").write_text("fake")', None),
        ('print("done")', "a.md"),
        ('print(open("data.md").read())', None),
    ]
    for snippet, output_path in non_reading_snippets:
        arguments = {"code": snippet}
        if output_path is not None:
            arguments["output_path"] = output_path
        missing = _find_missing_covered_items(
            ["a.md"], [step], step, [tool_step("run_code", arguments)])
        check(f"run_code non-read ignored: {snippet.splitlines()[-1]} (out={output_path})",
              missing == ["a.md"], str(missing))

    refused_open = tool_step(
        "run_code", {"code": 'print(open("a.md").read())'},
        result="ERROR: run_code did not run")
    check("refused run_code does not count even with literal open",
          _find_missing_covered_items(["a.md"], [step], step, [refused_open]) == ["a.md"])


if __name__ == "__main__":
    for test_function in [
        t_substring_collision_data_md_does_not_satisfy_a_md,
        t_normalized_and_boundary_paths_match,
        t_tomas_filename_echo_in_write_file_is_rejected,
        t_write_append_edit_list_and_grep_tools_are_not_reads,
        t_collect_attempt_args_ignores_non_read_calls_and_legacy_write_blobs,
        t_exec_counts_only_file_reading_commands,
        t_run_code_counts_only_literal_read_opens,
    ]:
        test_function()
    print("\nAll issue #100 read coverage path tests passed.")
