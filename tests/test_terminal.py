"""The interface: FreeHand's own, with a small server in the place of the small model. Nothing is drawn on a screen here."""
import contextlib
import io
import json
import os
import shlex
import signal
import sys
import threading
import time
import unittest
from unittest import mock

from freehand import session as fh
from rich.console import Console

from base import Case, Fake, git
from hx import cli, place, terminal
from hx.models import Spec
from hx.setup import Setup
from test_agent import CHANGE, JOB, QUESTION, edits, remark
from test_freehand import Model

EDIT = {"bash": "printf 'x = 2\\n' > a.py"}


class Replies:
    """what the model says next. A function gets the request and decides by what stands in it"""

    def __init__(self, model: Model, replies) -> None:
        self.model, self.left = model, list(replies)

    def pop(self, _):
        return self.left(self.model.asked[-1]) if callable(self.left) else self.left.pop(0)


class Interface(Case):
    def open(self, *replies, reviewer=None, small=None, at=None, allow=()):
        import os
        os.environ["TEST_KEY"] = "secret-123"
        fh.set_trust(self.project, True)
        self.model = Model()
        self.model.replies = Replies(self.model, replies)
        if len(replies) == 1 and callable(replies[0]):
            self.model.replies.left = replies[0]
        self.addCleanup(self.model.server.shutdown)
        s = Setup(self.model.spec(), terminal.Spec("claude", "strong") if reviewer else None, allow=list(allow))
        s.write()
        real = terminal.engine
        patch = mock.patch.object(terminal, "engine", lambda spec, folder, tell=None: reviewer if spec.model == "strong" else small or real(spec, folder, tell))
        patch.start()
        self.addCleanup(patch.stop)
        return self.window(at, s)

    def window(self, at=None, s=None):
        s = s or Setup.read()
        at = at or fh.create(self.project, interactive=True, overrides=terminal.config(s.small))
        self.app = terminal.Terminal(at, self.project, s, console=Console(file=io.StringIO(), width=110), overrides=terminal.config(s.small))
        return self.app

    def say(self, text, app=None, wait=True):
        app = app or self.app
        start = len(app.c.file.getvalue())
        app.handle(text)
        if wait:
            self.done(app)
        return app.c.file.getvalue()[start:]

    def done(self, app=None):
        app = app or self.app
        for _ in range(400):
            if not app.busy and not (app.worker and app.worker.is_alive()):
                return
            time.sleep(0.05)
        self.fail("it does not end: " + app.c.file.getvalue()[-2000:])

    def users(self):
        """what the small model has got as words of the user, in its last call"""
        return [str(m["content"]) for m in self.model.asked[-1]["messages"] if m["role"] == "user"]


class Fits(unittest.TestCase):
    def test_the_installed_freehand_has_what_hx_relies_on(self):
        self.assertEqual(terminal.misfit(), "", "FreeHand has changed: look at every place in hx/terminal.py that uses this")

    def test_what_is_gone_or_different_is_named(self):
        with mock.patch.object(terminal.ui.Interactive, "undo", None):
            self.assertIn("Interactive.undo is gone", terminal.misfit())
        with mock.patch.object(terminal.ui.Interactive, "send", lambda self, words: None):
            self.assertIn("Interactive.send takes words", terminal.misfit())


class Straight(unittest.TestCase):
    def test_what_goes_straight_to_the_model(self):
        for text, talked, wanted in (("Thanks!", False, True), ("go on", True, True), ("why did you do that?", True, True), ("what is the next step?", True, True), ("run it again with -v", True, True),
                                     ("do the same for with_vat", True, True), ("why does `total` round here?", True, False), ("Why does the import fail?", False, False),
                                     ("Make x two", False, True), ("commit README.md with the message 'x', then run git push", False, True), ("Pushing fails when the branch is new, repair that", False, False), ("word " * 30, True, False)):
            self.assertEqual(terminal.straight(text, talked), wanted, text)


class HandIn(unittest.TestCase):
    def test_the_form_stays_off_the_screen(self):
        form = 'All done.\n```hand-in\n{"requirements": [{"what": "a"}]}\n```\nBye.'
        for size in (1, 7, 500):
            f = terminal.Form()
            self.assertEqual("".join(f.feed(form[i:i + size]) for i in range(0, len(form), size)) + f.end(), "All done.\nBye.", size)

    def test_other_code_goes_through(self):
        f = terminal.Form()
        text = "Look:\n```python\nx = {}\n```\nend"
        self.assertEqual(f.feed(text) + f.end(), text)


class Conversation(Interface):
    def test_a_change_with_its_review_in_one_conversation(self):
        reviewer = Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4)]})], name="strong")
        self.open(CHANGE, EDIT, "Made it two.", {"bash": "printf 'x = 3\\n' > a.py"}, "Also negative ones.", reviewer=reviewer)
        said = self.say("Please make x two in the file a.py")
        for line in ("Made it two.", "strong reads the change once", "rule “Review”", "negative numbers", "resolves the findings", "Also negative ones.", "Changed: a.py"):
            self.assertIn(line, said)
        self.assertEqual(said.count("Please make x two"), 1, "the user's words stand there once")
        self.assertNotIn(self.app.kept["sent"][-1]["head"][:60], said, "what HX tells the model is not shown")
        self.assertEqual(len(self.users()), 2, "the work and its completion are one conversation")
        self.assertEqual((self.project / "a.py").read_text(), "x = 3\n")
        self.assertGreater(self.app.cost(), 0.01)
        why = self.say("/why")
        self.assertIn("rule “Completion”", why)
        self.assertIn("because", why)
        with mock.patch.object(self.app, "select", lambda *a, **k: 1), mock.patch.object(self.app.talk, "share") as share:
            self.say("/undo")
        self.assertEqual([c.args[0]["undone"] for c in share.call_args_list], [True], "the trace is sent again")
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")
        self.assertTrue(self.app.talk.past()[-1]["undone"])

    def test_undo_reports_a_change_through_a_link(self):
        other = self.root / "not-in-the-project"
        other.write_text("one")
        (self.project / "config.ini").symlink_to(other)
        app = self.open(CHANGE, {"bash": "echo two > config.ini; echo two > a.py"}, "Done.")
        said = self.say("Please update both files")
        self.assertIn("Changed: a.py", said)
        self.assertIn("config.ini", said)
        self.assertIn("outside the project", " ".join(said.split()))
        with mock.patch.object(app, "select", lambda *a, **k: 1):
            said = self.say("/undo")
        self.assertIn("config.ini", said)
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")
        self.assertEqual(other.read_text(), "two\n")

    def test_only_a_link_changed_in_the_last_turn(self):
        other = self.root / "not-in-the-project"
        other.write_text("one")
        (self.project / "config.ini").symlink_to(other)
        app = self.open(CHANGE, EDIT, "Edited a.py.", {"bash": "echo two > config.ini"}, "Done.")
        self.say("Please make x two in the file a.py")
        self.assertIn("config.ini", self.say("Update config.ini too"))
        with mock.patch.object(app, "select", lambda *a, **k: 1):
            said = self.say("/undo")
        self.assertIn("outside the project", " ".join(said.split()))
        self.assertEqual((self.project / "a.py").read_text(), "x = 2\n")
        self.assertEqual(other.read_text(), "two\n")
        # The external-only turn is no longer the one being undone.
        with mock.patch.object(app, "select", lambda *a, **k: 1):
            earlier = self.say("/undo")
        self.assertNotIn("config.ini", earlier)
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")

    def test_comparing_a_backup_after_undo_does_not_open_a_restored_link(self):
        other = self.root / "not-in-the-project"
        other.write_text("one\n")
        link = self.project / "config.ini"
        link.symlink_to(other)
        app = self.open(CHANGE, {"bash": "rm config.ini; echo one > config.ini"}, "Replaced config.ini.")
        self.say("Please replace config.ini with a local copy")
        self.assertFalse(link.is_symlink())
        compare = terminal.filecmp.cmp
        def check(a, b, **kwargs):
            self.assertNotIn(other, (a.resolve(), b.resolve()), "do not compare against a target outside the project")
            return compare(a, b, **kwargs)
        with mock.patch.object(app, "select", lambda *a, **k: 1), mock.patch.object(terminal.filecmp, "cmp", check):
            self.say("/undo")
        self.assertTrue(link.is_symlink())
        self.assertEqual(other.read_text(), "one\n")

    def test_a_new_file_that_the_answer_does_not_name(self):
        app = self.open(CHANGE, {"bash": "echo 'x = 2' > a.py; echo 1 > dump.rdb"}, "Made it two.", {"bash": "rm dump.rdb"}, "Made it two. The dump is gone.")
        shown = self.say("Please make x two in the file a.py")
        self.assertIn("HX: what is left open", self.say("/fork"))
        self.assertIn("The dump is gone.", shown)
        self.assertIn("Changed: a.py.", shown)
        self.assertFalse((self.project / "dump.rdb").exists())
        self.assertTrue(app)

    def test_undo_keeps_what_you_changed_during_the_request(self):
        reviewer = Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4)]})], name="strong")
        ask, file = reviewer.ask, self.project / "a.py"

        def while_you_type(*a, **k):
            file.write_text(file.read_text() + "\n" * 9 + "yours = 1\n")
            (self.project / "draft.txt").write_text("a draft\n")
            return ask(*a, **k)

        reviewer.ask = while_you_type
        file.write_text("x = 1\n" + "\n" * 9 + "z = 1\n")
        self.open(CHANGE, {"bash": "sed -i.bak 's/x = 1/x = 2/' a.py; rm a.py.bak"}, "Made it two.", {"bash": "sed -i.bak 's/x = 2/x = 3/' a.py; rm a.py.bak"}, "Also negative ones.", reviewer=reviewer)
        said = self.say("Please make x two in the file a.py")
        self.assertIn("Changed: a.py.", said)
        with mock.patch.object(self.app, "select", lambda *a, **k: 1):
            said = self.say("/undo")
        self.assertIn("Your own changes are kept: a.py, draft.txt", said)
        self.assertEqual(file.read_text(), "x = 1\n" + "\n" * 9 + "z = 1\n" + "\n" * 9 + "yours = 1\n")
        self.assertEqual((self.project / "draft.txt").read_text(), "a draft\n")
        self.assertTrue(self.app.talk.past()[-1]["undone"])

    def test_another_hx_works_in_this_folder(self):
        from hx.cli import only_one
        self.open(CHANGE, "unused")
        with only_one(self.project / ".hx"):
            said = " ".join(self.say("Please make x two in the file a.py").split())
        self.assertIn("Another HX process is working in this folder", said)
        self.assertIn("send your message again", said)
        self.assertNotIn("go on", said, "that would continue something else")
        self.assertNotIn("/undo", said)

    def test_a_conversation_opened_again_tells_its_whole_cost(self):
        reviewer = Fake(self.project, [json.dumps({"points": []})], name="strong")
        app = self.open(CHANGE, EDIT, "Made it two.", reviewer=reviewer)
        self.say("Please make x two in the file a.py")
        app.goodbye()
        again = self.window(app.dir)
        again.replay()
        self.assertIn(f"Resumed · 1 request so far · ${app.cost():.2f}", again.c.file.getvalue())

    def test_replay_times_include_parallel_work_and_review(self):
        app = self.open(CHANGE, EDIT, "Made it two.")
        self.say("Please make x two in the file a.py")
        record = place.read(app.dir / "hx.json")
        start, end = record["intervals"][0]
        self.assertGreater(end, start)
        record["intervals"] = [[start, start + 52.5]]
        place.write(app.dir / "hx.json", record)
        again = self.window(app.dir)
        again.replay()
        self.assertIn("Worked for 52s", again.c.file.getvalue())

    def test_replay_shows_only_one_receipt_for_the_whole_edit(self):
        reviewer = Fake(self.project, [json.dumps({"points": [remark("handle empty files", 4)]})], name="strong")
        app = self.open(CHANGE, EDIT, "Made it two.", "Finished.", reviewer=reviewer)
        self.say("Please make x two in the file a.py")
        again = self.window(app.dir)
        again.replay(every=True)
        shown = again.c.file.getvalue()
        self.assertEqual(shown.count("Worked for"), 1, shown)
        self.assertIn("Finished.", shown)

    def test_earlier_release_uses_saved_request_duration(self):
        app = self.open(CHANGE, EDIT, "Made it two.")
        self.say("Please make x two in the file a.py")
        p = app.talk.past()[-1]
        p.put(minutes=2.25)
        record = place.read(app.dir / "hx.json")
        record.pop("intervals", None)
        place.write(app.dir / "hx.json", record)
        again = self.window(app.dir)
        again.replay()
        self.assertIn("Worked for 2m 15s", again.c.file.getvalue())

    def test_a_stopped_turn_has_an_end(self):
        """else the library takes it for one that still runs, and no other conversation in this folder can undo"""
        from freehand.runtime.agent import Cancelled
        self.open(CHANGE, "unused")
        with mock.patch.object(type(self.app.agent), "submit", side_effect=Cancelled()):
            self.assertFalse(self.app.send("Please make x two in the file a.py"))
        entries = self.app.snaps.entries()
        self.assertEqual(len(entries), 1)
        self.assertTrue(all(e.get("end") and e.get("end_time") for e in entries), entries)

    def test_small_talk_is_one_call(self):
        reviewer = Fake(self.project, name="strong")
        self.open(CHANGE, "It is one already.", "You are welcome.", reviewer=reviewer)
        self.say("Please make sure that x is one")
        calls = len(self.model.asked)
        said = self.say("Thanks!")
        self.assertIn("You are welcome.", said)
        self.assertNotIn("rule", said)
        self.assertEqual((len(self.model.asked) - calls, reviewer.asked), (1, []))
        self.assertEqual(self.app.talk.past()[-1]["kind"], "talk")

    def test_a_follow_up_that_changes_files_gets_its_review(self):
        reviewer = Fake(self.project, ['{"points": []}'], name="strong")
        self.open("Hello.", EDIT, "Two now.", CHANGE, reviewer=reviewer)
        self.say("Hello")
        self.assertIn("strong reads the change once", self.say("make it two"))
        self.assertEqual(len(reviewer.asked), 1)

    def test_a_small_edit_is_reviewed_on_request(self):
        reviewer = Fake(self.project, ['{"points": []}'], name="strong")
        self.open("Hello.", EDIT, "Two now.", CHANGE.replace('"asks"', '"spelled_out": "yes", "asks"'), reviewer=reviewer)
        self.say("Hello")
        said = self.say("make it two")
        self.assertIn("Not reviewed · rule “Small edit”. /review has strong read it.", said)
        self.assertEqual(reviewer.asked, [])
        said = self.say("/review")
        self.assertIn("strong reads the change once", said)
        self.assertNotIn("Not reviewed", said)
        self.assertEqual(len(reviewer.asked), 1)
        self.assertIn("There is no change without a review", self.say("/review"))
        with mock.patch.object(self.app.setup, "reviewer", None):
            self.assertIn("No reviewer is set up", self.say("/review"))

    def test_what_you_add_meanwhile_reaches_the_reviewer_too(self):
        reviewer = Fake(self.project, ['{"points": []}'], name="strong")
        left = [CHANGE, EDIT, "Made it."]

        def answers(asked):
            if len(left) == 2:
                self.app.handle("take three and not two")
            return left.pop(0)
        self.open(answers, reviewer=reviewer)
        said = self.say("Please make x two in the file a.py")
        self.assertTrue(any("take three" in u for u in self.users()), "the small model has got it")
        read = str(reviewer.asked[0])
        self.assertIn("take three and not two", read)
        self.assertEqual(read.count("What the user has added"), 1)
        self.assertNotIn("What the user has added", said, "this is for the models")
        self.assertEqual(len(self.app.talk.past()), 1, "it is a part of the request and no second one")

    def test_a_question_cannot_undo_a_later_save_or_an_earlier_change(self):
        form = '{"wants":"answer", "one_look":"yes"}'
        app = self.open(CHANGE, EDIT, "Edited.", form, {"bash": "echo trial > a.py"}, "Two", "Two.")
        self.say("Please make x two in the file a.py")
        said = self.say("What is the value of `x` in a.py and where is it set?")
        self.assertIn("put-back", said)
        self.assertEqual((self.project / "a.py").read_text(), "x = 2\n")
        saved = self.project / "personal.txt"
        saved.write_text("mine")
        again = self.window(app.dir)
        with mock.patch.object(again, "select", return_value=1) as choose:
            self.assertIn("question", self.say("/undo", again))
            choose.assert_not_called()
            self.assertEqual((self.project / "a.py").read_text(), "x = 2\n")
            self.assertEqual(saved.read_text(), "mine")
            self.say("/undo", again)
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")
        self.assertEqual(saved.read_text(), "mine")

    def test_failure_after_an_experiment_mentions_recovery_not_undo(self):
        form = '{"wants":"answer", "one_look":"yes"}'
        app = self.open(form, EDIT, 404)
        said = " ".join(self.say("What is the value of x in a.py?").split())
        self.assertIn("put-back", said)
        self.assertIn("go on", said)
        self.assertNotIn("/undo", said)
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")
        self.assertFalse(app.talk.past()[-1]["files"])

    def test_an_answer_from_knowledge_is_shown_and_known_later(self):
        form = '{"wants": "answer", "may_change_files": "no", "names_a_result": "no", "one_action": "no", "one_look": "yes", "at_once": "%s", "asks": 1}'
        strong = Fake(self.project, ['{"answer": "Au is **gold**.", "certainty": "guess", "needs_the_project": "no"}'], name="strong")

        def answers(asked):
            if not asked.get("tools"):
                return form % ("yes" if "Which element" in json.dumps(asked["messages"][-1]) else "no")
            return "x is one."
        self.open(answers, reviewer=strong)
        said = self.say("Which element is Au?")
        self.assertIn("Au is gold.", said)
        self.assertIn("This is a guess.", said)
        self.assertIn("needs nothing from the project", said)
        self.assertEqual(len(strong.asked), 1)
        said = self.say("And what is the value of x in the file a.py, which is a completely different question about this project here?")
        self.assertIn("x is one.", said)
        first = "\n".join(self.model.asked[-2]["messages"][i]["content"] if isinstance(self.model.asked[-2]["messages"][i]["content"], str) else json.dumps(self.model.asked[-2]["messages"][i]["content"]) for i in range(len(self.model.asked[-2]["messages"])))
        self.assertIn("Au is **gold**.", first, "the model that goes on has to know what was answered here")

    def test_a_reviewer_below_the_minimum(self):
        self.open("unused", reviewer=Fake(self.project, [], name="strong"))
        self.assertIn("meets the minimum", self.say("/reviewer gpt-6.2-sol:medium"))
        self.assertIn("below the minimum", self.say("/reviewer gpt-6.2-sol:low"))
        self.assertEqual(Setup.read().reviewer.effort, "medium", "the choice before stays")
        self.app.setup.reviewer = Spec("builtin", "gpt-6.2-sol", "low")  # a setup of an earlier version
        self.assertIn("below the minimum", self.app.models_line())

    def test_models_for_kinds_of_requests(self):
        self.open("unused", reviewer=Fake(self.project, [], name="strong"))
        self.assertIn("every request", self.say("/models"))
        self.assertIn("changes to the project", self.say("/models change claude/claude-opus-5-6:low"))
        self.assertIn("takes changes", self.app.models_line())
        self.assertEqual(Setup.read().workers["change"].effort, "low")
        self.assertIn("no kind of request", self.say("/models poem claude"))
        self.assertIn("/models KIND MODEL", self.say("/models one two three"))
        self.say("/models change none")
        self.assertEqual(Setup.read().workers, {})

    def test_a_kind_of_request_goes_to_its_own_model(self):
        own = Fake(self.project, [], [edits("x = 2\n", "Made it two.")], name="own")
        self.open(CHANGE, reviewer=own)
        self.say("/models change claude/strong:low")
        said = self.say("Please make x two in the file a.py")
        self.assertIn("own works on this change", said)
        self.assertEqual(((self.project / "a.py").read_text(), len(own.jobs)), ("x = 2\n", 1))

    def test_a_question_shows_one_part_and_keeps_the_rest(self):
        def answers(asked):
            text = json.dumps(asked["messages"])
            if not asked.get("tools"):
                return QUESTION
            step = next((s for s in ("names", "trials") if f"PART-{s}" in text), "explain")
            return {"explain": "x is one.", "names": "- `x`: 1\n" * 60, "trials": "I ran it: 1\n" * 40}[step]
        from hx import agent
        real = agent.text
        with mock.patch.object(agent, "text", lambda name: real(name) + (f"\nPART-{name}" if name in ("names", "trials") else "")):
            self.open(answers)
            said = self.say("What is the value of x in the file a.py, and why is it that one?")
        self.assertIn("x is one.", said)
        self.assertNotIn("I ran it: 1", said)
        self.assertIn("/all shows the complete findings", said)
        self.assertIn("I ran it: 1", self.say("/all"))
        self.assertEqual(len(self.app.talk.past()), 1)

    def test_a_job_shows_requirements_and_not_the_form(self):
        def form(*rows):
            return "Handing in.\n\n```hand-in\n" + json.dumps({"requirements": [dict(zip(("what", "state", "command", "expect"), r)) for r in rows], "left_open": ""}) + "\n```"
        self.open(JOB, form(("x is two", "met", "cat a.py", "x = 2")), EDIT, form(("x is two", "met", "cat a.py", "x = 2")), *[form(("x is two", "met", "cat a.py", "x = 2"))] * 4)
        said = self.say("Bring the folder to the state that x is two and prove it with a command")
        self.assertIn("○ x is two", said)
        self.assertIn("the job continues", said)
        self.assertIn("✓ x is two", said)
        self.assertNotIn('"requirements"', said)

    def test_esc_stops_a_review_and_go_on_takes_it_up_again(self):
        class Slow(Fake):
            gone = threading.Event()

            def ask(self, *a, **k):
                self.asked.append(a)
                if len(self.asked) > 1:
                    return '{"points": []}', {"in": 1, "cached": 0, "out": 1, "dollars": 0.0}
                self.gone.wait(10)
                raise terminal.Stopped("stopped by you")

            def stop(self):
                self.gone.set()

        reviewer = Slow(self.project, name="strong")
        self.open(CHANGE, EDIT, "Made it two.", reviewer=reviewer)
        self.say("Please make x two in the file a.py", wait=False)
        for _ in range(200):
            if reviewer.asked:
                break
            time.sleep(0.05)
        self.app.interrupt()
        self.done()
        said = self.app.c.file.getvalue()
        self.assertNotIn("error:", said)
        self.assertEqual((self.project / "a.py").read_text(), "x = 2\n", "what was done stays")
        calls = len(self.model.asked)
        self.assertIn("Changed: a.py", self.say("go on"))
        self.assertEqual((len(reviewer.asked), len(self.model.asked)), (2, calls), "only the review runs again")

    def test_go_on_without_a_request_before_it(self):
        from hx.cli import only_one
        self.open(EDIT, "I found something to do.")
        with only_one(self.project / ".hx"):
            self.say("Please make x two in the file a.py")
        self.assertIn("There is nothing to continue", " ".join(self.say("go on").split()))
        self.assertEqual((self.model.asked, (self.project / "a.py").read_text()), ([], "x = 1\n"))
    def test_a_request_whose_process_was_killed(self):
        app = self.open(CHANGE, EDIT, "Made it two.", "Still two.")
        real, seen = app.talk._run, []

        def killed(p, coder, work):  # what stands on the disk at that moment is all that a killed process leaves
            seen.append((json.loads((app.dir / "hx.json").read_text())["requests"], p.at.name))
            return real(p, coder, work)
        with mock.patch.object(app.talk, "_run", killed):
            self.say("Please make x two in the file a.py")
        self.assertEqual(seen[0][0], [seen[0][1]], "the conversation knows the request from its beginning")
        place.write(app.talk.here[-1] / "request.json", place.read(app.talk.here[-1] / "request.json") | {"status": "running"})
        journal = next(app.dir.rglob("journal.jsonl"))
        journal.write_text("".join(x + "\n" for x in journal.read_text().splitlines() if '"turn_end"' not in x))
        again = self.window(app.dir)
        again.replay()
        said = again.c.file.getvalue()
        self.assertIn("Interrupted", said)
        self.assertNotIn("Worked for", said)
        third = self.window(app.dir)
        third.replay()
        self.assertEqual(third.c.file.getvalue().count("Interrupted"), 1)

    def test_a_connection_that_fails_is_said_at_once(self):
        """while the request is read or reviewed nobody else writes, so there is nothing to wait for"""
        app, seen = self.open(CHANGE, EDIT, "Made it two."), []
        real = app.announce

        def announce(steps, kind):
            real(steps, kind)
            t = threading.Thread(target=lambda: app.told(f"refused at {steps[0][0]}. Trying again in 5 s."))
            t.start()
            t.join()
            seen.append((steps[0][0], f"refused at {steps[0][0]}" in app.c.file.getvalue()))
        app.announce = announce
        self.say("Please make x two in the file a.py")
        self.assertEqual(dict(seen).get("classify"), True, seen)
        self.assertEqual(dict(seen).get("work"), False, seen)

    def test_an_undo_keeps_what_the_user_saved_meanwhile(self):
        app = self.open(CHANGE, {"bash": "echo 'x = 2' > a.py; echo mine > mine.txt"}, "Made it two; mine.txt is new.")
        self.say("Please make x two in the file a.py")
        with mock.patch.object(app, "select", lambda *a, **k: 0):
            self.say("/undo")
        self.assertTrue((self.project / "mine.txt").exists())
        self.assertEqual(list((self.project / ".hx").rglob("undone*")), [], "nothing was undone, so there is no copy")
        with mock.patch.object(app, "select", lambda *a, **k: 1):
            said = self.say("/undo")
        self.assertFalse((self.project / "mine.txt").exists())
        kept = next((self.project / ".hx").rglob("undone"))
        self.assertEqual(((kept / "mine.txt").read_text(), (kept / "a.py").read_text()), ("mine\n", "x = 2\n"))
        self.assertIn(kept.parent.name, "".join(said.split()))  # a long path is broken into lines

    def test_an_undo_that_cannot_copy_your_files_first_changes_nothing(self):
        from freehand.snapshots import SnapshotError
        app = self.open(CHANGE, {"bash": "echo 'x = 2' > a.py; echo mine > mine.txt"}, "Made it two; mine.txt is new.")
        self.say("Please make x two in the file a.py")
        for what, patch in {"the state of the files": mock.patch.object(app.snaps, "changes_since", side_effect=SnapshotError("Not enough disk space for a file snapshot.")),
                            "the copies": mock.patch.object(terminal.shutil, "copy2", side_effect=OSError(28, "No space left on device"))}.items():
            with self.subTest(what), patch, mock.patch.object(app, "select", lambda *a, **k: 1):
                said = " ".join(self.say("/undo").split())
                self.assertIn("Nothing was undone", said)
                self.assertRegex(said, "Not enough disk space|No space left")
                self.assertEqual(((self.project / "a.py").read_text(), (self.project / "mine.txt").read_text()), ("x = 2\n", "mine\n"))
                self.assertEqual(list((self.project / ".hx").rglob("undone*")), [], "half a copy helps nobody")
        with mock.patch.object(app, "select", lambda *a, **k: 1):
            self.say("/undo")
        self.assertEqual(((self.project / "a.py").read_text(), (self.project / "mine.txt").exists()), ("x = 1\n", False), "it can be repeated")

    def test_an_undo_that_stops_half_way_does_not_say_that_nothing_was_undone(self):
        app = self.open(CHANGE, {"bash": "rm a.py"}, "It is gone.")
        self.say("Please remove the file a.py")
        with mock.patch.object(app, "select", lambda *a, **k: 1), mock.patch.object(app.snaps, "undo", side_effect=OSError(28, "No space left on device")):
            said = " ".join(self.say("/undo").split())
        self.assertIn("/undo stopped", said)
        self.assertNotIn("Nothing was undone", said)

    def test_an_undo_that_cannot_keep_your_own_changes_says_when_it_failed(self):
        from hx.marks import Marks, NoMark
        for fails, wanted in ((1, "Nothing was undone"), (2, "Your own changes could not be put back")):
            with self.subTest(fails):
                reviewer = Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4)]})], name="strong")
                ask, file = reviewer.ask, self.project / "a.py"
                file.write_text("x = 1\n" + "\n" * 9 + "z = 1\n")

                def while_you_type(*a, **k):
                    file.write_text(file.read_text() + "\n" * 9 + "yours = 1\n")
                    return ask(*a, **k)

                reviewer.ask = while_you_type
                app = self.open(CHANGE, {"bash": "sed -i.bak 's/x = 1/x = 2/' a.py; rm a.py.bak"}, "Made it two.", {"bash": "sed -i.bak 's/x = 2/x = 3/' a.py; rm a.py.bak"}, "Also negative ones.", reviewer=reviewer)
                self.say("Please make x two in the file a.py")
                before, take, count = file.read_text(), Marks.take, []

                def failing(marks):
                    count.append(1)
                    if len(count) == fails:
                        raise NoMark("git: No space left on device")
                    return take(marks)

                with mock.patch.object(app, "select", lambda *a, **k: 1), mock.patch.object(Marks, "take", failing):
                    said = " ".join(self.say("/undo").split())
                self.assertIn(wanted, said)
                self.assertIn("No space left on device", said)
                kept = list((self.project / ".hx").rglob("undone*/a.py"))
                if fails == 1:
                    self.assertEqual((file.read_text(), kept), (before, []))
                else:
                    self.assertNotIn("yours", file.read_text())
                    self.assertEqual([k.read_text() for k in kept], [before], "your version is in the copy")

    def test_a_terminal_that_is_closed_ends_the_command_too(self):
        app = self.open(CHANGE, {"bash": "echo $$ > pid; exec sleep 60"}, "done")
        pid = self.project / "pid"

        def run():
            app.handle("Please make x two in the file a.py")
            for _ in range(200):
                if pid.exists() and pid.read_text().strip():
                    break
                time.sleep(0.05)
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(5)
            return 0
        with mock.patch.object(terminal, "Terminal", lambda *a, **k: app), mock.patch.object(app, "run", run), mock.patch.object(terminal.traces, "notice_due", lambda *a: False):
            with self.assertRaises(SystemExit) as end:
                terminal.start(self.project)
        self.assertEqual(end.exception.code, 143)
        self.assertFalse(app.worker and app.worker.is_alive())
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid.read_text()), 0)

    def test_a_model_that_breaks_off_is_said(self):
        self.open(404)
        self.assertIn("Enter “go on” to continue", self.say("Hello"))


class Asking(Interface):
    PUSH = {"bash": "git push origin nowhere"}

    def answer(self, words):
        def later():
            for _ in range(200):
                if waiting := self.app.questions.snapshot():
                    self.asked = waiting[0]
                    self.app.questions.answer(waiting[0]["id"], [words])
                    return
                time.sleep(0.05)
        threading.Thread(target=later, daemon=True).start()

    def results(self):
        return [m["content"] for m in self.model.asked[-1]["messages"] if m["role"] == "tool"]

    def test_once_never_and_always(self):
        self.open("Hello.", *[self.PUSH, "Tried."] * 4)
        self.say("Hello")
        self.answer("Not now")
        self.assertIn("Not allowed by you · rule “Pushing”", self.say("push it"))
        self.assertIn("the command was not run", self.results()[-1])
        self.assertEqual(self.asked["questions"][0]["options"], ["Allow once", "Not now", "Always allow this"])
        self.answer("Allow once")
        self.say("push it now")
        self.assertIn("If the user asks for it again", json.dumps(self.model.asked[-1], ensure_ascii=False))
        self.assertNotIn("the command was not run", self.results()[-1])
        self.assertEqual(Setup.read().allow, [])
        self.answer("Always allow this")
        self.assertIn("from now on", self.say("push it again"))
        self.assertEqual(Setup.read().allow, ["Pushing"])
        self.asked = None
        self.say("and once more")  # nobody answers: it is not asked any more
        self.assertIsNone(self.asked)

    def test_words_of_your_own_are_a_no_and_reach_the_model(self):
        self.open("Hello.", self.PUSH, "Fine, not that.", "Fine.")
        self.say("Hello")
        self.answer("no, to the branch docs")
        self.say("push it")
        self.assertIn("the command was not run", self.results()[-1])
        self.assertIn("no, to the branch docs", json.dumps(self.model.asked[-1]))

    def test_a_locked_command_is_said_at_its_place(self):
        self.open({"bash": "git push --force"}, "I leave it to you.")
        self.assertIn("Force push", self.say("Hello there"))


class Around(Interface):
    def test_going_on_shows_the_words_of_the_user_only(self):
        reviewer = Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4)]})], name="strong")
        app = self.open(CHANGE, EDIT, "Made it two.", "Completed.", "You are welcome.", reviewer=reviewer)
        self.say("Please make x two in the file a.py")
        again = self.window(app.dir)
        again.banner()
        shown = again.c.file.getvalue()
        self.assertEqual(shown.count("Please make x two"), 1)
        self.assertIn("HX: complete the work", shown)
        self.assertNotIn(app.kept["sent"][-1]["head"][:60], shown)
        self.assertEqual(again.cost(), app.cost())
        self.assertIn("You are welcome.", self.say("Thanks!"))
        self.assertGreater(len(self.users()), 2, "the model has the conversation before it")

    def test_the_choice_of_the_model_begins_at_the_one_in_use(self):
        from hx.setup import OFFERS
        app = self.open()
        for key in ("chatgpt", "openai"):
            seen = []
            app.setup.small = OFFERS[key].small
            with mock.patch.object(app, "select", lambda title, rows, initial=0, **k: seen.append(rows[initial][1]) or initial):
                self.assertIsNone(app.pick("small", "", [("Another model", "")]), "Enter changes nothing")
            self.assertTrue(seen[0].startswith(OFFERS[key].title), seen)

    def test_usage_has_the_whole_cost(self):
        reviewer = Fake(self.project, [json.dumps({"points": []})], name="strong")
        app = self.open(CHANGE, EDIT, "Made it two.", reviewer=reviewer)
        self.say("Please make x two in the file a.py")
        self.assertIn(f"With the reviewer and the steps beside this conversation: ${app.cost():.2f}", self.say("/usage"))

    def test_a_copy_of_a_conversation_knows_its_requests(self):
        reviewer = Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4)]})], name="strong")
        app = self.open(CHANGE, EDIT, "Made it two.", "Completed.", reviewer=reviewer)
        self.say("Please make x two in the file a.py")
        first, sent, cost = app.dir, app.kept["sent"][-1]["head"][:60], app.cost()
        shown = self.say("/fork")
        self.assertNotEqual(app.dir, first)
        self.assertNotIn(sent, shown, "what HX tells the model is not shown as your words")
        self.assertIn("Resumed · 1 request so far", shown)
        self.assertEqual(app.cost(), cost)
        self.assertIn("rule “Completion”", self.say("/why"))
        self.assertIn(app.dir, [x["path"] for x in terminal.conversations(self.project)])

    def test_its_sessions_stay_out_of_freehands_list(self):
        app = self.open("Hello.")
        self.say("Hello")
        self.assertEqual(fh.for_cwd(self.project), [])
        self.assertEqual([x["path"] for x in terminal.conversations(self.project)], [app.dir])

    def test_commands(self):
        self.open()
        shown = self.say("/help")
        self.assertLessEqual(len(terminal.COMMANDS), 11)
        for name in terminal.COMMANDS:
            self.assertIn(name, shown)
            self.assertIn(name, self.app.menu_commands([]))
            self.assertTrue(hasattr(self.app, "hx_" + name[1:]), name)
        self.assertIn("No rule has made a decision", self.say("/why"))
        self.assertIn("There is no answer", self.say("/all"))
        self.assertIn("nobody reviews", self.say("/reviewer nobody"))
        self.assertIsNone(Setup.read().reviewer)
        self.assertIn("claude-opus-5-6 reviews", self.say("/reviewer claude"))
        self.assertIn("No rule matches", self.say("/rules qqqq"))
        self.assertIn("hx login", self.say("/account"))
        with mock.patch.object(self.app, "select", lambda *a, **k: 0):
            self.assertIn("Never run `git push --force`", self.say("/rules push"))
        with mock.patch.object(self.app, "select", lambda *a, **k: 1):
            self.assertIn("hx trial", self.say("/trial"))
        head, _, spent = self.app.footer_parts()
        self.assertIn("reviewer claude-opus-5-6", head)
        self.assertRegex(head, r"\d+ rules")
        self.assertEqual(spent, "")

    def test_a_long_conversation_is_condensed_on_request(self):
        self.open("word " * 9000, "You are welcome.", "## Goal\nHe said hello.", "Still here.")
        self.say("hello there")
        self.say("thanks")
        with mock.patch.object(self.app, "wait", lambda label, work, tail=None: (True, work())):
            self.assertIn("Context compacted", self.say("/compact"))
        self.assertIn("summarization", self.model.asked[-1]["messages"][0]["content"])
        self.say("and now")
        self.assertLess(sum(len(str(m["content"])) for m in self.model.asked[-1]["messages"][1:]), 9000)
        self.assertIn("He said hello.", str(self.model.asked[-1]["messages"]))
        self.assertIn("nothing to condense", self.say("/compact"))

    def test_no_editor_on_this_machine(self):
        self.open()
        with mock.patch.dict(os.environ, {"PATH": "/nowhere", "EDITOR": "", "VISUAL": ""}), mock.patch.object(terminal.wishes, "pro", lambda: True):
            self.assertIn("export EDITOR=nano", self.say("/context"))
            self.assertIn("export EDITOR=nano", self.say("/rules edit"))

    def test_an_editor_error_does_not_submit_the_template(self):
        self.open()
        with mock.patch.dict(os.environ, {"EDITOR": "false", "VISUAL": ""}), mock.patch.object(terminal.wishes, "pro", return_value=True), \
                mock.patch.object(terminal.wishes, "own", return_value=""), mock.patch.object(terminal.wishes, "checked") as checked:
            self.assertIn("Nothing was saved", self.say("/rules edit"))
            checked.assert_not_called()

    def test_your_rules_in_the_editor(self):
        self.open()
        good = {"ok": True, "rules": [{"reads": "it reads so"}], "marks": []}
        program = place.home() / "my editor.py"
        program.write_text("import pathlib, sys\np = pathlib.Path(sys.argv[1])\np.write_text('RULE\\n' + p.read_text())\n")
        with mock.patch.dict(os.environ, {"EDITOR": shlex.join([sys.executable, str(program)]), "VISUAL": ""}), mock.patch.object(terminal.wishes, "pro", lambda: True), mock.patch.object(terminal.wishes, "own", lambda: "Never run `x`.\n"), \
                mock.patch.object(terminal.wishes, "checked", lambda text, model: (text, good)), mock.patch.object(terminal.wishes, "save") as save, \
                mock.patch.object(self.app, "wait", lambda label, work, tail=None: (True, work())), mock.patch.object(self.app, "select", lambda *a, **k: 0):
            self.assertIn("Saved", self.say("/rules edit"))
        self.assertEqual(save.call_args.args[0], "RULE\nNever run `x`.\n")

    def test_status_names_the_reviewer_and_the_whole_cost(self):
        self.open()
        at = self.app.talk.home / "one"
        terminal.Past(at).put(status="done", dollars=.31)
        self.app.talk.here.append(at)
        shown = " ".join(self.say("/status").split())
        self.assertIn("nobody reviews", shown)
        self.assertIn("$0.31", shown)

    def test_the_pickers_begin_at_what_is_in_use(self):
        self.open()
        seen = []
        with mock.patch.object(self.app, "select", lambda title, rows, initial=0, **k: seen.append(rows[initial][0]) or None):
            self.say("/reviewer")
        self.assertEqual(seen, ["nobody"])

    def test_the_program_of_another_maker(self):
        small = Fake(self.project, [CHANGE], [lambda job: "First reply.", lambda job: "Second reply."])
        small.sees_commands = False
        self.open(small=small)
        self.assertIn("First reply.", self.say("Please say something about the file a.py"))
        self.app.kept["outside"]["builtin"] = "abc"
        self.assertIn("Second reply.", self.say("Thanks!"))
        self.assertEqual(small.jobs[-1].session, "abc", "its own conversation goes on")


    def test_claude_code_asks_through_the_picker(self):
        """A small program in the place of Claude Code calls the hook, as the real one does, and says how its commands ended."""
        import os
        import stat
        program = self.root / "bin" / "claude"
        program.parent.mkdir()
        program.write_text(f"#!{sys.executable}\n" + """
import json, shlex, subprocess, sys
sys.stdin.read()
hooks = json.loads(sys.argv[sys.argv.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]
say = lambda **e: print(json.dumps(e), flush=True)
def bash(n, command, out):
    say(type="assistant", message={"content": [{"type": "tool_use", "id": n, "name": "Bash", "input": {"command": command}}]})
    e = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": ".", "tool_name": "Bash", "tool_input": {"command": command}}
    got = json.loads(subprocess.run(shlex.split(hooks["command"].replace(" -I ", " ")), input=json.dumps(e), capture_output=True, text=True).stdout)
    why = got.get("hookSpecificOutput", {}).get("permissionDecisionReason")
    say(type="user", message={"content": [{"type": "tool_result", "tool_use_id": n, "content": why or out, "is_error": bool(why) or out.startswith("Exit")}]})
    return "refused" if why else "ran"
got = [bash("1", "ls", "a.py"), bash("2", "false", "Exit code 1\\nbad"), bash("3", "git push", "pushed"), bash("4", "git push --force", "pushed")]
say(type="result", subtype="success", result=" ".join(got), usage={}, total_cost_usd=0.01, session_id="abc")
""", encoding="utf-8")
        program.chmod(program.stat().st_mode | stat.S_IXUSR)
        from pathlib import Path
        with mock.patch.dict(os.environ, {"PATH": f"{program.parent}:{os.environ['PATH']}", "PYTHONPATH": str(Path(terminal.__file__).parents[1])}):
            self.open()
            self.app.setup.small = terminal.Spec("claude", "claude-haiku-5-5")
            for answer, wanted in (("Allow once", "ran ran ran refused"), ("Not now", "ran ran refused refused")):
                asked = []
                with mock.patch.object(type(self.app.questions), "__call__", lambda _, args, check=None: asked.append(args) or json.dumps({"answers": [{"answer": answer}]})), mock.patch.object(self.app, "unfold", lambda: None):
                    said = self.say("push it")
                self.assertIn(wanted, said)
                self.assertEqual(len(asked), 1, "a locked command is not asked about")
                self.assertIn("Always allow this", asked[0]["questions"][0]["options"])
                self.assertIn("rule “Pushing”", said)
                self.assertIn("refused by the rule “Force push”", said)
                self.assertIn("exit 1", said)

    def test_a_question_from_a_hook_that_was_stopped_does_not_hold_up_the_next_one(self):
        self.open()
        app, got = self.app, []
        app.coder = None
        for turn in range(2):
            app.run_there = object()
            t = threading.Thread(target=lambda: got.append(app.may_there("git push", "This sends commits.", "coding.safety", "Pushing")))
            t.start()
            for _ in range(100):
                if app.questions.pending:
                    break
                time.sleep(0.02)
            self.assertTrue(app.questions.pending, turn)
            app.questions.clear()  # what Esc does
            app.run_there = None
            t.join(3)
            self.assertEqual(got, [False] * (turn + 1))

class CommandLine(Interface):
    def hx(self, *words, there=True):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(cli, "someone_there", lambda: there), mock.patch.object(out, "isatty", lambda: there):
            code = cli.main(["--folder", str(self.project), *words] if words[:1] != ("help",) else list(words))
        return code, out.getvalue(), err.getvalue()

    def test_what_opens_the_interface(self):
        for words, there, wanted in (([], True, ("", False, None, False)), (["fix", "it"], True, ("fix it", False, None, False)), (["-c"], True, ("", True, None, False)), (["--resume"], True, ("", False, None, True)),
                                     (["--resume", "2026-x"], True, ("", False, "2026-x", False)), (["-p", "fix it"], True, None), (["fix it"], False, None), (["--alone", "fix it"], True, None), (["--list"], True, None)):
            with mock.patch.object(terminal, "start", return_value=0) as start, mock.patch.object(cli, "cmd_request", return_value=0) as request:
                self.hx(*words, there=there)
            self.assertEqual(start.call_args and start.call_args.args[1:], wanted, words)
            self.assertEqual(request.called, wanted is None, words)

    def test_a_freehand_that_does_not_fit(self):
        with mock.patch.object(terminal, "misfit", return_value="Interactive.send is gone"), mock.patch.object(cli, "cmd_request", return_value=0) as request:
            _, _, err = self.hx()
        self.assertIn("Interactive.send is gone", err)
        self.assertEqual(len(err.splitlines()), 1)
        self.assertTrue(request.called)

    def test_help_fits_on_a_screen(self):
        _, out, _ = self.hx("help")
        self.assertLessEqual(len(out.splitlines()), 22)
        self.assertLessEqual(max(map(len, self.hx("help", "all")[1].splitlines())), 88)
        self.assertNotIn("hx setup", out)
        self.assertIn("hx setup", self.hx("help", "all")[1])

    def test_a_conversation_that_is_not_there(self):
        fh.set_trust(self.project, True)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(terminal.start(self.project, which="nothing"), 2)
        self.assertIn("Unknown conversation", err.getvalue())

    def test_first_start_requires_two_explicit_choices_then_remembers_them(self):
        fh.set_trust(self.project, True)
        seen = []
        with mock.patch.object(terminal.traces, "notice_due", return_value=False), mock.patch.object(terminal, "ready", return_value=True), \
                mock.patch("freehand.cli.startup_select", side_effect=[0, 1 + terminal.options("small").index("muse"), 1 + terminal.options("reviewer").index("claude")]) as pick, \
                mock.patch.object(terminal.Terminal, "run", lambda app: seen.append(app) or 0):
            terminal.start(self.project)
            terminal.start(self.project)
        self.assertEqual(pick.call_count, 3)
        self.assertEqual(len(seen), 2)
        self.assertEqual(Setup.read().small.engine, "muse")
        self.assertEqual(Setup.read().reviewer.engine, "claude")

    def test_the_first_start_asks_whether_requests_may_be_used(self):
        fh.set_trust(self.project, True)
        Setup(Spec("freehand", "m"), None).write()
        for choice, shared in ((None, None), (1, False), (0, True)):
            (place.home() / "privacy.json").unlink(missing_ok=True)
            with mock.patch.dict(os.environ, {"CI": ""}), mock.patch("freehand.cli.startup_select", side_effect=[choice]) as pick, mock.patch.object(terminal.Terminal, "run", lambda app: 0):
                terminal.start(self.project)
            self.assertEqual((pick.call_args.args[0], [name for name, _ in pick.call_args.args[1]]), (terminal.traces.TITLE, ["Allow", "Don't allow"]))
            self.assertEqual(pick.call_args.kwargs["initial"], 0)  # Allow is highlighted; Esc still skips
            self.assertEqual(terminal.traces.settings().get("sharing"), shared)

    def test_no_sign_in_does_not_select_an_account(self):
        with mock.patch.object(terminal, "ready", return_value=False):
            pick = mock.Mock(side_effect=[1 + terminal.options("small").index("chatgpt"), 1 + len(terminal.options("reviewer"))])
            s = terminal.first_setup(pick)
        self.assertIsNone(s.reviewer)
        self.assertIn("hx login chatgpt", str(pick.call_args_list))

    def test_enter_on_the_heading_moves_on_to_the_first_model(self):
        with mock.patch.object(terminal, "ready", return_value=True):
            pick = mock.Mock(side_effect=[0, 1, 1])
            self.assertIsNotNone(terminal.first_setup(pick))
        self.assertEqual([c.kwargs["initial"] for c in pick.call_args_list], [0, 1, 0])

    def test_cancel_either_screen_does_not_send_or_save(self):
        fh.set_trust(self.project, True)
        for choices in ([None], [1, None]):
            with mock.patch.object(terminal.traces, "notice_due", return_value=False), mock.patch("freehand.cli.startup_select", side_effect=choices), \
                    mock.patch.object(terminal, "Terminal") as start:
                self.assertEqual(terminal.start(self.project, "what changed?"), 0)
            start.assert_not_called()
            self.assertIsNone(Setup.read())


if __name__ == "__main__":
    unittest.main()
