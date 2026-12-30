import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

from base import Case
from hx import hook, place
from hx.rules import coding


class Hooks(Case):
    def call(self, agent: str, event: dict) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(json.dumps(event))), mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            code = hook.main(agent)
        return code, out.getvalue(), err.getvalue()

    def own_rules(self, *locks) -> None:
        place.write(place.home() / "rules.json", {"packs": [{"name": "yours", "program": {"language": 1, "pack": "yours", "things": [], "strata": [], "locks": list(locks)}}]})

    LOCK = {"rule": "old", "kind": "lock", "on": ["edit"], "say": "Write a new one.", "when": [["is", "file.path", ["?f", "?p"]], ["like", "?p", "migrations/*"], ["not", "file.new", ["?f"]]]}

    def claude(self, name: str, tool: str, given: dict) -> dict:
        code, out, _ = self.call("claude", {"hook_event_name": name, "session_id": "s1", "cwd": str(self.project), "tool_name": tool, "tool_input": given})
        self.assertEqual(code, 0)
        return json.loads(out)

    def test_a_session_that_goes_to_another_folder(self):
        """Claude Code sends the folder in which its shell is now. The rules are about the one in which the session began."""
        new = {"rule": "new", "kind": "lock", "on": ["edit"], "say": "No.", "when": [["is", "file.path", ["?f", "?p"]], ["like", "?p", "*.sql"], ["is", "file.new", ["?f"]]]}
        secret = {"rule": "secret", "kind": "lock", "on": ["command"], "say": "No.", "when": [["is", "command.names", ["migrations/1.sql"]]]}
        self.own_rules(self.LOCK, new, secret)
        there = self.project / "migrations"
        self.claude("PreToolUse", "Bash", {"command": "cd migrations"})
        self.claude("PostToolUse", "Bash", {"command": "cd migrations"})
        with mock.patch.object(self, "project", there):
            self.assertIn("No.", json.dumps(self.claude("PreToolUse", "Bash", {"command": "cat 1.sql"})))
            self.assertEqual(self.claude("PreToolUse", "Bash", {"command": "ls"}), {})
            self.assertEqual(self.claude("PostToolUse", "Bash", {"command": "ls"}), {})
            self.assertEqual([p.name for p in there.iterdir()], ["1.sql"], "nothing is taken away and nothing is added")
            (there / "1.sql").write_text("drop\n")
            self.assertIn("reverted migrations/1.sql", self.claude("PostToolUse", "Bash", {"command": "sed .."})["reason"])
        self.assertEqual((there / "1.sql").read_text(), "create table a;\n")

    SWAP = {"rule": "pnpm", "kind": "swap", "on": ["command"], "say": "This project uses pnpm.", "when": [["is", "command.runs", ["npm"]]], "swap": {"old": ["npm *"], "new": "pnpm *"}}

    def test_another_command_in_place_of_the_one_that_was_written(self):
        self.own_rules(self.SWAP)
        got = self.claude("PreToolUse", "Bash", {"command": "npm install a", "timeout": 9})["hookSpecificOutput"]
        self.assertEqual(got["updatedInput"], {"command": "pnpm install a", "timeout": 9}, "Claude Code puts this in place of the whole input")
        self.assertNotIn("permissionDecision", got, "whether it may run is up to the permissions that you have set there")
        self.assertIn("HX runs `pnpm install a` instead of `npm install a`, as the user's rules want.", got["additionalContext"])
        got = self.claude("PreToolUse", "Bash", {"command": "npm publish"})["hookSpecificOutput"]  # the safety rules ask about pnpm publish as well
        self.assertEqual((got["permissionDecision"], got["updatedInput"]["command"]), ("ask", "pnpm publish"))
        for agent, event in (("codex", {"hook_event_name": "PreToolUse", "session_id": "s2", "cwd": str(self.project), "tool_name": "Bash", "tool_input": {"command": "npm ci && ls"}}),):
            got = json.loads(self.call(agent, event)[1])["hookSpecificOutput"]
            self.assertEqual((got["permissionDecision"], got["permissionDecisionReason"]), ("deny", "A rule wants another command here. Run this one: pnpm ci && ls"))
        code, _, err = self.call("freehand", {"event": "pre_bash", "session": "s3", "cwd": str(self.project), "command": "npm ci"})
        self.assertEqual((code, err.strip()), (1, "A rule wants another command here. Run this one: pnpm ci"))

    def test_claude_code(self):
        self.own_rules(self.LOCK)
        self.assertEqual(self.claude("PreToolUse", "Bash", {"command": "ls"}), {})
        got = self.claude("PreToolUse", "Bash", {"command": "git push --force"})["hookSpecificOutput"]
        self.assertEqual((got["permissionDecision"], got["hookEventName"]), ("deny", "PreToolUse"))
        got = self.claude("PreToolUse", "Bash", {"command": "git push"})["hookSpecificOutput"]
        self.assertEqual((got["permissionDecision"], got["permissionDecisionReason"]), ("ask", "This publishes commits to a remote repository."), "Claude Code asks the user itself")
        got = self.claude("PreToolUse", "Edit", {"file_path": str(self.project / "migrations" / "1.sql")})["hookSpecificOutput"]
        self.assertIn("Write a new one.", got["permissionDecisionReason"])
        self.assertEqual(self.claude("PreToolUse", "Write", {"file_path": str(self.project / "migrations" / "2.sql")}), {})
        (self.project / "migrations" / "1.sql").write_text("changed by a script\n")
        got = self.claude("PostToolUse", "Bash", {"command": "python change.py"})
        self.assertEqual(got["decision"], "block")
        self.assertIn("migrations/1.sql", got["reason"])
        self.assertEqual((self.project / "migrations" / "1.sql").read_text(), "create table a;\n")

    TESTS = {"rule": "tests", "kind": "lock", "on": ["finish"], "say": "Run the tests.", "when": [["not", "passed", ["npm test"]], ["is", "files_changed", ["?n"]], ["cmp", ">", "?n", 0]]}

    def test_the_end_in_claude_code(self):
        self.own_rules(self.TESTS)
        self.assertEqual(self.claude("Stop", "", {}), {})
        self.claude("PreToolUse", "Bash", {"command": "ls"})
        (self.project / "a.js").write_text("1\n")
        self.claude("PostToolUse", "Edit", {"file_path": str(self.project / "a.js")})
        got = self.claude("Stop", "", {})
        self.assertEqual(got["decision"], "block")
        self.assertIn("Run the tests.", got["reason"])
        self.claude("PostToolUse", "Bash", {"command": "npm test 2>&1 | tail"})
        self.assertIn("Run it by itself", self.claude("Stop", "", {})["reason"])
        self.claude("PostToolUseFailure", "Bash", {"command": "npm test"})
        self.assertEqual(self.claude("Stop", "", {})["decision"], "block")
        self.claude("PostToolUse", "Bash", {"command": "npm test"})
        self.assertEqual(self.claude("Stop", "", {}), {})

    def test_codex(self):
        self.own_rules(self.LOCK, self.TESTS)
        record = self.root / "rollout.jsonl"
        record.write_text("")
        def call(event, tool="", command="", key="exec-1"):
            code, out, _ = self.call("codex", {"hook_event_name": event, "session_id": "c", "cwd": str(self.project), "transcript_path": str(record), "tool_name": tool, "tool_input": {"command": command}, "tool_use_id": key, "tool_response": ""})
            self.assertEqual(code, 0)
            return json.loads(out)
        def ended(key, code):
            with open(record, "a") as f:
                f.write(json.dumps({"type": "event_msg", "payload": {"type": "item_completed", "item": {"type": "CommandExecution", "id": key, "exit_code": code}}}, separators=(",", ":")) + "\n")
        self.assertEqual(call("PreToolUse", "Bash", "ls"), {})
        got = call("PreToolUse", "Bash", "git push")["hookSpecificOutput"]
        self.assertEqual(got["permissionDecision"], "deny", "Codex does not let a hook ask")
        self.assertIn("let him run it", got["permissionDecisionReason"])
        patch = "*** Begin Patch\n*** Add File: new.js\n+1\n*** Update File: migrations/1.sql\n@@\n-a\n+b\n*** End Patch"
        self.assertIn("Write a new one.", call("PreToolUse", "apply_patch", patch)["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(call("PreToolUse", "apply_patch", "*** Begin Patch\n*** Add File: migrations/2.sql\n+x\n*** End Patch"), {}, "a new file is fine")
        (self.project / "migrations" / "2.sql").write_text("x\n")
        self.assertEqual(call("PostToolUse", "apply_patch", patch), {})
        self.assertEqual(call("Stop")["decision"], "block")
        call("PostToolUse", "Bash", "npm test", "exec-2")
        self.assertEqual(call("Stop")["decision"], "block", "how it ended is not known yet")
        ended("exec-2", 1)
        self.assertEqual(call("Stop")["decision"], "block", "it has failed")
        call("PostToolUse", "Bash", "npm test", "exec-3")
        ended("exec-3", 0)
        self.assertEqual(call("Stop"), {})

    def test_a_broken_guard_does_not_hold_the_end_for_ever(self):
        with mock.patch.object(hook, "guard_of", side_effect=OSError("disk full")):
            self.assertIn("systemMessage", self.claude("Stop", "", {}))
            self.assertEqual(self.claude("PreToolUse", "Bash", {"command": "ls"})["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_antigravity(self):
        self.own_rules(self.LOCK)
        def call(event, name, args, **more):
            code, out, _ = self.call("antigravity", {"hookEventName": event, "conversationId": "c", "cwd": str(self.project), "toolCall": {"id": "1", "name": name, "args": args}, **more})
            self.assertEqual(code, 0)
            return json.loads(out)
        self.assertEqual(call("PreToolUse", "run_command", {"CommandLine": "npm test"}), {})
        self.assertEqual(call("PreToolUse", "run_command", {"CommandLine": "git push -f"})["decision"], "deny")
        self.assertEqual(call("PreToolUse", "run_command", {"CommandLine": "npm publish"})["decision"], "force_ask")
        self.assertEqual(call("PreToolUse", "edit_file", {"Path": str(self.project / "migrations/1.sql")})["decision"], "deny")
        (self.project / "migrations" / "1.sql").write_text("x\n")
        got = call("PostToolUse", "run_command", {"CommandLine": "sh x.sh"}, result="Command exited with code 0.")
        self.assertTrue(got["overwriteResult"].startswith("Command exited with code 0."))
        self.assertIn("reverted migrations/1.sql", got["overwriteResult"])

    def test_freehand(self):
        self.own_rules(self.LOCK)
        call = lambda event, command, **more: self.call("freehand", {"event": event, "session": "f", "cwd": str(self.project), "command": command, **more})  # noqa: E731
        self.assertEqual(call("pre_bash", "ls")[0], 0)
        code, _, why = call("pre_bash", "git push")
        self.assertEqual(code, 1)
        self.assertIn("let him run it", why)
        (self.project / "migrations" / "1.sql").write_text("x\n")
        self.assertEqual(call("post_bash", "sh x.sh", exit_code=0)[0], 0)
        code, _, why = call("pre_bash", "ls")
        self.assertEqual(code, 1, "what happened is told at the next command")
        self.assertIn("reverted migrations/1.sql", why)
        self.assertEqual(call("pre_bash", "ls")[0], 0)

    def test_a_guard_that_breaks_opens_no_door(self):
        for agent, wanted in (("claude", '"deny"'), ("antigravity", '"deny"')):
            code, out, _ = self.call(agent, {"cwd": "/does/not/exist", "hook_event_name": "PreToolUse", "hookEventName": "PreToolUse", "tool_name": "Bash", "tool_input": 5, "toolCall": 5})
            self.assertEqual(code, 0)
            self.assertIn(wanted, out)
            self.assertIn("hx hooks off", out)
        with mock.patch.object(hook, "guard_of", side_effect=RuntimeError("broken")):
            code, _, why = self.call("freehand", {"event": "pre_bash", "cwd": ".", "command": "ls", "session": 1})
        self.assertEqual(code, 1)
        self.assertIn("hx hooks off", why)

    def test_on_and_off_leave_everything_else_alone(self):
        for agent, text in (("claude", {"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "mine.sh"}]}]}}), ("freehand", {"theme": "dark", "hooks": {"pre_bash": ["mine.sh"]}}), ("antigravity", {"mine": {"Stop": []}})):
            path = hook.places()[agent][1]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(text))
            self.assertFalse(hook.guarded(agent))
            hook.switch(agent, True)
            first = path.read_text()
            hook.switch(agent, True)
            self.assertEqual(path.read_text(), first, "twice is the same as once")
            self.assertTrue(hook.guarded(agent))
            self.assertIn("mine", first)
            hook.switch(agent, False)
            self.assertEqual(json.loads(path.read_text()), text)
        path.write_text("{broken")
        self.assertIn("did not modify it", hook.switch("antigravity", True))
        self.assertEqual(path.read_text(), "{broken")

    def test_off_does_not_claim_to_have_removed_what_was_not_there(self):
        path = hook.places()["codex"][1]
        self.assertFalse(hook.guarded("codex"))
        self.assertIn("nothing to remove", hook.switch("codex", False))
        self.assertFalse(path.exists())
        hook.switch("codex", True)
        self.assertIn("hooks removed", hook.switch("codex", False))
        self.assertFalse(hook.guarded("codex"))

    def test_the_line_works_from_any_folder(self):
        """also from one that holds a program with the name hx"""
        import subprocess
        (self.project / "hx.py").write_text("raise SystemExit('the wrong hx')")
        done = subprocess.run(hook.line("claude"), shell=True, cwd=self.project, input=json.dumps({"hook_event_name": "PreToolUse", "cwd": str(self.project), "tool_name": "Bash", "tool_input": {"command": "git push -f"}}), capture_output=True, text=True)
        self.assertIn("deny", done.stdout, done.stderr)

    def test_questions_go_to_the_terminal_of_hx(self):
        import threading
        home, over = self.root / "request", threading.Event()
        home.mkdir()
        t = threading.Thread(target=hook.answer_questions, args=(home, lambda what, say: what == "git push", over.is_set))
        t.start()
        ask = hook.over_there(home)
        self.assertEqual((ask("git push", "?"), ask("rm", "?")), (True, False))
        over.set()
        t.join()

    def test_a_question_ends_with_the_hx_that_would_answer_it(self):
        import threading
        import time
        home, over, got = self.root / "request", threading.Event(), []

        def nobody(what, say):
            over.wait(10)
            raise OSError  # stopped while the question was open
        t = threading.Thread(target=hook.answer_questions, args=(home, nobody, over.is_set))
        t.start()
        for _ in range(100):  # a hook asks only where somebody listens
            if (home / "listening").exists():
                break
            time.sleep(0.05)
        w = threading.Thread(target=lambda: got.append(hook.over_there(home)("git push", "?")))
        w.start()
        time.sleep(0.6)
        self.assertEqual(got, [])
        over.set()
        w.join(5)
        t.join(5)
        self.assertEqual(got, [False])
        self.assertFalse((home / "listening").exists())


class Skill(Case):
    """HX 0.6 put its skill for writing rules into other agents, HX 0.7 takes it out again"""

    def test_it_is_not_installed_and_an_old_one_goes(self):
        from hx import hook
        for on in (True, False):
            for agent, (_, path, _) in hook.places().items():
                at = path.parent / "skills" / "hx-rules" / "SKILL.md"
                at.parent.mkdir(parents=True, exist_ok=True)
                at.write_text("---\nname: hx-rules\ndescription: of 0.6\n---\n", encoding="utf-8")
                hook.switch(agent, on)
                self.assertFalse(at.parent.exists(), agent)

    def test_the_fourth_agent_is_not_named(self):
        from hx.cli import main
        import contextlib
        import io
        for command in (["hooks", "status"], ["guard", "status"], ["hooks", "on"], ["guard", "off"]):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(command), 0)
            self.assertNotIn("built in", out.getvalue().lower())

    def test_a_skill_of_somebody_else_stays(self):
        from hx import hook
        at = hook.places()["claude"][1].parent / "skills" / "hx-rules"
        at.mkdir(parents=True)
        (at / "SKILL.md").write_text("mine", encoding="utf-8")
        hook.switch("claude", True)
        hook.switch("claude", False)
        self.assertEqual((at / "SKILL.md").read_text(encoding="utf-8"), "mine")


class Pack(unittest.TestCase):
    def test_every_rule_can_be_read(self):
        for name, p in coding()["packs"].items():
            self.assertTrue(p["about"] and p["text"].startswith(f"# {name.capitalize()}\n> "))
            for r in p["rules"]:
                self.assertTrue(r["reads"].endswith((".", "”")), r)
        self.assertGreater(Path(hook.__file__).with_name("packs").joinpath("coding.json").stat().st_size, 10_000)


if __name__ == "__main__":
    unittest.main()
