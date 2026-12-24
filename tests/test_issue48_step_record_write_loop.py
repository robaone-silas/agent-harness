"""Stub tests for the issue #48 recurrence: a step writes to its own
step record, the .harness guard blocks every attempt, and the run
fails honestly with no deliverable.

Status: STUB, opened 2026-12-24 at Ansel's direction so his personal
agent and Muse can both work the problem on one branch. The scenarios
below are named and described but not yet asserted; each one is a
pending check to turn red first, then fix, test-first. Nothing here
passes or fails on behavior yet.

Field evidence (daily persona runs on main bb97f4eb, v0.8.10):

- 2026-12-23, Priya Nair and Marcus Bennett, same run: each step 2
  was a pure read step. After reading its source correctly, the model
  tried three times to write its extracted output to its own step
  record path under .harness/runs/. Every write was blocked, step 3
  never ran, and no deliverable was created. Honest failure, return
  code 1, sources unchanged. Commented on closed issue #48:
  https://github.com/robaone-silas/agent-harness/issues/48#issuecomment-8000327402
- 2026-12-24, Marcus Bennett: the same loop through run_code. The
  compile step ran correct code three times with output_path set to
  its own step record; every attempt was blocked, so
  parts-order-list.txt was never created. Commented on issue #48:
  https://github.com/robaone-silas/agent-harness/issues/48#issuecomment-8039514784

Why it matters: the failure is honest, so nothing false ships. The
cost is the whole task. The model had the right content in hand and
spent its attempts writing to the one path that can never accept it,
because the blocked-write guidance names a file the step does not
name, or no file at all. One clear redirect would have finished the
task.

Candidate directions, undecided, for Ansel and both agents to weigh:

1. Blocked-write feedback names the step's actual deliverable, from
   the When or from a Then subject file, so the retry has a target.
2. A pure read step is told plainly that it writes nothing and its
   findings are recorded for it, before it tries.
3. run_code with output_path inside .harness/ is refused up front
   with the deliverable named, the same shape as the step-record
   program policy in harness/run_code_policy.py.
4. After the first blocked write to a step record, the next attempt
   to the same path ends the step with a named reason instead of
   burning the remaining attempts.

Pending scenarios, in the order the evidence arrived:

- A read step that tries to write to its step record is redirected
  to finish without writing, and the following compile step runs.
- A compile step whose blocked-write feedback names its deliverable
  writes the deliverable on retry instead of looping.
- run_code with output_path set to a step record is refused with
  the deliverable named, and the retry writes the deliverable.
- Repeated blocked writes to the same step record path stop early
  with a named reason rather than exhausting the step budget.
"""

PENDING_SCENARIOS = (
    "read step redirected from its step record, compile step still runs",
    "blocked-write feedback names the deliverable, retry writes it",
    "run_code output_path to a step record refused with deliverable named",
    "repeated blocked writes to one step record stop early, named reason",
)


def report_pending_scenarios() -> None:
    for scenario_description in PENDING_SCENARIOS:
        print(f"PENDING (stub, not asserted): {scenario_description}")


if __name__ == "__main__":
    report_pending_scenarios()
