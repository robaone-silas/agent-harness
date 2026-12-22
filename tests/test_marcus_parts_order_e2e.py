#!/usr/bin/env python3
"""Mocked end-to-end test for a Marcus-like parts-order workflow.

Exercises all four PR #101 fixes together through planner.run_planned:
1. Proposal succeeds with no invented preserves fields (done_on_trust).
2. The compare/write step prompt receives the shortfall idiom.
3. A deliverable-bearing .harness output_path misroute runs without writing
   to .harness, surfaces refusal_hint, and does not send SUCCESS_STEER.
4. A subsequent run_code call where the script writes the deliverable file
   itself keeps that file intact and finishes done_on_trust.

Run: python3 tests/test_marcus_parts_order_e2e.py
"""
import re
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import planner
from harness.config import Config

TASK = (
    "Make a parts order list for my current repair jobs: what I need to "
    "order, based on what each job needs and what is already in stock. "
    "Write it in a file I can keep, and do not change the original records."
)

PLAN_GHERKIN = """Feature: Parts order list
  Scenario: Step 1 - Read repair jobs
    Intent: know what parts are needed for all current repair jobs
    When I read "repair-jobs.txt"
    Then the output shows the parts needed
  Scenario: Step 2 - Read stock levels
    Intent: know the quantity of each part currently in stock
    When I read "parts-inventory.csv"
    Then the output shows the stock levels
  Scenario: Step 3 - Compare needs against stock and write parts-order-list.txt
    When I compare the needs from step 1 against the stock from step 2 and write parts-order-list.txt
    Then "parts-order-list.txt" contains the parts to order
"""


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name
          + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        raise AssertionError(name)


def _tool_call(name: str, arguments: dict, thought: str) -> dict:
    return {
        "role": "assistant",
        "content": thought,
        "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
    }


def _build_step3_calls(initial_prompt: str) -> list[dict]:
    prior_paths = re.findall(r"Full output: (\S+)", initial_prompt)
    reads = [_tool_call("read_file", {"path": path}, f"Reading {path}.") for path in prior_paths]
    write_script = (
        "with open('parts-order-list.txt', 'w') as out:\n"
        "    out.write('keybed assembly,1\\n')\n"
        "print('written to parts-order-list.txt')\n"
    )
    misroute = _tool_call(
        "run_code",
        {"code": "print('keybed assembly,1')", "output_path": ".harness/runs/r/step-03.md"},
        "Trying step record path.",
    )
    direct_write = _tool_call(
        "run_code",
        {"code": write_script, "output_path": "parts-order-list.txt"},
        "Writing deliverable directly.",
    )
    return reads + [misroute, direct_write, {"role": "assistant", "content": "DONE: wrote parts-order-list.txt."}]


class _FakeChatScript:
    def __init__(self):
        self.seen_prompts: list[str] = []
        self.seen_step3_user_messages: list[list[str]] = []
        self.step3_calls: list[dict] | None = None

    def __call__(self, messages, tool_defs):
        user_texts = [m["content"] for m in messages if m["role"] == "user"]
        joined = "\n".join(user_texts)
        self.seen_prompts.append(joined)
        if "You are a planner." in joined:
            return {"role": "assistant", "content": PLAN_GHERKIN}
        if "You are executing step 1" in joined:
            return _tool_call("read_file", {"path": "repair-jobs.txt"}, "Reading jobs.") if len(messages) == 2 else {"role": "assistant", "content": "DONE: read repair-jobs.txt."}
        if "You are executing step 2" in joined:
            return _tool_call("read_file", {"path": "parts-inventory.csv"}, "Reading stock.") if len(messages) == 2 else {"role": "assistant", "content": "DONE: read parts-inventory.csv."}
        if "You are executing step 3" in joined:
            if self.step3_calls is None:
                self.step3_calls = _build_step3_calls(user_texts[0])
            self.seen_step3_user_messages.append(user_texts)
            return self.step3_calls.pop(0)
        return {"role": "assistant", "content": "DONE: parts-order-list.txt complete."}


def _assert_e2e_result(workspace_dir: str, result, seen_prompts: list[str], seen_step3_user_messages: list[list[str]]) -> None:
    check("planned run completes as done_on_trust", result.status == "done_on_trust", f"{result.status}: {result.answer}")
    order_text = Path(workspace_dir, "parts-order-list.txt").read_text()
    check("deliverable preserves the program-written order list", order_text == "keybed assembly,1\n", repr(order_text))
    check("nothing written into .harness/runs/r/step-03.md", not Path(workspace_dir, ".harness/runs/r/step-03.md").exists())
    step3_prompts = [prompt for prompt in seen_prompts if "You are executing step 3" in prompt]
    check("step 3 prompt carried the shortfall idiom", any("order only what stock cannot cover" in p for p in step3_prompts))
    check("step 3 .harness misroute did not append a new SUCCESS_STEER", len(seen_step3_user_messages) >= 4 and sum("that succeeded" in t for t in seen_step3_user_messages[3]) == 2)
    check("step 3 real write appended SUCCESS_STEER", len(seen_step3_user_messages) >= 5 and "that succeeded" in seen_step3_user_messages[4][-1])


def t_marcus_parts_order_end_to_end():
    workspace_dir = tempfile.mkdtemp(prefix="marcus-e2e-")
    try:
        Path(workspace_dir, "repair-jobs.txt").write_text("job1: replacement keybed assembly\njob2: fader\n", encoding="utf-8")
        Path(workspace_dir, "parts-inventory.csv").write_text("part,in_stock\nkeybed assembly,0\nfader,2\n", encoding="utf-8")
        fake_chat = _FakeChatScript()
        config = Config(workspace=workspace_dir, max_steps=10, step_max_steps=8, max_consecutive_errors=3)
        result = planner.run_planned(TASK, config, chat_fn=fake_chat)
        _assert_e2e_result(
            workspace_dir, result, fake_chat.seen_prompts, fake_chat.seen_step3_user_messages)
    finally:
        shutil.rmtree(workspace_dir)


if __name__ == "__main__":
    t_marcus_parts_order_end_to_end()
    print("\nAll Marcus parts-order e2e tests passed.")
