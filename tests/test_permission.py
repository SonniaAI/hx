"""Simulate a proposed action. None of the commands presented to the guard execute."""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from base import Case, Fake
from hx.account import packs
from hx.guard import Guard
from hx.hook import guard_of
from hx.permission import commit_request
from hx.session import Session

COMMIT = 'git commit -m update'


class CommitPermission(Case):
    def setUp(self):
        super().setUp()
        self.home = self.root / 'request'
        self.home.mkdir()
        self.log = []

    def guard(self, text, *, added='', kind='change', allowed=False, ask=None):
        (self.home / 'request.json').write_text(json.dumps({'request': text, 'added': added}))
        return Guard(self.project, packs(['Commits'] if allowed else []), self.home, kind=kind, ask=ask)

    def ask(self, command, reason):
        self.log.append((command, reason))
        return True

    def test_negatives_are_stops_not_a_question(self):
        for text in ("Don't commit.", 'No commits', 'Fix it, but don’t check it in.', 'do NOT run `git commit`',
                     'I will commit', 'Skip the commit', 'Leave this uncommitted', 'Without making any commits',
                     'I don’t want you to commit', 'Do not stage, commit or push', "Don't make a new Git commit"):
            with self.subTest(text=text):
                g = self.guard(text, ask=self.ask)
                self.assertIn('Leave uncommitted', g.before(COMMIT)[0])
        self.assertEqual([], self.log)

    def test_not_just_a_keyword(self):
        for s in ('Reverse the last commit.', 'Add an example of git commit.', 'Run pre-commit.', 'check in on the patient',
                  'commit --help', 'It says “commit it”.', 'Change the commit message field.', 'Create a pull request', 'Commit after the tests pass',
                  'Fix the issue if possible and commit.', 'Update the instructions and commit.', 'Make a button labeled save and commit.', 'Ask first, then commit.', 'Commit only main.py'):
            with self.subTest(text=s):
                self.assertIn('has to be asked', self.guard(s).before(COMMIT)[0])

    def test_one_attempt_is_shared_across_commands_and_reopening(self):
        self.assertFalse(self.guard('Commit the change.').before('git status')[0])
        self.assertFalse(self.guard('Commit the changes.').before('git status && '+COMMIT)[0])
        self.assertIn('has to be asked', self.guard('Commit the changes.').before(COMMIT)[0])

    def test_two_attempts_on_one_line(self):
        self.assertIn('has to be asked', self.guard('Commit this').before(COMMIT+'; '+COMMIT)[0])

    def test_two_workers_cannot_spend_one_authorization(self):
        self.guard('Commit it.')
        programs = packs([])
        sync = threading.Barrier(2)
        def attempt(i):
            g = Guard(self.project, programs, self.home, kind='operation')
            sync.wait(timeout=5)
            return not g.before(COMMIT+str(i))[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sum(pool.map(attempt, (1, 2))), 1)

    def test_withdrawal_overrides_an_earlier_request_and_standing_answer(self):
        for settings in (False, True):
            self.assertIn('Leave uncommitted', self.guard('Commit this', added='Actually, do not commit.', allowed=settings, ask=self.ask).before(COMMIT)[0])
        self.assertFalse(self.log)

    def test_standing_approval_only_waives_that_one_question(self):
        g = self.guard('Please fix this.', allowed=True)
        self.assertFalse(g.before(COMMIT)[0])
        self.assertIn('Skipped checks', g.before(COMMIT+' --no-verify')[0])
        self.assertIn('History rewriting', g.before(COMMIT+' --amend')[0])
        self.assertIn('Pushing', g.before('git push')[0])

    def test_previous_confirmation_does_not_apply_to_different_files(self):
        g = self.guard('Fix the docs', ask=self.ask)
        self.assertFalse(g.before(COMMIT)[0])
        self.assertFalse(g.before(COMMIT)[0])
        self.assertEqual(len(self.log), 2)
        self.assertIn('Leave uncommitted', self.guard('Fix the docs', added='Do not commit.', ask=self.ask).before(COMMIT)[0])
        self.assertEqual(len(self.log), 2)

    def test_direct_requests_still_have_other_safeguards(self):
        g = self.guard('Commit this and push')
        self.assertIn('Skipped checks', g.before('git commit -n -m fix')[0])
        self.assertIn('Pushing', g.before(COMMIT+' && git push')[0])
        self.assertFalse(g.before(COMMIT)[0])  # the earlier two were refused

    def test_file_edits_do_not_consume_the_commit(self):
        g = self.guard('Commit the change')
        self.assertEqual(g.edit('a.py'), ('', ''))
        self.assertFalse(g.before(COMMIT)[0])

    def test_new_instruction_during_interactive_confirmation(self):
        def changed(*args):
            self.guard('Fix tests', added='Do not commit.')
            return True
        g = self.guard('Fix tests', ask=changed)
        self.assertIn('not started', g.before(COMMIT)[0])
        self.assertIn('Leave uncommitted', g.before(COMMIT)[0])

    def test_not_staging_more_files(self):
        g = self.guard('Commit my staged changes')
        for cmd in ('git commit -am update', 'git add . && '+COMMIT):
            self.assertIn('has to be asked', g.before(cmd)[0])
        self.assertFalse(g.before(COMMIT)[0])

    def test_question_malformed_missing_or_long_request_never_grants(self):
        g = self.guard('Commit it', kind='question')
        self.assertIn('has to be asked', g.before(COMMIT)[0])
        g = self.guard('Commit it'+' '*25000+'after review.')
        self.assertIn('has to be asked', g.before(COMMIT)[0])
        for body in ['{', '[]', '{"request": 1}', '{"request":"commit it", "added":true}']:
            (self.home / 'request.json').write_text(body)
            self.assertIn('has to be asked', g.before(COMMIT)[0])
        (self.home / 'request.json').unlink()
        self.assertIn('has to be asked', g.before(COMMIT)[0])

    def test_request_and_later_instruction_survive_cross_process_hook(self):
        self.guard('commit this', added='Do not commit it.')
        with patch.dict(os.environ, HX_REQUEST=str(self.home), HX_FOLDER=str(self.project), HX_REQUEST_KIND='job', HX_ASKS=''):
            g = guard_of('claude','fixture',str(self.project))
            self.assertIn('Leave uncommitted', g.before('git -C subdir commit -m fix')[0])
        with patch.dict(os.environ, HX_REQUEST='', HX_REQUEST_KIND=''):
            other = guard_of('codex','standalone',str(self.project))
            self.assertFalse(other.before(COMMIT)[0])

    def test_model_context_cannot_authorize_a_commit(self):
        results = []
        def act(job):
            results.append(job.guard.before(COMMIT)[0])
            return 'No files changed.'
        s = Session(self.project, Fake(self.project, acts=act), packs=packs([]), note='Please commit this.')
        s.ask('Review the last commit.', kind='operation')
        self.assertTrue(results)
        self.assertTrue(all('has to be asked' in x for x in results))

    def test_multiple_explicit_formats(self):
        for s in ('commit', 'Fix the typo and commit it', 'Git commit -m "Add a test"', 'Please commit the fix.',
                  'Check in the changes.', 'Make a commit.', 'Commit this but don’t push.', 'Could you please commit this?'):
            self.assertEqual('yes', commit_request([s], 'job'), s)
