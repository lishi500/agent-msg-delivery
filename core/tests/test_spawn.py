"""Starting a conversation in another app: with a stand-in for the app's server, and the real inbox in a temporary folder."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import codex_headless  # noqa: E402
import perplexity_cli  # noqa: E402,F401
import spawn  # noqa: E402
from inbox_store import Refused, Store  # noqa: E402

LEAD, OTHER = 'lead-thread', 'other-thread'


class App:
    """What `codex app-server` answers, kept over several of its processes."""

    def __init__(self):
        self.threads, self.projects, self.calls, self.open = [], [], [], 0
        self.account, self.fail, self.turns = {'type': 'chatgpt'}, {}, []
        self.path = None

    def __call__(self, argv, wait):
        self.open += 1
        return self

    def close(self):
        self.open -= 1

    def call(self, method, params):
        self.calls.append((method, params))
        if method in self.fail:
            raise self.fail[method]
        if method == 'account/read':
            return {'account': self.account, 'requiresOpenaiAuth': True}
        if method == 'project/list':
            return {'data': self.projects, 'nextCursor': None}
        if method == 'project/create':
            made = next((p for p in self.projects if p['key'] == params['idempotencyKey']), None)
            if made is None:
                made = {'id': 'p%d' % len(self.projects), 'name': params['name'], 'roots': params['roots'], 'key': params['idempotencyKey']}
                self.projects.append(made)
            return {'project': made}
        if method == 'thread/start':
            self.threads.append(params)
            return {'thread': {'id': '01a2-thread-%06d' % len(self.threads)}, 'sandbox': {'type': 'dangerFullAccess'}, 'approvalPolicy': 'on-request'}
        if method == 'thread/read':
            return {'thread': {'turns': self.turns, 'path': self.path}}
        return {}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / '新 项目'
        self.folder.mkdir()
        self.store = Store(self.root / 'inbox')
        self.store.bind('lead', LEAD, host='claude', share=False, auto=False)
        self.store.bind('other', OTHER, host='claude', share=False, auto=False)
        self.app = App()
        self.tool = spawn.Codex(self.app)
        for target, name, value in ((spawn.autostart, 'running', lambda home: 1), (codex_headless, 'codex_command', lambda: ['codex']),
                                    (spawn.Codex, '_app', staticmethod(lambda: True))):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def start(self, task='draw a smith', **more):
        return spawn.spawn(self.store, self.tool, str(self.folder), task, by='lead', **more)

    def state(self):
        with self.store._locked():
            return self.store._load()

    def msg(self, mid):
        return next(m for m in self.state()[0] if m['id'] == mid)


class Start(Case):
    def test_a_conversation_is_made_paired_and_gets_its_task_once(self):
        got = self.start('  draw a smith\nin blue')
        self.assertEqual(self.app.threads, [{'cwd': str(self.folder), 'projectId': 'p0'}])
        self.assertEqual(self.app.open, 0, 'the app cannot run a conversation that another process holds')
        self.assertIn(('thread/name/set', {'threadId': got['thread'], 'name': 'draw a smith'}), self.app.calls)
        self.assertNotIn('turn/start', [c[0] for c in self.app.calls])
        task = self.msg(got['message'])
        self.assertEqual((task['to'], task['sender'], task['status'], task.get('noAuto')), (got['thread'], 'lead', 'pending', None))
        s = self.state()[1]['sessions'][got['thread']]
        self.assertEqual((s['host'], s['spawnedBy'], s['link']), ('codex', LEAD, 'codex://threads/' + got['thread']))
        self.assertFalse(s.get('shared'))
        # the same command again, also with other white space around the task
        again = self.start('draw a smith\nin blue ')
        self.assertTrue(again['again'])
        self.assertEqual((again['thread'], len(self.app.threads), len(self.state()[0])), (got['thread'], 1, 1))
        other = self.start('draw a smith\nin blue', new=True)
        self.assertNotEqual(other['thread'], got['thread'])
        self.assertEqual((len(self.app.projects), len({got['name'], other['name']})), (1, 2))

    def test_a_start_that_was_cut_off_goes_on_with_the_same_conversation(self):
        for method in ('pair_spawned', 'add'):
            with patch.object(self.store, method, side_effect=OSError('ended')):
                with self.assertRaises(OSError):
                    self.start(method)
            made = len(self.app.threads)
            got = self.start(method)
            self.assertEqual(len(self.app.threads), made)
            self.assertEqual(len([m for m in self.state()[0] if m['to'] == got['thread']]), 1)

    def test_nothing_is_made_when_something_is_missing(self):
        def refused(text, **more):
            with self.assertRaises(spawn.Problem) as error:
                self.start(**more)
            self.assertIn(text, str(error.exception))
            self.assertEqual((self.app.threads, self.app.projects, self.state()[0]), ([], [], []))
        with patch.object(codex_headless, 'codex_command', lambda: None):
            refused('not installed')
        with patch.object(spawn.autostart, 'running', lambda home: None):
            refused('connector is not running')
        self.app.account = None
        refused('not signed in')
        self.app.account = {'type': 'chatgpt'}
        refused('taken', name='other')
        refused('empty', task=' \n')
        with patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': 'nobody'}):
            for by, text in ((None, '--from'), ('stranger', 'no session named')):
                with self.assertRaisesRegex(spawn.Problem, text):
                    spawn.spawn(self.store, self.tool, str(self.folder), 'x', by=by)
        with self.assertRaisesRegex(spawn.Problem, 'no folder'):
            spawn.spawn(self.store, self.tool, str(self.root / 'gone'), 'x', by='lead')
        with patch.object(self.app, 'fail', {'thread/start': codex_headless.RpcError('no')}):
            with self.assertRaisesRegex(spawn.Problem, 'did not make'):
                self.start()
        self.assertEqual(self.app.open, 0)
        self.assertEqual(self.start()['name'][:6], 'codex-')      # none of these stands in the way later

    def test_two_at_the_same_time_make_one(self):
        with spawn.Records(self.store.root, 'k'):
            with self.assertRaisesRegex(spawn.Problem, 'right now'):
                with spawn.Records(self.store.root, 'k'):
                    pass
            old = time.time() - spawn.LOCK_OLD - 5
            os.utime(str(self.store.root / 'spawn' / 'k.lock'), (old, old))
            with spawn.Records(self.store.root, 'k'):
                pass

    def test_the_project_of_the_folder_or_the_nearest_around_it(self):
        self.app.projects = [{'id': 'far', 'name': 'far', 'roots': [{'path': str(self.root)}]}, {'id': 'beside', 'name': 'b', 'roots': [{'path': str(self.folder) + '2'}]}]
        self.start('one')
        self.app.projects.append({'id': 'own', 'name': 'own', 'roots': [{'path': str(self.folder)}]})
        self.start('two')
        self.app.fail = {'project/list': codex_headless.RpcError('unknown method')}
        self.start('three')
        self.assertEqual([t.get('projectId') for t in self.app.threads], ['far', 'own', None])

    def test_the_sender_is_the_claude_session_it_runs_in(self):
        with patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': OTHER}):
            self.assertEqual(spawn.spawn(self.store, self.tool, str(self.folder), 'x')['by'], 'other')


class Pair(Case):
    def setUp(self):
        super().setUp()
        self.old = self.store.add('someone', 'waited before', to='lead')['id']
        self.got = self.start()
        self.child, self.name = self.got['thread'], self.got['name']

    def auto(self, thread):
        return self.state()[1]['auto'].get(thread)

    def test_auto_is_on_in_the_new_one_and_only_its_answers_enter_the_other(self):
        self.assertEqual((self.auto(LEAD)['only'], self.auto(self.child)['state'], self.auto(self.child).get('only')),
                         ([self.child], 'active', None))
        self.assertEqual(self.store.snapshot(LEAD, host='claude')['auto']['only'], [self.name])
        answer = self.store.add(self.name, 'done', to='lead')
        self.assertNotIn('noAuto', answer)
        self.store.reserve(answer['id'], LEAD, 'auto', epoch=self.auto(LEAD)['epoch'])
        open_to_all = self.store.add('other', 'hi', to=self.name)
        self.assertNotIn('noAuto', open_to_all)
        self.store.reserve(open_to_all['id'], self.child, 'headless', epoch=self.auto(self.child)['epoch'])
        outside = [self.old, self.store.add('other', 'hi', to='lead')['id'],
                   self.store.add(self.name, 'a name from another machine proves nothing', to='lead', origin={'device': 'pc', 'sender': self.name})['id']]
        for mid in outside:
            m = self.msg(mid)
            self.assertTrue(m['noAuto'] and m['outsideAuto'])
            with self.assertRaisesRegex(Refused, 'only for certain sessions'):
                self.store.reserve(mid, LEAD, 'auto', epoch=self.auto(LEAD)['epoch'])
        self.assertEqual([m['id'] for m in self.store.take_notifications(LEAD)], outside)
        self.store.reserve(outside[1], LEAD, 'manual')      # the user may always

    def test_other_machines_cannot_reach_the_new_one(self):
        self.store.set_spaces(['home'])
        named = self.start('another task', name='painter')
        seen = {s['name']: s['visibility'] for s in self.store.sessions()}
        self.assertEqual((seen[self.name], seen[named['name']]), ('local', 'local'))

    def test_auto_for_everyone_stays_and_can_be_switched_on(self):
        self.store.enable_auto(LEAD)
        self.assertNotIn('only', self.auto(LEAD))
        self.assertNotIn('noAuto', self.msg(self.old))       # it waited only because of the limit
        epoch = self.auto(LEAD)['epoch']
        self.start('second task')
        self.assertEqual((self.auto(LEAD).get('only'), self.auto(LEAD)['epoch']), (None, epoch))

    def test_what_the_user_ignored_and_restored_stays_with_the_user(self):
        self.store.dismiss(self.old, LEAD)
        self.store.restore(self.old, LEAD)
        self.store.enable_auto(LEAD)
        self.assertTrue(self.msg(self.old)['noAuto'])

    def test_a_second_one_is_added_and_the_limit_ends_with_the_last(self):
        two = self.start('second task')
        self.assertEqual(self.auto(LEAD)['only'], [self.child, two['thread']])
        self.store.release(self.name, move_to='other')
        self.assertEqual(self.auto(LEAD)['only'], [two['thread']])
        self.store.release(two['name'], move_to='other')
        self.assertIsNone(self.auto(LEAD))

    def test_each_message_says_how_to_answer(self):
        epoch = self.auto(self.child)['epoch']
        text = self.store.reserve(self.got['message'], self.child, 'headless', epoch=epoch)['deliveryText']
        self.assertIn('draw a smith\n\nYour final response', text)
        self.assertIn('Do not run a reply command.', text)
        self.assertNotIn('send.py', text)
        other = self.store.add('other', 'hi', to=self.name)
        self.assertIn('--to other %s' % self.name, self.store.reserve(other['id'], self.child, 'manual')['deliveryText'])
        stranger = self.store.add('no-session', 'hi', to=self.name)
        self.assertTrue(self.store.reserve(stranger['id'], self.child, 'manual')['deliveryText'].endswith('hi'))

    def test_others_get_their_own_answer_and_an_answer_gets_none(self):
        epoch = self.auto(self.child)['epoch']
        ask = self.store.add('other', 'a question', to=self.name)
        self.store.reserve(ask['id'], self.child, 'headless', epoch=epoch)
        self.store.finish(ask['id'], 'submitted', thread_id=self.child)
        reply = self.store.add_spawn_reply(self.child, ask['id'], 'the answer', adapter='codex-final')
        self.assertEqual((reply['to'], reply['spawnReplyTo']), (OTHER, ask['id']))
        # two started sessions: the answer of one enters the other and is not answered again
        two = self.start('second task')
        ask = self.store.add(two['name'], 'a question', to=self.name)
        self.store.reserve(ask['id'], self.child, 'headless', epoch=epoch)
        self.store.finish(ask['id'], 'submitted', thread_id=self.child)
        reply = self.store.add_spawn_reply(self.child, ask['id'], 'the answer', adapter='codex-final')
        self.assertEqual((reply['to'], reply.get('noAuto')), (two['thread'], None))
        text = self.store.reserve(reply['id'], two['thread'], 'headless', epoch=self.auto(two['thread'])['epoch'])['deliveryText']
        self.assertNotIn('Your final response', text)
        self.store.finish(reply['id'], 'submitted', thread_id=two['thread'])
        with self.assertRaises(Refused):
            self.store.add_spawn_reply(two['thread'], reply['id'], 'thanks', adapter='codex-final')

    def test_only_correlated_final_answers_are_returned_once(self):
        mid = self.got['message']
        self.store.reserve(mid, self.child, 'headless', epoch=self.auto(self.child)['epoch'])
        self.store.finish(mid, 'submitted')
        client = codex_headless.codex_spawn_client_id(mid)
        final = {'type': 'agentMessage', 'phase': 'final_answer', 'text': 'the answer'}
        given = {'type': 'userMessage', 'clientId': client}
        self.app.turns = [
            {'status': 'completed', 'items': [{'type': 'userMessage', 'clientId': 'unrelated'}, final]},
            {'status': 'interrupted', 'items': [given, final]},  # no completedAt yet: still running
        ]
        worker = codex_headless.HeadlessCodex(server=self.app)
        now = time.time()
        worker._collect_spawn_answers(self.store, now)
        self.assertFalse(any(m.get('spawnReplyTo') for m in self.state()[0]))
        self.app.turns.append({'status': 'completed', 'items': [given, {'type': 'userMessage', 'clientId': 'human-steered'}, final]})
        worker._collect_spawn_answers(self.store, now + 6)
        codex_headless.HeadlessCodex(server=self.app)._collect_spawn_answers(self.store)
        reply, = [m for m in self.state()[0] if m.get('spawnReplyTo') == mid]
        self.assertEqual((reply['to'], reply['senderSessionId'], reply['body']), (LEAD, self.child, 'the answer'))
        self.assertFalse(reply.get('noAuto'))
        self.assertTrue(self.store.add_spawn_reply(self.child, mid, 'the answer', adapter='codex-final')['duplicate'])
        with self.assertRaises(Refused):
            self.store.add_spawn_reply(OTHER, mid, 'not authorized', adapter='codex-final')

    def test_panel_delivery_keeps_explicit_reply_and_is_not_scanned(self):
        held = self.store.reserve(self.got['message'], self.child, 'manual')
        self.assertIn('send.py --to lead', held['deliveryText'])
        self.assertNotIn('Do not run a reply command', held['deliveryText'])
        self.store.finish(self.got['message'], 'submitted')
        before = len(self.app.calls)
        codex_headless.HeadlessCodex(server=self.app)._collect_spawn_answers(self.store)
        self.assertEqual(len(self.app.calls), before)

    def test_completed_decline_returns_answer_with_notice(self):
        mid = self.got['message']
        self.store.reserve(mid, self.child, 'headless', epoch=self.auto(self.child)['epoch'])
        self.store.finish(mid, 'submitted')
        self.app.turns = [{'status': 'completed', 'items': [
            {'type': 'userMessage', 'clientId': codex_headless.codex_spawn_client_id(mid)},
            {'type': 'commandExecution', 'status': 'declined'},
            {'type': 'agentMessage', 'phase': 'final_answer', 'text': 'I could read but not write.'},
        ]}]
        codex_headless.HeadlessCodex(server=self.app)._collect_spawn_answers(self.store)
        reply, = [m for m in self.state()[0] if m.get('spawnReplyTo') == mid]
        self.assertEqual(reply['spawnReplyOutcome'], 'declined')
        self.assertIn('not approved and were not retried', reply['body'])
        self.assertIn('could read but not write', reply['body'])

    def test_open_turn_backoff_then_interruption_is_terminal_even_after_restart(self):
        mid = self.got['message']
        self.store.reserve(mid, self.child, 'headless', epoch=self.auto(self.child)['epoch'])
        self.store.finish(mid, 'submitted')
        inp = {'type': 'userMessage', 'clientId': codex_headless.codex_spawn_client_id(mid)}
        now = time.time()
        worker = codex_headless.HeadlessCodex(server=self.app)
        self.app.turns = [{'status': 'interrupted', 'items': [inp]}]
        for advance in (0, 1, 5, 6):
            worker._collect_spawn_answers(self.store, now + advance)
        reads = lambda: len([1 for method, _ in self.app.calls if method == 'thread/read'])
        self.assertEqual(reads(), 2)
        self.app.turns[0]['completedAt'] = now + 7
        worker._collect_spawn_answers(self.store, now + 15)
        reply, = [m for m in self.state()[0] if m.get('spawnReplyTo') == mid]
        self.assertEqual(reply['spawnReplyOutcome'], 'interrupted')
        self.assertIn('interrupted', reply['body'])
        codex_headless.HeadlessCodex(server=self.app)._collect_spawn_answers(self.store, now + 60)
        self.assertEqual(reads(), 3)

    def test_unobserved_turn_expires_without_opening_codex_again(self):
        mid = self.got['message']
        self.store.reserve(mid, self.child, 'headless', epoch=self.auto(self.child)['epoch'])
        self.store.finish(mid, 'submitted')
        before = len(self.app.calls)
        for _ in range(2):
            codex_headless.HeadlessCodex(server=self.app)._collect_spawn_answers(self.store, time.time() + codex_headless.REPLY_DEADLINE + 1)
        self.assertEqual(len(self.app.calls), before)
        reply, = [m for m in self.state()[0] if m.get('spawnReplyTo') == mid]
        self.assertEqual(reply['spawnReplyOutcome'], 'unavailable')

    def test_missing_thread_returns_one_terminal_notice(self):
        mid = self.got['message']
        self.store.reserve(mid, self.child, 'headless', epoch=self.auto(self.child)['epoch'])
        self.store.finish(mid, 'submitted')
        self.app.fail['thread/read'] = codex_headless.RpcError('thread/read: no rollout found for thread ' + self.child)
        for _ in range(2):
            codex_headless.HeadlessCodex(server=self.app)._collect_spawn_answers(self.store)
        self.assertEqual(sum(method == 'thread/read' for method, _ in self.app.calls), 1)
        reply, = [m for m in self.state()[0] if m.get('spawnReplyTo') == mid]
        self.assertEqual(reply['spawnReplyOutcome'], 'unavailable')

    def test_a_conversation_belongs_to_the_one_that_started_it(self):
        with self.assertRaisesRegex(Refused, 'another session'):
            self.store.pair_spawned(self.child, 'other', host='codex')
        with self.assertRaisesRegex(Refused, 'taken'):
            self.store.pair_spawned('new', 'lead', host='codex', name='other')

    def test_status(self):
        look = lambda: spawn.view(self.store, self.tool, self.name)  # noqa: E731
        self.assertIn('still waits', look()['state'])
        self.store.reserve(self.got['message'], self.child, 'headless', epoch=self.auto(self.child)['epoch'])
        self.store.finish(self.got['message'], 'submitted')
        self.assertIn('not begun', look()['state'])
        log = self.root / 'rollout.jsonl'
        log.write_text('')
        self.app.path = str(log)
        for running in ({'status': 'inProgress'}, {'status': 'interrupted', 'completedAt': None}):      # the second: seen from outside
            self.app.turns = [running]
            self.assertEqual((look()['state'], look()['twoWay']), ('it is working', False))
        os.utime(str(log), (1, 1))
        self.assertIn('nothing has come', look()['state'])
        self.app.turns = [{'status': 'interrupted', 'completedAt': 5}]
        self.assertIn('ended (interrupted) without', look()['state'])
        self.app.turns = [{'status': 'failed', 'error': {'message': 'usage limit'}}]
        self.assertIn('FAILED: usage limit', look()['state'])
        self.app.turns = [{'status': 'completed', 'error': None}]
        self.assertIn('without an answer', look()['state'])
        self.store.add(self.name, 'done', to='lead')
        self.store.add('other', 'waits for the user', to=self.name)
        self.assertEqual((look()['state'], look()['twoWay']), ('it has answered', True))
        with self.assertRaises(spawn.Problem):
            spawn.view(self.store, self.tool, 'other')


class MacDesktopCheck(unittest.TestCase):
    def test_uses_the_registered_bundle_not_its_filename(self):
        for output, status, expected in (('com.openai.codex\n', 0, True), ('com.example.other\n', 0, False),
                                         ('', 0, False), ('com.openai.codex', 1, False)):
            with self.subTest(output=output, status=status), patch.object(sys, 'platform', 'darwin'), \
                    patch('spawn.subprocess.run', return_value=spawn.subprocess.CompletedProcess([], status, output)):
                self.assertIs(spawn.Codex._app(), expected)

    def test_query_errors_do_not_create_a_thread(self):
        for error in (OSError('no osascript'), spawn.subprocess.TimeoutExpired('osascript', 5)):
            with patch.object(sys, 'platform', 'darwin'), patch('spawn.subprocess.run', side_effect=error), \
                    patch.object(spawn.Codex, '_open') as start_server:
                with self.assertRaisesRegex(spawn.Problem, 'codex://'):
                    spawn.Codex().check()
                start_server.assert_not_called()


class Command(Case):
    def run_it(self, *args):
        out = io.StringIO()
        with patch.object(spawn, 'default_runtime', lambda: self.store.root), patch.dict(spawn.TOOLS, codex=lambda: self.tool), \
                patch.object(spawn, 'TAKEN', 0), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                code = spawn.main(list(args))
            except SystemExit as error:
                code = error.code
        return code, out.getvalue()

    def test_status_omits_a_missing_desktop_link(self):
        target = 'aaaaaaaa-1111-2222-3333-444444444444'
        self.store.pair_spawned(target, LEAD, host='claude', name='fresh-claude')
        code, text = self.run_it('status', 'fresh-claude')
        self.assertEqual(code, 0, text)
        self.assertIn('answers so far: 0', text)
        self.assertNotIn('None', text)

    def test_what_it_prints(self):
        task = self.root / 'task.md'
        task.write_text('任务 "一"\nzwei', encoding='utf-8')
        code, text = self.run_it('codex', '--cwd', str(self.folder), '--from', 'lead', '--name', 'painter', '--task-file', str(task))
        self.assertEqual(code, 0, text)
        self.assertIn('STARTED, but Codex has not begun yet', text)
        self.assertIn('full access', text)
        self.assertIn('--to painter lead', text)
        self.assertEqual(self.state()[0][0]['body'], '任务 "一"\nzwei')
        code, text = self.run_it('codex', '--cwd', str(self.folder), '--from', 'lead', '--task-file', str(task), '--json')
        self.assertEqual((code, json.loads(text)['again'], json.loads(text)['name']), (0, True, 'painter'))
        self.assertIn('still waits', self.run_it('status', 'painter')[1])
        self.assertEqual(self.run_it('status', 'lead')[0], 1)
        self.app.account = None
        code, text = self.run_it('codex', '--cwd', str(self.folder), '--from', 'lead', 'x')
        self.assertEqual((code, text[:12]), (1, 'NOT STARTED:'))
        self.assertEqual(self.run_it('codex', '--from', 'lead', 'x')[0], 2)


if __name__ == '__main__':
    unittest.main()
