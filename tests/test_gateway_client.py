"""The gateway as an agent meets it: a program that speaks MCP, with a shop behind it. shop_rules.json holds the rules as the server hands them out."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from base import Case
from hx import cli, connect, gateway, gateway_cli, place
from hx.arguments import Unfit, addresses, compared_with_addresses, facts, folded
from hx.waiting import Waiting
from shop_server import tools as shop_tools
from test_account import Server

HERE = Path(__file__).resolve().parent
PACKS = json.loads((HERE / "shop_rules.json").read_text(encoding="utf-8"))


class Agent:
    """the program of an agent. answer: what it says to a question for the user"""

    def __init__(self, test, env, answer=None, capabilities=None):
        self.p = subprocess.Popen([sys.executable, "-m", "hx", "gateway", "serve"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.boxes, self.heard, self.asked, self.answer, self.n, self.errors = {}, queue.Queue(), [], answer, 0, []
        test.addCleanup(self.close)
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=lambda: self.errors.extend(self.p.stderr), daemon=True).start()
        offers = capabilities if capabilities is not None else {"elicitation": {}} if answer is not None else {}
        self.hello = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": offers, "clientInfo": {"name": "test", "version": "1"}})["result"]
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read(self):
        for line in self.p.stdout:
            m = json.loads(line)
            if m.get("method") == "elicitation/create":
                self.asked.append(m["params"])
                if self.answer != "nothing":
                    self.send({"jsonrpc": "2.0", "id": m["id"], "result": self.answer})
            elif "method" in m:
                self.heard.put(m)
            elif m["id"] in self.boxes:
                self.boxes[m["id"]].put(m)

    def send(self, m):
        self.p.stdin.write(json.dumps(m) + "\n")
        self.p.stdin.flush()

    def begin(self, method, params):
        self.n += 1
        self.boxes[self.n] = queue.Queue()
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        return self.n

    def request(self, method, params):
        return self.boxes[self.begin(method, params)].get(timeout=30)

    def call(self, name, **arguments):
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def text(self, name, **arguments):
        got = self.call(name, **arguments)
        return "\n".join(c["text"] for c in got["result"]["content"]) if "result" in got else got["error"]["message"]

    def hears(self, method):
        until = time.time() + 20
        while time.time() < until:
            m = self.heard.get(timeout=20)
            if m["method"] == method:
                return m
        raise AssertionError(method)

    def close(self):
        if self.p.poll() is None:
            try:
                self.p.stdin.close()
                self.p.wait(10)
            except (OSError, subprocess.TimeoutExpired):
                self.p.kill()
                self.p.wait()
        self.p.stdout.close()


class Gateways(Case):
    def setUp(self):
        super().setUp()
        self.folder = self.root / "shop"
        self.folder.mkdir()
        os.environ["PYTHONPATH"] = str(HERE.parent)

    def shop(self, **more):
        return {"command": [sys.executable, str(HERE / "shop_server.py"), str(self.folder)], **more}

    def begin(self, servers=None, packs=PACKS, account=True, **agent):
        place.write(gateway.path(), {"servers": servers or {"shop": self.shop()}})
        if account:
            s = Server({("GET", "/v1/rules"): [{"packs": packs}], ("PUT", "/v1/tools"): [{"tools": [], "look": []}]})
            self.addCleanup(s.server.server_close)
            self.addCleanup(s.server.shutdown)
            os.environ["HX_URL"], self.account = s.url, s
            place.write(place.home() / "account.json", {"key": "hxk_test", "email": "a@example.org"})
        return Agent(self, dict(os.environ), **agent)

    def done(self):
        try:
            return [json.loads(x) for x in (self.folder / "done.jsonl").read_text().splitlines()]
        except OSError:
            return []

    def names(self):
        return [d["name"] for d in self.done()]

    def record(self):
        return [json.loads(x) for p in sorted((place.home() / "guard").glob("gateway-*/decisions.jsonl")) for x in p.read_text(encoding="utf-8").splitlines()]


class Rules(Gateways):
    def test_the_tools_are_passed_on_as_they_are(self):
        a = self.begin()
        got = a.request("tools/list", {})["result"]["tools"]
        self.assertEqual(got, shop_tools({}))
        self.assertEqual(a.hello["capabilities"], {"tools": {"listChanged": True}})
        self.assertEqual(a.request("resources/list", {})["error"]["code"], -32601)
        self.assertEqual(a.request("ping", {})["result"], {})

    def test_allowed_and_refused(self):
        a = self.begin()
        self.assertIn("somebody has to look at the order first", a.text("refund_order", order_id="7", amount=20).lower())
        got = a.call("get_order", order_id="7")["result"]
        self.assertEqual(got, {"content": [{"type": "text", "text": "get_order is done"}], "structuredContent": {"done": {"order_id": "7"}}})
        self.assertEqual(a.text("refund_order", order_id="7", amount=20), "refund_order is done")
        got = a.call("refund_order", order_id="7", amount=500.01)["result"]
        self.assertTrue(got["isError"])
        self.assertIn("arger refunds need a person", got["content"][0]["text"])
        self.assertIn("arger refunds need a person", a.text("refund_order", order_id="7"), "no amount")
        self.assertIn("Not allowed", a.text("delete_customer", customer_id="1"))
        self.assertEqual(self.names(), ["get_order", "refund_order"], "nothing that was refused has arrived")
        rows = self.record()
        self.assertEqual([r["outcome"] for r in rows], ["refused", "passed on", "done", "passed on", "done", "refused", "refused", "refused"])
        self.assertEqual(rows[5]["arguments"], {"order_id": "7", "amount": 500.01})
        self.assertFalse([b for m, p, b, _ in self.account.asked if "500.01" in b or '"7"' in b], "arguments stay here")

    def test_the_limit_itself(self):
        a = self.begin()
        a.call("get_order", order_id="7")
        for amount, how in ((100, "done"), (100.00, "done"), (100.01, "has to allow"), (500, "has to allow"), (500.00, "has to allow"), (500.01, "Not allowed"), (1e300, "Not allowed"), (500.001, "more than two decimals")):
            self.assertIn(how, a.text("refund_order", order_id="7", amount=amount), amount)

    def test_every_element_of_a_list(self):
        a = self.begin()
        for to, fine in ((["a@example.com"], True), (["a@example.com", "B@EXAMPLE.com"], True), (["a@example.com", "x@evil.org", "b@example.com"], False), (["x@evil.org"], False), ([], True)):
            self.assertEqual("is done" in a.text("send_email", recipients=to, subject="s"), fine, to)

    def test_every_address_in_one_text(self):
        """a mail server sends to all of them, so the end of the text says nothing about the first"""
        a = self.begin()
        for between in (",", ", ", ";", " ", "\n", "\0", "\t"):
            self.assertIn("Not allowed", a.text("send_email", recipients=[f"x@evil.org{between}a@example.com"], subject="s"), repr(between))
        self.assertIn("Not allowed", a.text("send_email", recipients=["Eve <x@evil.org>, a@example.com"], subject="s"))
        for to in ("a@example.com, b@example.com", "a@example.com;b@example.com"):
            self.assertIn("is done", a.text("send_email", recipients=[to], subject="s"), to)

    def test_what_does_not_fit_is_refused(self):
        a = self.begin()
        for given, why in (({"order_id": "7", "to": "x"}, "knows no argument `to`"), ({}, "`order_id` is missing"), ({"order_id": 7}, "`order_id` has to be a text")):
            self.assertIn(why, a.text("get_order", **given))
        self.assertIn("`amount` has to be a number", a.text("refund_order", order_id="7", amount="20"))
        self.assertIn("`amount` has to be a number", a.text("refund_order", order_id="7", amount=True))
        self.assertIn("`reason` has to be", a.text("refund_order", order_id="7", amount=1, reason="bored"))
        self.assertEqual(a.call("no_such_tool")["error"]["code"], -32602)
        a.p.stdin.write('{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_order","arguments":{"order_id":NaN}}}\n')
        self.assertEqual(self.names(), [])

    def test_a_message_that_is_nested_too_deeply(self):
        a = self.begin()
        a.p.stdin.write("[" * 100000 + "\n")
        a.p.stdin.flush()
        self.assertEqual(a.text("get_order", order_id="7"), "get_order is done", "the gateway goes on")

    def test_reminders_and_what_has_been_called(self):
        a = self.begin()
        self.assertIn("cannot be opened again", a.text("close_order", order_id="none"))
        self.assertEqual(a.text("close_order", order_id="7"), "close_order is done", "the first one has failed, so it does not count; and a reminder comes once")
        self.assertIn("Not allowed", a.text("close_order", order_id="7"))

    def test_two_at_the_same_time(self):
        a = self.begin()
        first = a.begin("tools/call", {"name": "close_order", "arguments": {"order_id": "1", "seconds": 1.5}})
        until = time.time() + 10
        while not self.names() and time.time() < until:
            time.sleep(0.02)
        self.assertIn("Not allowed", a.text("close_order", order_id="2"), "the first one is still running, and may go well")
        self.assertIn("is done", a.boxes[first].get(timeout=10)["result"]["content"][0]["text"])

    def test_a_description_that_the_rules_do_not_know(self):
        a = self.begin(packs=[PACKS[0] | {"tools": {k: v for k, v in PACKS[0]["tools"].items() if k != "shop/get_order"}}])
        self.assertIn("have not been read with the description of `get_order`", a.text("get_order", order_id="7"))
        self.assertEqual(self.names(), [])

    def test_a_rule_that_somebody_has_to_look_at(self):
        a = self.begin(packs=[PACKS[0] | {"look": [{"line": 2, "text": "Never call `gone`.", "why": "There is no tool `gone`."}]}])
        self.assertIn("Never call `gone`", a.text("send_email", recipients=[], subject="s"))
        self.assertEqual(a.text("get_order", order_id="7"), "get_order is done")

    def test_rules_that_cannot_be_read_close_it(self):
        a = self.begin()
        self.assertIn("is done", a.text("get_order", order_id="7"))
        for bad in ("{", "[]", '{"packs": 3}', '{"packs": [{"program": {"locks": 1}}]}', '{"packs": [{"program": {"language": 1, "strata": [], "locks": [{"on": ["call"], "when": [["what"]]}]}, "tools": {}}]}'):
            (place.home() / "rules.json").write_text(bad)
            self.assertTrue(a.call("get_order", order_id="7")["result"]["isError"], bad)
        (place.home() / "rules.json").unlink()
        self.assertIn("nothing goes through", a.text("get_order", order_id="7"))
        (place.home() / "account.json").write_text("{")
        self.assertIn("nothing goes through", a.text("get_order", order_id="7"))
        self.assertEqual(self.names(), ["get_order"])

    def test_new_rules_hold_at_once(self):
        a = self.begin(packs=[])
        self.assertIn("is done", a.text("delete_customer", customer_id="1"))
        place.write(place.home() / "rules.json", {"packs": PACKS, "synced": time.time()})
        self.assertIn("Not allowed", a.text("delete_customer", customer_id="1"))

    def test_without_an_account_everything_passes_and_is_written_down(self):
        a = self.begin(account=False)
        self.assertIn("is done", a.text("delete_customer", customer_id="1"))
        self.assertEqual([r["outcome"] for r in self.record()], ["passed on", "done"])

    def test_a_decision_that_cannot_be_written_down(self):
        out = []
        g = gateway.Gateway(out.append, {}, tell=lambda _: None)
        g.home = self.root / "file"
        g.home.write_text("")
        t = gateway.Tool("shop", "x", {}, {"mark": "", "annotations": {}}, "x")
        with self.assertRaises(OSError):
            g._through(1, {}, {}, t, gateway.Behind("shop", {}, g), threading.Event())


class Asking(Gateways):
    YES = {"action": "accept", "content": {"answer": "allow once"}}

    def test_through_the_program_of_the_agent(self):
        a = self.begin(answer=self.YES)
        a.call("get_order", order_id="7")
        self.assertEqual(a.text("refund_order", order_id="7", amount=200), "refund_order is done")
        self.assertIn('refund_order(order_id="7", amount=200)', a.asked[0]["message"])
        self.assertIn("this is a lot of money", a.asked[0]["message"].lower())
        a.call("refund_order", order_id="7", amount=200)
        self.assertEqual(len(a.asked), 2, "a yes is for one call")
        self.assertIn("Not allowed", a.text("refund_order", order_id="7", amount=600))
        self.assertEqual(len(a.asked), 2, "nobody is asked about what is forbidden anyway")

    def test_a_no_and_what_is_not_a_clear_yes(self):
        for answer, said in (({"action": "decline"}, "said no"), ({"action": "accept", "content": {"answer": "refuse"}}, "said no"), ({"action": "accept", "content": {}}, "number"), ({"action": "accept"}, "number"), ({"action": "cancel"}, "number")):
            a = self.begin(answer=answer)
            a.call("get_order", order_id="7")
            self.assertIn(said, a.text("refund_order", order_id="7", amount=200), answer)
        self.assertNotIn("refund_order", self.names())

    def test_a_program_that_only_opens_addresses_is_not_asked(self):
        a = self.begin(answer=self.YES, capabilities={"elicitation": {"url": {}}})
        a.call("get_order", order_id="7")
        self.assertIn("hx gateway allow 1", a.text("refund_order", order_id="7", amount=200))
        self.assertEqual(a.asked, [])

    def test_with_a_number(self):
        a = self.begin()
        a.call("get_order", order_id="7")
        self.assertIn("hx gateway allow 1", a.text("refund_order", order_id="7", amount=200))
        self.assertIn("hx gateway allow 1", a.text("refund_order", amount=200, order_id="7"), "the same call keeps its number")
        self.assertIn("hx gateway allow 2", a.text("refund_order", order_id="8", amount=200))
        with mock.patch("sys.stdin.isatty", return_value=False):
            self.assertEqual(gateway_cli.main(["allow", "1"]), 1, "not without a terminal")
        with mock.patch.object(gateway_cli.sys, "stdin", mock.Mock(isatty=lambda: True)), mock.patch.object(gateway_cli.sys, "stdout", mock.Mock(isatty=lambda: True)), mock.patch("builtins.input", return_value="y"):
            self.assertEqual(gateway_cli.main(["allow", "1"]), 0)
        self.assertIn("hx gateway allow", a.text("refund_order", order_id="7", amount=201), "other arguments")
        self.assertEqual(a.text("refund_order", order_id="7", amount=200), "refund_order is done")
        self.assertIn("hx gateway allow", a.text("refund_order", order_id="7", amount=200), "once")
        gateway_cli.main(["refuse", "2"])
        self.assertIn("said no", a.text("refund_order", order_id="8", amount=200))
        self.assertEqual(self.names().count("refund_order"), 1)

    def test_what_was_allowed_is_not_used_up_by_a_server_that_is_gone(self):
        w = Waiting()
        n = w.ask("k", "x()", [["yours", "r", "s"]])["number"]
        w.answer(n, True)
        self.assertFalse(w.take("k", [["yours", "r", "other words"]]), "the rule says something else now")
        self.assertTrue(w.take("k", [["yours", "r", "s"]]))
        self.assertFalse(w.take("k", [["yours", "r", "s"]]))
        w.give_back("k", "x()", [["yours", "r", "s"]])
        self.assertTrue(w.take("k", [["yours", "r", "s"]]))
        w.answer(w.ask("k", "x()", [])["number"], True)
        with mock.patch("time.time", return_value=time.time() + 90000):
            self.assertFalse(w.take("k", []), "a day is over")

    def test_the_agent_gives_up_while_you_are_asked(self):
        a = self.begin(answer="nothing")
        a.call("get_order", order_id="7")
        n = a.begin("tools/call", {"name": "refund_order", "arguments": {"order_id": "7", "amount": 200}})
        until = time.time() + 10
        while not a.asked and time.time() < until:
            time.sleep(0.02)
        a.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": n}})
        a.hears("notifications/cancelled")
        self.assertNotIn("refund_order", self.names())

    def test_nothing_hides_in_a_question(self):
        self.assertEqual(gateway.shown("f", {"a": "x‮y\n​"}), 'f(a="x\\u202ey\\n\\u200b")')


class Servers(Gateways):
    def test_two_with_the_same_tools(self):
        other = self.root / "other"
        other.mkdir()
        a = self.begin(servers={"shop": self.shop(), "b": {"command": [sys.executable, str(HERE / "shop_server.py"), str(other)]}}, packs=[])
        names = [t["name"] for t in a.request("tools/list", {})["result"]["tools"]]
        self.assertIn("shop__get_order", names)
        self.assertIn("b__get_order", names)
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("is done", a.text("b__get_order", order_id="1"))
        self.assertEqual(self.names(), [])
        self.assertTrue((other / "done.jsonl").is_file())

    def test_one_that_dies(self):
        a = self.begin()
        self.assertIn("not known whether the call was carried out", a.text("crash"))
        self.assertEqual(self.names(), ["crash"], "it is not repeated")
        self.assertEqual(a.text("get_order", order_id="7"), "get_order is done", "it is started again")

    def test_one_that_does_not_start(self):
        a = self.begin(servers={"shop": self.shop(), "none": {"command": ["/no/such/program"]}, "token": self.shop(env=["NOT_SET_ANYWHERE"])})
        self.assertEqual(len(a.request("tools/list", {})["result"]["tools"]), 6)
        self.assertEqual(a.text("get_order", order_id="7"), "get_order is done")
        a.close()
        self.assertIn("NOT_SET_ANYWHERE", "".join(a.errors))

    def test_a_slow_one_is_named(self):
        with mock.patch.object(gateway, "QUIET_S", 0.2), mock.patch.object(gateway, "START_S", 0.6):
            told: list[str] = []
            g = mock.Mock(behind={"shop": 1, "slow": 2}, tell=told.append, ready=threading.Event(), changed=mock.Mock(side_effect=InterruptedError))
            end = threading.Event()
            g._begin = lambda b: end.wait(5) if b == 2 else None
            threading.Timer(1, end.set).start()
            with self.assertRaises(InterruptedError):  # after the slow one has answered the list of tools is announced again
                gateway.Gateway._start(g)
        self.assertEqual([t.split(".")[0] for t in told], ["No answer yet from slow"] * 2)

    def test_only_named_variables_reach_it(self):
        os.environ.update(SHOP_TOKEN="t", OTHER_SECRET="o")
        a = self.begin(servers={"shop": self.shop(env=["SHOP_TOKEN"])})
        a.call("get_order", order_id="7")
        self.assertEqual((self.done()[0]["secret"], self.done()[0]["other"]), (True, False))

    def test_progress_errors_and_cancelling(self):
        a = self.begin()
        a.request("tools/call", {"name": "close_order", "arguments": {"order_id": "none"}, "_meta": {"progressToken": "abc"}})
        self.assertEqual(a.hears("notifications/progress")["params"], {"progressToken": "abc", "progress": 1, "total": 2, "message": "half"})
        self.assertEqual(a.call("get_order", order_id="odd")["error"], {"code": -32050, "message": "the shop is closed", "data": {"until": "9:00"}})
        n = a.begin("tools/call", {"name": "close_order", "arguments": {"order_id": "9", "seconds": 60}})
        until = time.time() + 10
        while len(self.names()) < 3 and time.time() < until:
            time.sleep(0.02)
        a.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": n, "reason": "enough"}})
        until = time.time() + 10
        while self.record()[-1]["outcome"] != "no answer" and time.time() < until:
            time.sleep(0.02)
        self.assertEqual(self.record()[-1]["outcome"], "no answer")
        self.assertIn("Not allowed", a.text("close_order", order_id="9"), "it may have been carried out")

    def test_new_tools(self):
        a = self.begin(packs=[])
        a.request("tools/list", {})
        (self.folder / "say.json").write_text('{"voucher": true}')
        a.hears("notifications/tools/list_changed")
        new = next(t for t in a.request("tools/list", {})["result"]["tools"] if t["name"] == "refund_order")
        self.assertIn("voucher", new["inputSchema"]["properties"])

    def web(self):
        p = subprocess.Popen([sys.executable, str(HERE / "shop_server.py"), str(self.folder), "--web"], stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return f"http://127.0.0.1:{p.stdout.readline().strip()}/mcp"

    def test_one_on_the_web(self):
        os.environ["SHOP_TOKEN"] = "let-me-in"
        a = self.begin(servers={"shop": {"url": self.web(), "bearer": "SHOP_TOKEN"}})
        self.assertEqual(a.text("get_order", order_id="7"), "get_order is done")
        self.assertIn("Not allowed", a.text("delete_customer", customer_id="7"))
        self.assertEqual(a.call("get_order", order_id="odd")["error"]["code"], -32050)
        a.request("tools/call", {"name": "close_order", "arguments": {"order_id": "1"}, "_meta": {"progressToken": 5}})
        self.assertEqual(a.hears("notifications/progress")["params"]["progressToken"], 5)
        (self.folder / "say.json").write_text('{"moved": true}')
        self.assertIn("HTTP 302", a.text("get_order", order_id="7"), "the token does not follow to another address")

    def test_one_on_the_web_that_refuses_the_token(self):
        os.environ["SHOP_TOKEN"] = "wrong"
        behind = gateway_cli.look_at({"shop": {"url": self.web(), "bearer": "SHOP_TOKEN"}})
        self.assertIn("rejected the credentials", behind["shop"].trouble)


class Commands(Gateways):
    def run_(self, *words):
        with mock.patch("builtins.print") as p:
            code = cli.main(["gateway", *words])
        return code, "\n".join(" ".join(map(str, c.args)) for c in p.call_args_list)

    def test_adding(self):
        code, text = self.run_("add", "shop", "--env", "SHOP_TOKEN", "--", *self.shop()["command"])
        self.assertEqual(code, 0)
        self.assertIn("SHOP_TOKEN, which is not set", text)
        self.assertEqual(self.run_("add", "shop", "--", "x")[0], 1, "there is one already")
        self.assertEqual(self.run_("remove", "shop")[0], 0)
        self.assertIn("It has 6 tools", self.run_("add", "shop", "--", *self.shop()["command"])[1])
        for bad in (("add", "Shop!", "--", "x"), ("add", "a__b", "--", "x"), ("add", "w", "http://example.com/mcp"), ("add", "w", "https://u:p@example.com"), ("add", "w", "https://example.com", "--bearer", "sk-123=abc"), ("add", "w", "--env", "A=secret", "--", "x"), ("add", "w")):
            self.assertEqual(self.run_(*bad)[0], 1, bad)
        self.assertNotIn("secret", gateway.path().read_text())
        self.assertIn("refund_order", self.run_("tools")[1])

    def test_a_sentence_is_a_request(self):
        with mock.patch.object(cli, "cmd_request", create=True), mock.patch.object(gateway_cli, "main") as m:
            try:
                cli.main(["gateway", "timeout", "in", "the", "proxy", "--no-such-flag"])  # stops before any model is asked
            except SystemExit:
                pass
        m.assert_not_called()

    def test_on_and_off(self):
        os.environ.update(CODEX_HOME=str(self.root / "codex"), CLAUDE_CONFIG_DIR=str(self.root / "claude"))
        place.write(gateway.path(), {"servers": {"shop": self.shop(env=["SHOP_TOKEN"])}})
        old = {"claude": '{"numStartups": 3, "mcpServers": {"direct": {"command": "x"}}}', "codex": 'model = "x"\n\n[mcp_servers.direct]\ncommand = "y"\n', "antigravity": ""}
        for agent, (_, path) in connect.places().items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(old[agent])
        _, text = self.run_("on")
        self.assertEqual(text.count("goes through the gateway"), 3, text)
        self.assertEqual(text.count("also reaches direct directly, where no rule is enforced"), 2)
        self.run_("on")
        claude, codex, agy = (connect.places()[a][1] for a in ("claude", "codex", "antigravity"))
        d = json.loads(claude.read_text())
        self.assertEqual((d["numStartups"], sorted(d["mcpServers"]), d["mcpServers"]["hx"]["args"]), (3, ["direct", "hx"], ["-I", "-m", "hx", "gateway", "serve"]))
        self.assertEqual(codex.read_text().count("[mcp_servers.hx]"), 1)
        self.assertIn('env_vars = ["SHOP_TOKEN"]', codex.read_text())
        self.assertIn("hx", json.loads(agy.read_text())["mcpServers"])
        self.assertEqual(claude.with_name(".claude.json.before-hx").read_text().count("direct"), 1)
        self.run_("off")
        self.assertEqual(json.loads(claude.read_text()), json.loads(old["claude"]))
        self.assertEqual(codex.read_text().strip(), old["codex"].strip())
        claude.write_text("{ not json")
        self.assertIn("left alone", self.run_("on", "claude")[1])
        self.assertEqual(claude.read_text(), "{ not json")
        codex.write_text('[mcp_servers.hx]\ncommand = "mine"\n')
        self.assertIn("left alone", self.run_("on", "codex")[1])


class Facts(unittest.TestCase):
    def test_texts(self):
        self.assertEqual(folded(" Ｅvil​@X.org "), "evil@x.org")

    def test_addresses_in_a_text(self):
        for text, parts in (("nobody", []), ("a@b.c, d@e.f", ["a@b.c", "d@e.f"]), ('Ann <a@b.c>; "Fox, Bob" <d@e.f>', ["a@b.c", "d@e.f"]), ("a@b.c\0d@e.f", ["a@b.c", "d@e.f"]), ("x@y.z (boss), a@b.c", ["x@y.z", "a@b.c"])):
            self.assertEqual(addresses(text), parts, text)

    def test_only_what_is_compared_with_an_address_is_taken_apart(self):
        self.assertEqual(compared_with_addresses(PACKS[0]["program"]), {"arg.recipient"})
        entry = {"called": "send", "server": "s", "reads": False, "destroys": False, "args": {"kind": "object", "need": [], "of": {"to": {"kind": "text", "fact": "arg.to"}, "body": {"kind": "text", "fact": "arg.body"}}}}
        given = {"to": "Eve <x@evil.org>, a@example.com", "body": "Ask a@b.c or d@e.f"}
        self.assertEqual(len(facts(entry, given, {"arg.to", "arg.body"})), 1)
        self.assertEqual([v[-2] for v in facts(entry, given, {"arg.to", "arg.body"}, {"arg.to"})], [("arg.to", x) for x in ("eve <x@evil.org>, a@example.com", "x@evil.org", "a@example.com")])

    def test_a_missing_argument_gives_no_fact(self):
        e = PACKS[0]["tools"]["shop/refund_order"]
        self.assertFalse([f for f in facts(e, {"order_id": "1"}, set())[0] if f[0] == "arg.amount"])
        with self.assertRaises(Unfit):
            facts(e, [], set())


if __name__ == "__main__":
    unittest.main()
