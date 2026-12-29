"""what a change has replaced in one place and forgotten elsewhere"""
import json
import unittest
from unittest import mock

from base import Case, Fake, bash, git
from hx import remarks, twins
from hx.marks import Marks, NoMark
from test_agent import QUESTION, SAFETY, remark
from hx.session import Session, report, unreviewed

EDIT = '{"wants": "change", "may_change_files": "yes", "names_a_result": "no", "one_action": "no", "one_look": "yes", "spelled_out": "%s", "asks": 0}'


class Search(Case):
    def diff(self, files, act):
        for name, text in files.items():
            (self.project / name).write_text(text)
        m = Marks(self.project, self.root / "home")
        before = m.take()
        act()
        after = m.take()
        return m, after, m.diff(before, after, "-U0")

    def found(self, files, act):
        return {(t["kind"], t["text"]): [(f, n) for f, n, _ in t["places"]] for t in twins.left(*self.diff(files, act))}

    def test_the_same_wrong_words_in_another_message(self):
        found = self.found({"b.go": 'x = "SMTPUTF8 is unsupported, can not convert sender address"\n', "c.go": "\n// can not convert it\ny := 1\n"},
                           lambda: (self.project / "b.go").write_text('x = "SMTPUTF8 is unsupported, cannot convert sender address"\n'))
        self.assertEqual(found, {("phrase", "can not"): [("c.go", 2)]})

    def test_the_old_name_and_the_same_line(self):
        found = self.found({"b.py": "def old_name():\n    raise ValueError(1)\n", "c.py": "from b import old_name\n\ndef other():\n    raise ValueError(1)\n"},
                           lambda: (self.project / "b.py").write_text("def new_name():\n    raise TypeError(1)\n"))
        self.assertEqual(found, {("name", "old_name"): [("c.py", 1)], ("line", "raise ValueError(1)"): [("c.py", 4)], ("name", "ValueError"): [("c.py", 4)]})

    def test_what_is_common_or_moved_or_new_says_nothing(self):
        many = "".join(f"return value_{i} or nothing\n" for i in range(30))
        self.assertEqual(self.found({"b.py": "return nothing\nx = 1\n", "c.py": many}, lambda: (self.project / "b.py").write_text("return everything\nx = 1\n")), {})
        self.assertEqual(self.found({"b.py": "alpha_beta = 1\ngamma = 2\n"}, lambda: (self.project / "b.py").write_text("gamma = 2\nalpha_beta = 1\n")), {})
        self.assertEqual(self.found({"b.py": "limit = 255\n"}, lambda: (self.project / "b.py").write_text("limit = 100\n")), {})

    def test_strange_files(self):
        found = self.found({"a:b 1.py": "one_name = 2\n", "b.py": "one_name = 1\n"}, lambda: (self.project / "b.py").write_text("two_names = 1\n"))
        self.assertEqual(found[("name", "one_name")], [("a:b 1.py", 1)])
        self.assertEqual(twins.replaced(""), [])

    def test_it_confirms_a_remark_about_another_place(self):
        found = [{"kind": "name", "text": "old_name", "places": [("lib/c.py", 1, "from b import old_name")]}]
        said = [remark("the same in other", 2, "elsewhere") | {"where": "lib/c.py, other"}, remark("the same in d.py", 2, "elsewhere")]
        self.assertEqual(remarks.sort(said, "", found=found, lines=60), said[:1])
        self.assertEqual(remarks.sort(said, "", found=found, lines=6), [], "in a small change the user decides")
        self.assertEqual(remarks.sort(said, "", lines=60), [])


class SmallEdit(Case):
    def ask(self, form, act, reviewer=True):
        self.reviewer = Fake(self.project, [json.dumps({"points": [remark("say it in the docs", 4)]})], name="strong")
        self.small = Fake(self.project, [form], act)
        self.session = Session(self.project, self.small, self.reviewer if reviewer else None, packs=SAFETY)
        return self.session.ask("Make x 2")

    def test_it_is_not_reviewed(self):
        two = lambda job: bash(job, "echo 'x = 2' > a.py") or "It is two."
        p, done = self.ask(EDIT % "yes", [two, "It is two, and the docs say so."])
        self.assertEqual([s["step"] for s in done.steps], ["classify", "work"])
        self.assertTrue(unreviewed(p, done, self.reviewer))
        self.assertIn(["lines.changed", 2], p.state()["facts"])
        p, done = self.session.review()
        self.assertEqual([s["step"] for s in done.steps], ["classify", "work", "review", "complete"])
        self.assertIn("say it in the docs", self.small.said[-1])
        self.assertEqual((done.text, p["status"], p["answer"]), ("It is two, and the docs say so.",) * 1 + ("done", "It is two, and the docs say so."))
        self.assertFalse(unreviewed(p, done, self.reviewer))
        self.assertIsNone(self.session.review(), "it has been read already")

    def test_what_is_reviewed_all_the_same(self):
        two = lambda job: bash(job, "echo 'x = 2' > a.py") or "It is two."
        for form, act, why in ((EDIT % "no", two, "the behaviour has to be worked out"), (EDIT % "yes", lambda job: bash(job, "seq 30 > a.py") or "Done.", "many lines"),
                               (EDIT % "yes", lambda job: bash(job, "echo 'y_long_name = 2' > b.py; echo 'x = 2' > a.py") or "b.py is new", "")):
            git(self.project, "checkout", "-q", "a.py")
            _, done = self.ask(form, [act, "Completed."])
            self.assertEqual("review" in [s["step"] for s in done.steps], bool(why), why)

    def renamed(self, form, *replies):
        git(self.project, "checkout", "-q", "a.py")
        (self.project / "b.py").write_text("from a import some_name\n")
        (self.project / "a.py").write_text("some_name = 1\n")

        def act(job):
            bash(job, "echo 'other_name = 1' > a.py")
            yield from replies
        return self.ask(form, [act, "Completed."])

    def test_the_model_decides_about_the_places_that_it_has_not_changed(self):
        _, done = self.renamed(EDIT % "yes", "Renamed.", "Renamed. b.py still imports the old name.")
        self.assertIn("- b.py:1  `some_name`", self.small.said[1])
        self.assertEqual(([s["step"] for s in done.steps], done.text), (["classify", "work"], "Renamed. b.py still imports the old name."))
        self.renamed(EDIT % "yes", "Renamed; b.py still uses the old name.")
        self.assertEqual(len(self.small.said), 1, "it has said so by itself")
        self.renamed(EDIT % "no", "Renamed.")
        self.assertNotIn("some_name`", str(self.small.said[1:]), "a request that leaves the edit open is reviewed, and the reviewer looks for such places")
        with mock.patch.object(twins, "left", side_effect=NoMark("too slow")):
            _, done = self.renamed(EDIT % "yes", "Renamed.")
        self.assertEqual(done.text, "Renamed.")

    def test_what_goes_beyond_the_request_is_said_and_not_done(self):
        beyond, asked = remark("the serve command ends with 1 too", 4, "elsewhere") | {"source": "beyond"}, remark("negative numbers", 3)
        for lines, kept, noticed in ((2, 1, 1), (60, 2, 0)):
            git(self.project, "checkout", "-q", "a.py")
            small = Fake(self.project, [EDIT % "no"], [lambda job, n=lines: bash(job, f"seq {n - 1} > a.py") or "Done.", "Completed."])
            p, done = Session(self.project, small, Fake(self.project, [json.dumps({"points": [beyond, asked]})], name="strong"), packs=SAFETY).ask("Make it so")
            review = next(s for s in done.steps if s["step"] == "review")
            self.assertEqual((len(review["kept"]), len(done.noticed)), (kept, noticed), lines)
            self.assertEqual("serve command" in small.said[-1], not noticed)
            self.assertEqual(any("left alone" in x and "serve command" in x for x in report(p, done)), bool(noticed))
        self.assertIn("serve command", p.everything() + str(done.steps))

    def test_a_kind_that_was_given_needs_the_form_only_before_a_review(self):
        two = lambda job: bash(job, "echo 'x = 2' > a.py") or "It is two."
        small = Fake(self.project, [EDIT % "yes"], [two])
        _, done = Session(self.project, small, Fake(self.project, name="strong"), packs=SAFETY).ask("Make x 2", "change")
        self.assertEqual([s["step"] for s in done.steps], ["work", "classify"])
        git(self.project, "checkout", "-q", "a.py")
        small = Fake(self.project, [], [two])
        _, done = Session(self.project, small, None, packs=SAFETY).ask("Make x 2", "change")
        self.assertEqual([s["step"] for s in done.steps], ["work"], "without a reviewer nobody asks")


if __name__ == "__main__":
    unittest.main()
