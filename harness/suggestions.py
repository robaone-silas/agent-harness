"""Suggestion library: fill known model knowledge gaps when warnings fire.

Small models fail some tasks not from bad reasoning but from missing idioms
(e.g. e2b hardcodes `print("main.py")` instead of computing the filename —
it doesn't know `os.path.basename(__file__)`). This module pairs trigger
phrases with concrete, copy-pasteable idioms.

Surfaced in three places, all matched against the task text:
  1. Planner prompt (`plan_prompts.py`) — so the plan doesn't bake in a broken implementation.
  2. Executor step prompt (`step_prompt.py`) — so working steps see the idiom when writing code.
  3. Eval TDD retry feedback (`eval/run_eval.py`) — so a failed attempt gets the idiom alongside the
     checker's complaint.

Pure data + case-insensitive substring matching. Zero model calls.
Add new entries as further gaps are observed; each needs the idiom, not
just advice.
"""
from __future__ import annotations

SUGGESTIONS: list[dict] = [
    {
        "id": "python-own-filename",
        "triggers": (
            "own filename",
            "its own filename",
            "the script's filename",
            "name of the script",
            "prints its own",
        ),
        "title": "A script's own filename, computed at runtime",
        "body": (
            "Never write the filename as a literal string — compute it at "
            "runtime so the script works under any name or path:\n"
            "    import os\n"
            "    print(os.path.basename(__file__))\n"
            "`__file__` is the running script's path; `os.path.basename()` "
            "strips the directories, leaving just e.g. `main.py`. Equivalent "
            "alternative:\n"
            "    import os, sys\n"
            "    print(os.path.basename(sys.argv[0]))"
        ),
    },
    {
        "id": "order-only-the-shortfall",
        "triggers": (
            "in stock",
            "on hand",
            "reorder",
            "re-order",
            "need to order",
            "parts to order",
            "items to order",
            "order list",
            "shortfall",
        ),
        "title": "Ordering against stock: order only what stock cannot cover",
        "body": (
            "A part is ordered ONLY when stock cannot cover the need. A "
            "part with enough stock is NOT ordered, and the comparison is "
            "`needed > in_stock`, never `in_stock > 0`. Count each job's "
            "need once, then compare once:\n"
            "    in_stock = {\"hinge\": 0, \"latch\": 4}   # every row of the stock file\n"
            "    needed = {\"hinge\": 1, \"latch\": 1}     # one count per part the jobs need\n"
            "    to_order = {part: count - in_stock.get(part, 0)\n"
            "                for part, count in needed.items()\n"
            "                if count > in_stock.get(part, 0)}\n"
            "    # to_order == {\"hinge\": 1}: the latch is in stock, so it is not ordered\n"
            "    job_of = {\"hinge\": \"Oak cabinet (R. Lee)\", \"latch\": \"Garden gate (M. Ortiz)\"}  # when needs come from jobs\n"
            "    lines = [f\"{part}: order {count} (for {job_of[part]})\"\n"
            "             for part, count in to_order.items()]\n"
            "Match a job's need to its stock row by the part's name: a "
            "need written as \"replacement hinge for the door\" is the "
            "\"hinge\" row. When the needs come from jobs (repairs, "
            "orders, projects), name beside each part ordered the job it "
            "is for: copy the item being worked on exactly as its record "
            "writes it, with the customer after it when the record names "
            "one, never a generic label like \"job\" or \"repair job\" and "
            "never the part itself, so the list says why each part is "
            "needed. Follow the output "
            "format the task asks for; "
            "if all parts or jobs are listed, keep any part needing 0 "
            "clearly marked as not ordered."
        ),
    },
]


def for_task(task: str) -> list[dict]:
    """Suggestions whose trigger phrases appear in the task text."""
    t = (task or "").lower()
    return [s for s in SUGGESTIONS
            if any(tr in t for tr in s["triggers"])]


def render(suggestions: list[dict]) -> str:
    """Compact rendering for prompt injection."""
    return "\n".join(f"- {s['title']}:\n{s['body']}" for s in suggestions)
