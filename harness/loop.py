"""The agent loop: prompt -> model -> tool call -> result -> repeat.

Two tool-call paths, tried in order:
  1. native: Ollama's structured tool_calls (tests whether the model's
     native function calling actually works).
  2. fallback: a ```toolcall {json} block in the text (many small models
     emit this even when native tools are offered).

The trace records which path each step took, so you can measure native
vs fallback reliability per model.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from . import client as _client
from . import prompts
from . import tools as _tools

TOOLCALL_RE = re.compile(r"```toolcall\s*(\{.*?\})\s*```", re.DOTALL)


@dataclass
class Step:
    n: int
    thought: str
    tool: str | None
    args: dict | None
    result: str | None
    path: str  # native | fallback | final | error


@dataclass
class RunResult:
    status: str  # done | error_limit | max_steps | model_error
    answer: str
    steps: list[Step] = field(default_factory=list)
    native_calls: int = 0
    fallback_calls: int = 0


def _extract_fallback(content: str) -> tuple[str, dict | None]:
    m = TOOLCALL_RE.search(content or "")
    if not m:
        return content, None
    try:
        data = json.loads(m.group(1))
    except json.JSONDecodeError:
        return content, None
    if not isinstance(data, dict) or "name" not in data:
        return content, None
    thought = TOOLCALL_RE.sub("", content).strip()
    return thought, {"name": data["name"], "arguments": data.get("arguments", {})}


MAX_CACHED_SUCCESS_REPEATS = 2


def _repeat_answer(call_key, last_call_key, last_outcome, last_success_key,
                   last_tool_result="", consecutive_repeats=0):
    """Answer a repeated tool call without running the tool again.

    Returns (tool_result, outcome, counts_as_error), or None when the
    call is fresh and should run. The first few repeats of a succeeded
    call return the cached result with guidance to continue: withholding
    the content the model asked for again gave it nothing new to act
    on, and it re-read the same record until the budget ended
    (issue #104). After MAX_CACHED_SUCCESS_REPEATS consecutive cached
    replies, fall back to LOOP_BREAKER without counting an error
    (issue #49) so large results do not keep growing message history
    until max_steps. A repeat of a failed call breaks the loop and
    still counts as an error, because that loop is failing work.
    """
    if call_key != last_call_key:
        return None
    if (last_outcome in ("ok", "nudged") and call_key == last_success_key
            and consecutive_repeats < MAX_CACHED_SUCCESS_REPEATS):
        cached_result = f"{prompts.REPEAT_SUCCESS_NUDGE}\n{last_tool_result}"
        return cached_result, "nudged", False
    return (f"ERROR: {prompts.LOOP_BREAKER}", "error",
            call_key != last_success_key)


def _apply_refusal_hint(tool_result: str, tool_name: str, refusal_hint: str | None) -> str:
    if not refusal_hint:
        return tool_result
    if tool_name in ("write_file", "append_file", "edit_file", "run_code"):
        return f"{tool_result}\n{refusal_hint}"
    return tool_result


def _run_tool_once(tool_def, tool_name, args, refusal_hint,
                   treat_store_refusal_as_guidance=False):
    """Run one fresh tool call, translating failures into result text.

    Returns (tool_result, outcome) with outcome "ok", "guided",
    "refused", or "error". A refusal is a safety boundary, not a
    failure of the work, but it still ends the call with an
    error-shaped result. A crashing tool never crashes the loop.

    When the caller's guidance handles the blocked write (issue #104:
    the step names no output file, so a blocked store write means the
    work belongs in the harness's record), a HarnessStoreRefusal is
    returned as "guided": it neither counts as an error nor pretends
    the call succeeded (no SUCCESS_STEER, no last_success_key, prior
    errors preserved). A run_code program that exited non-zero still
    returns "error" even when its output_path targeted .harness/.
    """
    try:
        tool_result = tool_def["func"](args)
    except _tools.Refusal as refusal:
        guidance_result = _apply_refusal_hint(
            f"ERROR: {refusal}", tool_name, refusal_hint)
        if (treat_store_refusal_as_guidance and refusal_hint
                and isinstance(refusal, _tools.HarnessStoreRefusal)):
            return guidance_result, "guided"
        return guidance_result, "refused"
    except _tools.ToolError as e:
        return f"ERROR: {e}", "error"
    except Exception as e:  # never let a tool crash the loop
        return f"ERROR: tool crashed: {type(e).__name__}: {e}"[:500], "error"
    if getattr(tool_result, "store_path_ignored", False) and refusal_hint:
        if getattr(tool_result, "program_failed", False):
            result_with_guidance = (
                tool_result if treat_store_refusal_as_guidance
                else _apply_refusal_hint(tool_result, tool_name, refusal_hint)
            )
            return result_with_guidance, "error"
        outcome = "guided" if treat_store_refusal_as_guidance else "refused"
        return _apply_refusal_hint(tool_result, tool_name, refusal_hint), outcome
    return tool_result, "ok"


def run(task: str, cfg, chat_fn=None, on_step=None, done_gate=None,
        only_tools=None, refusal_hint=None,
        treat_store_refusal_as_guidance=False) -> RunResult:
    """Run the agent loop. chat_fn(messages, tools) -> assistant message dict;
    inject a fake for tests. on_step(step) receives each Step for live display.
    done_gate(steps) -> str | None: consulted once before a DONE: is accepted;
    returning text pushes back with that message instead (the caller decides
    what "ready to finish" requires — e.g. the planner's grounding gate).
    only_tools: optional allowlist of tool names (v0.8.1 Tier 2 discovery
    runs read-only: the registry itself is restricted, so a step cannot
    write even if its instructions say to).
    refusal_hint: optional text appended to a write tool's refusal
    result (issue #48): a refused write is actionable only when the
    feedback names where the work belongs, and only the caller (a
    plan step) knows that; the loop itself stays step-agnostic.
    treat_store_refusal_as_guidance: the guidance handles a blocked
    .harness-store write (issue #104, no output file named), so the
    refusal returns outcome "guided" instead of counting as an error
    or pretending the call succeeded.

    Budget accounting (v0.8.1): cfg.max_steps bounds the model's own
    turns. The harness's capped pushbacks (the done_gate, at most 2, and
    the DONE-after-error pushback, at most 1) each refund the turn they
    consumed: three live plan steps died with their work done because
    supervision spent their budgets. Everything else counts as before,
    including the uncapped narration nudge, so refunds cannot loop."""
    chat_fn = chat_fn or (lambda messages, tool_defs: _client.chat(
        cfg.endpoint, cfg.model, messages,
        tools=_client.to_ollama_tools(tool_defs) if tool_defs else None,
        temperature=cfg.temperature, top_p=cfg.top_p,
        timeout=cfg.request_timeout))

    jail = _tools.Jail(cfg.workspace)
    registry = _tools.make_tools(jail, cfg.blocked_substrings, cfg.exec_timeout,
                                 cfg.max_output_chars)
    if only_tools is not None:
        registry = {k: v for k, v in registry.items() if k in only_tools}
    tool_defs = [{k: d[k] for k in ("name", "description", "parameters")}
                 for d in registry.values()]

    messages = [
        {"role": "system", "content": prompts.build_system_prompt(tool_defs)},
        {"role": "user", "content": task},
    ]
    result = RunResult(status="done", answer="")
    errors = 0
    last_call_key: tuple | None = None  # (tool_name, canonical args) of previous step
    # The last call that actually ran and succeeded. A repeat of it never
    # runs the tool again, so it is supervision, not a tool error, and it
    # must not consume the consecutive-error budget (issue 49).
    last_success_key: tuple | None = None
    # What the previous tool interaction was: None (no calls yet), "ok",
    # "guided" (.harness store refusal with no-output guidance),
    # "refused", "error", or "nudged" (repeat-after-success nudge).
    last_outcome: str | None = None
    last_tool_result = ""  # cached for a repeated successful call
    consecutive_repeats = 0
    error_pushback_sent = False
    gate_fires = 0  # done_gate pushbacks so far (capped at 2, v0.8.1 gate v2)

    def emit(step: Step):
        result.steps.append(step)
        if on_step:
            on_step(step)

    n = 0
    pushbacks = 0  # capped harness pushbacks fired; each refunds its turn
    hit_error_limit = False
    while n < cfg.max_steps + pushbacks:
        n += 1
        try:
            msg = chat_fn(messages, tool_defs)
        except Exception as e:  # model/transport failure ends the run
            result.status = "model_error"
            result.answer = f"Model call failed: {e}"
            return result

        content = (msg.get("content") or "").strip()
        native_calls = msg.get("tool_calls") or []

        tool_name, args, path = None, None, "final"
        if native_calls:
            fn = native_calls[0].get("function", {})
            tool_name, args, path = fn.get("name"), fn.get("arguments", {}), "native"
            if len(native_calls) > 1:
                content += f" [note: model made {len(native_calls)} calls; harness ran the first]"
        else:
            thought, fb = _extract_fallback(content)
            if fb:
                content, tool_name, args, path = thought, fb["name"], fb["arguments"], "fallback"

        assistant_msg: dict = {"role": "assistant", "content": msg.get("content") or ""}
        if native_calls:
            assistant_msg["tool_calls"] = native_calls
        elif tool_name is not None:
            # Fallback path: synthesize the call so history shows the action.
            assistant_msg["tool_calls"] = [{"function": {
                "name": tool_name,
                "arguments": args if isinstance(args, dict) else {}}}]
        messages.append(assistant_msg)

        if tool_name is None:
            if content.strip().upper().startswith("DONE:"):
                if last_outcome == "error" and not error_pushback_sent:
                    # The model is declaring victory over a failed action
                    # (e.g. a plan referencing a file that doesn't exist).
                    # Push back once and demand engagement with the error.
                    error_pushback_sent = True
                    pushbacks += 1  # harness turn, not model work: refund it
                    emit(Step(n, content, None, None, None, "nudge"))
                    messages.append({"role": "user",
                                     "content": prompts.DONE_AFTER_ERROR_PUSHBACK})
                    continue
                if done_gate is not None and gate_fires < 2:
                    # Caller-supplied readiness check (e.g. grounding: the
                    # step never read the earlier output it builds on, or
                    # read it and changed nothing). Consulted on every
                    # DONE until it clears, capped at two pushbacks — the
                    # gate advises with teeth, it does not imprison.
                    try:
                        pushback = done_gate(list(result.steps))
                    except Exception:
                        pushback = None
                    if pushback:
                        gate_fires += 1
                        pushbacks += 1  # harness turn, not model work: refund it
                        emit(Step(n, content, None, None, None, "nudge"))
                        messages.append({"role": "user", "content": pushback})
                        continue
                emit(Step(n, content, None, None, None, "final"))
                result.answer = content
                result.status = "done"
                return result
            # The model narrated instead of acting: nudge it back to work.
            emit(Step(n, content, None, None, None, "nudge"))
            messages.append({"role": "user", "content": prompts.NUDGE_PROMPT})
            continue

        # Validate and execute.
        succeeded = False
        tool_def = registry.get(tool_name)
        if tool_def is None:
            tool_result = f"ERROR: unknown tool: {tool_name!r}"
            errors += 1
            last_outcome = "error"
        else:
            try:
                args = _tools.validate_args(tool_def, args)
            except _tools.ToolError as e:
                tool_result = f"ERROR: {e}"
                errors += 1
                last_outcome = "error"
            else:
                call_key = (tool_name, json.dumps(args, sort_keys=True, default=str))
                repeat = _repeat_answer(call_key, last_call_key,
                                        last_outcome, last_success_key,
                                        last_tool_result, consecutive_repeats)
                if repeat is not None:
                    tool_result, last_outcome, counts_as_error = repeat
                    if last_outcome == "nudged":
                        consecutive_repeats += 1
                    if counts_as_error:
                        errors += 1
                else:
                    last_call_key = call_key
                    consecutive_repeats = 0
                    tool_result, last_outcome = _run_tool_once(
                        tool_def, tool_name, args, refusal_hint,
                        treat_store_refusal_as_guidance)
                    last_tool_result = str(tool_result)
                    if last_outcome == "ok":
                        last_success_key = call_key
                        errors = 0
                        succeeded = True
                        error_pushback_sent = False
                    elif last_outcome == "guided":
                        pass
                    else:
                        errors += 1

        if path == "native":
            result.native_calls += 1
        else:
            result.fallback_calls += 1
        emit(Step(n, content, tool_name, args if isinstance(args, dict) else None,
                  tool_result, path))
        # Label the result with the call that produced it — the model can't
        # connect an orphaned result to its action. Then, on success, say so
        # plainly and steer to the next move instead of leaving it guessing.
        arg_label = json.dumps(args, default=str)[:160] if isinstance(args, dict) else ""
        messages.append({"role": "tool",
                         "content": f"[result of {tool_name} {arg_label}]\n{tool_result}"})
        if succeeded:
            messages.append({"role": "user", "content": prompts.SUCCESS_STEER})

        if errors >= cfg.max_consecutive_errors:
            result.status = "error_limit"
            hit_error_limit = True
            break
    if not hit_error_limit:
        # The budget ran out (the model's own turns plus any refunded
        # pushback turns): the run ends as a step-limit failure.
        result.status = "max_steps"

    # One final call so the run ends with a human-readable summary, not a trace.
    try:
        messages.append({"role": "user", "content": prompts.FINAL_SUMMARY_PROMPT})
        msg = chat_fn(messages, None)
        result.answer = (msg.get("content") or "").strip() or "(no summary)"
    except Exception as e:
        result.answer = f"(summary call failed: {e})"
    return result


def _trace_step_record(step: Step) -> dict:
    return {
        "step": step.n,
        "path": step.path,
        "thought": step.thought,
        "tool": step.tool,
        "args": step.args,
        "result": (step.result or "")[:2000],
    }


def write_trace(path: str, task: str, cfg, result: RunResult) -> None:
    header = {
        "task": task,
        "model": cfg.model,
        "endpoint": cfg.endpoint,
        "status": result.status,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    with open(path, "w") as f:
        f.write(json.dumps(header) + "\n")
        for step in result.steps:
            f.write(json.dumps(_trace_step_record(step)) + "\n")
