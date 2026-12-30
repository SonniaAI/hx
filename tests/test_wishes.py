"""Standing preferences: the filter by words, the rule out of them, the offer. The server is a stand-in that knows two sentences."""
import contextlib
import io
import json
import os
import threading
import time
from unittest import mock
import unittest

from base import Case, Fake
from hx import cli, place, terminal, traces, wishes
from test_account import Accounts
from test_terminal import Interface

RULE = "## Linter\n`npm run lint` must pass before finishing."
OK = {"ok": True, "findings": [], "marks": [[0, 9, "head"]], "rules": [{"name": "Linter", "kind": "lock", "text": "`npm run lint` must pass before finishing", "reads": "The work does not end before npm run lint has passed.", "example": ["finish"]}]}
WRONG = {"ok": False, "findings": [{"kind": "mistake", "line": 2, "text": "This is not a sentence of the grammar.", "hint": "Try: must pass before finishing."}], "rules": []}
CHECK, GET, PUT = ("POST", "/v1/rules/check"), ("GET", "/v1/rules"), ("PUT", "/v1/rules")


class Filter(unittest.TestCase):
    def test_a_general_rule_does_not_slip_under_a_project(self):
        old = "# Mine\n\n## A\nNever push.\n\n# From AGENTS.md of acme/shop\nThese rules hold only in the project `acme/shop`.\n\n## B\nNever run `npm`.\n"
        self.assertEqual(wishes.joined(old, "## C\nNever run `x`.\n"), old.replace("\n\n# From", "\n\n## C\nNever run `x`.\n\n# From"))
        new = "# From CLAUDE.md of acme/web\nThese rules hold only in the project `acme/web`.\n\n## D\nNever run `y`."
        self.assertEqual(wishes.joined(old, new), old + "\n" + new + "\n")
        self.assertEqual(wishes.joined("", "Never push."), "Never push.\n")
        self.assertEqual(wishes.joined("These rules hold only in the project `a`.\nNever push.", "Never run `x`."), "Never run `x`.\n\nThese rules hold only in the project `a`.\nNever push.\n")

    def test_what_sounds_like_a_preference(self):
        for text in ("Fix the import. Always run the linter before you finish.", "never touch generated files", "From now on use pnpm", "in future, ask me first", "Don't ever push", "don’t ever push", "Run the tests every time", "stop using npm here"):
            self.assertTrue(wishes.maybe(text), text)

    def test_what_does_not(self):
        for text in ("Fix the import in a.py", "Why does the build fail?", "Add a page for the nevertheless flag", "```\nalways: true\n```\nWhat is this?", "> never do this\nIs that comment right?"):
            self.assertFalse(wishes.maybe(text), text)

    def test_only_the_sentence_that_says_it(self):
        self.assertEqual(wishes.signs("Fix the import. Never touch dist/. Thanks!"), "Never touch dist/.")


class Rules(Accounts):
    def setUp(self):
        super().setUp()
        for name in ("CI", "DO_NOT_TRACK", "HX_SHARE"):
            os.environ.pop(name, None)
        traces.accept()

    def find(self, answers, text="Always run the linter before you finish"):
        self.model = Fake(self.project, answers)
        return wishes.find(text, lambda: self.model, self.project)

    def test_a_preference_becomes_a_checked_rule(self):
        s = self.server({CHECK: [OK]})
        o = self.find([RULE])
        self.assertEqual((o.rule, o.why), (RULE, ""))
        self.assertIn("## The parts of a sentence", self.model.asked[0][0])
        self.assertEqual(json.loads(s.asked[0][2]), {"text": RULE})

    def test_none_costs_one_call_and_nothing_else(self):
        s = self.server({CHECK: [OK]})
        for said in ("none", "None.", "`none`", ""):
            self.assertIsNone(self.find([said]))
        self.assertIsNone(self.find([RULE], "Fix the import"))
        self.assertEqual((self.model.asked, s.asked), ([], []))

    def test_a_preference_that_no_rule_can_express_is_a_note(self):
        s = self.server({CHECK: [OK]})
        o = self.find(["note: Always use type hints."])
        self.assertEqual((o.rule, o.said, o.why, s.asked), ("", "Always use type hints.", "no rule", []))

    def test_preferences_in_other_languages_are_noticed(self):
        for text in ("Ab jetzt bitte nur noch pnpm verwenden.", "Utilise toujours uv.", "A partir de ahora usa pnpm."):
            self.assertTrue(wishes.maybe(text), text)

    def test_one_repair_and_not_two(self):
        self.server({CHECK: [WRONG, OK]})
        self.assertEqual(self.find(["Linter always.", RULE]).rule, RULE)
        self.assertIn("This is not a sentence of the grammar.", self.model.asked[1][1])
        self.server({CHECK: [WRONG]})
        o = self.find(["Linter always.", "Still wrong.", "never asked for"])
        self.assertEqual((o.rule, o.why, len(self.model.asked)), ("", "no rule", 2))

    def test_no_text_leaves_the_machine_when_sharing_is_off(self):
        s = self.server({CHECK: [OK]})
        traces.switch(False)
        self.assertEqual(self.find([RULE]).why, "not checked")
        self.assertEqual(s.asked, [])

    def test_a_rule_that_is_there_is_not_offered_again(self):
        self.server({CHECK: [OK]})
        place.write(place.home() / "rules.json", {"packs": [{"name": "yours", "text": RULE + "\n"}], "plan": "pro"})
        self.assertIsNone(self.find([RULE]))

    def hx(self, *words, answers=()):
        from hx.setup import Setup
        Setup(terminal.Spec("builtin", "m")).write()
        self.model = Fake(self.project, answers)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "engine", lambda *_: self.model), mock.patch.object(cli, "someone_there", lambda: False), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["rules", *words])
        return code, out.getvalue() + err.getvalue()

    def saved(self, s):
        return [json.loads(body)["text"] for method, _, body, _ in s.asked if method == "PUT"]

    def test_push_saves_only_what_has_passed(self):
        self.signed_in()
        file = self.root / "my.rules"
        file.write_text("Linter always.\n")
        s = self.server({CHECK: [WRONG], GET: [{"packs": []}], PUT: [{}]})
        code, said = self.hx("push", str(file), answers=["Still wrong."])
        self.assertEqual((code, self.saved(s)), (1, []))
        self.assertIn("nothing was saved", said)
        s = self.server({CHECK: [WRONG, OK], GET: [{"packs": []}], PUT: [{}]})
        code, said = self.hx("push", str(file), answers=[RULE])
        self.assertEqual((code, self.saved(s)), (1, []), "a correction is not saved without a yes")
        self.assertIn("+`npm run lint` must pass", said)
        s = self.server({CHECK: [WRONG, OK], GET: [{"packs": []}], PUT: [{}]})
        self.assertEqual(self.hx("push", str(file), "--yes", answers=[RULE])[0], 0)
        self.assertEqual(self.saved(s), [RULE + "\n"])

    def test_add(self):
        self.signed_in()
        s = self.server({CHECK: [WRONG, OK, OK], GET: [{"packs": [{"name": "yours", "text": "Never push.\n"}]}], PUT: [{}]})
        self.assertEqual(self.hx("add", "the linter has to be run", answers=[RULE])[0], 0)
        self.assertEqual(self.saved(s), [f"Never push.\n\n{RULE}\n"])
        self.server({CHECK: [WRONG]})
        code, said = self.hx("add", "write nice code", answers=["CANNOT: quality is not visible to a rule."])
        self.assertEqual(code, 1)
        self.assertIn("quality is not visible", said)


class Offers(Interface):
    signed_in, server = Accounts.signed_in, Accounts.server

    def setUp(self):
        super().setUp()
        self.open(lambda _: "unused")
        self.web = self.server({CHECK: [OK], GET: [{"packs": [], "plan": "pro"}], PUT: [{}]})

    def pro(self):
        self.signed_in()
        place.write(place.home() / "rules.json", {"packs": [], "plan": "pro"})

    def offered(self, answer=None):
        t = threading.Thread(target=self.app.offer, args=(wishes.Offer("Always lint.", RULE, OK),), daemon=True)
        t.start()
        if answer:
            for _ in range(100):
                if waiting := self.app.questions.snapshot():
                    break
                time.sleep(0.05)
            self.assertEqual(waiting[0]["questions"][0]["options"], ["Keep as a rule", "Edit", "Not now"])
            self.app.questions.answer(waiting[0]["id"], [answer])
            t.join(10)
        return t

    def notes(self):
        return self.app.talk.notes()

    def screen(self):
        return " ".join(self.app.c.file.getvalue().split())

    def test_keep(self):
        self.pro()
        self.offered("Keep as a rule")
        self.assertEqual([json.loads(b)["text"] for m, _, b, _ in self.web.asked if m == "PUT"], [RULE + "\n"])
        self.assertIn("The work does not end before npm run lint has passed.", self.screen())
        self.assertEqual(self.notes(), "")

    def test_edit_and_not_now(self):
        self.pro()
        self.offered("Not now")
        self.offered("Edit")
        self.assertEqual(self.app.prefill, f"/rules add {RULE}")
        self.assertFalse([1 for m, *_ in self.web.asked if m == "PUT"])

    def test_without_pro_it_is_a_note(self):
        self.offered().join(10)
        self.assertEqual(self.notes(), "- `npm run lint` must pass before finishing.")
        self.assertIn("On the Pro plan HX compiles this into a rule", self.screen())
        self.assertEqual(self.app.questions.snapshot(), [])

    def test_a_new_request_takes_the_offer_away(self):
        self.pro()
        t = self.offered()
        for _ in range(100):
            if self.app.questions.snapshot():
                break
            time.sleep(0.05)
        self.app.busy = True
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertEqual(self.app.questions.snapshot(), [], "or the question of a rule would not be asked")
        self.assertTrue(self.app.asking_lock.acquire(timeout=1))
        self.app.asking_lock.release()
        self.app.busy = False

    def test_the_offer_waits_for_the_answer(self):
        seen = []
        self.app.busy = True
        with mock.patch.object(wishes, "find", return_value=wishes.Offer("Always lint.", RULE, OK)), mock.patch.object(self.app, "offer", lambda o: seen.append(self.app.busy)):
            self.app.listen("Always lint.")
            time.sleep(0.4)
            self.assertEqual(seen, [])
            self.app.busy = False
            for _ in range(50):
                if seen:
                    break
                time.sleep(0.05)
        self.assertEqual(seen, [False])


for name in [n for n in dir(Interface) if n.startswith("test_")]:  # they run in their own file
    setattr(Offers, name, None)
for name in [n for n in dir(Accounts) if n.startswith("test_")]:
    setattr(Rules, name, None)
del Accounts, Interface, Case


if __name__ == "__main__":
    unittest.main()
