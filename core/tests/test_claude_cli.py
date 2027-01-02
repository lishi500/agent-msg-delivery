import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from threading import Event
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import claude_cli
from inbox_store import Refused, Store


def answer(text):
    return claude_cli.TurnResult(True, True, True, 'answered', text)


class ManagedClaude(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = tmp.name
        self.store = Store(Path(self.cwd) / 'inbox')
        self.parent, self.child = 'dsh-parent', str(uuid.uuid4())
        self.store.snapshot(self.parent, host='dsh')
        self.parent_name = self.store.sessions()[0]['name']
        self.name = self.store.pair_spawned(self.child, self.parent, host='claude', facts={
            'cwd': self.cwd, 'spawnRunner': 'claude-cli', 'spawnReply': 'claude-cli-final'})['name']
        self.epoch = self.store.snapshot(self.child)['auto']['epoch']
        self.worker = claude_cli.ClaudeRunner(log=lambda _: None)

    def messages(self):
        with self.store._locked():
            return self.store._load()[0]

    def open_desktop(self):
        return self.store.snapshot(self.child, host='claude', link='claude://code/continue?session=local_' + self.child)

    def mark_ready(self):
        self.open_desktop()
        self.assertTrue(self.store.mark_claude_desktop_ready(self.child))

    def test_complete_two_turns_and_stop_cli_permanently_at_handoff(self):
        first = self.store.add(self.parent_name, 'first', to=self.child)
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', side_effect=[answer('one'), answer('two')]) as run:
            self.worker._work(self.store)
            second = self.store.add(self.parent_name, 'second', to=self.child)
            self.worker._work(self.store)
            self.assertEqual([args[0][-1] for args in run.call_args_list], [False, True])
            self.assertEqual(self.store.fence_claude_spawn(self.child), self.cwd)
            third = self.store.add(self.parent_name, 'third', to=self.child)
            self.worker._work(self.store)
            self.assertEqual(run.call_count, 2)
        row = {m['id']: m for m in self.messages()}
        self.assertEqual(row[third['id']]['status'], 'pending')
        replies = [m for m in row.values() if m.get('spawnReplyTo')]
        self.assertEqual([(m['to'], m['spawnReplyTo'], m['body']) for m in replies], [
            (self.parent, first['id'], 'one'), (self.parent, second['id'], 'two')])
        self.mark_ready()
        self.store.reserve(third['id'], self.child, 'auto', epoch=self.epoch)

    def test_another_local_session_gets_its_answer_and_another_machine_waits(self):
        self.store.snapshot('reviewer-thread', host='codex')
        self.store.rename('reviewer-thread', 'reviewer')
        ask = self.store.add('reviewer', 'a question', to=self.child)
        far = self.store.add(self.parent_name, 'from elsewhere', to=self.child, origin={'device': 'pc', 'sender': self.parent_name})
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', return_value=answer('yes')) as run:
            self.worker._work(self.store)
            self.worker._work(self.store)
            self.assertEqual(run.call_count, 1)
        row = {m['id']: m for m in self.messages()}
        self.assertEqual((row[ask['id']]['status'], row[far['id']]['status']), ('submitted', 'pending'))
        reply, = [m for m in row.values() if m.get('spawnReplyTo')]
        self.assertEqual((reply['to'], reply['body']), ('reviewer-thread', 'yes'))

    def test_desktop_and_second_worker_cannot_write_during_cli_flight(self):
        first = self.store.add(self.parent_name, 'first', to=self.child)
        later = self.store.add(self.parent_name, 'second', to=self.child)
        with self.assertRaises(Refused):
            self.store.reserve(first['id'], self.child, 'auto', epoch=self.epoch)
        self.store.reserve(first['id'], self.child, 'headless', epoch=self.epoch, claude_spawn=True)
        with self.assertRaises(Refused):
            self.store.reserve(later['id'], self.child, 'headless', epoch=self.epoch, claude_spawn=True)
        with self.assertRaises(Refused):
            self.store.fence_claude_spawn(self.child)
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn') as run:
            self.worker._work(self.store)
            run.assert_not_called()

    def test_desktop_matches_only_the_reserved_prompt_in_the_imported_history(self):
        first = self.store.add(self.parent_name, 'bootstrap', to=self.child)
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', return_value=answer('booted')):
            self.worker._work(self.store)
        self.store.fence_claude_spawn(self.child)
        self.assertEqual(self.open_desktop()['session']['threadId'], self.child)
        self.mark_ready()
        next_msg = self.store.add(self.parent_name, 'correct it', to=self.child)
        with patch.dict(os.environ, {'CLAUDE_CODE_ENTRYPOINT': 'claude-desktop', 'CLAUDE_CODE_HOST_SESSION_ID': 'local_' + self.child}):
            held = self.store.reserve(next_msg['id'], self.child, 'auto', epoch=self.epoch)
        self.store.finish(next_msg['id'], 'submitted', thread_id=self.child)
        rows = [
            dict(type='user', sessionId=self.child, uuid='prompt', origin={'kind': 'plugin', 'name': 'agent-inbox'},
                 message={'content': claude_cli.DESKTOP_PROMPT_PREFIX + held['deliveryText'] + claude_cli.DESKTOP_PROMPT_SUFFIX}),
            dict(type='assistant', sessionId=self.child, uuid='note', parentUuid='prompt', message={'stop_reason': 'end_turn',
                 'content': [{'type': 'thinking', 'thinking': 'not a visible answer'}]}),
            dict(type='user', sessionId=self.child, uuid='next-human', parentUuid='note', message={'content': 'an unrelated human prompt'}),
            dict(type='assistant', sessionId=self.child, uuid='unrelated', parentUuid='next-human', message={'stop_reason': 'end_turn',
                 'content': [{'type': 'text', 'text': 'do not return this'}]}),
            dict(type='assistant', sessionId=self.child, uuid='sidechain', parentUuid='prompt', isSidechain=True,
                 message={'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'private sidechain'}]}),
        ]
        with patch('claude_cli.desktop_history', return_value=rows):
            self.worker._work(self.store)
        self.assertEqual([m['spawnReplyTo'] for m in self.messages() if m.get('spawnReplyTo')], [first['id']])
        rows.append(dict(type='assistant', sessionId=self.child, uuid='final', parentUuid='note', message={'stop_reason': 'end_turn',
                         'content': [{'type': 'text', 'text': 'the Desktop answer'}]}))
        with patch('claude_cli.desktop_history', return_value=rows):
            # A new connector can check immediately; the durable reply is still unique.
            claude_cli.ClaudeRunner()._work(self.store)
            claude_cli.ClaudeRunner()._work(self.store)
        reply, = [m for m in self.messages() if m.get('spawnReplyTo') == next_msg['id']]
        self.assertEqual((reply['to'], reply['body']), (self.parent, 'the Desktop answer'))
        self.assertFalse(reply.get('noAuto'))

    def test_desktop_capture_is_not_enabled_for_other_senders_or_old_bridges(self):
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', return_value=answer('booted')):
            self.store.add(self.parent_name, 'bootstrap', to=self.child)
            self.worker._work(self.store)
        self.store.fence_claude_spawn(self.child)
        self.mark_ready()
        a = self.store.add(self.parent_name, 'legacy bridge', to=self.child)
        b = self.store.add('other', 'unrelated sender', to=self.child)
        with patch.dict(os.environ, {'CLAUDE_CODE_ENTRYPOINT': 'claude-desktop', 'CLAUDE_CODE_HOST_SESSION_ID': 'local_wrong-id'}):
            self.assertNotIn('spawnPromptHash', self.store.reserve(a['id'], self.child, 'manual')['attempt'])
        with patch.dict(os.environ, {'CLAUDE_CODE_ENTRYPOINT': 'claude-desktop', 'CLAUDE_CODE_HOST_SESSION_ID': 'local_' + self.child}):
            self.assertNotIn('spawnPromptHash', self.store.reserve(b['id'], self.child, 'manual')['attempt'])

    def test_warm_preview_keeps_tasks_pending_and_requests_one_peer_wake(self):
        import watchdog
        from datetime import datetime, timezone
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', return_value=answer('booted')):
            self.store.add(self.parent_name, 'bootstrap', to=self.child)
            self.worker._work(self.store)
        self.store.fence_claude_spawn(self.child)
        self.open_desktop()
        task = self.store.add(self.parent_name, 'needs a native turn', to=self.child)
        self.assertTrue(self.open_desktop()['messages'][-1]['noAuto'])
        with self.assertRaisesRegex(Refused, 'first turn'):
            self.store.reserve(task['id'], self.child, 'auto', epoch=self.epoch)
        with self.store._locked():
            msgs, state = self.store._load()
        now = time.time() + 1
        done = {'sessionId': self.child, 'type': 'assistant', 'entrypoint': 'sdk-cli', 'message': {'stop_reason': 'end_turn'},
                'timestamp': datetime.fromtimestamp(now, timezone.utc).isoformat()}
        with patch('claude_cli.desktop_history', return_value=[done]), patch('watchdog.ask', wraps=watchdog.ask) as asked:
            self.worker._warm_desktops(self.store, msgs, state, now)
            claude_cli.ClaudeRunner()._warm_desktops(self.store, msgs, state, now + 5)
            asked.assert_called_once()
        self.assertEqual(watchdog.ask_view(self.store.root, 'local_' + self.child)[0], 'waiting')
        with patch('claude_cli.desktop_history', return_value=[dict(done, entrypoint='claude-desktop')]):
            self.worker._warm_desktops(self.store, msgs, state, now + 10)
        self.assertFalse(self.open_desktop()['messages'][-1].get('noAuto'))
        self.assertTrue(self.store.reserve(task['id'], self.child, 'auto', epoch=self.epoch))

    def test_wake_retries_missing_or_expired_request_then_warns_on_ack_without_ready(self):
        import watchdog
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', return_value=answer('booted')):
            self.store.add(self.parent_name, 'bootstrap', to=self.child)
            self.worker._work(self.store)
        self.store.fence_claude_spawn(self.child)
        self.open_desktop()
        task = self.store.add(self.parent_name, 'keep waiting', to=self.child)
        now = time.time() + 1
        key = 'local_' + self.child

        def scan(seconds):
            with self.store._locked():
                msgs, state = self.store._load()
            # Every scan simulates a connector restart: the retry markers must survive in the Store.
            claude_cli.ClaudeRunner(log=lambda _: None)._warm_desktops(self.store, msgs, state, now + seconds)

        with patch('claude_cli.desktop_history', return_value=[]):
            with patch('watchdog.ask', side_effect=OSError('stopped after recording its intent')):
                scan(0)
            self.assertIsNone(watchdog.ask_view(self.store.root, key)[0])
            with patch('watchdog.ask', wraps=watchdog.ask) as asked:
                scan(5)
                asked.assert_not_called()
                scan(16)
                scan(30)
                asked.assert_called_once()  # fresh .ask is not replaced
                scan(16 + watchdog.ASK_FRESH + 1)
                self.assertEqual(asked.call_count, 2)  # expired wake is reissued
                self.assertEqual(watchdog.claim_ask(self.store.root, 'local_helper', now=now + 78)['session'], key)
                scan(95)
                self.assertEqual(asked.call_count, 2)  # don't replace an in-flight claim
                self.assertTrue(watchdog.answer_ask(self.store.root, key, True, 'delivery: delivered', now=now + 96))
                scan(200)
                scan(260)
                self.assertEqual(asked.call_count, 2)  # delivered wake is not resent even though no turn is visible
        notice, = [m for m in self.messages() if m.get('spawnWakeNoticeFor') == self.child]
        self.assertEqual(notice['to'], self.parent)
        self.assertNotIn('spawnReplyTo', notice)
        self.assertIn('send it a short message', notice['body'])
        row = next(m for m in self.messages() if m['id'] == task['id'])
        self.assertEqual(row['status'], 'pending')

    def test_unopened_desktop_also_warns_but_does_not_wake_an_unregistered_target(self):
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', return_value=answer('booted')):
            self.store.add(self.parent_name, 'bootstrap', to=self.child)
            self.worker._work(self.store)
        self.store.fence_claude_spawn(self.child)
        self.store.add(self.parent_name, 'waiting for import', to=self.child)
        with self.store._locked():
            msgs, state = self.store._load()
        with patch('watchdog.ask') as asked:
            self.worker._warm_desktops(self.store, msgs, state, time.time() + 200)
            asked.assert_not_called()
        self.assertEqual(sum(m.get('spawnWakeNoticeFor') == self.child for m in self.messages()), 1)

    def test_refused_turn_returns_one_notice_and_next_request_can_run(self):
        first = self.store.add(self.parent_name, 'first', to=self.child)
        denied = claude_cli.TurnResult(False, False, True, 'failed', 'Not approved; no retry.')
        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', side_effect=[denied, answer('next reply')]) as run:
            self.worker._work(self.store)
            self.worker._work(self.store)
            run.assert_called_once()
            self.store.add(self.parent_name, 'next', to=self.child)
            self.worker._work(self.store)
            self.assertEqual(run.call_count, 2)
        notice, = [m for m in self.messages() if m.get('spawnReplyTo') == first['id']]
        self.assertEqual((notice['to'], notice['body'], notice['spawnReplyOutcome']), (self.parent, denied.text, 'failed'))
        self.assertEqual(next(m for m in self.messages() if m['id'] == first['id'])['status'], 'unknown')

    def test_restart_reports_interrupted_flight_once_and_admits_next_request(self):
        first = self.store.add(self.parent_name, 'slow', to=self.child)
        owner = 'previous-owner'
        with patch('inbox_store.os.getpid', return_value=91234):
            self.store.reserve(first['id'], self.child, 'headless', epoch=self.epoch, claude_spawn=True, claude_owner=owner)
            self.store.record_claude_spawn_process(self.child, first['id'], owner, 91235, 'posix-group')
        with patch('claude_cli.old_scope_ended', return_value=True), patch('claude_cli.command', return_value='claude'), \
                patch('claude_cli.run_turn', return_value=answer('next reply')) as run:
            self.worker._work(self.store)
            claude_cli.ClaudeRunner()._work(self.store)
            run.assert_not_called()
            followup = self.store.add(self.parent_name, 'next task', to=self.child)
            self.worker._work(self.store)
            run.assert_called_once()
        rows = self.messages()
        old, = [m for m in rows if m.get('spawnReplyTo') == first['id']]
        new, = [m for m in rows if m.get('spawnReplyTo') == followup['id']]
        self.assertEqual(old['spawnReplyOutcome'], 'interrupted')
        self.assertIn('not retried', old['body'])
        self.assertEqual(new['body'], 'next reply')
        self.assertEqual(next(m for m in rows if m['id'] == first['id'])['status'], 'unknown')

    def test_restart_notifies_uncertain_scope_and_keeps_fence_until_proved_safe(self):
        first = self.store.add(self.parent_name, 'slow', to=self.child)
        with patch('inbox_store.os.getpid', return_value=91234):
            self.store.reserve(first['id'], self.child, 'headless', epoch=self.epoch, claude_spawn=True, claude_owner='old')
        followup = self.store.add(self.parent_name, 'let this wait', to=self.child)
        with patch('claude_cli.old_scope_ended', return_value=False):
            self.worker._work(self.store)
            claude_cli.ClaudeRunner()._work(self.store)
        rows = self.messages()
        notice, = [m for m in rows if m.get('spawnReplyTo') == first['id']]
        self.assertEqual(notice['spawnReplyOutcome'], 'unclear')
        self.assertEqual(next(m for m in rows if m['id'] == followup['id'])['status'], 'pending')
        with self.assertRaises(Refused):
            self.store.reserve(followup['id'], self.child, 'headless', epoch=self.epoch, claude_spawn=True)
        with patch('claude_cli.old_scope_ended', return_value=True), patch('claude_cli.command', return_value='claude'), \
                patch('claude_cli.run_turn', return_value=answer('later answer')) as run:
            resumed = claude_cli.ClaudeRunner()
            resumed._work(self.store)
            resumed._work(self.store)
            run.assert_called_once()
        self.assertEqual(sum(m.get('spawnReplyTo') == first['id'] for m in self.messages()), 1)
        self.assertEqual(sum(m.get('spawnReplyTo') == followup['id'] for m in self.messages()), 1)

    def test_slow_session_does_not_block_another_session_or_desktop_collection(self):
        other = str(uuid.uuid4())
        facts = {'cwd': self.cwd, 'spawnRunner': 'claude-cli', 'spawnReply': 'claude-cli-final'}
        self.store.pair_spawned(other, self.parent, host='claude', facts=facts)
        self.store.add(self.parent_name, 'slow', to=self.child)
        self.store.add(self.parent_name, 'fast', to=other)
        slow, release, fast = Event(), Event(), Event()

        def launch(exe, sid, cwd, text, resume, *, on_bound=None):
            if sid == self.child:
                slow.set()
                release.wait(4)
            else:
                fast.set()
            return answer('done')

        with patch('claude_cli.command', return_value='claude'), patch('claude_cli.run_turn', side_effect=launch) as run, \
                patch.object(self.worker, '_return_desktop_answers', wraps=self.worker._return_desktop_answers) as collect:
            try:
                self.worker._work(self.store, self.worker._start_job)
                self.assertTrue(slow.wait(2) and fast.wait(2))
                self.worker._work(self.store, self.worker._start_job)
                self.assertEqual(collect.call_count, 2)
                self.assertEqual(run.call_count, 2)
            finally:
                release.set()
                deadline = time.monotonic() + 4
                while self.worker.jobs and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertFalse(self.worker.jobs)


class Finding(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'where the Windows desktop app keeps its CLI')
    def test_the_newest_cli_of_the_desktop_app(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, {'AGENT_MSG_DELIVERY_CLAUDE': ''}), \
                patch('claude_cli.shutil.which', return_value=None):
            self.assertIsNone(claude_cli.command(home))
            for version in ('2.1.99', '2.1.358', 'staging'):
                exe = Path(home) / 'AppData/Local/Claude-Data/claude_x/claude-code' / version / 'ab12' / 'claude.exe'
                exe.parent.mkdir(parents=True)
                exe.write_bytes(b'')
            self.assertIn('2.1.358', claude_cli.command(home))

    def test_nothing_runs_where_no_session_was_started(self):
        with tempfile.TemporaryDirectory() as root:
            store, runner = Store(Path(root) / 'inbox'), claude_cli.ClaudeRunner()
            runner.tick(store)
            store.snapshot('an-ordinary-one', host='claude')
            runner.tick(store)
            self.assertIsNone(runner.worker)


class Report(unittest.TestCase):
    def test_report_requires_matching_native_result_and_preserves_denial(self):
        sid = str(uuid.uuid4())
        start = dict(type='system', subtype='init', session_id=sid, permissionMode='default')
        done = dict(type='result', subtype='success', session_id=sid, is_error=False, result='answer')
        encode = lambda *events: '\n'.join(json.dumps(x) for x in events).encode()
        self.assertEqual(claude_cli.turn_result(encode(start, done), 0, sid), answer('answer'))
        denied = claude_cli.turn_result(encode(start, dict(done, permission_denials=[{}])), 0, sid)
        self.assertEqual(denied.outcome, 'declined')
        self.assertIn('not approved', denied.text)
        self.assertIn('answer', denied.text)
        for pair in ((start, dict(done, session_id='other')),
                     (start, dict(done, is_error=True))):
            self.assertFalse(claude_cli.turn_result(encode(*pair), 0, sid).accepted)
        self.assertFalse(claude_cli.turn_result(encode(start, done), 1, sid).accepted)

    def test_the_users_own_permission_setting_counts(self):
        sid = str(uuid.uuid4())
        for mode in ('default', 'acceptEdits', 'bypassPermissions'):
            lines = [dict(type='system', subtype='init', session_id=sid, permissionMode=mode),
                     dict(type='result', subtype='success', is_error=False, session_id=sid, result='ok')]
            self.assertEqual(claude_cli.turn_result('\n'.join(map(json.dumps, lines)).encode(), 0, sid).outcome, 'answered')
        with patch('claude_cli.subprocess.Popen', side_effect=OSError) as popen:
            claude_cli.run_turn('claude', sid, tempfile.gettempdir(), 'x', False)
        args = popen.call_args[0][0]
        self.assertNotIn('--permission-mode', args)
        self.assertFalse([a for a in args if 'dangerously' in a])
        self.assertEqual(args[args.index('--permission-prompts') + 1], 'none')
        with tempfile.TemporaryDirectory() as home:
            self.assertFalse(claude_cli.asks_nothing(home))
            (Path(home) / '.claude').mkdir()
            for mode, said in (('acceptEdits', False), ('bypassPermissions', True)):
                (Path(home) / '.claude/settings.json').write_text(json.dumps({'permissions': {'defaultMode': mode}}))
                self.assertIs(claude_cli.asks_nothing(home), said)

    @unittest.skipUnless(os.name == 'nt', 'Windows job object')
    def test_windows_job_terminates_a_real_descendant(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            nested = 'import pathlib,time; pathlib.Path("started").touch(); time.sleep(3); pathlib.Path("escaped").touch()'
            code = 'import subprocess,sys,time; subprocess.Popen([sys.executable,"-c",%r]); time.sleep(30)' % nested
            real_popen = subprocess.Popen
            with patch('claude_cli.TIMEOUT', 2), patch('claude_cli.subprocess.Popen', side_effect=lambda _, **kw:
                       real_popen([sys.executable, '-c', code], **kw)):
                result = claude_cli.run_turn('fake.exe', str(uuid.uuid4()), tmp, 'test', False)
            self.assertTrue((root / 'started').is_file())
            self.assertEqual((result.safe, result.outcome), (True, 'unclear'))
            time.sleep(1.2)
            self.assertFalse((root / 'escaped').exists())

    @unittest.skipUnless(os.name == 'posix', 'POSIX process group')
    def test_timeout_terminates_a_real_child_process_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            program = root / 'fake-claude'
            program.write_text('#!' + sys.executable + '\n' +
                               'import subprocess, sys, time\n'
                               'subprocess.Popen([sys.executable, "-c", "import pathlib,time; '
                               'pathlib.Path(\'child-started\').touch(); time.sleep(1.6); pathlib.Path(\'left-running\').touch()"] )\n'
                               'time.sleep(30)\n', encoding='utf-8')
            program.chmod(0o700)
            with patch('claude_cli.TIMEOUT', 1.0):
                got = claude_cli.run_turn(str(program), str(uuid.uuid4()), tmp, 'task', False)
            self.assertTrue((root / 'child-started').is_file())
            self.assertTrue(got.safe)
            self.assertEqual(got.outcome, 'unclear')
            time.sleep(.8)
            self.assertFalse((root / 'left-running').exists())
