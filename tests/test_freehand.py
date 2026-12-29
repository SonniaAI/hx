"""FreeHand itself, with a small server in the place of the model."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import unittest

from base import Case
from hx.guard import Guard
from hx.models import FreeHand, Job, Spec, Trouble
from hx.rules import coding


class Model:
    """replies: a text, or {"bash": command}, or an HTTP status"""

    def __init__(self, *replies) -> None:
        self.replies, self.asked = list(replies), []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                outer.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))) | {"key": self.headers.get("Authorization")})
                r = outer.replies.pop(0)
                if isinstance(r, int):
                    self.send_response(r)
                    self.end_headers()
                    self.wfile.write(b'{"error": {"message": "no such model"}}')
                    return
                delta = {"content": r} if isinstance(r, str) else {"tool_calls": [{"index": 0, "id": f"c{len(outer.asked)}", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": r["bash"]})}}]}
                events = [{"choices": [{"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None}]}, {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop" if isinstance(r, str) else "tool_calls"}]},
                          {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 400}}}]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events) + b"data: [DONE]\n\n")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def spec(self, **more) -> Spec:
        return Spec("freehand", "muse-ember-1.1", "high", {"provider": "openai-chat", "api_base": f"http://127.0.0.1:{self.server.server_port}/v1", "api_key_env": "TEST_KEY", **more})


class WithFreeHand(Case):
    def setUp(self):
        super().setUp()
        os.environ["TEST_KEY"] = "secret-123"

    def engine(self, *replies) -> FreeHand:
        self.model = Model(*replies)
        self.addCleanup(self.model.server.shutdown)
        return FreeHand(self.model.spec(), self.project)

    def job(self, **more) -> Job:
        return Job("work", "You are a test.", "Do it.", self.root / "request" / "work", **more)

    def test_a_question_without_tools(self):
        e = self.engine('{"a": 1}')
        got, used = e.ask("Be brief.", "What is it?")
        self.assertEqual(got, '{"a": 1}')
        self.assertEqual((used["in"], used["cached"], used["out"]), (1000, 400, 100))
        self.assertAlmostEqual(used["dollars"], (600 * .07 + 400 * .002 + 100 * .35) / 1e6)
        sent = self.model.asked[0]
        self.assertFalse(sent.get("tools"))
        self.assertEqual(sent["messages"][0]["content"], "Be brief.")
        self.assertEqual(sent["key"], "Bearer secret-123")

    def test_a_model_server_that_is_not_running(self):
        """waiting does not start it, so nobody waits for minutes"""
        e = self.engine()
        self.model.server.shutdown()
        self.model.server.server_close()
        self.assertEqual(e.ask("Be brief.", "What is it?")[0], None)
        self.assertTrue(e.trouble.startswith("fatal: "), e.trouble)
        self.assertIn("nothing is listening at", e.trouble)
        with self.assertRaises(Trouble) as caught:
            e.work(self.job())
        self.assertTrue(caught.exception.final)

    def test_work_with_rules_around_it(self):
        g = Guard(self.project, {"coding.safety": coding()["packs"]["safety"]["program"]}, self.root / "request")
        seen, replies = [], []
        e = self.engine({"bash": "cat a.py; echo key=$TEST_KEY"}, {"bash": "git push --force"}, {"bash": "echo 'x = 2' > a.py"}, "first", "second")
        text, used = e.work(self.job(guard=g, watch=lambda step, c: seen.append(c), on_reply=lambda r: replies.append(r) or ("Go on." if len(replies) == 1 else None)))
        self.assertEqual((text, replies), ("second", ["first", "second"]))
        self.assertEqual(seen[1], "git push --force")
        results = [m["content"] for m in self.model.asked[-1]["messages"] if m["role"] == "tool"]
        self.assertIn("x = 1", results[0])
        self.assertIn("key=\n", results[0], "the commands of a model do not see the key")
        self.assertIn("the command was not run", results[1])
        self.assertIn("Force push", results[1])
        self.assertEqual((self.project / "a.py").read_text(), "x = 2\n")
        self.assertEqual(used["in"], 5000)
        self.assertEqual(self.model.asked[-1]["messages"][-1]["content"], "Go on.")
        self.assertIn("hx engine trace", (self.root / "request" / "work" / "session.txt").read_text())

    def test_a_command_with_a_note_is_not_shown_as_failed(self):
        from freehand.ui import bash_parts
        e = self.engine({"bash": "echo fine"}, {"bash": "echo bad; exit 3"}, {"bash": "true"}, "done")
        e.work(self.job(pause=lambda begins: "a note" if begins else "", left=lambda: 250.0))
        results = [m["content"] for m in self.model.asked[-1]["messages"] if m["role"] == "tool"]
        self.assertEqual([bash_parts(x)[1] for x in results], [True, False, True], results)
        self.assertTrue(bash_parts(results[1])[2].startswith("exit 3"), results[1])
        for x in results:
            self.assertIn("[a note]\n[The time is nearly up. Finish now.]\n[exit ", x)
    def test_commands_find_the_programs_of_your_terminal(self):
        """/etc/profile of Debian and macOS sets PATH anew, and an activated virtual environment would be ignored"""
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "python3").write_text("#!/bin/sh\necho 'mine'\n")
        (tools / "python3").chmod(0o755)
        (self.root / "home" / ".bash_profile").write_text("PATH=/usr/bin:/bin\n")
        os.environ["PATH"] = f"{tools}:{os.environ['PATH']}"
        engine = self.engine({"bash": "python3 --version; echo \"[$HX_PATH][$#]\" 'a\\b'\ncat <<E\nhere $((1+1))\nE\nexit 3"}, "done")
        engine.work(self.job())
        told = str(self.model.asked[1]["messages"][-1]["content"])
        for text in ("mine\n", "[][0] a\\b", "here 2", "exit 3"):
            self.assertIn(text, told)

    def test_a_model_that_is_not_there(self):
        with self.assertRaises(Trouble):
            self.engine(404).work(self.job())
        self.assertIsNone(self.engine(404).ask("a", "b")[0])

    def test_harder(self):
        e = self.engine("first", "second")
        first = []
        e.work(self.job(on_reply=lambda r: first.append(r) or (e.harder(), "Again.")[1] if not first else None))
        self.assertEqual([a.get("reasoning_effort") for a in self.model.asked], ["high", "max"])

    def test_stopping_and_the_end_of_the_time(self):
        e = self.engine({"bash": "sleep 60"}, "never")
        with self.assertRaises(Trouble) as c:
            e.work(self.job(left=lambda: 2.0))
        self.assertIn("at the time limit", str(c.exception))


if __name__ == "__main__":
    unittest.main()
