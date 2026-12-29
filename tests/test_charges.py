"""A reply costs money even if a later verification or reply is interrupted."""
from __future__ import annotations

import threading
from unittest import mock

from base import Case, Fake
from test_agent import CHANGE, SAFETY, edits, form
from test_terminal import EDIT, Interface
from hx import models, place, session, terminal
from hx.models import Stopped, Trouble


PRICE = {"in": 200, "cached": 80, "out": 9, "dollars": 0.04}


def stopped():
    exc = Stopped("stopped by you")
    exc.used = dict(PRICE)
    return exc


class Interrupted(Fake):
    """The second reply is interrupted, with usage known."""

    def _begin(self, job):
        def say(text):
            if not self.said:
                self.said.append(text)
                return form(("ready", "met", "echo no", "yes")), {"in": 500, "cached": 50, "out": 17, "dollars": 0.08}
            raise stopped()
        return say


class Accounting(Case):
    def test_stopped_second_reply_and_resume(self):
        talk = session.Session(self.project, Interrupted(self.project))
        with self.assertRaises(Stopped):
            talk.ask("Make the tests pass", "job")
        p = talk.past()[-1]
        self.assertAlmostEqual(p["dollars"], .12)
        self.assertEqual(p["status"], "stopped")
        self.assertEqual(p.state()["spent"]["small"], {"in": 700, "cached": 130, "out": 26, "dollars": .12, "runs": 1})
        talk.small = Fake(self.project, acts=[[form(("ready", "met", "echo yes", "yes"))] * 3])
        p, done = talk.resume()
        self.assertAlmostEqual(p["dollars"], .12 + .02 * len(talk.small.said))
        self.assertEqual(done.spent["small"]["runs"], 2)
        self.assertEqual(done.spent["small"]["in"], 700 + 1000 * len(talk.small.said))

    def test_stopped_in_verification_after_reply(self):
        talk = session.Session(self.project, Fake(self.project, acts=[[form(("ready", "met", "echo yes", "yes"))]]))
        with mock.patch('hx.agent.shell', side_effect=[("true", 0), Stopped("cancelled")]) as shell, self.assertRaises(Stopped):
            talk.ask("Check a file", "job")
        self.assertEqual(shell.call_args.args[1], "echo yes")
        self.assertEqual(talk.past()[-1]["dollars"], .02)

    def test_stopped_reviewer_is_not_a_worker_call(self):
        small = Fake(self.project, acts=[[form(("ready", "met", "echo yes", "yes"))] * 3])
        reviewer = Fake(self.project, name="reader")
        talk = session.Session(self.project, small, reviewer)
        with mock.patch.object(reviewer, "ask", side_effect=stopped()), self.assertRaises(Stopped):
            talk.ask("Check a file", "job")
        p = talk.past()[-1]
        self.assertAlmostEqual(p["dollars"], .02 * len(small.said) + .04)
        self.assertEqual(p.state()["spent"]["reader"]["in"], 200)
        self.assertEqual(p.state()["spent"]["small"]["in"], 1000 * len(small.said))

    def test_paid_but_cancelled_builtin(self):
        from freehand.runtime.agent import Cancelled
        engine = models.FreeHand(models.Spec("builtin", "test"), self.project)
        agent = mock.Mock(meta={"cost_usd": 10.0, "input_tokens": 420})

        def cancel(*a, **k):
            agent.meta.update(cost_usd=10.04, input_tokens=620, output_tokens=9, cached_tokens=80)
            raise Cancelled()

        agent.submit.side_effect = cancel
        with self.assertRaises(Stopped) as cm:
            engine._submit(agent, "Try once", 20)
        got = getattr(cm.exception, "used", {})
        self.assertEqual(got.get("in"), 200)
        self.assertAlmostEqual(got["dollars"], .04)

    def test_an_empty_receipt_is_not_zero_cost(self):
        engine = models.Engine(models.Spec("builtin", "test"), self.project)
        with mock.patch.object(engine, "_answer", return_value=("done", dict(models.NOTHING))):
            _, used = engine.ask("read", "once")
            self.assertIsNone(used["dollars"])
        with mock.patch.object(engine, "_begin", return_value=lambda _: ("done", dict(models.NOTHING))):
            _, used = engine.work(models.Job("work", "read", "once", self.root / "job"))
            self.assertIsNone(used["dollars"])

    def test_program_usage_before_cancel(self):
        for cls, model, event, price in (
            (models.Claude, "reader", {"type": "result", "total_cost_usd": .04, "usage": {"input_tokens": 10, "output_tokens": 2}}, .04),
            (models.Antigravity, "gemini-helium", {"usage": {"input_tokens": 10, "output_tokens": 2}}, .000030),
            (models.Muse, "muse-ember-1.1", {"payload_type": "run.usage", "payload": {"models": [{"input_tokens": 10, "output_tokens": 2}]}}, .0000014),
        ):
            def interrupt(argv, given, seconds, hear, *args, **kwargs):
                hear(event)
                raise Stopped("stopped by you")

            engine = cls(models.Spec("builtin", model), self.project)
            with self.subTest(cls=cls), mock.patch.object(engine, "_run", side_effect=interrupt), self.assertRaises(Stopped) as cm:
                engine.ask("read", "once")
            self.assertIsNotNone(getattr(cm.exception, "used", None))
            self.assertEqual(cm.exception.used["in"], 10)
            self.assertAlmostEqual(cm.exception.used["dollars"], price)

    def test_stop_without_receipt_is_unknown(self):
        engine = models.Claude(models.Spec("claude", "reader"), self.project)
        with mock.patch.object(engine, "_run", side_effect=Stopped("cancelled")), self.assertRaises(Stopped) as cm:
            engine.ask("read", "once")
        self.assertIsNotNone(getattr(cm.exception, "used", None))
        self.assertIsNone(cm.exception.used["dollars"])

    def test_failure_after_a_reply_keeps_both_charges_once(self):
        def answers(text):
            if not got:
                got.append(1)
                return form(("ready", "met", "echo no", "yes")), dict(PRICE)
            raise Trouble("Unavailable", dict(PRICE), final=True)
        got = []
        small = Fake(self.project)
        talk = session.Session(self.project, small)
        with mock.patch.object(small, "_begin", return_value=answers), self.assertRaises(Trouble):
            talk.ask("Check a file", "job")
        p = talk.past()[-1]
        self.assertEqual(p["dollars"], .08)
        self.assertEqual(p.state()["spent"]["small"]["runs"], 1)

    def test_report_does_not_claim_a_total_for_an_unpriced_call(self):
        small, reviewer = Fake(self.project, [CHANGE], [edits("x = 2")]), Fake(self.project, name="reader")
        with mock.patch.object(reviewer, "ask", return_value=('{"points": []}', PRICE | {"dollars": None})):
            p, done = session.Session(self.project, small, reviewer, packs=SAFETY).ask("Change x")
        self.assertIsNone(p["dollars"])
        line = session.report(p, done)[-1]
        self.assertIn("$0.03", line)
        self.assertIn("partial", line.lower())

    def test_unpriced_reply_in_the_middle(self):
        small = Fake(self.project)
        answers = [(form(("ok", "met", f"echo {x}", "yes")), PRICE | {"dollars": cost}) for x, cost in (("a", .03), ("b", None), ("yes", .02))]
        with mock.patch.object(small, "_begin", return_value=mock.Mock(side_effect=answers)):
            p, done = session.Session(self.project, small).ask("Do the job", "job")
        self.assertIsNone(p["dollars"])
        self.assertEqual(done.spent["small"]["in"], 600)
        self.assertIn("$0.05", session.report(p, done)[-1])


class Costs(Interface):
    def test_resume_list_uses_whole_request_without_altering_the_model_record(self):
        app = self.open(CHANGE, EDIT, "Done.", reviewer=Fake(self.project, ['{"points": []}'], name="strong"))
        self.say("Please change x in the file a.py to 2")
        p = app.talk.past()[-1]
        self.assertAlmostEqual(p["dollars"], .01 + .0000778 * 3)
        old = place.read(app.dir / 'session.json')
        other = self.window()
        with mock.patch.object(other, 'select', return_value=None) as select:
            other.resume()
        self.assertIn('$0.01', str(select.call_args.args[1]))
        self.assertEqual(place.read(app.dir / 'session.json'), old)

    def test_go_on_cost_is_not_added_to_itself(self):
        entered, leave = threading.Event(), threading.Event()

        def asks(*a, **k):
            if not entered.is_set():
                entered.set()
                raise stopped()
            waiting.set()
            leave.wait(6)
            return '{"points": []}', dict(PRICE)

        waiting = threading.Event()
        reviewer = Fake(self.project, name='strong')
        app = self.open(CHANGE, EDIT, "Done.", reviewer=reviewer)
        with mock.patch.object(reviewer, 'ask', side_effect=asks):
            self.say("Please change x in the file a.py to 2")
            prior = app.cost()
            self.say("go on", wait=False)
            try:
                self.assertTrue(waiting.wait(6))
                self.assertAlmostEqual(app.cost(), prior)
            finally:
                leave.set()
                self.done()
        self.assertAlmostEqual(prior, .04 + 3 * .0000778)
        self.assertAlmostEqual(app.cost(), prior + .04)
        self.assertAlmostEqual(self.window(app.dir).cost(), app.cost())

    def test_partial_cost_survives_reopen(self):
        app = self.open()
        for i, price in enumerate((.42, None)):
            at = app.talk.home / str(i)
            session.Past(at).put(status='done', dollars=price)
            app.talk.here.append(at)
        app.keep()
        again = self.window(app.dir)
        for cmd in ("/usage", "/status"):
            msg = ' '.join(self.say(cmd, app=again).split())
            self.assertIn("$0.42", msg)
            self.assertIn('partial', msg.lower())
        self.assertIn('partial', again.goodbye().lower())

    def test_all_unpriced_is_not_free(self):
        app = self.open()
        at = app.talk.home / 'old'
        session.Past(at).put(status='done', dollars=None)
        app.talk.here.append(at)
        self.assertIn('cost unavailable', ' '.join(self.say('/status').lower().split()))

    def test_legacy_conversation_without_receipts_still_appears(self):
        app = self.open("First answer")
        self.say("Hello")
        place.write(app.dir / "hx.json", {})
        other = self.window()
        with mock.patch.object(other, 'select', return_value=None) as select:
            other.resume()
        self.assertTrue(select.called)
        self.assertIn("Hello", str(select.call_args.args[1]))

    def test_completed_request(self):
        app = self.open('Hello')
        self.say('Hello')
        self.assertAlmostEqual(app.cost(), .0000778)
        self.assertAlmostEqual(self.window(app.dir).cost(), .0000778)
