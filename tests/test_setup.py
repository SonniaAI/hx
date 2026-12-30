import json
import os
from pathlib import Path
import unittest
from unittest import mock

from base import Case
from hx import place, setup
from hx.models import Spec
from hx.setup import EFFORTS, LEVELS, MINIMUM, OFFERS, RECOMMENDED, Setup, SetupError, as_reviewer, assignment, effort_for_knowledge, kind_of, level, options, spec_of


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

    def test_how_strong_a_reviewer_is(self):
        for words, wanted in (("gpt-6.2-sol:low", "weak"), ("gpt-6.2-sol", "enough"), ("gpt-6.2-sol:medium", "enough"), ("gpt-6.2-sol:max", "recommended"), ("gpt-6.3-astra:low", "weak"), ("gpt-6.3-astra:medium", "recommended"),
                              ("openai/gpt-6.3-astra:medium", "recommended"), ("claude/claude-opus-5-6:low", "recommended"), ("claude/claude-opus-5-6-20261120:low", "recommended"), ("claude/claude-sonnet-5-6:medium", "enough"),
                              ("gpt-6.1-terra:max", "weak"), ("muse/muse-ember-1.1:max", "weak"), ("my-model", None), ("gpt-6.3-astra:persistent", None)):
            self.assertEqual(level(spec_of(words, "reviewer")), wanted, words)
        for key in options("reviewer"):
            self.assertEqual(level(OFFERS[key].reviewer), "recommended", f"{key}: the menu says so of every model in it")
        self.assertEqual((level(Spec("builtin", "gpt-6.2-sol", "medium")), level(Spec("builtin", "gpt-6.3-astra", "medium"))), ("enough", "recommended"), "the two models that name the levels")
        for name, (least, good) in LEVELS.items():
            self.assertTrue({least, good} <= {"", *EFFORTS} and (not good or least and EFFORTS.index(least) <= EFFORTS.index(good)), name)
            self.assertNotEqual(level(Spec("builtin", name, effort_for_knowledge(Spec("builtin", name)) or "max")), "enough" if not least else "weak", name)

    def test_a_reviewer_below_the_minimum(self):
        for words, way in (("gpt-6.2-sol:low", "builtin/gpt-6.2-sol:medium"), ("claude/claude-sonnet-5-6:low", "claude/claude-sonnet-5-6:medium"), ("muse/muse-ember-1.1:max", "`none` works without a reviewer")):
            with self.assertRaises(SetupError, msg=words) as c:
                as_reviewer(spec_of(words, "reviewer"))
            for part in (MINIMUM, RECOMMENDED, way):
                self.assertIn(part, str(c.exception))
        self.assertEqual(as_reviewer(spec_of("claude", "reviewer")), "")
        self.assertIn("meets the minimum", as_reviewer(spec_of("gpt-6.2-sol:medium", "reviewer")))
        self.assertIn("does not know how strong my-model is", as_reviewer(spec_of("my-model", "reviewer")))
        self.assertIn(f"below the minimum, {MINIMUM}", assignment(Setup(spec_of("chatgpt", "small"), spec_of("gpt-6.2-sol:low", "reviewer"))), "a setup of an earlier version")
        self.assertNotIn("below", assignment(Setup(spec_of("chatgpt", "small"), spec_of("claude", "reviewer"))))

    def test_the_guide_names_the_same_levels(self):
        guide = (Path(__file__).resolve().parent.parent / "docs" / "models.md").read_text()
        table = guide.partition("| Reviewer | Meets the minimum from | Recommended from |")[2].partition("\n\n")[0]
        rows = [[x.strip() for x in line.strip("|").split("|")] for line in table.strip().splitlines()[1:]]
        self.assertEqual({name.lower().replace(" ", "-").replace(".", "-"): (least, good) for name, least, good in rows}, {k: v for k, v in LEVELS.items() if v[0]})
        self.assertIn(f"**Minimum:** {MINIMUM}", guide)
        self.assertIn(f"**Recommended:** {RECOMMENDED} or stronger", guide)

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
