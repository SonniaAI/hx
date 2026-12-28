import json
import os
import unittest
from unittest import mock

from base import Case
from hx import place, setup
from hx.models import Spec
from hx.setup import Setup, SetupError, spec_of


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

    def test_what_is_there_is_suggested(self):
        for there, wanted in ((("chatgpt", "claude"), ("chatgpt", "claude")), (("muse", "chatgpt"), ("chatgpt", "chatgpt")), (("antigravity",), ("antigravity", "antigravity")), ((), ("", ""))):
            with mock.patch.object(setup, "ready", lambda k: k in there):
                self.assertEqual(setup.suggestion(), wanted)


if __name__ == "__main__":
    unittest.main()
