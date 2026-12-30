import contextlib
import io
import json
import os
import signal
import sys
import threading
import time
import unittest
from unittest import mock

from base import Case, Fake, bash, git
from hx import cli, place
from hx.setup import Setup, spec_of
from test_agent import CHANGE, QUESTION, edits


class Cli(Case):
    def hx(self, *words: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(words))
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
        return code, out.getvalue(), err.getvalue()

    def models(self, small, reviewer=None):
        Setup(spec_of("chatgpt", "small"), spec_of("claude", "reviewer") if reviewer else None).write()
        engines = iter([small, reviewer])
        return mock.patch.object(cli, "engine", lambda spec, folder, tell=None: next(engines))

    def test_signed_in_without_consent_a_request_does_not_send_an_overview(self):
        with self.models(Fake(self.project, [CHANGE], [edits("x = 2\\n")])), mock.patch.object(cli.account, "mine", return_value={"key": "test"}), \
                mock.patch.object(cli.account, "fresh"), mock.patch.object(cli.account, "report") as report, mock.patch.object(cli, "someone_there", return_value=False):
            code, _, err = self.hx("--folder", str(self.project), "Make x two")
            self.assertEqual(code, 0, err)
            report.assert_not_called()

    def test_rules_editor_errors_do_not_submit_or_save(self):
        for editor, message in (("false", "Nothing was saved"), ("no_such_editor", "export EDITOR"), ('"unfinished', "export EDITOR")):
            with self.subTest(editor=editor), mock.patch.dict(os.environ, {"VISUAL": "", "EDITOR": editor}), \
                    mock.patch.object(cli.wishes, "own", return_value=""), mock.patch.object(cli, "save_rules") as save:
                code, _, err = self.hx("rules", "edit")
                self.assertNotEqual(code, 0)
                self.assertIn(message, err)
                save.assert_not_called()

    def test_what_is_a_command_and_what_a_request(self):
        for words, wanted in ((["setup"], "setup"), (["setup", "--small", "muse"], "setup"), (["setup", "the", "database"], "request"), (["fix it"], "request"), ([], "request"), (["--undo"], "request"),
                              (["rules"], "rules"), (["rules", "add", "x"], "rules"), (["check", "the", "tests"], "request"), (["check", "--base", "x"], "check"), (["login", "chatgpt"], "login"), (["learn"], "learn"), (["learn", "how", "it", "works"], "request")):
            self.assertEqual(cli.words_of(words)[0], wanted, words)

    def test_which_model_does_what(self):
        for words, wanted in ((["models"], "models"), (["models", "change", "claude"], "models"), (["models", "changes", "gpt-6.3-astra:high"], "models"), (["models", "job", "none"], "models"), (["models", "change", "schema"], "request"),
                              (["models", "are", "slow"], "request"), (["models", "change", "too", "often"], "request")):
            self.assertEqual(cli.words_of(words)[0], wanted, words)
        self.assertIn("Run `hx setup`", self.hx("models")[2])
        Setup(spec_of("chatgpt", "small"), spec_of("claude", "reviewer")).write()
        code, out, _ = self.hx("models")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"every request +gpt-6.2-sol")
        code, out, _ = self.hx("models", "change", "claude/claude-opus-5-6:low")
        self.assertRegex(out, r"changes to the project +claude-opus-5-6 \(low\)")
        self.assertEqual((code, Setup.read().workers["change"].effort), (0, "low"))
        self.assertEqual(self.hx("models", "change", "none")[0], 0)
        self.assertEqual(Setup.read().workers, {})

    def test_a_reviewer_below_the_minimum_is_refused(self):
        code, _, err = self.hx("setup", "--small", "chatgpt", "--reviewer", "gpt-6.2-sol:medium")
        self.assertEqual(code, 0)
        self.assertIn("meets the minimum", err)
        code, _, err = self.hx("setup", "--reviewer", "gpt-6.2-sol:low")
        self.assertNotEqual(code, 0)
        self.assertIn("builtin/gpt-6.2-sol:medium", err)
        self.assertEqual(Setup.read().reviewer.effort, "medium", "the setup stays as it was")
        code, _, err = self.hx("setup", "--reviewer", "my-model", "--reviewer-provider", "openai-chat", "--reviewer-base", "http://localhost:8000/v1")
        self.assertEqual((code, Setup.read().reviewer.model), (0, "my-model"))
        self.assertIn("does not know how strong my-model is", err)
        self.assertNotIn("strong", self.hx("setup", "--hours", "2")[2], "said once, when the reviewer is chosen")

    def test_a_change_goes_to_its_own_model(self):
        Setup(spec_of("chatgpt", "small"), None, workers={"change": spec_of("claude/claude-opus-5-6:low", "small")}).write()
        small, own = Fake(self.project, [CHANGE]), Fake(self.project, [], [edits("x = 2\n", "Made it two.")], name="own")
        engines = iter([small, own])
        with mock.patch.object(cli, "engine", lambda spec, folder, tell=None: next(engines)):
            code, out, err = self.hx("--folder", str(self.project), "Make x two")
        self.assertEqual((code, out, small.jobs, len(own.jobs)), (0, "Made it two.\n", [], 1), err)
        self.assertIn("own works on this change, as you have set", err)

    def test_a_request_from_start_to_end(self):
        with self.models(Fake(self.project, [CHANGE], [edits("x = 2\\n", "Made it two.")]), Fake(self.project, ['{"points": []}'], name="strong")):
            code, out, err = self.hx("--folder", str(self.project), "Make x two")
        self.assertEqual((code, out), (0, "Made it two.\n"), err)
        self.assertIn("Changed: a.py", err)
        self.assertIn("Nothing is committed", err)
        code, out, _ = self.hx("--folder", str(self.project), "--list")
        self.assertIn("Make x two", out)
        code, out, _ = self.hx("--folder", str(self.project), "--undo")
        self.assertEqual(out, "Put back: a.py\n")
        self.assertIn("taken back", self.hx("--folder", str(self.project), "--list")[1])
        self.assertEqual(self.hx("--folder", str(self.project), "--bad", "too many comments")[0], 0)
        self.assertIn("too many comments", (self.project / ".hx/requests/notes.txt").read_text())

    def test_undo_reports_a_change_through_a_link(self):
        other = self.root / "not-in-the-project"
        other.write_text("one")
        (self.project / "config.ini").symlink_to(other)
        with self.models(Fake(self.project, [CHANGE], [lambda job: bash(job, "echo two > config.ini; echo two > a.py") or "Done."])):
            code, out, err = self.hx("-p", "--folder", str(self.project), "Update both")
        self.assertEqual((code, out), (0, "Done.\n"), err)
        self.assertIn("config.ini", err)
        self.assertNotIn(other.name, err)
        code, out, err = self.hx("--folder", str(self.project), "--undo")
        self.assertEqual((code, out), (0, "Put back: a.py\n"))
        self.assertIn("config.ini", err)
        self.assertIn("outside the project", err)
        self.assertEqual(other.read_text(), "two\n")

    def test_a_commit_that_was_asked_for(self):
        def commits(job):
            bash(job, "echo 'x = 2' > a.py && git -c user.name=t -c user.email=t@e commit -qam two")
            return "Committed."
        with self.models(Fake(self.project, [CHANGE], [commits])):
            _, _, err = self.hx("--folder", str(self.project), "Make x two and commit it")
        self.assertIn("Committed during this request", err)
        before = git(self.project, "rev-parse", "HEAD~1").strip()
        code, out, err = self.hx("--folder", str(self.project), "--undo")
        self.assertEqual((code, out), (0, "Put back: a.py\n"))
        self.assertIn(f"git log {before[:12]}..HEAD", err)

    def test_an_undo_without_the_earlier_state_does_not_claim_that_nothing_changed(self):
        import shutil
        with self.models(Fake(self.project, [CHANGE], [edits("x = 2\\n")])):
            self.hx("-p", "--folder", str(self.project), "Make x two")
        shutil.rmtree(next((self.project / ".hx" / "requests").glob("*/files.git")))
        code, out, err = self.hx("--folder", str(self.project), "--undo")
        self.assertEqual((code, out), (2, ""), err)
        self.assertIn("a.py", err)
        self.assertIn("no longer", err)
        for wrong in ("--undo", "--resume"):
            self.assertNotIn(wrong, err, "neither helps here")
        self.assertNotIn("Traceback", err)

    def test_an_undo_says_where_the_replaced_files_are(self):
        def act(job):
            bash(job, "echo 'x = 2' > a.py")
            (self.project / "mine.py").write_text("mine\n")  # saved by the user meanwhile
            return "done"
        with self.models(Fake(self.project, [CHANGE], [act])):
            self.hx("-p", "--folder", str(self.project), "Make x two")
        _, _, err = self.hx("--folder", str(self.project), "--undo")
        kept = next((self.project / ".hx" / "requests").glob("*/undone"))
        self.assertIn(str(kept), err)
        self.assertEqual(((kept / "a.py").read_text(), (self.project / "a.py").read_text()), ("x = 2\n", "x = 1\n"))
        self.assertEqual((self.project / "mine.py").read_text(), "mine\n", "what you saved meanwhile is not a change of HX")

    def with_input(self, given, *words):
        """hx with a pipe on its standard input; given None: nobody writes to it or closes it"""
        read, write = os.pipe()
        if given is not None:
            threading.Thread(target=lambda: (os.write(write, given), os.close(write))).start()
        small = Fake(self.project, [CHANGE], [edits("x = 2\\n")])
        with open(read, encoding="utf-8") as pipe, mock.patch.object(sys, "stdin", pipe), self.models(small):
            got = self.hx("-p", "--folder", str(self.project), *words)
        if given is None:
            os.close(write)
        return *got, small

    def test_what_is_piped_in_belongs_to_the_request(self):
        code, _, err, small = self.with_input("+ y = 'ü'\n".encode(), "review this")
        self.assertEqual(code, 0, err)
        for part in ("review this", "+ y = 'ü'"):
            self.assertIn(part, small.jobs[0].question)
        code, _, err, small = self.with_input(b"What is x?\n")
        self.assertIn("What is x?", small.jobs[0].question, "the request alone can come from there too")

    def test_a_long_step_shows_signs_of_life(self):
        import time
        def act(job):
            job.watch(job.step, "sleep 77")
            time.sleep(0.5)
            return "done"
        real = cli.Pulse
        with self.models(Fake(self.project, [CHANGE], [act])), mock.patch.object(cli, "Pulse", lambda: real(0.15)):
            code, _, err = self.hx("-p", "--folder", str(self.project), "Make x two")
        self.assertEqual(code, 0, err)
        self.assertRegex(err, r"\d+ sec so far, last command \d+ sec ago: \$ sleep 77")

    def test_piped_input_is_never_dropped_silently(self):
        with mock.patch.object(cli, "MOST_INPUT", 100):
            code, _, err, small = self.with_input(b"x" * 101, "review this")
        self.assertEqual((code, small.jobs), (2, []))
        self.assertIn("more than 100 bytes", err)
        with mock.patch.object(cli, "INPUT_WITHIN", 0.2):
            code, _, err, small = self.with_input(None, "review this")
        self.assertEqual((code, len(small.jobs)), (0, 1))
        self.assertIn("Nothing arrived on standard input", err)

    def test_a_request_that_is_terminated(self):
        def act(job):
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(5)
            return "done"
        with self.models(Fake(self.project, [CHANGE], [act])):
            code, _, err = self.hx("-p", "--folder", str(self.project), "Make x two")
        self.assertEqual(code, 143, err)
        self.assertIn("Interrupted", err)
        self.assertIn("stopped", self.hx("--folder", str(self.project), "--list")[1])
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    def test_interrupted_question_does_not_suggest_undoing_an_older_change(self):
        def act(job):
            bash(job, 'echo trial > a.py')
            raise KeyboardInterrupt

        with self.models(Fake(self.project, ['{"wants":"answer", "one_look":"yes"}'], act)):
            code, out, err = self.hx('-p', '--folder', str(self.project), 'What is x?')
        self.assertEqual((code, out), (130, ''), err)
        self.assertEqual((self.project / 'a.py').read_text(), 'x = 1\n')
        self.assertIn('put-back', err)
        self.assertNotIn('--undo', err)
        self.assertIn('--resume', err)

    def test_a_question(self):
        with self.models(Fake(self.project, [QUESTION], lambda job: f"The {job.step} part names `value_{job.step}`.")):
            code, out, err = self.hx("--folder", str(self.project), "What is x?")
        self.assertEqual(out, "The explain part names `value_explain`.\n", err)

    def test_what_goes_wrong_is_said(self):
        self.assertIn("No working model selected", self.hx("setup")[2])
        self.assertIn("No such folder", self.hx("--folder", str(self.root / "nothing"), "x")[2])
        with self.models(Fake(self.project)):
            code, _, err = self.hx("--folder", str(self.project), "x")
        self.assertEqual(code, 2)
        self.assertIn("no answer in this test", err)
        self.assertIn("`hx -p --resume` continues", err, "without -p it lists the conversations")

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "root may write everywhere")
    def test_a_folder_that_cannot_be_written(self):
        self.project.chmod(0o555)
        self.addCleanup(self.project.chmod, 0o755)
        with self.models(Fake(self.project)):
            code, _, err = self.hx("--folder", str(self.project), "What is x in a.py?")
        self.assertEqual(code, 2)
        self.assertIn("cannot be written", err)
        self.assertNotIn("Errno", err)

    def test_a_machine_without_git(self):
        there = {"bash": "/bin/bash", "apk": "/sbin/apk"}
        with mock.patch.object(cli.shutil, "which", there.get), mock.patch.object(sys, "platform", "linux"):
            self.assertEqual(cli.missing(), "HX needs git, and this machine does not have it. To install: apk add git")

    def test_blank_input_does_not_choose_a_provider(self):
        with mock.patch.object(cli, "someone_there", return_value=True), mock.patch.object(cli, "ready", return_value=True), \
                mock.patch("builtins.input", side_effect=["", "chatgpt", "", "0"]) as lines:
            self.assertEqual(self.hx("setup")[0], 0)
        self.assertEqual(lines.call_count, 4)
        self.assertIsNone(Setup.read().reviewer)

    def test_a_script_never_uses_a_sign_in_without_configuration(self):
        with mock.patch.object(cli, "someone_there", return_value=False), mock.patch.object(cli, "ready", return_value=True):
            self.assertEqual(self.hx("-p", "what changed?")[0], 2)
            self.assertIsNone(Setup.read())

    def test_setup_from_the_command_line(self):
        code, out, err = self.hx("setup", "--small", "muse/muse-ember-1.1:max", "--reviewer", "claude", "--allow", "push", "--hours", "1")
        self.assertEqual(code, 0, err)
        s = Setup.read()
        self.assertEqual((s.small.engine, s.reviewer.model, s.allow, s.hours), ("muse", "claude-opus-5-6", ["Pushing"], 1))
        self.hx("setup", "--ask", "push", "--reviewer", "none")
        self.assertEqual((Setup.read().allow, Setup.read().reviewer), ([], None))
        self.assertIn("Unknown question", self.hx("setup", "--allow", "rewrite_server")[2])
        self.hx("setup", "--small", "my-model", "--small-provider", "openai-chat", "--small-base", "http://localhost:8000/v1", "--small-key-env", "MY_KEY")
        self.assertEqual(Setup.read().small.options, {"provider": "openai-chat", "api_base": "http://localhost:8000/v1", "api_key_env": "MY_KEY"})

    def test_logout_without_an_account(self):
        code, out, _ = self.hx("logout")
        self.assertEqual(code, 0)
        self.assertIn("was not connected", out)
        self.assertNotIn("is disconnected from your account", out)

    def test_the_rules_can_be_read(self):
        _, out, _ = self.hx("rules")
        self.assertIn("## Pushing\nAsk before running `git push`,\n  because this publishes commits to a remote repository.\n", out)
        self.assertIn("The request is a question\n  if", out)
        self.assertNotIn("\x1b", out, "colours are for people")
        _, out, _ = self.hx("rules", "show", "safety")
        self.assertNotIn("The request is a question if", out)

    def test_check_for_a_pull_request(self):
        place.write(place.home() / "rules.json", {"packs": [{"name": "yours", "program": {"language": 1, "pack": "yours", "things": [], "strata": [], "locks": [
            {"rule": "old", "kind": "lock", "on": ["edit"], "say": "Write a new one.", "when": [["is", "file.path", ["?f", "?p"]], ["like", "?p", "migrations/*"], ["not", "file.new", ["?f"]]]}]}}]})
        git(self.project, "branch", "base")
        (self.project / "a.py").write_text("x = 2\n")
        git(self.project, "commit", "-qam", "fine")
        code, out, _ = self.hx("check", "--base", "base", "--folder", str(self.project))
        self.assertEqual((code, out), (0, "1 files against base: no violations\n"))
        (self.project / "migrations/1.sql").write_text("changed\n")
        git(self.project, "commit", "-qam", "not fine")
        code, out, _ = self.hx("check", "--base", "base", "--folder", str(self.project))
        self.assertEqual(code, 1)
        self.assertIn("migrations/1.sql: Not allowed by the rule “old”: Write a new one.", out)
        self.assertEqual((self.project / "migrations/1.sql").read_text(), "changed\n", "check changes nothing")

    def test_the_list_while_another_hx_works_and_after_one_was_killed(self):
        import fcntl
        with self.models(Fake(self.project, [CHANGE], [edits("x = 2\\n", "Made it two.")])):
            self.hx("--folder", str(self.project), "Make x two")
        at = next((self.project / ".hx/requests").glob("[0-9]*/request.json"))
        at.write_text(json.dumps(json.loads(at.read_text()) | {"status": "running"}))
        with open(self.project / ".hx" / "lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            code, out, err = self.hx("--folder", str(self.project), "--list")
            self.assertEqual(code, 0, err)
            self.assertIn("running", out)
        out = self.hx("--folder", str(self.project), "--list")[1]
        self.assertIn("broken off", out)
        self.assertNotIn("running", out)

    def test_two_at_once(self):
        import fcntl
        (self.project / ".hx").mkdir()
        with open(self.project / ".hx" / "lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            with self.models(Fake(self.project)):
                self.assertIn("Another HX process is working", self.hx("--folder", str(self.project), "x")[2])


if __name__ == "__main__":
    os.environ.setdefault("PYTHONWARNINGS", "ignore")
    json.dumps({})
    unittest.main()
