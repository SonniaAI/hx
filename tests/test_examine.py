import json
import random
import re
import unittest
from unittest import mock

from base import Fake, git
from hx import examine, history, place, proof, setup, trial
from hx.models import Spec
from hx.setup import Setup, SetupError, examiner_of, usual_examiner
import test_trial

JUDGE = "freehand/judge:medium"


class Examining(test_trial.Models):
    """The examiner wants the function, a comment in it, something that the real commit does not have, and something that nobody could know."""

    def setUp(self) -> None:
        super().setUp()
        self.questions, self.verdicts, self.raw, self.moods = [], [], [], {}

    def make(self, spec, folder, tell=None, today=False):
        if spec.model != "judge":
            return super().make(spec, folder, tell, today)
        m = Fake(folder, name="judge")

        def ask(system, question, effort=None, seconds=0):
            self.questions.append((system, question))
            if self.raw:
                m.trouble = "fatal: no sign-in" if self.raw[0] is None else ""
                return self.raw.pop(0), {"dollars": 0.02}
            if "Write down the must-haves" in system:
                name = re.search(r"\+def (\w+)", question)[1]
                must = [(f"There is a function {name}", True), ("It counts aloud", True), ("It is documented in Latin", True), ("The variable is called y", False)]
                return json.dumps({"must": [{"point": p, "where": f"calc.py, {name}", "foreseeable": f} for p, f in must]}), {"dollars": 0.02}
            change = question.partition("# The change under review")[2].partition("# The must-haves")[0]
            asked = re.findall(r"(?m)^(\d+)\. (.+)$", question.partition("# The must-haves")[2])
            self.verdicts.append([p for _, p in asked])
            return json.dumps({"points": [{"n": int(n), "met": self.met(p, change), "where": "calc.py", "why": f"looked for: {p}"} for n, p in asked]}), {"dollars": 0.02}
        m.ask = ask
        return m

    def met(self, point: str, change: str) -> bool:
        if self.moods.get(point):
            return self.moods[point].pop(0)
        return "+def" in change if point.startswith("There is") else "+    # counts" in change if point.startswith("It counts") else "Latin" not in point

    def begun(self, *args, **more) -> trial.Trial:
        return super().begun(*args, **{"examiner": JUDGE} | more)

    def lists(self, t) -> str:
        return (t.home / "must-haves.md").read_text()

    def judged(self) -> list:
        """the questions about what the arms have made"""
        return [q for s, q in self.questions if "for comparison" in q]


class Lists(Examining):
    def test_they_are_written_before_the_runs_and_held_against_the_real_commit(self):
        t = self.begun(changes=1)
        t.look(), t.requests(), t.lists()
        self.assertEqual(self.runs, [])
        self.assertEqual([len(self.questions), len(self.verdicts)], [2, 1])
        self.assertEqual(self.verdicts[0], ["There is a function five", "It counts aloud", "It is documented in Latin"], "what nobody could know is not asked")
        self.assertNotIn("for comparison", self.questions[1][1], "it is not told that this is the real one")
        page = self.lists(t)
        self.assertIn("- There is a function five\n  Shown by: calc.py, five\n", page)
        self.assertIn("- not foreseeable: The variable is called y\n", page)
        self.assertIn("- not met by the real commit: It is documented in Latin\n", page)
        c, = t.chosen()
        self.assertEqual(t.examiner.points(c)[0], ["There is a function five", "It counts aloud"])
        self.assertEqual(len(t.examiner.points(c)[1]), 2)

    def test_the_examiner_reads_the_request_the_commit_and_its_tests(self):
        t = self.begun(changes=2)
        t.look(), t.requests(), t.lists()
        quad = next(q for _, q in self.questions if "+def quad" in q and "# Its tests" in q)
        self.assertIn("Please add a function quad", quad)
        self.assertIn("Add quad (#4)", quad)
        self.assertIn("+++ b/tests/test_quad.py", quad)
        self.assertNotIn("uv.lock", quad)

    def test_answers_that_cannot_be_used(self):
        t = self.begun(changes=1)
        t.look(), t.requests()
        self.raw = ["no idea", '{"must": []}']
        t.lists()
        self.assertEqual(len(self.questions), 4)
        (t.home / "must-haves.md").unlink()
        self.raw = ["no", "{}", '{"must": [{"point": 7}]}']
        with self.assertRaisesRegex(trial.Pause, "no usable answer"):
            t.lists()
        self.raw = [None]
        with self.assertRaisesRegex(trial.Pause, "judge does not answer: no sign-in.*--no-examiner"):
            t.lists()
        t.lists()
        self.assertIn("a function five", self.lists(t))

    def test_another_request_gets_another_list_but_yours_stays(self):
        t = self.whole()
        path = t.home / "must-haves.md"
        path.write_text(path.read_text().replace("There is a function quad", "There is a good function quad"))
        asked = t.home / "requests.md"
        asked.write_text(asked.read_text().replace("Please add", "Do add"))
        self.questions.clear()
        t.lists()
        self.assertEqual(sum("# Its tests" in q for _, q in self.questions), 1)
        self.assertIn("Do add a function five", self.questions[0][1])
        self.assertIn("a good function quad", self.lists(t))


class Verdicts(Examining):
    def test_the_judge_is_not_told_who_made_it(self):
        with mock.patch.object(random, "shuffle", side_effect=lambda x: x.reverse()) as shuffled:
            t = self.whole(changes=1, arms=["strong"])
        self.assertEqual(shuffled.call_count, 1)
        self.assertEqual(len(self.judged()), 6)
        for s, q in [x for x in self.questions if "for comparison" in x[1]]:
            words = re.findall(r"[\w$.]+", f"{s}\n{q}")
            for secret in ("small", "hx", "HX", "strong", "reviewed", "dollars", "minutes", str(t.home), self.five[:8]):
                self.assertNotIn(secret, words)
                self.assertNotIn(f"/{secret}/", q)
        self.assertEqual(len({q for q in self.judged()}), 2, "the arms made the same, so the questions are the same: one for each order of the points")

    def test_what_a_program_leaves_behind_does_not_tell_who_it_was(self):
        t = self.whole(changes=1)
        c, = t.chosen()
        folder = self.root / "work"
        history.fresh(self.project, c.parent, folder)
        for name, content in {".claude/settings.json": "{}\n", "uv.lock": "locked\n", "tests/test_mine.py": "x\n", "calc.py": (folder / "calc.py").read_text().replace("return 1", "return 11")}.items():
            (folder / name).parent.mkdir(exist_ok=True)
            (folder / name).write_text(content)
        git(folder, "add", "-A", "-f")
        patch = self.root / "change.diff"
        patch.write_text(git(folder, "diff", "--cached", "--binary", "HEAD"))
        objects = lambda: sorted(p.name for p in (self.project / ".git/objects").rglob("*"))  # noqa: E731
        before = objects()
        seen = examine.made(self.project, c, patch)
        self.assertEqual(re.findall(r"(?m)^\+\+\+ (.*)$", seen), ["b/calc.py"])
        self.assertIn("+    return 11", seen)
        self.assertEqual(objects(), before, "nothing is written into your repository")
        patch.write_text(patch.read_text().replace("-    return 1\n", "-    return 7\n"))
        self.assertEqual(re.findall(r"(?m)^\+\+\+ (.*)$", examine.made(self.project, c, patch)), ["b/calc.py"], "a patch that git cannot read is shown as it is")

    def test_where_two_readings_disagree_a_third_decides(self):
        t = self.begun(changes=1)
        t.look(), t.requests(), t.lists()
        self.verdicts.clear()
        self.moods = {"It counts aloud": [True, False, False]}
        with mock.patch.object(random, "shuffle", lambda x: None):
            t.run()
        self.assertEqual(self.verdicts[:3], [["There is a function five", "It counts aloud"], ["It counts aloud", "There is a function five"], ["It counts aloud"]])
        got = json.loads((t.home / "runs" / self.five[:12] / "small" / "must-haves.json").read_text())
        self.assertEqual([(v["met"], v["readings"]) for v in got["verdicts"]], [(True, [True, True]), (False, [True, False, False])])
        self.assertIn("for 1 of 4 must-haves the two readings disagreed", t.report())

    def test_a_verdict_that_leaves_a_point_out_is_asked_for_again(self):
        t = self.begun(changes=1)
        t.look(), t.requests(), t.lists()
        self.raw = ['{"points": [{"n": 1, "met": true}]}', '{"points": [{"n": 1, "met": "yes"}, {"n": 2, "met": true}]}']
        t.run()
        self.assertEqual(self.raw, [])
        self.assertEqual(t.unexamined(), 0)

    def test_an_arm_that_changed_nothing_needs_no_examiner(self):
        self.how = {("small", "five"): "wrong"}
        t = self.whole(changes=1)
        self.assertEqual(len(self.judged()), 2, "only HX")
        self.assertIn("The small model alone: 2 of 2 must-haves missing:\n\n- There is a function five (Nothing was changed outside of tests.)", t.report())


class GoingOn(Examining):
    def test_what_is_judged_is_not_judged_again(self):
        self.whole()
        self.questions.clear(), self.runs.clear()
        t = self.whole(changes=None, examiner=None)
        self.assertEqual((self.questions, self.runs, t.unexamined(), t.open()), ([], [], 0, 0))
        self.assertEqual(t.examiner.name, "judge medium", "the examiner stays the one of the first call")

    def test_a_must_have_that_you_change_is_judged_anew_and_nothing_else(self):
        t = self.whole()
        path = t.home / "must-haves.md"
        path.write_text(path.read_text().replace("- not met by the real commit: It is documented in Latin", "- It is documented\n  in Latin", 1))
        self.assertEqual(t.unexamined(), 2)
        self.assertIn("not examined", t.report())
        self.questions.clear(), self.runs.clear()
        t = self.whole(changes=None)
        self.assertEqual(self.runs, [])
        self.assertEqual(len(self.judged()), len(self.questions))
        self.assertEqual(len(self.judged()), 4, "two readings for each arm of one change")
        self.assertIn("1 of 3 must-haves missing", t.report())

    def test_a_list_that_you_empty_leaves_the_change_out(self):
        t = self.whole()
        path = t.home / "must-haves.md"
        path.write_text(re.sub(r"(?ms)^(## 1\..*?-->\n).*?(?=^## 2)", r"\1\n", path.read_text()))
        page = t.report()
        self.assertEqual(t.unexamined(), 0)
        self.assertIn("| HX (small, reviewed by strong) | 1 of 1 | 21% and 100% | 2 of 2 |", page)
        self.assertIn("1 change had no must-haves", page)

    def test_another_examiner_judges_anew_and_none_leaves_it_out(self):
        self.whole(changes=1)
        self.questions.clear(), self.runs.clear()
        t = self.whole(changes=1, examiner="freehand/judge:high")
        self.assertEqual((len(self.questions), self.runs), (6, []))
        t = self.whole(changes=1, examiner="none")
        self.assertNotIn("Could be merged", t.report())
        self.assertIsNone(self.begun(changes=1, examiner=None).examiner)

    def test_the_plan_counts_what_has_to_be_judged_again_with_a_new_list(self):
        t = self.whole()
        (t.home / "must-haves.md").unlink()
        self.assertEqual(t.unexamined(), 2 + 4)
        self.assertIn("writes 2 lists of must-haves before the runs, and judges 4 results", t.plan())
        self.assertEqual(self.whole().unexamined(), 0)

    def test_a_run_that_is_made_again_is_judged_again(self):
        t = self.whole(changes=1)
        c, = t.chosen()
        (t.at(c, "hx") / "result.json").unlink()
        self.questions.clear()
        self.whole(changes=1)
        self.assertEqual(len(self.judged()), 2)

    def test_the_money(self):
        t = self.whole(changes=1)
        state = place.read(t.home / "state.json")
        self.assertAlmostEqual(state["examination"]["dollars"], 6 * 0.02)
        self.assertAlmostEqual(state["spent"], t.now)
        self.assertGreater(t.now, 0.12)
        self.assertAlmostEqual(place.read(t.at(t.chosen()[0], "small") / "must-haves.json")["dollars"], 0.04)
        self.assertLess(place.read(t.at(t.chosen()[0], "small") / "result.json")["dollars"], 0.03, "it is in no arm's price")
        self.assertIn("The examiner has cost $0.12. That is in no arm's price.", t.report())
        t = self.begun(changes=2, most=0.04)
        t.look(), t.requests()
        with self.assertRaisesRegex(trial.Pause, "the examiner needs more than what is left"):
            t.lists()

    def test_it_stops_between_two_verdicts(self):
        t = self.begun(changes=1)
        t.look(), t.requests(), t.lists()
        self.raw = ['{"points": [{"n": 1, "met": true}, {"n": 2, "met": true}]}'] * 2 + [None]
        with self.assertRaisesRegex(trial.Pause, "does not answer"):
            t.run()
        self.assertEqual(t.unexamined(), 1)
        self.runs.clear()
        self.assertEqual(self.whole(changes=1).unexamined(), 0)
        self.assertEqual(self.runs, [])

    def test_the_plan_says_who_and_what_it_costs(self):
        t = self.begun()
        t.look()
        with mock.patch.object(trial, "price_known", lambda s: True):
            self.assertIn("judge medium examines whether the changes are complete: it writes 2 lists of must-haves before the runs, and judges 4 results without knowing whose they are, for about $0.36", t.plan())
        self.assertIn("The examiner (judge medium)", t.plan(), "its price is not known")
        self.assertIn("only the tests count", self.begun(examiner="none").plan())


class Who(Examining):
    def test_not_the_reviewer_if_there_is_another_one(self):
        opus, astra = setup.OFFERS["claude"].reviewer, setup.OFFERS["chatgpt"].reviewer
        small = setup.OFFERS["chatgpt"].small
        for there, reviewer, wanted in ((("chatgpt", "claude"), opus, astra), (("chatgpt", "claude"), astra, opus), (("claude", "anthropic"), opus, opus), ((), opus, opus), ((), None, None), (("claude",), None, opus)):
            with mock.patch.object(setup, "ready", lambda k: k in there):
                self.assertEqual(usual_examiner(Setup(small, reviewer)), wanted)

    def test_a_named_one_takes_the_sign_in_that_is_there(self):
        s = Setup(setup.OFFERS["chatgpt"].small, setup.OFFERS["claude"].reviewer)
        with mock.patch.object(setup, "ready", lambda k: False):
            self.assertEqual(examiner_of("freehand/gpt-6.2-sol:medium", s), Spec("freehand", "gpt-6.2-sol", "medium", s.small.options))
            self.assertEqual(examiner_of("claude/claude-opus-5-6:high", s), Spec("claude", "claude-opus-5-6", "high"))
            self.assertEqual(examiner_of("freehand/x", Setup(Spec("muse", "m"))), Spec("freehand", "x"))
            with self.assertRaises(SetupError):
                examiner_of("what is this", s)

    def test_it_is_said_if_hx_is_examined_by_its_reviewer(self):
        t = self.begun(Setup(Spec("freehand", "small"), Spec("claude", "judge")), changes=1)
        t.look()
        self.assertIn("This is also the reviewer of HX", t.plan())
        page = t.report()
        self.assertIn("the examiner and the reviewer of HX are the same model (judge medium)", page.partition("## How to read this")[0])
        self.assertIn("are the same model (judge medium)", (t.home / "trial.html").read_text())
        self.assertNotIn("are the same model", self.begun(changes=1).report())

    def test_it_is_said_if_the_examiner_did_the_work(self):
        t = self.begun(Setup(Spec("freehand", "judge", "low"), Spec("claude", "strong")), changes=1)
        t.look()
        self.assertIn("did the work itself in: the small model alone, HX.", t.report())


class Page(unittest.TestCase):
    about = test_trial.Report.about

    def rows(self, small: str, hx: str, dollars=0.1) -> list:
        """+ could be merged, o passes its tests and lacks something, - fails"""
        rows = test_trial.Report.rows(self, small.replace("o", "+"), hx.replace("o", "+"), dollars)
        for r, a, b in zip(rows, small, hx):
            r["must"] = ["One | <i>", "Two"]
            for arm, x in (("small", a), ("hx", b)):
                r["results"][arm]["verdict"] = {"points": r["must"], "verdicts": [{"met": x == "+", "why": "not there", "where": "a.py", "readings": [True, True]}, {"met": True, "why": "", "where": "", "readings": [True, True]}]}
        return rows

    def test_both_measures_stand_in_the_table_and_the_first_one_leads(self):
        about, rows = self.about(examiner="judge"), self.rows("oo+-", "++o-")
        page = proof.markdown(about, rows)
        self.assertIn("| Could be merged | The true share lies between | Tests passed | The true share lies between | Must-haves met |", page)
        self.assertIn("| The small model alone (s) | 1 of 4 | 5% and 70% | 3 of 4 | 30% and 95% | 62% |", page)
        self.assertIn("| HX (s, reviewed by r) | 2 of 4 | 15% and 85% | 3 of 4 | 30% and 95% | 75% |", page)
        self.assertIn("HX did better than the small model alone: 2 could be merged with HX and 1 with the small model alone. 2 could be merged only with HX, 1 only with", page)
        self.assertIn("Tests passed: 3 with HX and 3 with the small model alone.", page)
        self.assertIn("The small model alone: 1 of 2 must-haves missing:\n\n- One \\| &lt;i> (not there)\n", page)
        self.assertIn("HX: could be merged.", page)
        web = proof.html(about, rows)
        self.assertIn("<li>One | &lt;i&gt; (not there)</li>", web)
        self.assertNotIn("<i>", web)

    def test_a_price_that_is_not_known_is_not_nothing(self):
        note = proof.examination(self.about(examiner="judge", examined=None), self.rows("+", "+"))
        self.assertIn("What the examiner has cost is not known.", note[-1])
        self.assertIn("the two readings agreed everywhere", note[1])

    def test_tests_that_fail_are_not_merged_even_if_nothing_is_missing(self):
        row = self.rows("+", "+")[0]
        row["results"]["hx"]["status"] = "failed"
        self.assertFalse(proof.complete(row["results"]["hx"]))
        self.assertEqual(proof.merging(row["results"]["hx"]), "nothing missing, but the tests fail")


class Called(Examining):
    call, hx = test_trial.Line.call, test_trial.Line.hx

    def test_the_whole_way(self):
        code, out, err = self.call("--changes", "1", "--test", test_trial.TEST, "--examiner", JUDGE, "--yes")
        self.assertEqual(code, 0, err)
        self.assertIn("must-haves.md. You can read and change them now", err)
        self.assertIn("| HX (small, reviewed by strong) | 1 of 1 | 21% and 100% | 1 of 1 | 21% and 100% | 100% |", out)
        path = self.project / ".hx/trial/must-haves.md"
        path.write_text(path.read_text().replace("It counts aloud", "It counts loudly"))
        self.questions.clear(), self.runs.clear()
        code, out, err = self.call("--yes")
        self.assertEqual((code, len(self.questions), self.runs), (0, 4, []), err)
        self.assertIn("judges 2 results", err)
        self.assertEqual(self.call("--no-examiner", "--yes")[0], 0)
        self.assertIn("does not know", self.call("--examiner", "what is this")[2])


if __name__ == "__main__":
    unittest.main()
