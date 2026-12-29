"""Temporary experiments should not become edits, even on cancellation."""
import queue
import threading
from unittest import mock

from base import Case, Fake, bash, git
from hx import agent
from hx.marks import Marks, NoMark
from hx.models import Stopped, Trouble
from hx.session import Session
from test_agent import QUESTION, SAFETY

SHORT = '{"wants":"answer", "one_look":"yes"}'
EDIT = 'echo trial > a.py; echo new > temp.txt'
PRICE = {"in": 200, "cached": 10, "out": 20, "dollars": .04}


class Questions(Case):
    def setUp(self):
        super().setUp()
        self.a, self.new = self.project / 'a.py', self.project / 'temp.txt'
        self.messages = []

    def session(self, act, form=SHORT):
        return Session(self.project, Fake(self.project, [form], act), packs=SAFETY, tell=self.messages.append)

    def test_experiments_are_temporary_even_after_an_error(self):
        old = self.project / 'prior.txt'
        old.write_text('already staged')
        git(self.project, 'add', 'prior.txt')
        index = git(self.project, 'write-tree')
        self.a.write_text('pre-existing edit')

        def act(job):
            bash(job, EDIT + '; rm prior.txt')
            raise Trouble('service unavailable', dict(PRICE))

        session = self.session(act)
        with self.assertRaisesRegex(Trouble, 'service unavailable'):
            session.ask('What does this code do?')
        past = session.past()[-1]
        self.assertEqual((past['kind'], past['status'], past['files']), ('question', 'broken off', []))
        self.assertEqual((self.a.read_text(), old.read_text()), ('pre-existing edit', 'already staged'))
        self.assertFalse(self.new.exists())
        self.assertFalse((past.at / 'change.diff').exists())
        self.assertEqual(git(self.project, 'write-tree'), index)
        self.assertEqual((past.at / 'put-back/temp.txt').read_text(), 'new\n')
        self.assertIn('put-back', '\n'.join(self.messages))
        self.assertAlmostEqual(past['dollars'], .05)

    def test_cancel_then_resume_only_the_missing_part(self):
        def part(job):
            if job.step == 'trials':
                bash(job, EDIT)
                raise Stopped('cancelled', dict(PRICE))
            return 'Already finished.'

        session = self.session(part, QUESTION)
        with self.assertRaises(Stopped):
            session.ask('What is going on?')
        self.assertEqual(self.a.read_text(), 'x = 1\n')
        self.assertFalse(self.new.exists())
        self.a.write_text('my later save\n')

        def retry(job):
            bash(job, EDIT)
            return 'Tested.'

        session.small = Fake(self.project, acts=retry)
        past, _ = session.resume()
        self.assertEqual([j.step for j in session.small.jobs], ['trials'])
        self.assertEqual((past['status'], past['files']), ('done', []))
        self.assertAlmostEqual(past['dollars'], .11)
        self.assertEqual(self.a.read_text(), 'my later save\n')
        self.assertFalse(self.new.exists())
        self.assertEqual(session.undo(), ([], []))

    def test_same_line_after_experiment_belongs_to_user(self):
        def act(job):
            bash(job, EDIT)
            self.a.write_text('my later save\n')
            bash(job, 'cat a.py')
            raise Stopped('cancelled')

        session = self.session(act)
        with self.assertRaises(Stopped):
            session.ask('What is x?')
        self.assertEqual(self.a.read_text(), 'my later save\n')
        self.assertFalse(self.new.exists())
        self.assertEqual(session.undo(force=True), ([], []))

    def test_immediate_save_after_prompt_stays(self):
        def act(job):
            bash(job, EDIT)
            self.a.write_text('mine\n')
            return ['x', 'confirmed']

        past, done = self.session(act).ask('What is x?')
        self.assertEqual((past['files'], done.steps[-1]['put_back']), ([], ['temp.txt']))
        self.assertEqual(self.a.read_text(), 'mine\n')

    def test_unknown_owner_is_not_an_edit_on_resume(self):
        def act(job):
            self.new.write_text('saved outside command')
            raise Trouble('interrupted')

        session = self.session(act)
        with self.assertRaises(Trouble):
            session.ask('What is x?')
        self.assertIn('left as they are: temp.txt', '\n'.join(self.messages))
        self.assertEqual(session.undo(force=True), ([], []))
        session.small = Fake(self.project, acts=lambda job: [bash(job, 'cat a.py'), 'Checked'])
        past, _ = session.resume()
        self.assertEqual(self.new.read_text(), 'saved outside command')
        self.assertFalse(past['files'])

    def test_overlapping_tools_share_one_boundary(self):
        opened, closed = threading.Event(), threading.Event()

        def part(job):
            if job.step == 'names':
                job.pause(True)
                self.a.write_text('first')
                opened.set()
                self.assertTrue(closed.wait(5))
                job.pause(False)
            if job.step == 'explain':
                self.assertTrue(opened.wait(5))
                job.pause(True)
                self.new.write_text('second')
                job.pause(False)
                closed.set()
            return 'done'

        past, _ = self.session(part, QUESTION).ask('How does x work?')
        self.assertEqual(self.a.read_text(), 'x = 1\n')
        self.assertFalse(self.new.exists())
        self.assertFalse(past['files'])

    def test_unfinished_tool_is_not_restored_blindly(self):
        def act(job):
            job.pause(True)
            self.a.write_text('uncertain')
            return ['first', 'second']

        session = self.session(act)
        with self.assertRaisesRegex(NoMark, 'command'):
            session.ask('What is x?')
        self.assertEqual(self.a.read_text(), 'uncertain')
        self.assertIn('could not restore', '\n'.join(self.messages))
        self.assertEqual(session.undo(), ([], []))

    def test_unsafe_restore_does_not_hide_the_original_error(self):
        def act(job):
            bash(job, EDIT)
            raise Trouble('interrupted')

        session = self.session(act)
        with mock.patch.object(Marks, 'put_back', side_effect=NoMark('not safe')), self.assertRaisesRegex(Trouble, 'interrupted'):
            session.ask('What is x?')
        self.assertIn('could not restore', '\n'.join(self.messages))
        self.assertFalse(session.past()[-1]['files'])
        self.assertTrue(self.new.is_file())

    def test_controller_waits_for_cancelled_worker_and_keeps_completed_parts(self):
        ready, stop = threading.Event(), threading.Event()
        original = queue.Queue.get

        def part(job):
            if job.step != 'trials':
                return 'done'
            job.pause(True)
            self.a.write_text('trial')
            ready.set()
            self.assertTrue(stop.wait(5))
            self.new.write_text('last write')
            job.pause(False)
            raise Stopped('stopped', dict(PRICE))

        session = self.session(part, QUESTION)
        calls = 0

        def interrupted(q, *args, **kwargs):
            nonlocal calls
            if threading.current_thread() is threading.main_thread() and not stop.is_set():
                if calls == 3:  # classification and two completed parts
                    self.assertTrue(ready.wait(5))
                    raise KeyboardInterrupt
                item = original(q, *args, **kwargs)
                calls += 1
                return item
            return original(q, *args, **kwargs)

        try:
            with mock.patch.object(session.small, 'stop', stop.set), mock.patch.object(queue.Queue, 'get', interrupted), self.assertRaises(KeyboardInterrupt):
                session.ask('Where does x come from?')
        finally:
            stop.set()
        self.assertEqual(self.a.read_text(), 'x = 1\n')
        self.assertFalse(self.new.exists())
        self.assertAlmostEqual(session.past()[-1]['dollars'], .09)
        session.small = Fake(self.project, acts=lambda job: 'recovered')
        session.resume()
        self.assertEqual([job.step for job in session.small.jobs], ['trials'])

    def test_controller_never_restores_under_a_live_writer(self):
        ready, release, ended = threading.Event(), threading.Event(), threading.Event()
        workers = []
        original = queue.Queue.get

        def act(job):
            workers.append(threading.current_thread())
            bash(job, EDIT)
            ready.set()
            try:
                release.wait(5)
                return ['one', 'two']
            finally:
                ended.set()

        def interrupt(q, *args, **kwargs):
            if threading.current_thread() is threading.main_thread() and ready.is_set():
                raise KeyboardInterrupt
            return original(q, *args, **kwargs)

        session = self.session(act)
        try:
            with mock.patch.object(agent, 'SETTLE_SECONDS', .01), mock.patch.object(queue.Queue, 'get', interrupt), self.assertRaises(KeyboardInterrupt):
                session.ask('What is x?')
            self.assertTrue(self.new.exists())
            self.assertIn('could not restore', '\n'.join(self.messages))
            self.assertEqual(session.undo(), ([], []))
        finally:
            release.set()
            self.assertTrue(ended.wait(5))
            for worker in workers:
                worker.join(5)
                self.assertFalse(worker.is_alive())
