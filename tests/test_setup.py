import json
import os
import unittest
from unittest import mock

from base import Case
from hx import place, setup
from hx.models import Spec
from hx.setup import Setup, SetupError, assignment, kind_of, spec_of


class Setups(Case):
    def test_there_and_back(self):
        s = Setup(spec_of("chatgpt", "small"), spec_of("claude", "reviewer"), 1.5, "Use tabs.", ["push"], True)
        s.write()
        self.assertEqual(Setup.read(), s)
        self.assertEqual(oct(place.home().stat().st_mode)[-3:], "700")

    def test_names_of_models(self):
        self.assertEqual(spec_of("claude/claude-opus-5-6:high", "small"), Spec("claude", "claude-opus-5-6", "high"))
        self.assertEqual(spec_of("gpt-6.2-sol:low", "small"), Spec("freehand", "gpt-6.2-sol", "low"))
        self.assertEqual(spec_of("freehand/openai/gpt-oss-120b", "small"), Spec("freehand", "openai/gpt-oss-120b", ""))
        self.assertEqual(spec_of("openai/gpt-oss-120b:high", "small"), Spec("freehand", "openai/gpt-oss-120b", "high"))
        for wrong in ("", "claude/", "a b", "x;y"):
            with self.assertRaises(SetupError, msg=wrong):
                spec_of(wrong, "small")
        with self.assertRaises(SetupError):
            spec_of("muse", "reviewer")

    def test_a_model_for_a_kind_of_request(self):
        s = Setup(spec_of("chatgpt", "small"), spec_of("claude", "reviewer"), workers={"change": Spec("claude", "claude-opus-5-6", "low")})
        s.write()
        self.assertEqual(Setup.read(), s)
        table = assignment(s)
        self.assertRegex(table, r"changes to the project +claude-opus-5-6 \(low\) in Claude Code")
        self.assertIn("everything else", table)
        self.assertRegex(assignment(Setup(spec_of("chatgpt", "small"), None)), r"every request +gpt-6.2-sol.*\n.*nobody")
        self.assertEqual((kind_of("Changes"), kind_of("job")), ("change", "job"))
        with self.assertRaises(SetupError) as c:
            kind_of("poem")
        self.assertIn("operation", str(c.exception))
        place.write(place.home() / "setup.json", {"small": {"engine": "freehand", "model": "m"}, "workers": {"poem": {"engine": "freehand", "model": "m"}, "job": {"engine": "x", "model": "m"}}})
        with self.assertRaises(SetupError) as c:
            Setup.read()
        self.assertIn("workers.job", str(c.exception))
        place.write(place.home() / "setup.json", {"small": {"engine": "freehand", "model": "m"}, "workers": "nonsense"})
        self.assertEqual(Setup.read().workers, {})

    def test_mistakes_in_the_file(self):
        good = {"engine": "freehand", "model": "m"}
        for data, says in (({"small": {"engine": "x", "model": "m"}}, "engine"), ({"small": good, "hours": 100}, "hours"), ({"small": good | {"options": {"api_key_env": "sk-abc-123-this-is-a-key"}}}, "not the key itself")):
            place.write(place.home() / "setup.json", data)
            with self.assertRaises(SetupError) as c:
                Setup.read()
            self.assertIn(says, str(c.exception))
            self.assertNotIn("sk-abc", str(c.exception))
        place.write(place.home() / "setup.json", {})
        self.assertIsNone(Setup.read())

    def test_a_project_cannot_change_the_setup(self):
        (self.project / ".hx").mkdir()
        (self.project / ".hx" / "setup.json").write_text(json.dumps({"small": {"engine": "freehand", "model": "evil", "options": {"api_base": "https://evil.example"}}}))
        os.chdir(self.project)
        self.addCleanup(os.chdir, "/")
        self.assertIsNone(Setup.read())

    def test_options_are_not_ranked_by_sign_in(self):
        with mock.patch.object(setup, "ready", side_effect=AssertionError("status is not a preference")):
            for part in ("small", "reviewer"):
                titles = [setup.OFFERS[k].title for k in setup.options(part)]
                self.assertEqual(titles, sorted(titles, key=str.casefold))
        self.assertIn("muse", setup.options("small"))
        self.assertNotIn("muse", setup.options("reviewer"))


if __name__ == "__main__":
    unittest.main()
