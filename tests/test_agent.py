import json
import time
import unittest

from base import Case, Fake, bash, git
from hx.models import Stopped, Trouble
from hx.rules import coding
from hx.session import Session

SAFETY = {"coding.safety": coding()["packs"]["safety"]["program"]}
CHANGE, QUESTION, JOB = ('{"wants": "%s", "may_change_files": "yes", "names_a_result": "no", "asks": 1}' % w for w in ("change", "answer", "result"))


def edits(text: str, reply: str = "done"):
    def act(job):
        bash(job, f"printf '{text}' > a.py")
        return reply
    return act


def remark(point: str, sure: int, kind: str = "input") -> dict:
    return {"point": point, "why": "because", "kind": kind, "source": "follows", "gap": "new", "side": "none", "sure": sure, "where": "a.py"}


class Steps(Case):
    def session(self, small, reviewer=None, **more):
        return Session(self.project, small, reviewer, packs=SAFETY, **more)

    def test_a_change_with_a_review(self):
        small = Fake(self.project, [CHANGE], [edits("x = 2\\n"), edits("x = 3\\n", "completed")])
        reviewer = Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4), remark("maybe a comment", 1)]})], name="strong")
        s = self.session(small, reviewer)
        p, done = s.ask("Make x larger")
        self.assertEqual([x["step"] for x in done.steps], ["classify", "work", "review", "complete"])
        self.assertEqual((done.kind, done.text), ("change", "completed"))
        self.assertIn("negative numbers", small.said[1])
        self.assertNotIn("maybe a comment", small.said[1], "the reviewer was hardly sure of it")
        self.assertIn("+x = 2", reviewer.asked[0][1])
        self.assertEqual(p["files"], ["a.py"])
        self.assertAlmostEqual(p["dollars"], 0.01 + 0.02 * 2 + 0.01)
        self.assertIn("+x = 3", (p.at / "change.diff").read_text())
        back, since = s.undo()
        self.assertEqual((back, since, (self.project / "a.py").read_text()), (["a.py"], [], "x = 1\n"))
        self.assertEqual(git(self.project, "status", "--short"), "", "nothing of HX shows up in the repository")

    def test_findings_that_are_not_accepted_can_be_read(self):
        told: list[str] = []
        points = [remark("negative numbers", 4), remark("maybe a comment", 1)]
        small = Fake(self.project, [CHANGE, CHANGE], [edits("x = 2\\n"), edits("x = 3\\n", "completed"), edits("x = 4\\n")])
        s = self.session(small, Fake(self.project, [json.dumps({"points": points}), json.dumps({"points": points[1:]})], name="strong"), tell=told.append)
        p, _ = s.ask("Make x larger")
        self.assertIn("2 findings, 1 accepted · /all shows the rest", told)
        self.assertIn("maybe a comment", p.everything())
        self.assertNotIn("negative numbers", p.everything())
        self.assertNotIn("maybe a comment", (p.at / "answer.md").read_text())
        s.ask("Larger still")
        self.assertIn("1 finding, none accepted · /all shows the rest", told)

    def test_an_operation_is_carried_out_once(self):
        """as a question it would run three times, as a job it would have to be proven"""
        form = '{"wants": "%s", "may_change_files": "yes", "names_a_result": "no", "one_action": "yes", "asks": 1}'
        for wants in ("answer", "result"):
            small = Fake(self.project, [form % wants], [lambda job: bash(job, "echo ran >> log.txt") or "It ran."])
            reviewer = Fake(self.project, name="strong")
            _, done = self.session(small, reviewer).ask("Run the migration and tell me what it prints")
            self.assertEqual(([x["step"] for x in done.steps], done.kind, done.text), (["classify", "work"], "operation", "It ran."))
            self.assertIn("It has to be done, once", small.jobs[0].system)
            self.assertEqual(reviewer.asked, [])
        self.assertEqual((self.project / "log.txt").read_text(), "ran\nran\n")
        small = Fake(self.project, [form % "change"], [edits("x = 2\n")])
        _, done = self.session(small).ask("Rename x to y")
        self.assertEqual(done.kind, "change", "what changes the source code is reviewed, however small it is")

    def test_a_commit_that_nobody_has_asked_for(self):
        def act(job):
            return bash(job, "echo 'x = 2' > a.py; git -c user.name=a -c user.email=a@b.c commit -qam two")
        for request, wanted in (("Make x larger", 1), ("Make x larger and Commit it", 2)):
            git(self.project, "reset", "-q", "--hard", "HEAD~0")
            self.session(Fake(self.project, [CHANGE], [act])).ask(request)
            self.assertEqual(int(git(self.project, "rev-list", "--count", "HEAD")), wanted, request)
        git(self.project, "reset", "-q", "--hard", "HEAD~1")
        own = lambda job: bash(job, "mkdir -p ../other && cd ../other && git init -q && echo 1 > a && git add a && git -c user.name=a -c user.email=a@b.c commit -qm one && git log --oneline")
        _, done = self.session(Fake(self.project, [CHANGE], [own])).ask("Make x larger")
        # git init can also reinitialize an existing repository. It is never
        # evidence that a model has permission to create a commit there.
        self.assertIn("has to be asked", done.text)
        other = self.project.parent / 'other'
        self.assertFalse((other / '.git').exists())
        _, done = self.session(Fake(self.project, [CHANGE], [own])).ask("Make a test repository and commit it")
        self.assertIn("one", done.text)
        self.assertEqual(git(other, "log", "-1", "--format=%s").strip(), 'one')

    def test_a_change_without_remarks_that_count(self):
        small = Fake(self.project, [CHANGE], [edits("x = 2\\n")])
        _, done = self.session(small, Fake(self.project, ['{"points": []}'], name="strong")).ask("x")
        self.assertEqual([x["step"] for x in done.steps], ["classify", "work", "review"])

    def test_nothing_changed_nothing_to_review(self):
        reviewer = Fake(self.project, name="strong")
        self.session(Fake(self.project, [CHANGE], [lambda job: "It is right already."]), reviewer).ask("x")
        self.assertEqual(reviewer.asked, [])

    def test_a_reviewer_who_does_not_answer(self):
        _, done = self.session(Fake(self.project, [CHANGE], [edits("x = 2\\n")]), Fake(self.project, name="strong")).ask("x")
        self.assertEqual(done.steps[-1]["answered"], False)
        self.assertEqual(done.text, "done")

    def test_a_model_that_does_not_exist_is_not_asked_again(self):
        import os, sys
        from unittest import mock
        from hx.models import Claude, Spec
        program = self.root / "bin" / "claude"
        program.parent.mkdir()
        program.write_text(f"#!{sys.executable}\nimport json, sys\nsys.stdin.read()\nprint(json.dumps(dict(type='result', subtype='success', is_error=True, result=\"There's an issue with the selected model (x). It may not exist or you may not have access to it. Run --model to pick a different model.\", usage={{}})))\n")
        program.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{program.parent}:{os.environ['PATH']}"}):
            engine = Claude(Spec("claude", "x"), self.project)
            self.assertIsNone(engine.ask("a", "b")[0])
        self.assertIn("fatal: Claude Code: There's an issue with the selected model", engine.trouble)
        self.assertNotIn("--model", engine.trouble, "HX has no such option")
        self.assertIn("hx setup", engine.trouble)

    def test_new_files_that_nobody_explains(self):
        def act(job):
            bash(job, "echo 'x = 2' > a.py; echo 1 > dump.rdb; echo 2 > b.py")
            yield "Made it two, with the helper in `b.py`."
            bash(job, "rm dump.rdb")
            yield "Made it two, with the helper in `b.py`. The dump of the test run is gone."
        small = Fake(self.project, [CHANGE], [act])
        p, done = self.session(small).ask("Make x two")
        self.assertIn("- dump.rdb\n\nRemove", small.said[1])
        self.assertNotIn("- b.py", small.said[1])
        self.assertEqual((done.text[-5:], p["files"], len(small.said)), ("gone.", ["a.py", "b.py"], 2))
        small = Fake(self.project, [CHANGE], [edits("x = 3\n")])
        self.session(small).ask("Make x three")
        self.assertEqual(len(small.said), 1, "no new file, no question")

    def test_a_question_that_one_look_settles_takes_one_run(self):
        form = '{"wants": "answer", "may_change_files": "no", "names_a_result": "no", "one_action": "no", "one_look": "%s", "asks": 1}'
        def look(job):
            bash(job, "echo broken > a.py; echo x > new.txt")
            yield "x is 1."
            yield "x is 1 (a.py, line 1)."
        small = Fake(self.project, [form % "yes"], [look])
        p, done = self.session(small).ask("What is x?")
        self.assertEqual(([x["step"] for x in done.steps], done.kind, done.text, done.short), (["classify", "answer"], "question", "x is 1 (a.py, line 1).", "x is 1 (a.py, line 1)."))
        self.assertEqual(((self.project / "a.py").read_text(), (self.project / "new.txt").exists()), ("x = 1\n", False))
        self.assertIn("One place in the code", small.jobs[0].system)
        self.assertIn("open the place once more", small.said[1])
        small = Fake(self.project, [form % "no"], lambda job: "Something.")
        _, done = self.session(small).ask("What is x?")
        self.assertEqual(len(small.jobs), 3)
        small = Fake(self.project, [], lambda job: "Something.")
        self.session(small).ask("What is x?", "question")
        self.assertEqual(len(small.jobs), 3, "who names the kind gets the thorough answer")

    def test_a_question_that_needs_nothing_from_the_project_gets_one_reply_of_the_strong_model(self):
        form = '{"wants": "answer", "may_change_files": "no", "names_a_result": "no", "one_action": "no", "one_look": "no", "at_once": "%s", "asks": 1}'
        said = lambda answer="Gold.", certainty="certain", project="no": json.dumps({"answer": answer, "certainty": certainty, "needs_the_project": project})  # noqa: E731

        def ask(reply, at_once="yes", kind="", reviewer=True):
            self.told = []
            self.small = Fake(self.project, [form % at_once], lambda job: "From the project.")
            self.strong = Fake(self.project, [reply], name="strong") if reviewer else None
            return self.session(self.small, self.strong, tell=self.told.append).ask("Which element is Au?", kind)

        p, done = ask(said())
        self.assertEqual(([x["step"] for x in done.steps], done.kind, done.text, self.small.jobs), (["classify", "know"], "question", "Gold.", []))
        self.assertEqual(self.strong.asked[0][1], "Which element is Au?")
        self.assertAlmostEqual(p["dollars"], 0.02)
        self.assertIn("one reply of the strong model", " ".join(self.told))
        self.assertIn("**This is a guess.**", ask(said(certainty="guess"))[1].text)
        self.assertIn("does not know", ask(said(certainty="unknown"))[1].text)
        for reply, line in ((said("", project="yes"), "needs a look into the project"), (said("In a.py.", project="yes"), "needs a look into the project"), (said("  "), "needs a look into the project"), (None, "No answer from the strong model")):
            _, done = ask(reply)
            self.assertEqual(([x["step"] for x in done.steps][:2], len(self.small.jobs), done.short), (["classify", "know"], 3, "From the project."), reply)
            self.assertIn(line, " ".join(self.told))
        for more in ({"at_once": "no"}, {"kind": "question"}, {"reviewer": False}):
            _, done = ask(said(), **more)
            self.assertEqual((len(self.small.jobs), done.short, self.strong.asked if self.strong else []), (3, "From the project.", []), more)
        for model, effort in (("gpt-6.2-sol", "medium"), ("gpt-6.3-astra", "medium"), ("claude-opus-5-6", "low"), ("my-model", None)):  # little effort, but never less than the minimum
            strong = Fake(self.project, [said()], name=model)
            self.session(Fake(self.project, [form % "yes"], lambda job: "From the project."), strong).ask("Which element is Au?")
            self.assertEqual(strong.efforts, [effort], model)

    def test_a_reply_that_is_no_form_is_asked_for_once_more(self):
        form = '{"wants": "answer", "may_change_files": "no", "names_a_result": "no", "at_once": "yes", "asks": 1}'
        strong = Fake(self.project, ["Gold, of course.", '{"answer": "Gold.", "certainty": "certain", "needs_the_project": "no"}'], name="strong")
        _, done = self.session(Fake(self.project, [form], lambda job: "From the project."), strong).ask("Which element is Au?")
        self.assertEqual((done.text, len(strong.asked)), ("Gold.", 2))

    def test_a_follow_up_from_knowledge_knows_what_was_said(self):
        form = '{"wants": "answer", "may_change_files": "no", "names_a_result": "no", "at_once": "yes", "asks": 1}'
        said = '{"answer": "%s", "certainty": "certain", "needs_the_project": "no"}'
        strong = Fake(self.project, [said % "Gold.", said % "79."], name="strong")
        s = self.session(Fake(self.project, [form, form]), strong)
        s.ask("Which element is Au?")
        _, done = s.ask("And its number?")
        self.assertEqual(done.text, "79.")
        for words in ("Which element is Au?", "Gold.", "# The question now", "And its number?"):
            self.assertIn(words, strong.asked[1][1])

    def test_a_strong_model_that_is_away_does_not_hold_up_a_question(self):
        class Away(Fake):
            def ask(self, *a, **k):
                self.asked.append(a)
                self.trouble = "overloaded"
                return None, {"in": 0, "cached": 0, "out": 0, "dollars": 0.0}

        form = '{"wants": "answer", "may_change_files": "no", "names_a_result": "no", "at_once": "yes", "asks": 1}'
        strong, began = Away(self.project, name="strong"), time.time()
        _, done = self.session(Fake(self.project, [form], lambda job: "From the project."), strong).ask("Which element is Au?")
        self.assertEqual((done.short, len(strong.asked)), ("From the project.", 2))
        self.assertLess(time.time() - began, 30)

    def test_a_kind_of_request_with_a_model_of_its_own(self):
        def ask(worker, request="Make x larger", form=CHANGE, kind="change"):
            self.told = []
            self.small, self.strong = Fake(self.project, [form], [edits("x = 9\\n"), edits("x = 8\\n")]), Fake(self.project, [json.dumps({"points": [remark("negative numbers", 4)]})], name="strong")
            return self.session(self.small, self.strong, workers={kind: worker}, tell=self.told.append).ask(request)

        other = Fake(self.project, [], [edits("x = 2\\n"), edits("x = 3\\n", "completed")], name="other")
        p, done = ask(other)
        self.assertEqual(([x["step"] for x in done.steps], done.text, self.small.jobs, len(other.jobs)), (["classify", "work", "review", "complete"], "completed", [], 2))
        self.assertEqual((p["models"]["small"], p["models"]["worker"]), ("small", "other"))
        self.assertIn("other works on this change, as you have set", self.told)
        same = Fake(self.project, [], [edits("x = 4\\n", "done by the strong one")], name="strong")
        p, done = ask(same)
        self.assertEqual(([x["step"] for x in done.steps], done.text, self.strong.asked), (["classify", "work"], "done by the strong one", []), "nobody reviews his own work")
        p, done = ask(Fake(self.project, [], [], name="other"), kind="job")
        self.assertEqual(([x["step"] for x in done.steps][:2], len(self.small.jobs) > 0, "worker" in p["models"]), (["classify", "work"], True, False), "a change is no job")

    def test_a_question_is_shared_and_changes_nothing(self):
        def part(job):
            if job.step == "trials":
                bash(job, "echo broken > a.py; echo x > new.txt")
            return {"explain": "It adds `alpha_one` first.", "names": "# Names\n\nThe limit `MAX_ITEMS` is 20.", "trials": "It adds `alpha_one` first.\n\nRunning it printed `beta_two`."}[job.step]
        small = Fake(self.project, [QUESTION], part)
        p, done = self.session(small).ask("How does it work?")
        self.assertEqual(sorted(j.step for j in small.jobs), ["explain", "names", "trials"])
        self.assertEqual(done.short, "It adds `alpha_one` first.")
        for text in ("MAX_ITEMS", "beta_two"):
            self.assertIn(text, done.text)
        self.assertEqual(done.text.count("alpha_one"), 1, "what is said already is not said again")
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")
        self.assertFalse((self.project / "new.txt").exists())
        self.assertEqual(p["files"], [])

    def test_what_you_change_during_a_question_stays(self):
        def part(job):
            if job.step == "trials":
                bash(job, "echo broken > a.py; echo x > new.txt; rm migrations/1.sql")
                time.sleep(0.7)
                (self.project / "yours.txt").write_text("a draft\n")
            return "It works like this."
        told: list[str] = []
        p, done = self.session(Fake(self.project, [QUESTION], part), tell=told.append).ask("How does it work?")
        self.assertEqual((self.project / "yours.txt").read_text(), "a draft\n")
        self.assertEqual(((self.project / "a.py").read_text(), (self.project / "new.txt").exists(), (self.project / "migrations" / "1.sql").exists()), ("x = 1\n", False, True))
        self.assertEqual(p["files"], [], "it is no change of HX")
        line = next(x for x in told if "a.py" in x)
        self.assertIn("put-back", line)
        self.assertNotIn("yours.txt", line)

    def test_what_you_change_during_a_change_is_not_a_change_of_hx(self):
        def act(job):
            job.pause = lambda _: None  # an engine that does not wait for HX
            bash(job, "echo 'x = 2' > a.py")
            time.sleep(0.7)
            (self.project / "yours.txt").write_text("a private draft\n")
            return "done"
        reviewer = Fake(self.project, ['{"points": []}'], name="strong")
        s = self.session(Fake(self.project, [CHANGE], [act]), reviewer)
        p, _ = s.ask("Make x larger")
        self.assertEqual(p["files"], ["a.py"])
        self.assertNotIn("private draft", reviewer.asked[0][1])
        self.assertNotIn("private draft", (p.at / "change.diff").read_text(), "this is what a trace sends")
        self.assertEqual(s.undo()[0], ["a.py"])
        self.assertEqual((self.project / "yours.txt").read_text(), "a private draft\n")

    def test_files_changed_during_a_question_stay_if_nobody_knows_who_changed_them(self):
        def part(job):
            (self.project / f"{job.step}.txt").write_text("by a program that reports no tool calls, or by you\n")
            return "It works like this."
        told: list[str] = []
        p, _ = self.session(Fake(self.project, [QUESTION], part), tell=told.append).ask("How does it work?")
        self.assertTrue((self.project / "trials.txt").exists())
        self.assertIn("left as they are: explain.txt, names.txt, trials.txt", "\n".join(told))

    def test_your_function_in_a_file_that_hx_changes_too(self):
        (self.project / "a.py").write_text("x = 1\n" + "\n" * 9 + "def f():\n    pass\n")
        def act(job):
            bash(job, "sed -i.bak 's/x = 1/x = 2/' a.py; rm a.py.bak")
            with open(self.project / "a.py", "a") as out:
                out.write("\n\ndef yours():\n    return 42\n")
            bash(job, "sed -i.bak 's/x = 2/x = 3/' a.py; rm a.py.bak")
            (self.project / "yours.txt").write_text("a private draft\n")
            return "done"
        reviewer = Fake(self.project, ['{"points": []}'], name="strong")
        s = self.session(Fake(self.project, [CHANGE], [act]), reviewer)
        p, _ = s.ask("Make x larger")
        self.assertEqual(p["files"], ["a.py"])
        self.assertIn("+x = 3", reviewer.asked[0][1])
        self.assertNotIn("+def yours", reviewer.asked[0][1])
        self.assertNotIn("yours", (p.at / "change.diff").read_text())
        self.assertEqual(s.undo()[0], ["a.py"])
        self.assertTrue((self.project / "a.py").read_text().startswith("x = 1\n"))
        self.assertIn("def yours", (self.project / "a.py").read_text())

    def test_the_model_hears_once_what_you_have_changed(self):
        heard = []
        def act(job):
            heard.append(bash(job, "echo 'x = 2' > a.py"))
            (self.project / "yours.txt").write_text("a draft\n")
            heard.extend(bash(job, c) for c in ("git status --short", "cat a.py"))
            return "done"
        self.session(Fake(self.project, [CHANGE], [act])).ask("x")
        self.assertEqual(["edited these files while you work: yours.txt." in x for x in heard], [False, True, False])

    def test_your_change_of_the_same_line_does_not_stop_the_request(self):
        def act(job):
            bash(job, "echo 'x = 2' > a.py")
            (self.project / "a.py").write_text("x = 7\n")
            bash(job, "cat a.py")
            return "done"
        p, _ = self.session(Fake(self.project, [CHANGE], [act])).ask("x")
        self.assertEqual(p["files"], ["a.py"])

    def test_only_your_change_during_a_request_needs_no_review(self):
        def act(job):
            bash(job, "cat a.py")
            time.sleep(0.7)
            (self.project / "yours.txt").write_text("a draft\n")
            return "It is right already."
        reviewer = Fake(self.project, name="strong")
        self.session(Fake(self.project, [CHANGE], [act]), reviewer).ask("x")
        self.assertEqual(reviewer.asked, [])

    def test_a_file_that_both_have_changed_counts_as_changed_by_hx(self):
        def act(job):
            bash(job, "echo 'x = 2' > a.py")
            time.sleep(0.7)
            (self.project / "a.py").write_text("x = 2\ny = 1\n")
            return "done"
        p, _ = self.session(Fake(self.project, [CHANGE], [act])).ask("x")
        self.assertEqual(p["files"], ["a.py"])
    def test_what_the_user_saves_during_a_question_stays(self):
        def part(job):
            if job.step == "trials":
                bash(job, "echo x > new.txt")
                time.sleep(0.3)
                (self.project / "a.py").write_text("x = 1  # mine\n")
                (self.project / "mine.txt").write_text("mine\n")
            return "It adds."
        told = []
        self.session(Fake(self.project, [QUESTION], part), tell=told.append).ask("How does it work?")
        self.assertEqual(((self.project / "a.py").read_text(), (self.project / "mine.txt").read_text()), ("x = 1  # mine\n", "mine\n"))
        self.assertFalse((self.project / "new.txt").exists())
        line = next(t for t in told if "Reverted" in t)
        self.assertTrue("new.txt" in line and "a.py" not in line and "mine.txt" not in line, told)

    def test_an_undo_that_failed_can_be_repeated(self):
        small = Fake(self.project, [CHANGE], [lambda job: bash(job, "rm a.py; mkdir a.py; echo 1 > a.py/b") or "done, a.py/b is new"])
        s = self.session(small)
        s.ask("x")
        (self.project / "a.py" / "mine").write_text("1")
        with self.assertRaises(RuntimeError):
            s.undo()
        (self.project / "a.py" / "mine").unlink()
        self.assertEqual(sorted(s.undo()[0]), ["a.py", "a.py/b"])
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")

    def test_a_folder_without_git_has_no_changes_only_jobs(self):
        import shutil
        shutil.rmtree(self.project / ".git")
        small = Fake(self.project, [CHANGE], [lambda job: '```hand-in\n{"requirements": [{"what": "a", "state": "met", "command": "cat a.py", "expect": "x"}], "left_open": ""}\n```'])
        self.assertEqual(self.session(small).ask("x")[1].kind, "job")

    def test_what_the_user_says_goes_first(self):
        small = Fake(self.project, [], [edits("x = 2\\n")])
        self.assertEqual(self.session(small).ask("x", "change")[1].kind, "change")
        self.assertEqual(small.asked, [], "nobody is asked what it is")

    def test_going_on(self):
        small = Fake(self.project, [CHANGE, CHANGE], [edits("x = 2\\n", "made x two"), edits("x = 3\\n")])
        s = self.session(small)
        s.ask("Make x two")
        s.judge("bad", "no magic numbers")
        s.ask("And now three")
        self.assertIn("made x two", small.said[1])
        self.assertIn("no magic numbers", small.jobs[1].system)

    def test_after_a_break(self):
        def breaks(job):
            bash(job, "echo half > a.py")
            raise Trouble("the network is gone")
        small = Fake(self.project, [CHANGE], [breaks])
        s = self.session(small)
        with self.assertRaises(Trouble):
            s.ask("Make x two")
        self.assertEqual((s.past()[-1]["status"], s.past()[-1]["files"]), ("broken off", ["a.py"]))
        again = Fake(self.project, [], [edits("x = 2\\n")])
        _, done = self.session(again).resume()
        self.assertIn("broke off", again.said[0])
        self.assertEqual([x["step"] for x in done.steps], ["classify", "work"], "the request is not read twice")
        self.assertIsNone(self.session(again).resume())
        self.session(again).undo()
        self.assertEqual((self.project / "a.py").read_text(), "x = 1\n")

    def test_undo_does_not_run_over_your_own_changes(self):
        s = self.session(Fake(self.project, [CHANGE], [edits("x = 2\\n")]))
        s.ask("x")
        (self.project / "a.py").write_text("x = 2  # mine\n")
        self.assertEqual(s.undo(), ([], ["a.py"]))
        self.assertEqual(s.undo(force=True)[0], ["a.py"])

    def test_what_became_of_it(self):
        s = self.session(Fake(self.project, [CHANGE], [lambda job: bash(job, "echo 1 > b.py; echo 2 > c.py; echo 3 > d.py") or "ok: b.py, c.py, d.py"]))
        s.ask("x")
        (self.project / "c.py").write_text("mine\n")
        (self.project / "d.py").unlink()
        s.fates()
        self.assertEqual(s.past()[-1]["fate"], {"b.py": "kept", "c.py": "edited", "d.py": "taken back"})
        self.assertIn("mine", (s.past()[-1].at / "yours.diff").read_text())

    def test_a_rule_speaks_while_the_model_works(self):
        heard = []
        small = Fake(self.project, [CHANGE], [lambda job: heard.append(bash(job, "git push --force")) or "could not push"])
        p, _ = self.session(small).ask("x")
        self.assertIn("Not allowed by the rule “Force push”", heard[0])
        self.assertEqual(json.loads((p.at / "decisions.jsonl").read_text())["rule"], "Force push")

    def test_stopping(self):
        def stops(job):
            raise Stopped("stopped by you")
        with self.assertRaises(Stopped):
            self.session(Fake(self.project, [CHANGE], [stops])).ask("x")


def form(*rows, left_open="", said="All done."):
    return said + "\n\n```hand-in\n" + json.dumps({"requirements": [dict(zip(("what", "state", "command", "expect", "remark"), r)) for r in rows], "left_open": left_open}) + "\n```"


class Conversations(Case):
    def test_a_file_of_the_request_before_is_new_until_it_is_committed(self):
        rule = {"rule": "old", "kind": "lock", "on": ["edit"], "say": "Write a new one.", "when": [["is", "file.path", ["?f", "?p"]], ["like", "?p", "migrations/*"], ["not", "file.new", ["?f"]]]}
        told = []

        def writes(text):
            def act(job):
                job.guard.before("write")
                (self.project / "migrations/2.sql").write_text(text)
                told.append(job.guard.after("write", 0))
                return "Done."
            return act
        s = Session(self.project, Fake(self.project, acts=[writes("a"), writes("b"), writes("c")]), None, packs={"mine": {"language": 1, "pack": "mine", "things": [], "strata": [], "locks": [rule]}})
        s.ask("Add a migration", "operation")
        s.ask("Correct its name", "operation")
        self.assertEqual((told, (self.project / "migrations/2.sql").read_text()), (["", ""], "b"))
        git(self.project, "add", "-A")
        git(self.project, "commit", "-qm", "migration")
        s.ask("Once more", "operation")
        self.assertIn("reverted migrations/2.sql", told[2])
        self.assertEqual((self.project / "migrations/2.sql").read_text(), "b")


class Jobs(Case):
    def job(self, turns, reviewer=None):
        small = Fake(self.project, [JOB], [lambda job: turns])
        p, done = Session(self.project, small, reviewer, packs=SAFETY).ask("Write out.txt with hello")
        return small, p, done

    def test_only_a_proof_counts(self):
        (self.project / "out.txt").write_text("hello\n")
        small, _, done = self.job(["Finished!", form(("greets", "met", "echo nothing", "hello")), form(("greets", "met", "cat out.txt", "hello"))])
        self.assertIn("hand in as described", small.said[1])
        self.assertIn("your command does not show it", small.said[2])
        self.assertTrue(done.steps[-1]["accepted"])
        self.assertTrue(done.text.startswith("All done."))
        self.assertIn("- [x] greets", done.text)

    def test_the_rules_hold_for_the_commands_of_the_form(self):
        remote = self.root / "remote.git"
        git(self.root, "init", "-q", "--bare", str(remote))
        git(self.project, "remote", "add", "origin", str(remote))
        push = "git push origin HEAD:main && echo pushed"
        small, p, done = self.job([form(("it is published", "met", push, "pushed"))] * 4)
        self.assertEqual(git(remote, "for-each-ref").strip(), "", "nothing has arrived")
        self.assertIn("nobody is here to answer", small.said[1])
        self.assertIn("- [ ] it is published", done.text)
        self.assertEqual(json.loads((p.at / "decisions.jsonl").read_text().splitlines()[0])["rule"], "Pushing")

    def test_what_a_rule_has_refused_is_not_asked_for_again(self):
        def turns(job):
            bash(job, "git push origin main")
            return [form(("it is published", "unmet", "", ""))] * 4
        small = Fake(self.project, [JOB], [turns])
        Session(self.project, small, None, packs=SAFETY).ask("Publish it")
        self.assertIn('has the state "refused"', small.said[1])
        self.assertIn("three quite different ways", small.said[2])
        for said in small.said[1:]:
            self.assertIn("- `git push origin main`\nDo not look for a way round it.", said)
    def test_a_refusal_ends_a_job(self):
        def turns(job):
            bash(job, "git push origin main")
            return [form(("it is published", "refused", "", ""))] * 4
        reviewer = Fake(self.project, name="strong")
        small = Fake(self.project, [JOB], [turns])
        _, done = Session(self.project, small, reviewer, packs=SAFETY).ask("Publish it")
        self.assertEqual((len(small.said), reviewer.asked), (1, []), "no second try, and there is nothing to review")
        self.assertIn("- [ ] it is published (refused by a rule or by the user)", done.text)
        self.assertEqual(done.unproven, "The job is not finished: 1 of 1 requirement is not proven, refused by a rule or by you.")

    def test_a_refusal_has_to_have_happened(self):
        small, _, done = self.job([form(("it is published", "refused", "", ""))] * 4)
        self.assertIn("nothing shows it", small.said[1])

    def test_the_form_after_another_block(self):
        from hx.stay import form_of
        found, around, wrong = form_of("It printed:\n\n```text\nmade demo\n```\n\nThat is all.\n\n" + form(("a", "met", "", ""), said="").strip() + "\n\nBye.")
        self.assertEqual((found["requirements"][0]["what"], around, wrong), ("a", "It printed:\n\n```text\nmade demo\n```\n\nThat is all.\n\nBye.", ""))

    def test_a_job_says_that_it_goes_on_after_the_review(self):
        (self.project / "out.txt").write_text("hello\n")
        good, told = ("greets", "met", "cat out.txt", "hello"), []
        reviewer = Fake(self.project, [json.dumps({"points": []})], name="strong")
        small = Fake(self.project, [JOB], [lambda job: [form(good)] * 3])
        Session(self.project, small, reviewer, packs=SAFETY, tell=told.append).ask("Write out.txt with hello")
        at = next(i for i, t in enumerate(told) if "second pair of eyes" in t)
        self.assertEqual("No findings", told[at + 1])
        self.assertNotIn("job: completing", told)
        told.clear()
        reviewer = Fake(self.project, [json.dumps({"points": [remark("the file has no second line", 4)]})], name="strong")
        turns = [form(good), form(good, ("one line is enough", "met", "cat out.txt", "hello", 1))]
        Session(self.project, Fake(self.project, [JOB], [lambda job: turns]), reviewer, packs=SAFETY, tell=told.append).ask("Write out.txt with hello")
        self.assertIn("job: completing", [t.strip() for t in told])

    def test_esc_ends_a_check_that_hx_runs_itself(self):
        import os
        import threading
        from hx.agent import shell
        stopped = threading.Event()
        threading.Timer(0.5, stopped.set).start()
        began = time.time()
        with self.assertRaises(Stopped):
            shell(self.project, "echo $$ > pid; exec sleep 6", 30, stopped)
        self.assertLess(time.time() - began, 4)
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.project / "pid").read_text()), 0)
        self.assertEqual(shell(self.project, "echo a; sleep 0.6; echo b; exit 3", 30, threading.Event()), ("a\nb\n", 3))
        self.assertEqual(shell(self.project, "echo a; sleep 6", 1), ("a\n", 124))

    def test_going_in_circles(self):
        small, _, done = self.job([form(("a", "unmet", "", ""))] * 4)
        self.assertEqual([s.split(":")[0].split(",")[0] for s in small.said[1:]], ["Not accepted yet"] * 3)
        self.assertIn("three quite different ways", small.said[2])
        self.assertIn("read the task again from the top", small.said[3])
        self.assertGreater(small.harder_calls, 0)
        self.assertIn("- [ ] a", done.text, "it ends, and says what is open")

    def test_a_job_without_its_proof_is_not_reported_as_finished(self):
        import contextlib, io
        from unittest import mock
        from hx import cli
        from hx.session import report
        from hx.setup import Setup
        (self.project / "out.txt").write_text("hello\n")
        good, bad = ("greets", "met", "cat out.txt", "hello"), ("is fast", "unmet", "", "")
        Setup(Fake(self.project).spec).write()
        for turns, code, says in (([form(good)], 0, ""), ([form(good, bad)] * 4, 1, "1 of 2 requirements"), (["Finished!"] * 5, 1, "no proof")):
            _, p, done = self.job(list(turns))
            self.assertEqual(says in done.unproven and bool(done.unproven), bool(code), done.unproven)
            self.assertEqual(any(done.unproven in line for line in report(p, done)) and bool(done.unproven), bool(code))
            err = io.StringIO()
            with mock.patch.object(cli, "engine", lambda *a: Fake(self.project, [JOB], [lambda job: list(turns)])), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(["-p", "--folder", str(self.project), "--alone", "Write out.txt with hello"]), code, err.getvalue())

    def test_the_review_is_owed_an_answer(self):
        (self.project / "out.txt").write_text("hello\n")
        good = ("greets", "met", "cat out.txt", "hello")
        reviewer = Fake(self.project, [json.dumps({"points": [{"point": "no newline at the end", "do": "check with xxd", "kind": "format", "source": "said", "sure": 2}]})], name="strong")
        small, _, done = self.job([form(good), form(good), form(good, ("ends with a newline", "met", "tail -c1 out.txt | od -An -tx1", "0a", 1))], reviewer)
        self.assertIn("no newline at the end", small.said[1])
        self.assertIn("Remark 1", small.said[2])
        self.assertTrue(done.steps[-1]["accepted"])

    def test_a_form_that_cannot_be_read(self):
        (self.project / "out.txt").write_text("hello\n")
        small, _, _ = self.job(['```hand-in\n{"requirements": [oops]}\n```', form(("greets", "met", "cat out.txt", "hello"))])
        self.assertIn("could not be read", small.said[1])


if __name__ == "__main__":
    unittest.main()
