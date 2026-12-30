import unittest

from hx.example import says


def lock(kind, name, *when, on="command"):
    return {"rule": name, "kind": kind, "on": [on], "say": "No.", "when": list(when)}


class Examples(unittest.TestCase):
    def test_what_rules_say_to_a_command_or_a_file(self):
        program = {"language": 1, "pack": "t", "things": [], "strata": [], "locks": [
            lock("swap", "pnpm", ["is", "command.runs", ["npm"]]), lock("ask", "push", ["is", "command.runs", ["git push -u origin main"]]), lock("lock", "format", ["not", "run", ["make format"]], ["is", "command.runs", ["git commit"]]),
            lock("lock", "gen", ["is", "file.path", ["?f", "?p"]], ["like", "?p", "gen/*"], ["not", "file.new", ["?f"]], on="edit"), lock("remind", "doc", ["is", "file.deleted", ["?f"]], on="edit"),
        ]}
        for example, spoken in (("npm ci && ls", ["pnpm"]), ("git push origin main -u", ["push"]), ("git push", []), ("git commit -m a", ["format"]), ("make format && git commit -m a", []), ("change gen/a.py", ["gen"]), ("create gen/a.py", []), ("delete gen/a.py", ["gen", "doc"]), ("change src/a.py", [])):
            self.assertEqual(sorted(x["rule"] for x in says(program, example)), sorted(spoken), example)


if __name__ == "__main__":
    unittest.main()
