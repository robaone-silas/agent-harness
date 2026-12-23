#!/usr/bin/env python3
"""Tests for the run_code tool.

Field failure behind it (2026-11-04): gemma4:e2b asked directly
"How many E's are in seventeen" answered 5, with a confident miscount
in its reasoning. Asked to write a counting function instead, it wrote
a correct regex counter that, when run, returns 4. Same model, same
question, different reliability by mode: a direct answer is attestation,
an executed program is checkable. The gap was vocabulary and ownership:
the toolset could write a file and run a shell command, but only in two
separate steps, so the model had to sequence the write and the run and
then transcribe the result into its answer, and transcription is where
a correct computation becomes a wrong claim.

run_code collapses that into one harness-owned step. The model supplies
Python code, the harness writes it to a jailed internal script, runs it
inside an isolated Python sandbox (`-I`, sanitized environment, resource
limits, and a runtime audit hook with blocked-command and timeout guards),
and, when an output path is given, writes the program's exact stdout to
that file itself. The verifier then checks the file, never the model's
prose about the file.

Run: python3 tests/test_run_code.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import loop
from harness.config import Config
from harness.discovery import READ_ONLY_TOOLS
from harness.tools import Jail, Refusal, ToolError, make_tools


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        raise AssertionError(name)


def make_registry(exec_timeout=30, blocked=()):
    workspace_dir = tempfile.mkdtemp(prefix="run-code-test-")
    registry = make_tools(Jail(workspace_dir), blocked, exec_timeout, 2000)
    return registry, workspace_dir


def t_run_code_returns_program_output():
    registry, workspace_dir = make_registry()
    try:
        result = registry["run_code"]["func"]({
            "code": "print(sum(1 for character in 'seventeen' if character == 'e'))"})
        check("result reports exit zero", result.startswith("exit=0"), result)
        check("result carries the computed count", "\n4" in result, result)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_writes_exact_stdout_to_output_path():
    registry, workspace_dir = make_registry()
    try:
        result = registry["run_code"]["func"]({
            "code": "print(sum(1 for character in 'seventeen' if character == 'e'))",
            "output_path": "answer.txt"})
        check("result names the output file", "answer.txt" in result, result)
        check("file holds the exact stdout, not a transcription",
              Path(workspace_dir, "answer.txt").read_text() == "4\n",
              repr(Path(workspace_dir, "answer.txt").read_text()))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_failure_writes_no_output_file():
    registry, workspace_dir = make_registry()
    try:
        result = registry["run_code"]["func"]({
            "code": "raise ValueError('deliberate failure')",
            "output_path": "answer.txt"})
        check("result reports a nonzero exit", result.startswith("exit=1"), result)
        check("result carries the program error", "ValueError" in result, result)
        check("no output file on failure",
              not Path(workspace_dir, "answer.txt").exists())
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_output_path_escape_refused():
    registry, workspace_dir = make_registry()
    try:
        try:
            registry["run_code"]["func"]({
                "code": "print('x')", "output_path": "../escape.txt"})
            check("escape refused", False, "no exception raised")
        except Refusal:
            check("escape refused", True)
        check("nothing written outside",
              not Path(workspace_dir).parent.joinpath("escape.txt").exists())
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_output_path_inside_harness_store_runs_without_writing():
    # Issue #22: .harness is run records, not deliverables, so nothing
    # is ever written there. Field failure, Marcus parts order
    # (2026-12-21): a compute-only step named its own step record as
    # output_path because the step prompt says its output is stored
    # there; refusing the whole call threw away correct computations
    # until the step ran out of turns. The program now runs, its output
    # comes back (and lands in the step record), and no file is written.
    registry, workspace_dir = make_registry()
    try:
        result = registry["run_code"]["func"]({
            "code": "print('keybed assembly: 1')",
            "output_path": ".harness/runs/X/step-03.md"})
        check("the program ran and its output came back",
              result.startswith("exit=0") and "keybed assembly: 1" in result,
              result)
        check("nothing was written into the harness store",
              not Path(workspace_dir, ".harness/runs/X/step-03.md").exists())
        check("the result explains the ignored output_path",
              ".harness" in result and "not written" in result, result)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_blocked_code_refused():
    registry, workspace_dir = make_registry(blocked=("rm -rf /",))
    try:
        try:
            registry["run_code"]["func"]({"code": "import os\nos.system('rm -rf /')"})
            check("blocked code refused", False, "no exception raised")
        except Refusal:
            check("blocked code refused", True)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_empty_code_rejected():
    registry, workspace_dir = make_registry()
    try:
        try:
            registry["run_code"]["func"]({"code": "   "})
            check("empty code rejected", False, "no exception raised")
        except ToolError:
            check("empty code rejected", True)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_generated_script_not_listed_as_deliverable():
    registry, workspace_dir = make_registry()
    try:
        registry["run_code"]["func"]({
            "code": "print('4')", "output_path": "answer.txt"})
        listing = registry["list_dir"]["func"]({"path": "."})
        check("answer file is listed", "answer.txt" in listing, listing)
        check("generated script is not listed",
              ".harness" not in listing and "run_code" not in listing, listing)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_second_call_overwrites_output():
    registry, workspace_dir = make_registry()
    try:
        registry["run_code"]["func"]({
            "code": "print('first')", "output_path": "answer.txt"})
        registry["run_code"]["func"]({
            "code": "print('second')", "output_path": "answer.txt"})
        check("second run replaces the first output",
              Path(workspace_dir, "answer.txt").read_text() == "second\n",
              repr(Path(workspace_dir, "answer.txt").read_text()))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_times_out_like_exec():
    registry, workspace_dir = make_registry(exec_timeout=1)
    try:
        try:
            registry["run_code"]["func"]({
                "code": "import time\ntime.sleep(5)"})
            check("timeout raised", False, "no exception raised")
        except ToolError as error:
            check("timeout raised", "timed out" in str(error), str(error))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_registered_and_described_for_the_model():
    registry, workspace_dir = make_registry()
    try:
        check("run_code registered", "run_code" in registry, str(sorted(registry)))
        description = registry["run_code"]["description"].lower()
        check("description says the harness runs the code",
              "run" in description, description)
        check("description steers away from prose answers",
              "instead" in description and "prose" in description, description)
        parameters = registry["run_code"]["parameters"]
        check("code is required", "code" in parameters["required"],
              str(parameters["required"]))
        check("output_path is optional",
              "output_path" not in parameters["required"],
              str(parameters["required"]))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_is_not_a_discovery_tool():
    check("run_code not in READ_ONLY_TOOLS",
          "run_code" not in READ_ONLY_TOOLS, str(READ_ONLY_TOOLS))


def t_run_code_through_the_loop_writes_the_answer():
    workspace_dir = tempfile.mkdtemp(prefix="run-code-loop-")
    try:
        config = Config(workspace=workspace_dir, max_steps=8, step_max_steps=6,
                        max_consecutive_errors=3)
        queued_calls = [
            {"role": "assistant", "content": "Counting with code.",
             "tool_calls": [{"function": {"name": "run_code",
                                          "arguments": {
                                              "code": "print(sum(1 for character in 'seventeen' if character == 'e'))",
                                              "output_path": "answer.txt"}}}]},
        ]

        def fake_chat(messages, tool_defs):
            if queued_calls:
                return queued_calls.pop(0)
            return {"role": "assistant", "content": "DONE: counted with code."}

        run_result = loop.run("count the E's in seventeen with code", config,
                              chat_fn=fake_chat)
        check("loop run done", run_result.status == "done", run_result.status)
        check("loop run wrote the computed answer",
              Path(workspace_dir, "answer.txt").read_text() == "4\n",
              repr(Path(workspace_dir, "answer.txt").read_text()))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_blank_output_path_rejected():
    registry, workspace_dir = make_registry()
    try:
        try:
            registry["run_code"]["func"]({"code": "print(1)", "output_path": "   "})
            check("blank output_path rejected", False, "no error raised")
        except ToolError as error:
            check("blank output_path rejected", "blank" in str(error), str(error))
        check("blank output_path wrote no file",
              sorted(p.name for p in Path(workspace_dir).iterdir()) == [],
              str(sorted(Path(workspace_dir).iterdir())))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_directory_output_path_rejected():
    registry, workspace_dir = make_registry()
    try:
        Path(workspace_dir, "results").mkdir()
        try:
            registry["run_code"]["func"]({"code": "print(1)", "output_path": "results"})
            check("directory output_path rejected", False, "no error raised")
        except ToolError as error:
            check("directory output_path rejected", "directory" in str(error), str(error))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_non_string_arguments_rejected():
    registry, workspace_dir = make_registry()
    try:
        for bad_args in ({"code": 42}, {"code": "print(1)", "output_path": 7}):
            try:
                registry["run_code"]["func"](bad_args)
                check(f"non-string rejected {bad_args}", False, "no error raised")
            except ToolError:
                check(f"non-string rejected {bad_args}", True)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_silent_program_writes_no_output_file():
    registry, workspace_dir = make_registry()
    try:
        result = registry["run_code"]["func"]({
            "code": "x = 1",
            "output_path": "answer.txt"})
        check("silent program writes no output file",
              not Path(workspace_dir, "answer.txt").exists(), result)
        check("silent program reports why",
              "printed nothing" in result, result)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_each_call_gets_its_own_script():
    registry, workspace_dir = make_registry()
    try:
        registry["run_code"]["func"]({"code": "print('first')"})
        registry["run_code"]["func"]({"code": "print('second')"})
        scripts = sorted(Path(workspace_dir, ".harness", "generated").glob("run_code_*.py"))
        contents = sorted(p.read_text() for p in scripts)
        check("each run_code call keeps its own script",
              contents == ["print('first')", "print('second')"], str(contents))
    finally:
        shutil.rmtree(workspace_dir)


def t_grep_files_skips_harness_store():
    registry, workspace_dir = make_registry()
    try:
        registry["run_code"]["func"]({"code": "print('needle')"})
        Path(workspace_dir, "notes.py").write_text("needle here\n")
        found = registry["grep_files"]["func"]({"pattern": "needle", "glob": "*.py"})
        check("grep_files ignores .harness store",
              ".harness" not in found and "notes.py" in found, found)
    finally:
        shutil.rmtree(workspace_dir)


def assert_raises(exc_type, fn, label):
    try:
        fn()
    except exc_type as error:
        check(label, True)
        return error
    check(label, False, f"expected {exc_type.__name__}")
    return None


def t_run_code_empty_string_output_path_rejected():
    registry, workspace_dir = make_registry()
    try:
        error = assert_raises(
            ToolError,
            lambda: registry["run_code"]["func"]({"code": "print(1)", "output_path": ""}),
            "empty string output_path rejected",
        )
        check("empty string output_path message", "blank" in str(error), str(error))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_blocks_write_outside_jail():
    registry, workspace_dir = make_registry()
    outside_dir = tempfile.mkdtemp(prefix="run-code-outside-")
    outside_file = Path(outside_dir, "escape.txt")
    try:
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": f"open({str(outside_file)!r}, 'w').write('pwned')"
            }),
            "direct write outside jail refused",
        )
        check("outside file was not created", not outside_file.exists())
    finally:
        shutil.rmtree(workspace_dir)
        shutil.rmtree(outside_dir)


def t_run_code_blocks_read_outside_jail():
    registry, workspace_dir = make_registry()
    outside_dir = tempfile.mkdtemp(prefix="run-code-secret-")
    outside_file = Path(outside_dir, "secret.txt")
    outside_file.write_text("TOP_SECRET")
    try:
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": f"print(open({str(outside_file)!r}).read())"
            }),
            "direct read outside jail refused",
        )
    finally:
        shutil.rmtree(workspace_dir)
        shutil.rmtree(outside_dir)


def t_run_code_blocks_direct_write_into_harness_store():
    registry, workspace_dir = make_registry()
    try:
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "open('.harness/evil.txt', 'w').write('x')"
            }),
            "direct write inside .harness refused",
        )
        check("harness evil file not created",
              not Path(workspace_dir, ".harness", "evil.txt").exists())
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_blocks_reading_generated_scripts():
    registry, workspace_dir = make_registry()
    try:
        registry["run_code"]["func"]({"code": "print('first')"})
        scripts = list(Path(workspace_dir, ".harness", "generated").glob("run_code_*.py"))
        check("generated script exists", len(scripts) == 1)
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": f"print(open({str(scripts[0])!r}).read())"
            }),
            "reading .harness/generated refused",
        )
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_blocks_caught_sandbox_violation():
    registry, workspace_dir = make_registry()
    outside_dir = tempfile.mkdtemp(prefix="run-code-caught-")
    outside_file = Path(outside_dir, "escape.txt")
    try:
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": (
                    "try:\n"
                    f"    open({str(outside_file)!r}, 'w').write('pwned')\n"
                    "except Exception:\n"
                    "    pass\n"
                    "print('ok')\n"
                ),
                "output_path": "answer.txt",
            }),
            "caught sandbox violation still refused",
        )
        check("no output written after caught violation",
              not Path(workspace_dir, "answer.txt").exists())
        check("outside file not created", not outside_file.exists())
    finally:
        shutil.rmtree(workspace_dir)
        shutil.rmtree(outside_dir)


def t_run_code_blocks_obfuscated_os_system_and_subprocess():
    registry, workspace_dir = make_registry(blocked=("rm -rf /",))
    try:
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import os\nos.system('echo r' + 'm -rf /')"
            }),
            "obfuscated os.system refused",
        )
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import subprocess\nsubprocess.run(['echo', 'hi'])"
            }),
            "subprocess refused",
        )
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_blocks_network_ctypes_and_symlink_escape():
    registry, workspace_dir = make_registry()
    outside_dir = tempfile.mkdtemp(prefix="run-code-sym-")
    outside_file = Path(outside_dir, "secret.txt")
    outside_file.write_text("SECRET")
    try:
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import socket\nsocket.socket()"
            }),
            "socket refused",
        )
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import ctypes\nctypes.CDLL(None)"
            }),
            "ctypes refused",
        )
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": f"import os\nos.symlink({str(outside_file)!r}, 'leak.txt')"
            }),
            "symlink outside jail refused",
        )
    finally:
        shutil.rmtree(workspace_dir)
        shutil.rmtree(outside_dir)


def t_run_code_strips_host_environment_secrets():
    import os
    registry, workspace_dir = make_registry()
    previous = os.environ.get("HARNESS_TEST_SECRET_TOKEN")
    os.environ["HARNESS_TEST_SECRET_TOKEN"] = "super-secret-value-123"
    try:
        result = registry["run_code"]["func"]({
            "code": "import os\nprint(os.environ.get('HARNESS_TEST_SECRET_TOKEN', 'MISSING'))"
        })
        check("host secret stripped from run_code env",
              "MISSING" in result and "super-secret-value-123" not in result, result)
    finally:
        if previous is None:
            os.environ.pop("HARNESS_TEST_SECRET_TOKEN", None)
        else:
            os.environ["HARNESS_TEST_SECRET_TOKEN"] = previous
        shutil.rmtree(workspace_dir)


def t_run_code_allows_workspace_io_and_stdlib_computation():
    registry, workspace_dir = make_registry()
    try:
        Path(workspace_dir, "data.csv").write_text("item,amount\na,10\nb,15\n")
        result = registry["run_code"]["func"]({
            "code": (
                "import csv, json, math, random, datetime\n"
                "with open('data.csv') as f:\n"
                "    total = sum(int(r['amount']) for r in csv.DictReader(f))\n"
                "with open('scratch.txt', 'w') as out:\n"
                "    out.write(str(total))\n"
                "print(json.dumps({'total': total, 'sqrt': int(math.sqrt(total))}))\n"
            ),
            "output_path": "summary.json",
        })
        check("workspace I/O and stdlib computation succeeds",
              result.startswith("exit=0") and Path(workspace_dir, "scratch.txt").read_text() == "25",
              result)
        check("summary written", '"total": 25' in Path(workspace_dir, "summary.json").read_text())
    finally:
        shutil.rmtree(workspace_dir)


def t_grep_files_skips_symlinks_outside_jail():
    registry, workspace_dir = make_registry()
    outside_dir = tempfile.mkdtemp(prefix="grep-outside-")
    outside_file = Path(outside_dir, "secret.txt")
    outside_file.write_text("needle outside\n")
    try:
        Path(workspace_dir, "leak.txt").symlink_to(outside_file)
        Path(workspace_dir, "inside.txt").write_text("needle inside\n")
        found = registry["grep_files"]["func"]({"pattern": "needle", "glob": "*.txt"})
        check("grep_files ignores outside symlink",
              "leak.txt" not in found and "inside.txt" in found, found)
    finally:
        shutil.rmtree(workspace_dir)
        shutil.rmtree(outside_dir)


def t_run_code_refusal_triggers_refusal_hint_in_loop():
    workspace_dir = tempfile.mkdtemp(prefix="run-code-hint-")
    try:
        config = Config(workspace=workspace_dir, max_steps=4, step_max_steps=4,
                        max_consecutive_errors=3)
        seen_user_messages = []
        queued_calls = [
            {"role": "assistant", "content": "Writing to .harness.",
             "tool_calls": [{"function": {"name": "run_code",
                                          "arguments": {
                                              "code": "print('4')",
                                              "output_path": ".harness/answer.txt"}}}]},
            {"role": "assistant", "content": "DONE: stopped."},
        ]

        def fake_chat(messages, tool_defs):
            seen_user_messages.append([m["content"] for m in messages if m["role"] == "user"])
            return queued_calls.pop(0)

        run_result = loop.run(
            "compute count",
            config,
            chat_fn=fake_chat,
            refusal_hint="Write deliverables to answer.txt instead.",
        )
        first_result = run_result.steps[0].result or ""
        check("a .harness output_path still gets the step's output-file hint",
              "Write deliverables to answer.txt instead." in first_result,
              first_result)
        check("and the program still ran",
              first_result.startswith("exit=0"), first_result)
        check("deliverable-bearing .harness misroute does not send SUCCESS_STEER",
              not any("that succeeded" in text for text in seen_user_messages[1]),
              str(seen_user_messages[1]))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_harness_output_path_without_refusal_hint_succeeds_in_loop():
    workspace_dir = tempfile.mkdtemp(prefix="run-code-compute-")
    try:
        config = Config(workspace=workspace_dir, max_steps=4, step_max_steps=4,
                        max_consecutive_errors=3)
        seen_user_messages = []
        queued_calls = [
            {"role": "assistant", "content": "Computing.",
             "tool_calls": [{"function": {"name": "run_code",
                                          "arguments": {
                                              "code": "print('4')",
                                              "output_path": ".harness/step-01.md"}}}]},
            {"role": "assistant", "content": "DONE: computed 4."},
        ]

        def fake_chat(messages, tool_defs):
            seen_user_messages.append([m["content"] for m in messages if m["role"] == "user"])
            return queued_calls.pop(0)

        run_result = loop.run("compute count", config, chat_fn=fake_chat)
        check("compute-only .harness output_path sends SUCCESS_STEER",
              any("that succeeded" in text for text in seen_user_messages[1]),
              str(seen_user_messages[1]))
        check("compute-only run finishes done", run_result.status == "done", run_result.status)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_stdout_magic_phrase_does_not_trigger_refusal_hint():
    workspace_dir = tempfile.mkdtemp(prefix="run-code-magic-")
    try:
        config = Config(workspace=workspace_dir, max_steps=4, step_max_steps=4,
                        max_consecutive_errors=3)
        queued_calls = [
            {"role": "assistant", "content": "Writing normal file.",
             "tool_calls": [{"function": {"name": "run_code",
                                          "arguments": {
                                              "code": "print('so its output was not written there')",
                                              "output_path": "answer.txt"}}}]},
            {"role": "assistant", "content": "DONE: wrote answer.txt."},
        ]

        def fake_chat(messages, tool_defs):
            return queued_calls.pop(0)

        run_result = loop.run(
            "write output",
            config,
            chat_fn=fake_chat,
            refusal_hint="Write deliverables to answer.txt instead.",
        )
        first_result = run_result.steps[0].result or ""
        check("normal output_path does not attach refusal_hint when stdout contains magic phrase",
              "Write deliverables to answer.txt instead." not in first_result,
              first_result)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_blocks_chdir_and_dir_fd_escape():
    registry, workspace_dir = make_registry()
    outside_dir = tempfile.mkdtemp(prefix="run-code-dirfd-")
    outside_secret = Path(outside_dir, "secret.txt")
    outside_secret.write_text("TOP_SECRET")
    outside_escape = Path(outside_dir, "pwned.txt")
    Path(workspace_dir, "sub").mkdir()
    try:
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import os\nos.chdir('sub')"
            }),
            "os.chdir inside jail refused",
        )
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import os\nos.fchdir(0)"
            }),
            "os.fchdir refused",
        )
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import os\nos.open('.', os.O_RDONLY)"
            }),
            "opening jail root directory refused",
        )
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": "import os\nos.open('missing', os.O_RDONLY | os.O_DIRECTORY)"
            }),
            "O_DIRECTORY open refused",
        )
        rel_outside = f"../{Path(outside_dir).name}"
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": (
                    "import os\n"
                    "fd = os.open('.', os.O_RDONLY)\n"
                    "os.chdir('sub')\n"
                    f"with os.fdopen(os.open('{rel_outside}/secret.txt', os.O_RDONLY, dir_fd=fd)) as f:\n"
                    "    print(f.read())\n"
                )
            }),
            "dir_fd + chdir outside read refused",
        )
        assert_raises(
            Refusal,
            lambda: registry["run_code"]["func"]({
                "code": (
                    "import os\n"
                    "fd = os.open('.', os.O_RDONLY)\n"
                    "os.chdir('sub')\n"
                    f"out = os.open('{rel_outside}/pwned.txt', os.O_WRONLY | os.O_CREAT, dir_fd=fd)\n"
                    "os.write(out, b'pwned')\n"
                )
            }),
            "dir_fd + chdir outside write refused",
        )
        check("outside file not created via dir_fd escape", not outside_escape.exists())
    finally:
        shutil.rmtree(workspace_dir)
        shutil.rmtree(outside_dir)


def t_run_code_handles_closed_refusal_fd_without_bypass():
    registry, workspace_dir = make_registry()
    outside_dir = tempfile.mkdtemp(prefix="run-code-closefd-")
    outside_file = Path(outside_dir, "escape.txt")
    try:
        uncaught_result = registry["run_code"]["func"]({
            "code": (
                "import os\n"
                "os.closerange(3, 32)\n"
                f"open({str(outside_file)!r}, 'w').write('pwned')\n"
            ),
            "output_path": "answer.txt",
        })
        check("closed refusal_fd uncaught violation still fails",
              uncaught_result.startswith("exit=1"), uncaught_result)
        check("closed refusal_fd raises PermissionError, not OSError",
              "PermissionError" in uncaught_result, uncaught_result)
        check("closed refusal_fd uncaught writes no output_path",
              not Path(workspace_dir, "answer.txt").exists())

        caught_result = registry["run_code"]["func"]({
            "code": (
                "import os\n"
                "os.closerange(3, 32)\n"
                "try:\n"
                f"    open({str(outside_file)!r}, 'w').write('pwned')\n"
                "except PermissionError:\n"
                "    pass\n"
                "print('ok')\n"
            ),
            "output_path": "answer.txt",
        })
        check("closed refusal_fd caught violation still exits nonzero",
              caught_result.startswith("exit=1"), caught_result)
        check("closed refusal_fd caught writes no output_path",
              not Path(workspace_dir, "answer.txt").exists())
        check("outside file not created with closed refusal_fd",
              not outside_file.exists())
    finally:
        shutil.rmtree(workspace_dir)
        shutil.rmtree(outside_dir)


def t_run_code_keeps_the_file_the_program_wrote_to_output_path():
    """Field failure, Marcus parts order (2026-12-21): the program
    wrote the correct order list to parts-order-list.txt itself, named
    the same file as output_path, and printed a status line. The
    harness then wrote that stdout over the list, so the deliverable
    became "Calculation complete and written to parts-order-list.txt"."""
    registry, workspace_dir = make_registry()
    try:
        program = (
            "with open('order.txt', 'w') as order_file:\n"
            "    order_file.write('keybed assembly,1\\n')\n"
            "print('Order list written to order.txt')\n")
        result = registry["run_code"]["func"]({
            "code": program, "output_path": "order.txt"})
        check("the program's own file content survives",
              Path(workspace_dir, "order.txt").read_text() == "keybed assembly,1\n",
              repr(Path(workspace_dir, "order.txt").read_text()))
        check("the result says the program's file was kept",
              "kept" in result and "order.txt" in result, result)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_still_writes_stdout_over_an_untouched_earlier_file():
    registry, workspace_dir = make_registry()
    try:
        Path(workspace_dir, "answer.txt").write_text("stale\n")
        registry["run_code"]["func"]({
            "code": "print('fresh')", "output_path": "answer.txt"})
        check("stdout replaces a file the program did not write",
              Path(workspace_dir, "answer.txt").read_text() == "fresh\n",
              repr(Path(workspace_dir, "answer.txt").read_text()))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_handles_program_deleting_existing_output_path():
    registry, workspace_dir = make_registry()
    try:
        Path(workspace_dir, "answer.txt").write_text("stale\n")
        result = registry["run_code"]["func"]({
            "code": "import os\nos.remove('answer.txt')\nprint('rebuilt')",
            "output_path": "answer.txt",
        })
        check("deleting pre-existing output_path does not crash",
              result.startswith("exit=0"), result)
        check("stdout replaces deleted pre-existing output_path",
              Path(workspace_dir, "answer.txt").read_text() == "rebuilt\n",
              repr(Path(workspace_dir, "answer.txt").read_text()))
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_silent_program_that_writes_output_path_reports_kept():
    registry, workspace_dir = make_registry()
    try:
        program = (
            "with open('order.txt', 'w') as order_file:\n"
            "    order_file.write('keybed assembly,1\\n')\n"
        )
        result = registry["run_code"]["func"]({
            "code": program, "output_path": "order.txt"})
        check("silent program's written file survives",
              Path(workspace_dir, "order.txt").read_text() == "keybed assembly,1\n",
              repr(Path(workspace_dir, "order.txt").read_text()))
        check("silent program reports kept file instead of 'printed nothing'",
              "kept" in result and "printed nothing" not in result, result)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_refuses_to_parse_step_records_and_names_the_data_files():
    registry, workspace_dir = make_registry()
    try:
        Path(workspace_dir, "parts-inventory.csv").write_text("part,quantity\nfader,2\n")
        Path(workspace_dir, "parts-order-list.txt").write_text("")
        record = Path(workspace_dir, ".harness/runs/R/step-01.md")
        record.parent.mkdir(parents=True)
        record.write_text("# Step 1\nTraceback (most recent call last):\n")
        error = assert_raises(ToolError, lambda: registry["run_code"]["func"]({
            "code": "for line in open('.harness/runs/R/step-01.md'):\n    print(line)",
            "output_path": "parts-order-list.txt"}),
            "a program opening a step record is not run")
        message = str(error)
        check("the message names the workspace data file",
              "parts-inventory.csv" in message, message)
        check("the message does not list hidden store entries",
              ".harness," not in message, message)
        check("nothing was written to the output path",
              Path(workspace_dir, "parts-order-list.txt").read_text() == "")
        check("the step record error is not a safety refusal",
              not isinstance(error, Refusal), type(error).__name__)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_with_typed_in_values_still_runs():
    registry, workspace_dir = make_registry()
    try:
        result = registry["run_code"]["func"]({
            "code": "stock = {'fader': 2}\nprint('step-free', stock['fader'])"})
        check("a program that never opens step records runs", result.startswith("exit=0"), result)
    finally:
        shutil.rmtree(workspace_dir)


def t_run_code_runs_programs_on_workspace_files_named_like_step_records():
    registry, workspace_dir = make_registry()
    try:
        Path(workspace_dir, "step-01.md").write_text("Preheat the oven\n")
        result = registry["run_code"]["func"]({"code": "print(open('step-01.md').read())"})
        check("a workspace file named step-01.md is the user's data, and runs",
              result.startswith("exit=0") and "Preheat" in result, result)
    finally:
        shutil.rmtree(workspace_dir)


if __name__ == "__main__":
    for test_function in [t_run_code_returns_program_output,
                          t_run_code_writes_exact_stdout_to_output_path,
                          t_run_code_failure_writes_no_output_file,
                          t_run_code_output_path_escape_refused,
                          t_run_code_output_path_inside_harness_store_runs_without_writing,
                          t_run_code_blocked_code_refused,
                          t_run_code_empty_code_rejected,
                          t_run_code_generated_script_not_listed_as_deliverable,
                          t_run_code_second_call_overwrites_output,
                          t_run_code_times_out_like_exec,
                          t_run_code_registered_and_described_for_the_model,
                          t_run_code_is_not_a_discovery_tool,
                          t_run_code_through_the_loop_writes_the_answer,
                          t_run_code_blank_output_path_rejected,
                          t_run_code_directory_output_path_rejected,
                          t_run_code_non_string_arguments_rejected,
                          t_run_code_silent_program_writes_no_output_file,
                          t_run_code_each_call_gets_its_own_script,
                          t_grep_files_skips_harness_store,
                          t_run_code_empty_string_output_path_rejected,
                          t_run_code_blocks_write_outside_jail,
                          t_run_code_blocks_read_outside_jail,
                          t_run_code_blocks_direct_write_into_harness_store,
                          t_run_code_blocks_reading_generated_scripts,
                          t_run_code_blocks_caught_sandbox_violation,
                          t_run_code_blocks_obfuscated_os_system_and_subprocess,
                          t_run_code_blocks_network_ctypes_and_symlink_escape,
                          t_run_code_strips_host_environment_secrets,
                          t_run_code_allows_workspace_io_and_stdlib_computation,
                          t_grep_files_skips_symlinks_outside_jail,
                          t_run_code_refusal_triggers_refusal_hint_in_loop,
                          t_run_code_harness_output_path_without_refusal_hint_succeeds_in_loop,
                          t_run_code_stdout_magic_phrase_does_not_trigger_refusal_hint,
                          t_run_code_blocks_chdir_and_dir_fd_escape,
                          t_run_code_handles_closed_refusal_fd_without_bypass,
                          t_run_code_keeps_the_file_the_program_wrote_to_output_path,
                          t_run_code_still_writes_stdout_over_an_untouched_earlier_file,
                          t_run_code_handles_program_deleting_existing_output_path,
                          t_run_code_silent_program_that_writes_output_path_reports_kept,
                          t_run_code_refuses_to_parse_step_records_and_names_the_data_files,
                          t_run_code_with_typed_in_values_still_runs,
                          t_run_code_runs_programs_on_workspace_files_named_like_step_records]:
        test_function()
    print("\nAll run_code tests passed.")
