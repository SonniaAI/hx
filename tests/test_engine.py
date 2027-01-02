"""The rule engine finds facts by an index: the answers and their reasons stay the same, with far fewer comparisons."""

import json
import random
import unittest
from pathlib import Path
from unittest import mock

from hx import engine


class Slow(engine.Facts):
    """without the index: every row is looked at"""

    def rows(self, name, args, env):
        return sorted(self.get(name, ()), key=str)


def outcome(program, given, action=""):
    a = engine.apply(program, given, action)
    return {k: v for k, v in a.facts.items() if v}, a.why, [(f.rule, f.kind, f.say, f.because) for f in a.fired]


class Index(unittest.TestCase):
    def test_same_answers_and_reasons_on_the_built_in_rules(self):
        packs = json.loads((Path(engine.__file__).parent / "packs" / "coding.json").read_text(encoding="utf-8"))["packs"]
        random.seed(7)
        for name, pack in packs.items():
            program = pack["program"]
            used, values = {}, ["a.py", "b.py", "change", "true", 0, 1, 2, 5, 30]

            def look(steps):
                for s in steps:
                    if s[0] in ("is", "not"):
                        used.setdefault(s[1], len(s[2]))
                        values.extend(x[1] if isinstance(x, list) else x for x in s[2] if not (isinstance(x, str) and (x[:1] == "?" or x == "_")))
                    elif s[0] == "none":
                        look(s[1])
                    elif s[0] == "agg":
                        for body in s[5]:
                            look(body)
            for r in [r for group in program["strata"] for r in group] + program["locks"]:
                look(r["when"])
            for _ in range(12):
                given = [(n, *(random.choice(values) for _ in range(size))) for n, size in used.items() for _ in range(random.randrange(5))]
                action = random.choice([a for r in program["locks"] for a in r["on"]] or [""])
                fast = outcome(program, given, action)
                with mock.patch.object(engine, "Facts", Slow):
                    self.assertEqual(fast, outcome(program, given, action), name)

    def test_a_join_over_many_facts_looks_at_few_rows(self):
        program = {"language": 1, "things": [], "locks": [], "strata": [[{"rule": "grandparent", "then": ["old", ["?a", "?c"]], "when": [["is", "parent", ["?a", "?b"]], ["is", "parent", ["?b", "?c"]]]}]]}
        given = [("parent", f"p{n}", f"p{n + 1}") for n in range(400)]
        calls = mock.Mock(side_effect=engine.match)
        with mock.patch.object(engine, "match", calls):
            answer = engine.apply(program, given)
        self.assertEqual(len(answer.facts["old"]), 399)
        self.assertLess(calls.call_count, 4000)  # 320,000 without the index


if __name__ == "__main__":
    unittest.main()
