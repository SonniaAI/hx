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


def network(n, link):
    """the load of a panel is its own load plus the loads of the panels behind it"""
    behind = ["is", "panel.panels", ["?p", "?q"]]
    program = {"language": 3, "things": [], "locks": [], "strata": [
        [{"rule": "load", "then": ["panel.load", ["?p", ["+", "?own", "?rest"]]], "when": [["is", "panel.own", ["?p", "?own"]], ["agg", "?rest", "sum", "?v", ["?q"], [[behind, ["is", "panel.load", ["?q", "?v"]]]]]],
          "along": ["?p", ["panel.load"], [["panel.load", "?q", [behind]]]]}],
        [{"rule": "over", "then": ["panel.over", ["?p"]], "when": [["is", "panel.load", ["?p", "?v"]], ["cmp", ">", "?v", 3]]}]]}
    return program, [("panel.own", i, 1) for i in range(n)] + [("panel.panels", *x) for x in link]


class Networks(unittest.TestCase):
    def test_from_the_ends(self):
        """each panel waits for those behind it, in whatever order the facts come"""
        program, given = network(5, [(0, 1), (0, 2), (2, 3), (3, 4)])
        for seed in range(20):
            random.Random(seed).shuffle(given)
            answer = engine.apply(program, given)
            self.assertEqual(answer.facts["panel.load"], {(0, 5), (1, 1), (2, 3), (3, 2), (4, 1)})
            self.assertEqual((answer.facts["panel.over"], answer.reason(("panel.over", 0))), ({(0,)}, ["over", "load"]))

    def test_a_long_chain(self):
        program, given = network(3000, [(i, i + 1) for i in range(2999)])
        self.assertIn((0, 3000), engine.apply(program, given).facts["panel.load"])

    def test_a_circle_is_named(self):
        for ring in ([(1, 1)], [(1, 2), (2, 1)], [(1, 2), (2, 3), (3, 4), (4, 1)]):
            program, given = network(6, [(0, 1), *ring])
            with self.assertRaises(engine.Circle) as e:
                engine.apply(program, given)
            self.assertEqual({k for _, k in e.exception.way}, {x for r in ring for x in r})
            self.assertIn(" -> ".join(map(str, [1, *[b for _, b in ring]])), str(e.exception))

    def test_rows_that_come_later_are_found(self):
        """a fact that is put in while others are remembered stands where it would have stood"""
        rng = random.Random(3)
        for _ in range(200):
            rows = [(rng.randrange(4), rng.randrange(6)) for _ in range(12)]
            one, two = engine.Facts(), engine.Facts()
            for i, r in enumerate(rows):
                one.put("f", r)
                one.rows("f", ["?a", "?b"], {})
                one.rows("f", [r[0], "?b"], {})
                two.setdefault("f", set()).add(r)
            for args in (["?a", "?b"], *([k, "?b"] for k in range(4)), ["?a", 3]):
                self.assertEqual(one.rows("f", args, {}), two.rows("f", args, {}))


if __name__ == "__main__":
    unittest.main()
