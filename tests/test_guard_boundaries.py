"""A standing file rule constrains the agent, not a person editing the same checkout."""
import json
import unittest
from unittest.mock import patch

from base import Case, Fake, bash
from hx.agent import Coder
from hx.guard import Guard
from hx.models import Job, Trouble, _worker
from hx.marks import NoMark
from hx.session import Session
from test_agent import CHANGE
from test_guard import OLD, TESTS, program


class Boundaries(Case):
    def setUp(self):
        super().setUp()
        self.migration = self.project / 'migrations/1.sql'
        self.log = []
        self.home = self.root / 'record'
        self.packs = {'mine': program(OLD)}
        self.g = Guard(self.project, self.packs, self.home, tell=self.log.append)
        self.g.begin()

    def test_idle_save_before_first_and_between_commands(self):
        for when in ('before the first', 'between two'):
            self.migration.write_text(when)
            self.assertEqual(self.g.before('ls'), ('', ''))
            self.assertEqual(self.g.after('ls', 0), '')
            self.assertEqual(self.migration.read_text(), when)
        self.assertEqual(self.g.decisions(), [])
        self.assertEqual(json.loads((self.home / 'guard.json').read_text())['changed'], [])

    def test_pending_approval_and_refusal_do_not_own_user_edits(self):
        ask = {'rule': 'permission', 'kind': 'ask', 'on': ['command'], 'say': 'Run it?', 'when': [['is', 'command.runs', ['ls']]]}
        def answer(*_):
            self.migration.write_text('during the question')
            return True
        g = Guard(self.project, {'mine': program(OLD, ask)}, self.home, ask=answer)
        self.assertFalse(g.before('ls')[0])
        self.assertEqual(g.after('ls', 0), '')
        self.assertEqual(self.migration.read_text(), 'during the question')
        g = Guard(self.project, {'mine': program(OLD, ask)}, self.root / 'other')
        g.begin()
        self.assertIn('nobody', g.before('ls')[0])
        self.migration.write_text('after refusal')
        g.before('pwd')
        self.assertEqual(g.after('pwd', 0), '')
        self.assertEqual(self.migration.read_text(), 'after refusal')

    def test_a_later_write_is_reverted_to_the_latest_user_save(self):
        self.migration.write_text('human')
        self.g.before('python format.py')
        self.migration.write_text('formatter')
        self.assertIn('reverted migrations/1.sql', self.g.after('python format.py', 1))
        self.assertEqual(self.migration.read_text(), 'human')
        self.assertEqual((self.home / 'put-back/migrations/1.sql').read_text(), 'formatter')
        self.assertIn('put-back', '\n'.join(self.log))

    def test_new_protected_file_of_user_is_not_new_to_the_agent(self):
        new = self.migration.with_name('2.sql')
        new.write_text('the user created this')
        self.g.before('command')
        new.write_text('not a new file')
        self.assertIn('reverted migrations/2.sql', self.g.after('command', 0))
        self.assertEqual(new.read_text(), 'the user created this')
        new.unlink()
        self.g.before('ls')
        self.assertEqual(self.g.after('ls', 0), '')
        self.assertFalse(new.exists(), 'the user deleted it between commands')

    def test_parallel_commands_must_not_adopt_each_others_writes(self):
        self.g.before('first')
        self.migration.write_text('not allowed')
        other = Guard(self.project, self.packs, self.home)
        other.before('second')
        self.assertIn('reverted', other.after('second', 0))
        self.assertEqual(self.migration.read_text(), 'create table a;\n')
        self.g.after('first', 0)
        self.migration.write_text('mine')
        self.g.before('third')
        self.assertFalse(self.g.after('third', 0))
        self.assertEqual(self.migration.read_text(), 'mine')

    def test_an_edit_tool_uses_the_same_boundaries_across_hook_processes(self):
        for i in range(2):
            self.migration.write_text(f'saved {i}')
            denied, _ = self.g.edit('a.py') if not i else self.g.edits([('a.py', False, False)])
            self.assertFalse(denied)
            (self.project / 'a.py').write_text(f'x = {i}\n')
            other = Guard(self.project, self.packs, self.home)
            self.assertEqual(other.whole_run(), '')
            self.assertEqual(self.migration.read_text(), f'saved {i}')
        self.assertIn('Not allowed', self.g.edit('migrations/1.sql')[0])

    def test_an_external_change_invalidates_the_earlier_test_pass(self):
        g = Guard(self.project, {'mine': program(TESTS)}, self.home)
        g.before('update')
        (self.project / 'a.py').write_text('work')
        g.after('update', 0)
        g.before('pytest')
        g.after('pytest', 0)
        self.assertFalse(g.ending())
        self.migration.write_text('mine')
        g.before('pwd')
        g.after('pwd', 0)
        self.assertIn('Run the tests', g.ending())
        self.assertEqual(json.loads((self.home / 'guard.json').read_text())['changed'], ['a.py'])

    def test_snapshot_failure_prevents_starting_under_a_stale_rule(self):
        self.migration.write_text('mine')
        with patch.object(self.g.marks, 'take', side_effect=NoMark('busy')):
            self.assertIn('busy', self.g.before('ls')[0])
        self.assertEqual(self.migration.read_text(), 'mine')

    def test_user_save_is_not_listed_reviewed_or_undone(self):
        def act(job):
            bash(job, 'echo change > a.py')
            self.migration.write_text('my private change')
            bash(job, 'ls')
            return 'done'
        reviewer = Fake(self.project, ['{"points":[]}'], name='strong')
        s = Session(self.project, Fake(self.project, [CHANGE], [act]), reviewer, packs=self.packs)
        p, _ = s.ask('Do this')
        self.assertEqual(self.migration.read_text(), 'my private change')
        self.assertEqual(p['files'], ['a.py'])
        self.assertNotIn('my private change', (p.at / 'change.diff').read_text())
        self.assertNotIn('my private change', reviewer.asked[0][1])
        self.assertEqual(s.undo(), (['a.py'], []))
        self.assertEqual(self.migration.read_text(), 'my private change')

    def test_an_edit_inside_a_command_is_recoverable_when_attribution_is_impossible(self):
        self.g.before('test')
        self.migration.write_text('concurrent save')
        self.assertIn('reverted', self.g.after('test', 130))
        self.assertEqual((self.home / 'put-back/migrations/1.sql').read_text(), 'concurrent save')
        self.assertIn('put-back', '\n'.join(self.log))

    def test_an_interrupted_worker_checks_the_files_before_saving_its_last_state(self):
        worker_type = _worker()
        worker = object.__new__(worker_type)
        observations = []
        def pause(begins):
            observations.append((begins, self.migration.read_text()))
            return ''
        def interrupted(*_):
            self.migration.write_text('formatter')
            raise KeyboardInterrupt
        worker.job = Job('work', '', '', self.home, guard=self.g, pause=pause)
        self.migration.write_text('saved before the tool')
        with patch.object(worker_type.__base__, 'tool_bash', side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            worker.tool_bash({'command': 'format'}, 1)
        self.assertEqual(observations, [(True, 'saved before the tool'), (False, 'saved before the tool')])
        self.assertEqual((self.home / 'put-back/migrations/1.sql').read_text(), 'formatter')
        self.assertEqual(json.loads((self.home / 'guard.json').read_text())['active'], 0)

    def test_an_interrupted_verification_command_is_guarded_too(self):
        coder = Coder(self.project, Fake(self.project), home=self.home, guard=self.g)
        self.migration.write_text('my version')
        def interrupted(*_):
            self.migration.unlink()
            raise KeyboardInterrupt
        with patch('hx.agent.shell', side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            coder._check('verify', 10)
        self.assertEqual(self.migration.read_text(), 'my version')
        self.assertEqual(json.loads((self.home / 'guard.json').read_text())['active'], 0)

    def test_an_unchecked_write_is_not_adopted_as_a_user_edit(self):
        self.g.before('test')
        self.migration.write_text('formatter')
        with patch.object(self.g.marks, 'take', side_effect=NoMark('busy')):
            self.assertIn('could not check', self.g.after('test', 0))
        self.assertIn('could not check', self.g.before('ls')[0])
        self.assertIn('reverted', self.g.whole_run())
        self.assertEqual(self.migration.read_text(), 'create table a;\n')
        self.assertFalse(self.g.before('ls')[0])
        self.g.after('ls', 0)

    def break_off(self):
        def paused(job):
            bash(job, 'echo first > a.py')
            raise Trouble('interrupted')
        s = Session(self.project, Fake(self.project, [CHANGE], [paused]), packs=self.packs)
        with self.assertRaises(Trouble):
            s.ask('Change two files')

    def test_go_on_does_not_claim_or_undo_files_saved_while_closed(self):
        self.break_off()
        self.migration.write_text('my saved migration')
        draft = self.project / 'private.txt'
        draft.write_text('private draft')
        def finish(job):
            bash(job, 'echo second > b.py')
            return 'Created b.py'
        reviewer = Fake(self.project, ['{"points":[]}'], name='strong')
        s = Session(self.project, Fake(self.project, [], [finish]), reviewer, packs=self.packs)
        p, _ = s.resume()
        self.assertEqual(p['files'], ['a.py', 'b.py'])
        self.assertNotIn('private draft', reviewer.asked[0][1])
        self.assertNotIn('my saved migration', (p.at / 'change.diff').read_text())
        self.assertEqual(s.undo(), (['a.py', 'b.py'], []))
        self.assertEqual(draft.read_text(), 'private draft')
        self.assertEqual(self.migration.read_text(), 'my saved migration')

    def test_a_user_replacement_while_closed_cannot_be_undone_as_an_agent_edit(self):
        self.break_off()
        file = self.project / 'a.py'
        file.write_text('my replacement')
        s = Session(self.project, Fake(self.project, [], ['Nothing left to do.']), packs=self.packs)
        p, _ = s.resume()
        self.assertEqual(p['files'], [])
        self.assertEqual(s.undo(), ([], []))
        self.assertEqual(file.read_text(), 'my replacement')

    def test_a_delayed_review_uses_the_original_diff_not_an_inverse_of_user_edits(self):
        def change(job):
            bash(job, 'echo first > a.py')
            return 'Changed a.py'
        s = Session(self.project, Fake(self.project, [CHANGE], [change]), packs=self.packs)
        s.ask('Change a.py')
        file = self.project / 'my-file'
        file.write_text('keep this private')
        reviewer = Fake(self.project, ['{"points":[]}'], name='strong')
        later = Session(self.project, Fake(self.project), reviewer, packs=self.packs)
        p, _ = later.review()
        self.assertIn('+first', reviewer.asked[0][1])
        self.assertNotIn('keep this private', reviewer.asked[0][1])
        self.assertEqual(p['files'], ['a.py'])
        self.assertEqual(later.undo(), (['a.py'], []))
        self.assertEqual(file.read_text(), 'keep this private')


if __name__ == '__main__': unittest.main()
