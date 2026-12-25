"""Restricted Antigravity sidecar and local hooks, using only synthetic fixtures."""
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
STORE_CODE = os.environ.get('AGENT_INBOX_STORE_CODE', str(Path(__file__).resolve().parents[3] / 'core'))
CONV = '7d1e2f30-0000-4000-8000-0000000f12ab'
OTHER = '11111111-2222-4333-8444-555555555555'
sys.path.insert(0, STORE_CODE)
sys.path.insert(0, str(ROOT / 'bin'))
import inbox_store  # noqa: E402

class World(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.runtime = base / 'inbox'
        self.runtime.mkdir()
        cfg = base / 'config.json'
        cfg.write_text(json.dumps({'storeCode': STORE_CODE, 'runtime': str(self.runtime)}))
        self.env = dict(os.environ, AGENT_INBOX_ANTIGRAVITY_CONFIG=str(cfg),
                        AGENT_MSG_DELIVERY_HOME=str(base / 'agent-msg-delivery'),
                        AGENT_MSG_DELIVERY_RELAY_CONFIG=str(base / 'no-live-relay.json'))
        self.store = inbox_store.Store(self.runtime)
        self.introduced = self.runtime / 'antigravity' / 'introduced'
        self.introduced.parent.mkdir(parents=True, exist_ok=True)
        self.introduced.touch()  # the one-time notice after an install has its own test

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, event, data=None, raw=None):
        payload = raw if raw is not None else json.dumps(dict({'conversationId': CONV}, **(data or {})))
        out = subprocess.run([sys.executable, str(ROOT / 'bin' / 'hook.py'), event], input=payload, capture_output=True,
                             text=True, env=self.env, timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def send(self, body, to=CONV):
        return self.store.add('codex-frontend', body, to=to)['id']

    def status(self, mid):
        return next(m for m in json.loads((self.runtime / 'inbox.json').read_text()) if m['id'] == mid)['status']

    def conv(self):
        path = self.runtime / 'antigravity' / ('conv-%s.json' % CONV)
        return json.loads(path.read_text()) if path.exists() else {}

    def outbox(self):
        d = self.runtime / 'antigravity' / 'outbox'
        return sorted(p.name for p in d.glob('*.json')) if d.exists() else []

class HookTests(World):
    def test_session_start_registers_the_conversation(self):
        self.assertEqual(self.hook('SessionStart'), {})
        session = next(s for s in self.store.sessions() if s['threadId'] == CONV)
        self.assertEqual((session['host'], session['name']), ('antigravity', 'antigravity-0f12ab'))
        self.assertFalse(self.conv()['busy'])

    def test_bad_input_never_breaks_the_agent(self):
        self.assertEqual(self.hook('PreInvocation', raw='not json'), {})
        self.assertEqual(self.hook('Stop', raw=json.dumps({'conversationId': 'nope'})), {})
        self.assertEqual(self.store.sessions(), [])

    def test_pre_invocation_marks_busy_and_tells_the_user_once_per_new_message(self):
        self.assertEqual(self.hook('SessionStart'), {})
        self.assertEqual(self.hook('PreInvocation', {'invocationNum': 1}), {})
        self.assertTrue(self.conv()['busy'])
        self.send('please review')
        out = self.hook('PreInvocation', {'invocationNum': 2})
        step = out['injectSteps'][0]['systemMessage']
        self.assertEqual(step['systemMessage'], '')  # the model is sent nothing
        self.assertIn('1 message for `antigravity-0f12ab`', step['metadata']['user_markdown'])
        self.assertIn('sidecar://agent-inbox/inbox/', step['metadata']['user_markdown'])
        self.assertEqual(self.hook('PreInvocation', {'invocationNum': 3}), {})
        self.send('second')
        self.assertIn('2 messages', self.hook('PreInvocation')['injectSteps'][0]['systemMessage']['metadata']['user_markdown'])

    def test_the_first_turn_after_the_install_shows_where_the_inbox_is_once(self):
        self.introduced.unlink()
        step = self.hook('PreInvocation')['injectSteps'][0]['systemMessage']
        self.assertEqual(step['systemMessage'], '')
        self.assertIn('is ready', step['metadata']['user_markdown'])
        self.assertIn('sidecar://agent-inbox/inbox/', step['metadata']['user_markdown'])
        self.assertEqual(self.hook('PreInvocation'), {})
        self.introduced.unlink()  # a message that waits already says where the inbox is; not two notices
        self.send('please review')
        self.assertIn('1 message', self.hook('PreInvocation')['injectSteps'][0]['systemMessage']['metadata']['user_markdown'])
        self.assertEqual(self.hook('PreInvocation'), {})

    def test_stop_leaves_previously_approved_message_waiting(self):
        self.hook('SessionStart')
        mid = self.send('please review')
        self.hook('PreInvocation')
        self.store.approve(mid, CONV)
        self.assertEqual(self.hook('Stop', {'terminationReason': 'NO_TOOL_CALL', 'fullyIdle': True}), {})
        self.assertEqual(self.outbox(), [])
        self.assertEqual(self.status(mid), 'pending')
        self.assertFalse(self.conv()['busy'])

    def test_stop_after_cancel_or_with_background_work_queues_nothing(self):
        self.hook('SessionStart')
        mid = self.send('please review')
        self.store.approve(mid, CONV)
        self.hook('PreInvocation')
        self.hook('Stop', {'terminationReason': 'NO_TOOL_CALL', 'fullyIdle': False})
        self.assertTrue(self.conv()['busy'])
        self.hook('Stop', {'terminationReason': 'USER_CANCELED', 'fullyIdle': True})
        self.assertFalse(self.conv()['busy'])
        self.assertEqual(self.outbox(), [])
        self.assertEqual(self.status(mid), 'pending')

    def test_messages_auto_will_deliver_are_not_announced(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        self.send('goes in by itself')
        self.assertEqual(self.hook('PreInvocation'), {})

    def test_no_hook_delivers_with_auto_on(self):
        self.hook('SessionStart')
        first = self.send('before auto')
        self.store.enable_auto(CONV)
        second = self.send('after auto')
        self.hook('PostToolUse')
        self.hook('Stop', {'terminationReason': 'NO_TOOL_CALL', 'fullyIdle': True})
        self.assertEqual(self.outbox(), [])
        self.assertEqual([self.status(first), self.status(second)], ['pending', 'pending'])


class ServerTests(World):
    def setUp(self):
        super().setUp()
        import server
        env = patch.dict(os.environ, self.env)
        env.start()
        self.addCleanup(env.stop)
        handler = type('FixtureHandler', (server.Handler,), {'token': 'fixture-token'})
        with patch('socket.getfqdn', side_effect=AssertionError('slow name lookup')):
            self.http = server.LocalServer(('127.0.0.1', 0), handler)
        self.port = self.http.server_address[1]
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.thread.join, 3)
        self.addCleanup(self.http.shutdown)

    def request(self, method, route, headers=None, body=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            conn.request(method, route, headers=headers or {}, body=body)
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read().decode('utf-8')
        finally:
            conn.close()

    def api(self, action, args=None, conv=CONV, token='fixture-token'):
        headers = {'X-Sidecar-Token': token} if token else {}
        code, _, body = self.request('POST', '/api/' + action, headers, json.dumps(dict(args or {}, conversation=conv)).encode())
        return code, json.loads(body)

    def test_the_page_holds_no_data_and_runs_only_its_own_script(self):
        import base64
        import hashlib
        import re
        import server
        with patch.object(server.ag, 'store', side_effect=AssertionError('the page reads the store')):
            code, headers, page = self.request('GET', '/?token=fixture-token&conversationId=' + CONV)
            self.assertEqual(code, 200)
            self.assertNotIn('fixture-token', page)
            self.assertNotIn(CONV, page)
            policy = headers['Content-Security-Policy']
            self.assertIn("default-src 'none'", policy)
            self.assertIn("connect-src 'self'", policy)
            self.assertNotIn("script-src 'unsafe", policy)
            scripts = re.findall('<script>(.*?)</script>', page, re.S)
            self.assertEqual((len(scripts), page.count('<script')), (1, 1))
            self.assertIn(base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode(), policy)
            self.assertNotRegex(page, 'innerHTML|insertAdjacentHTML|document.write')
            self.assertEqual((headers['Referrer-Policy'], headers['Cache-Control']), ('no-referrer', 'no-store'))
            self.assertEqual(self.request('GET', '/api/inbox_list')[0], 404)

    def test_local_host_and_origin_are_checked_on_both_methods(self):
        for method in ('GET', 'POST'):
            for headers in ({'Host': 'example.invalid'}, {'Origin': 'https://example.invalid'}, {'Origin': 'null'},
                            {'Origin': 'http://127.0.0.1:1'}):
                with self.subTest(method=method, headers=headers):
                    self.assertEqual(self.request(method, '/health', headers=headers)[0], 403)
            for headers in ({'Host': 'localhost.example.invalid:80'}, {'Host': 'localhost:80@example.invalid'}):
                self.assertEqual(self.request(method, '/', headers=headers)[0], 403)
            gateway = {'Host': 'localhost:60324'}      # Antigravity's gateway keeps its own port in Host
            self.assertEqual(self.request(method, '/', headers=gateway)[0], 200 if method == 'GET' else 401)
            local = {'Host': f'localhost:{self.port}', 'Origin': f'http://localhost:{self.port}'}
            self.assertEqual(self.request(method, '/health', headers=local)[0], 200 if method == 'GET' else 401)

    def test_nothing_is_read_without_the_token(self):
        import server
        self.hook('SessionStart')
        with patch.object(server.ag, 'store', side_effect=AssertionError('store access')):
            for action in server.ACTIONS:
                for token in (None, 'wrong'):
                    self.assertEqual(self.api(action, token=token)[0], 401)
            with patch.object(self.http.RequestHandlerClass, 'token', None):
                self.assertEqual(self.api('inbox_list')[0], 401)
        for bad in (b'', b'[]', b'not json'):
            self.assertEqual(self.request('POST', '/api/inbox_list', {'X-Sidecar-Token': 'fixture-token'}, bad)[0], 400)
        self.assertEqual(self.api('inbox_team')[0], 404)

    def test_only_conversations_the_hooks_named_are_reachable(self):
        import server
        self.hook('SessionStart')
        secret = self.send('for a codex session', to=self.codex())
        self.store.snapshot(OTHER.replace('5', '6'), host='antigravity')     # in the store, never named by a hook
        for conv in (OTHER, OTHER.replace('5', '6'), None, '', '../' + CONV, CONV + '\n', 7):
            for action in server.ACTIONS:
                with self.subTest(conv=conv, action=action):
                    code, body = self.api(action, {'id': secret, 'index': 0, 'on': True, 'name': 'taken'}, conv=conv)
                    self.assertEqual((code, body.get('unbound')), (409, True))
        self.assertEqual(self.status(secret), 'pending')
        self.assertFalse(self.store.snapshot_auto(OTHER))
        # A bound conversation cannot touch a message addressed to another one either.
        for action in ('inbox_deliver', 'inbox_dismiss', 'inbox_attachment', 'inbox_reveal'):
            code, body = self.api(action, {'id': secret, 'index': 0})
            self.assertEqual(code, 400)
            self.assertNotIn('codex session', json.dumps(body))
        self.assertNotIn('for a codex session', json.dumps(self.api('inbox_list')[1]))

    def test_a_broken_setup_is_an_answer_not_a_dropped_connection(self):
        self.hook('SessionStart')
        with patch.dict(os.environ, {'AGENT_INBOX_ANTIGRAVITY_CONFIG': str(Path(self.tmp.name) / 'missing.json')}):
            code, body = self.api('inbox_list')
        self.assertEqual(code, 500)
        self.assertNotIn('missing.json', body['error'])

    def codex(self):
        self.store.snapshot(OTHER, host='codex')
        return OTHER

    def test_the_panel_lists_ignores_restores_renames_and_switches_auto(self):
        self.hook('SessionStart')
        note = Path(self.tmp.name) / 'note.md'
        note.write_text('attached text', encoding='utf-8')
        mid = self.store.add('codex-frontend', 'please review 中文', to=CONV, files=[str(note)])['id']
        code, view = self.api('inbox_list')
        self.assertEqual((code, view['session']['name'], view['busy'], view['auto']['state']), (200, 'antigravity-0f12ab', False, 'off'))
        self.assertEqual([(m['id'], m['body'], m['attachments']) for m in view['messages']],
                         [(mid, 'please review 中文', [{'name': 'note.md', 'size': 13}])])
        self.assertEqual(self.api('inbox_attachment', {'id': mid, 'index': 0})[1], {'text': 'attached text', 'truncated': False})
        for index in (5, -1, '0', None):
            self.assertEqual(self.api('inbox_attachment', {'id': mid, 'index': index})[0], 400)
        self.assertEqual(self.api('inbox_dismiss', {'id': mid})[0], 200)
        self.assertEqual(self.status(mid), 'dismissed')
        self.assertEqual(self.api('inbox_restore', {'id': mid})[0], 200)
        self.assertEqual(self.api('inbox_rename', {'name': 'gemini-ui'})[1], {'name': 'gemini-ui'})
        self.assertEqual(self.api('inbox_rename', {'name': 'NO spaces!'})[0], 400)
        self.assertEqual(self.api('auto', {'on': 'yes'})[0], 400)
        self.assertEqual(self.api('auto', {'on': True})[1]['auto']['state'], 'active')
        self.assertTrue(self.store.snapshot_auto(CONV))
        self.assertEqual(self.api('auto', {'on': False})[1]['auto']['state'], 'off')

    def test_deliver_only_releases_the_message_to_the_worker(self):
        import deliver
        self.hook('SessionStart')
        mid, unaddressed = self.send('hello'), self.store.add('someone', 'to nobody')['id']
        with patch.object(deliver, 'agentapi', side_effect=AssertionError('a request sent a message')):
            for message in (mid, unaddressed):
                self.assertEqual(self.api('inbox_deliver', {'id': message})[0], 200)
        view = self.api('inbox_list')[1]
        self.assertEqual([(m['status'], m['approvedBy']) for m in view['messages']], [('pending', CONV)] * 2)
        self.assertEqual(view['unaddressed'], [])

    def test_only_waiting_unaddressed_messages_are_shown(self):
        self.hook('SessionStart')
        old, waiting = (self.store.add('someone', text)['id'] for text in ('old', 'waiting'))
        self.store.snapshot(OTHER, host='codex')
        self.store.approve(old, OTHER)
        self.store.dismiss(old, OTHER)
        self.assertEqual([m['id'] for m in self.api('inbox_list')[1]['unaddressed']], [waiting])


class DeliverTests(World):
    """The Auto worker with a fake agentapi. Conversations and their state come from the real hooks."""
    def setUp(self):
        super().setUp()
        import deliver
        self.deliver = deliver
        env = patch.dict(os.environ, self.env)
        env.start()
        self.addCleanup(env.stop)
        self.calls, self.fail = [], {}
        api = patch.object(deliver, 'agentapi', self.api)
        api.start()
        self.addCleanup(api.stop)
        self.worker = deliver.Worker()
        self.now = time.time() + 5     # the hooks ran "a while ago"

    def api(self, args, project=None):
        self.calls.append((args[0], args[1], project) + tuple(args[2:]))
        if args[0] in self.fail:
            raise self.deliver.SendFailed(self.fail[args[0]])
        return {'response': {'conversationMetadata': {'metadata': {'projectId': 'project-1'}}}}

    def sends(self):
        return [c for c in self.calls if c[0] == 'send-message']

    def turn(self, reason='NO_TOOL_CALL'):
        self.hook('PreInvocation')
        self.hook('Stop', {'terminationReason': reason, 'fullyIdle': True})

    def test_nothing_is_sent_or_looked_up_with_auto_off(self):
        self.hook('SessionStart')
        mid = self.send('hello')
        self.assertEqual(self.worker.tick(self.now), [])
        self.assertEqual((self.calls, self.status(mid)), ([], 'pending'))

    def test_messages_go_in_one_per_turn_oldest_first(self):
        self.hook('SessionStart')
        first = self.send('first 中文 "quoted" %PATH% & more')
        self.store.enable_auto(CONV)
        second = self.send('second')
        self.assertEqual(self.worker.tick(self.now), [first])
        _, conv, project, text = self.sends()[0]
        self.assertEqual((conv, project), (CONV, 'project-1'))
        self.assertTrue(text.startswith('Message from codex-frontend via Agent Msg Inbox'))
        self.assertIn('first 中文 "quoted" %PATH% & more', text)
        self.assertEqual(self.worker.tick(self.now + 2), [])          # its turn has not started yet
        self.hook('PreInvocation')
        self.assertEqual(self.worker.tick(self.now + 4), [])          # working
        self.hook('Stop', {'terminationReason': 'NO_TOOL_CALL', 'fullyIdle': True})
        self.assertEqual(self.worker.tick(time.time() + 5), [second])
        self.assertEqual([self.status(first), self.status(second)], ['submitted', 'submitted'])
        self.assertEqual(self.worker.tick(time.time() + 500), [])
        self.assertEqual(len(self.sends()), 2)

    def test_an_accepted_message_that_starts_no_turn_does_not_block_the_next(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        self.send('first')
        second = self.send('second')
        self.worker.tick(self.now)
        self.assertEqual(self.worker.tick(self.now + 30), [])
        self.assertEqual(self.worker.tick(self.now + 61), [second])

    def test_a_stopped_or_failed_turn_gets_a_pause(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        self.turn('USER_CANCELED')
        mid = self.send('later')
        self.assertEqual(self.worker.tick(self.now), [])
        self.assertEqual(self.worker.tick(self.now + self.deliver.RETRY_AFTER), [mid])

    def test_a_conversation_the_app_cannot_reach_keeps_its_messages(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        mid = self.send('hello')
        self.fail['get-conversation-metadata'] = 'not found'
        self.assertEqual(self.worker.tick(self.now), [])
        self.assertEqual((self.sends(), self.status(mid)), ([], 'pending'))
        self.assertNotEqual(self.store.consumer(CONV, now=self.now)['consumer'], 'live')
        self.worker.tick(self.now + 61)
        log = (self.runtime / 'antigravity' / 'errors.log').read_text(encoding='utf-8')
        self.assertEqual(log.count('not found'), 1)       # tried again, logged once
        self.fail.clear()
        self.assertEqual(self.worker.tick(self.now + 122), [mid])
        self.assertEqual(self.store.consumer(CONV, now=self.now + 123)['consumer'], 'live')

    def test_a_failed_send_is_unknown_and_never_repeated(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        first, second = self.send('first'), self.send('second')
        self.fail['send-message'] = 'connection lost'
        self.assertEqual(self.worker.tick(self.now), [])
        self.assertEqual([self.status(first), self.status(second)], ['unknown', 'pending'])
        self.fail.clear()
        self.assertEqual(self.worker.tick(self.now + 100), [])
        self.assertEqual(self.worker.tick(self.now + self.deliver.RETRY_AFTER + 1), [second])
        self.assertEqual(sum('first' in c[3] for c in self.sends()), 1)

    def test_only_its_own_messages_and_only_antigravity_conversations(self):
        self.hook('SessionStart')
        self.store.snapshot(OTHER, host='codex')
        for conv in (CONV, OTHER):
            self.store.enable_auto(conv)
        other, unaddressed = self.send('for codex', to=OTHER), self.store.add('someone', 'to nobody')['id']
        restored = self.send('ignored and restored')
        self.store.dismiss(restored, CONV)
        self.store.restore(restored, CONV)
        self.assertEqual(self.worker.tick(self.now), [])
        self.assertEqual([self.status(m) for m in (other, unaddressed, restored)], ['pending'] * 3)
        self.assertEqual(self.sends(), [])

    def test_a_conversation_no_hook_reported_gets_nothing(self):
        self.store.snapshot(CONV, host='antigravity')
        self.store.enable_auto(CONV)
        mid = self.send('hello')
        self.worker.tick(self.now)
        self.assertEqual((self.sends(), self.status(mid)), ([], 'pending'))

    def test_a_message_released_by_hand_goes_in_with_auto_off(self):
        self.hook('SessionStart')
        first, second = self.send('first'), self.send('second')
        self.store.approve(second, CONV)
        self.hook('PreInvocation')
        self.assertEqual(self.worker.tick(self.now), [])              # working: it waits for the end of the turn
        self.hook('Stop', {'terminationReason': 'USER_CANCELED', 'fullyIdle': True})
        self.assertEqual(self.worker.tick(self.now), [second])        # a click does not sit out the pause
        self.assertEqual(self.worker.tick(self.now + 600), [])
        self.assertEqual([self.status(first), self.status(second)], ['pending', 'submitted'])

    def test_a_click_after_a_failed_send_does_not_wait_and_auto_still_does(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        first, second, third = (self.send(x) for x in ('first', 'second', 'third'))
        self.fail['send-message'] = 'connection lost'
        self.worker.tick(self.now)
        self.fail.clear()
        self.store.approve(third, CONV)
        self.worker.nudge(CONV)
        self.assertEqual(self.worker.tick(self.now + 61), [third])
        self.assertEqual([self.status(m) for m in (first, second)], ['unknown', 'pending'])

    def test_a_restored_message_goes_in_only_by_hand(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        mid = self.send('hello')
        self.store.dismiss(mid, CONV)
        self.store.restore(mid, CONV)
        self.assertEqual(self.worker.tick(self.now), [])
        self.store.approve(mid, CONV)
        self.assertEqual(self.worker.tick(self.now + 2), [mid])

    def test_a_message_too_long_for_a_command_line_goes_in_as_a_file(self):
        self.hook('SessionStart')
        self.store.enable_auto(CONV)
        body = 'long "text" ' * 12000
        mid = self.send(body)
        self.assertEqual(self.worker.tick(self.now), [mid])
        text = self.sends()[0][3]
        self.assertLess(len(text), 1000)
        path = Path(text.rsplit('file: ', 1)[1])
        self.assertIn(body.strip(), path.read_text(encoding='utf-8'))


class AgentApiTests(unittest.TestCase):
    def test_arguments_and_errors(self):
        import deliver
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'fake.py'
            fake.write_text("import json, os, sys\nprint(json.dumps({'error': 'refused'} if sys.argv[-1] == 'bad' else "
                            "{'args': sys.argv[1:], 'project': os.environ.get('ANTIGRAVITY_PROJECT_ID')}))", encoding='utf-8')
            with patch.object(deliver, 'agentapi_command', lambda: [sys.executable, str(fake)]):
                text = 'line\n中文 "q" %PATH% & | > \\'
                self.assertEqual(deliver.agentapi(['send-message', CONV, text], 'p1'),
                                 {'args': ['send-message', CONV, text], 'project': 'p1'})
                with self.assertRaisesRegex(deliver.SendFailed, 'refused'):
                    deliver.agentapi(['send-message', CONV, 'bad'])
            with patch.object(deliver, 'agentapi_command', lambda: [str(Path(tmp) / 'missing')]):
                with self.assertRaises(deliver.SendFailed) as caught:
                    deliver.agentapi(['send-message', CONV, 'private text'])
                self.assertNotIn('private text', str(caught.exception))

    @unittest.skipUnless(os.name == 'nt', 'cmd.exe would interpret the message')
    def test_windows_never_runs_a_batch_file(self):
        import deliver
        for value in ('', 'C:\\x\\agentapi.bat'):
            with patch.dict(os.environ, {'ANTIGRAVITY_AGENTAPI_EXE': value}), self.assertRaises(deliver.SendFailed):
                deliver.agentapi_command()


class OutboxTests(World):
    def test_local_retirement_only_marks_matching_antigravity_attempts_unknown(self):
        import ag_inbox as ag
        import server
        with patch.dict(os.environ, self.env):
            self.store.snapshot(CONV, host='antigravity')
            self.store.snapshot(OTHER, host='codex')
            old, untouched = self.send('held'), self.send('other host', to=OTHER)
            for conv, mid in ((CONV, old), (OTHER, untouched)):
                reserved = self.store.reserve(mid, conv, 'manual')
                ag.write_json(ag.outbox_dir() / (mid + '.json'),
                              {'conversation': conv, 'id': mid, 'text': reserved['deliveryText']})
            outbox = ag.outbox_dir()
            path = outbox / (old + '.json')
            path.rename(path.with_suffix('.sending'))
            malformed = outbox / 'malformed.json'
            malformed.write_text('{}', encoding='utf-8')
            self.assertEqual(server.retire_outbox(), {'retired': 1})
            self.assertEqual([self.status(old), self.status(untouched)], ['unknown', 'submitting'])
            self.assertEqual(self.outbox(), sorted([untouched + '.json', 'malformed.json']))
            self.assertEqual(server.retire_outbox(), {'retired': 0})


class InstallTests(unittest.TestCase):
    def test_install_writes_absolute_hooks_and_the_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'plugins' / 'agent-inbox'
            out = subprocess.run([sys.executable, str(ROOT / 'install.py'), '--store-code', STORE_CODE, '--runtime', str(Path(tmp) / 'rt'),
                                  '--dest', str(dest)], capture_output=True, text=True, timeout=20)
            self.assertEqual(out.returncode, 0, out.stderr)
            hooks = json.loads((dest / 'hooks.json').read_text())['agent-inbox']
            self.assertEqual(set(hooks), {'SessionStart', 'PreInvocation', 'PostToolUse', 'Stop'})
            command = hooks['Stop'][0]['command']
            self.assertIn(str(dest.resolve() / 'bin' / 'hook.py'), command)
            self.assertEqual(command.split()[-1].strip('"'), 'Stop')
            self.assertEqual(hooks['PostToolUse'][0]['matcher'], '*')
            side = json.loads((dest / 'sidecars' / 'inbox' / 'sidecar.json').read_text())
            self.assertTrue(side['has_web_ui'])
            self.assertEqual(side['ui_config']['views'][0]['entrypoint'], 'SIDECAR_UI_ENTRYPOINT_AUX_PANE')
            self.assertEqual(side['args'], [str(dest.resolve() / 'bin' / 'server.py')])
            self.assertTrue((dest / 'plugin.json').exists() and (dest / 'panel.html').exists() and (dest / 'rules' / 'AGENTS.md').exists())
            self.assertEqual(json.loads((dest / 'config.json').read_text())['storeCode'], str(Path(STORE_CODE).resolve()))


if __name__ == '__main__':
    unittest.main()
