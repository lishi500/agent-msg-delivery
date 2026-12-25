"""Cursor Agent Msg Inbox: hooks and MCP server against the real store on a temporary inbox.

Run: python3 -m unittest discover -s tests   (AGENT_INBOX_STORE_CODE may point at the folder with inbox_store.py)
"""
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE_CODE = os.environ.get('AGENT_INBOX_STORE_CODE', str(Path(__file__).resolve().parents[3] / 'core'))
CHAT = '2f0c8d1e-55aa-4b1c-9d0e-0123456789ab'
OTHER = '7a1b2c3d-55aa-4b1c-9d0e-ba9876543210'
sys.path.insert(0, STORE_CODE)
import inbox_store  # noqa: E402


class World(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.tmp.name) / 'inbox'
        self.runtime.mkdir()
        cfg = Path(self.tmp.name) / 'config.json'
        cfg.write_text(json.dumps({'storeCode': STORE_CODE, 'runtime': str(self.runtime)}))
        # AGENT_MSG_DELIVERY_HOME: a throwaway home, so nothing here reads or publishes to this machine's real relays.
        self.env = dict(os.environ, AGENT_INBOX_CURSOR_CONFIG=str(cfg), AGENT_MSG_DELIVERY_HOME=str(Path(self.tmp.name) / 'home'),
                        AGENT_MSG_DELIVERY_RELAY_CONFIG='', AGENT_MSG_DELIVERY_NO_NOTIFY='1', PYTHONDONTWRITEBYTECODE='1')
        self.store = inbox_store.Store(self.runtime)

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, event, data, raw=None):
        payload = raw if raw is not None else json.dumps(dict({'hook_event_name': event, 'conversation_id': CHAT}, **data))
        out = subprocess.run([sys.executable, str(ROOT / 'bin' / 'hook.py'), event], input=payload, capture_output=True,
                             encoding='utf-8', env=self.env, timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def mcp(self, *requests):
        lines = ''.join(json.dumps(dict({'jsonrpc': '2.0'}, **r)) + '\n' for r in requests)
        out = subprocess.run([sys.executable, str(ROOT / 'bin' / 'server.py')], input=lines, capture_output=True,
                             encoding='utf-8', env=self.env, timeout=20)
        self.assertEqual(out.returncode, 0, out.stderr)
        return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]

    def tool(self, name, args=None, meta=None):
        params = {'name': name, 'arguments': args or {}}
        if meta is not None:
            params['_meta'] = meta
        reply = self.mcp({'id': 1, 'method': 'tools/call', 'params': params})[0]
        return reply['result']

    def send(self, body, to=CHAT):
        return self.store.add('codex-frontend', body, to=to)['id']

    def status(self, mid):
        return next(m for m in json.loads((self.runtime / 'inbox.json').read_text(encoding='utf-8')) if m['id'] == mid)['status']

    def busy(self):
        path = self.runtime / 'cursor' / ('chat-%s.json' % CHAT)
        return json.loads(path.read_text())['busy'] if path.exists() else False


class HookTests(World):
    def test_hook_and_mcp_pipes_use_utf8_even_with_ascii_process_stdio(self):
        self.env['PYTHONIOENCODING'] = 'ascii'
        self.hook('sessionStart', {})
        mid = self.send('收件箱 🙂')
        listing = self.tool('inbox_list', {'chat': CHAT})['structuredContent']
        self.assertIn('收件箱 🙂', json.dumps(listing, ensure_ascii=False))
        self.tool('inbox_approve', {'chat': CHAT, 'id': mid})
        approved = self.hook('stop', {'status': 'completed', 'loop_count': 0})
        self.assertIn('收件箱 🙂', approved['followup_message'])

    def test_session_start_registers_the_chat_as_a_cursor_session(self):
        self.assertEqual(self.hook('sessionStart', {'session_id': CHAT}), {})
        session = next(s for s in self.store.sessions() if s['threadId'] == CHAT)
        self.assertEqual(session['host'], 'cursor')
        self.assertEqual(session['name'], 'cursor-6789ab')
        self.assertFalse(self.busy())

    def test_the_draft_placeholder_of_a_new_chat_is_not_registered(self):
        self.assertEqual(self.hook('sessionStart', {}, raw=json.dumps({'conversation_id': 'empty-state-draft', 'session_id': 'empty-state-draft'})), {})
        self.assertEqual(self.store.sessions(), [])

    def test_before_submit_marks_busy_and_never_blocks(self):
        self.assertEqual(self.hook('beforeSubmitPrompt', {'prompt': 'hi'}), {'continue': True})
        self.assertTrue(self.busy())
        self.assertEqual(self.hook('beforeSubmitPrompt', {}, raw='not json'), {'continue': True})
        self.assertTrue((self.runtime / 'cursor' / 'errors.log').exists())

    def test_stop_enters_a_message_approved_during_the_turn(self):
        self.hook('sessionStart', {})
        self.hook('beforeSubmitPrompt', {})
        mid = self.send('please review')
        self.store.approve(mid, CHAT)
        out = self.hook('stop', {'status': 'completed', 'loop_count': 0})
        self.assertIn('please review', out['followup_message'])
        self.assertIn('via Agent Msg Inbox', out['followup_message'])
        self.assertEqual(self.status(mid), 'submitting')
        self.assertTrue(self.busy())  # the followup starts a new turn
        self.assertEqual(self.hook('stop', {'status': 'completed', 'loop_count': 1}), {})
        self.assertFalse(self.busy())
        self.assertEqual(self.status(mid), 'submitted')  # that turn is the sign that Cursor took it

    def test_a_handoff_without_its_turn_ends_as_unknown(self):
        self.hook('sessionStart', {})
        for prompt, status in (('something the user typed', 'unknown'), (None, 'submitted')):
            mid = self.send('please review ' + status)
            self.store.approve(mid, CHAT)
            text = self.hook('stop', {'status': 'completed', 'loop_count': 0})['followup_message']
            self.hook('beforeSubmitPrompt', {'prompt': prompt or text})
            self.assertEqual(self.status(mid), status)
        late = self.send('never taken')
        self.store.approve(late, CHAT)
        self.hook('stop', {'status': 'completed', 'loop_count': 0})
        path = self.runtime / 'cursor' / ('handoff-%s.json' % CHAT)
        path.write_text(json.dumps(dict(json.loads(path.read_text()), at=time.time() - 601)))
        self.tool('inbox_list', {'chat': CHAT})
        self.assertEqual(self.status(late), 'unknown')

    def test_stop_never_sends_unapproved_messages_without_auto(self):
        self.hook('sessionStart', {})
        mid = self.send('just waiting')
        self.assertEqual(self.hook('stop', {'status': 'completed', 'loop_count': 0}), {})
        self.assertEqual(self.status(mid), 'pending')

    def test_stop_after_an_aborted_turn_or_at_the_loop_guard_sends_nothing(self):
        self.hook('sessionStart', {})
        mid = self.send('later')
        self.store.approve(mid, CHAT)
        self.assertEqual(self.hook('stop', {'status': 'aborted', 'loop_count': 0}), {})
        self.assertEqual(self.hook('stop', {'status': 'completed', 'loop_count': 9}), {})
        self.assertEqual(self.status(mid), 'pending')

    def test_auto_sends_waiting_and_later_messages_one_per_turn_and_skips_restored_ones(self):
        self.hook('sessionStart', {})
        early = self.send('before auto')
        self.store.enable_auto(CHAT)
        later = self.send('after auto')
        restored = self.send('restored')
        self.store.dismiss(restored, CHAT)
        self.store.restore(restored, CHAT)
        out = self.hook('stop', {'status': 'completed', 'loop_count': 0})
        self.assertIn('before auto', out['followup_message'])  # oldest first, including what was already waiting
        out = self.hook('stop', {'status': 'completed', 'loop_count': 1})
        self.assertIn('after auto', out['followup_message'])
        self.assertEqual(self.hook('stop', {'status': 'completed', 'loop_count': 2}), {})
        self.assertEqual([self.status(m) for m in (early, later, restored)], ['submitted', 'submitted', 'pending'])

    def test_tool_heartbeat_keeps_auto_alive_during_a_long_turn(self):
        self.hook('sessionStart', {})
        self.store.enable_auto(CHAT)
        state = json.loads((self.runtime / 'state.json').read_text())
        state['auto'][CHAT]['heartbeat'] = time.time() - 80
        (self.runtime / 'state.json').write_text(json.dumps(state))
        self.hook('postToolUse', {'tool_name': 'Shell'})
        beat = json.loads((self.runtime / 'state.json').read_text())['auto'][CHAT]['heartbeat']
        self.assertGreater(beat, time.time() - 5)


class ServerTests(World):
    def test_protocol_lists_one_model_tool_and_serves_the_panel(self):
        init, listed, res = self.mcp(
            {'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
            {'method': 'notifications/initialized'},
            {'id': 2, 'method': 'tools/list'},
            {'id': 3, 'method': 'resources/list'})
        self.assertEqual(init['result']['serverInfo']['name'], 'agent-inbox')
        tools = {t['name']: t for t in listed['result']['tools']}
        model_visible = [n for n, t in tools.items() if 'app' not in t['_meta']['ui'].get('visibility', ['model'])]
        self.assertEqual(model_visible, ['inbox_panel'])
        uri = res['result']['resources'][0]['uri']
        page = self.mcp({'id': 4, 'method': 'resources/read', 'params': {'uri': uri}})[0]['result']['contents'][0]
        self.assertEqual(page['mimeType'], 'text/html;profile=mcp-app')
        self.assertIn('ui/message', page['text'])

    def test_panel_binds_to_the_chat_the_hook_reported_once(self):
        self.assertEqual(self.hook('beforeMCPExecution', {'tool_name': 'inbox_panel', 'mcp_server_name': 'agent-inbox'}), {})
        first = self.tool('inbox_panel')
        self.assertEqual(first['structuredContent']['chat'], CHAT)
        self.assertEqual(first['structuredContent']['name'], 'cursor-6789ab')
        second = self.tool('inbox_panel')
        self.assertIsNone(second['structuredContent']['chat'])
        self.assertIn('Could not tell which Cursor chat', second['content'][0]['text'])

    def test_a_stale_hook_record_is_not_used(self):
        self.hook('beforeMCPExecution', {'tool_name': 'inbox_panel'})
        rec = self.runtime / 'cursor' / 'panel-call.json'
        data = json.loads(rec.read_text())
        data[0]['at'] -= 60
        rec.write_text(json.dumps(data))
        self.assertIsNone(self.tool('inbox_panel')['structuredContent']['chat'])

    def test_two_chat_openers_without_a_match_fail_closed(self):
        other = '99999999-0000-0000-0000-000000000000'
        self.hook('beforeMCPExecution', {'tool_name': 'inbox_panel', 'tool_call_id': 'a'})
        self.hook('beforeMCPExecution', {'tool_name': 'inbox_panel', 'tool_call_id': 'b', 'conversation_id': other})
        self.assertIsNone(self.tool('inbox_panel', {'chat': CHAT})['structuredContent']['chat'])
        self.assertIsNone(self.tool('inbox_panel', meta={'toolCallId': 'absent'})['structuredContent']['chat'])
        self.assertEqual(self.tool('inbox_panel', meta={'toolCallId': 'b'})['structuredContent']['chat'], other)
        self.assertEqual(self.tool('inbox_panel', meta={'conversationId': CHAT, 'toolCallId': 'a'})['structuredContent']['chat'], CHAT)
        self.assertIsNone(self.tool('inbox_panel')['structuredContent']['chat'])

    def test_trusted_host_chat_and_hook_must_not_conflict(self):
        other = '99999999-0000-0000-0000-000000000000'
        self.hook('beforeMCPExecution', {'tool_name': 'inbox_panel', 'tool_call_id': 'test'})
        self.assertIsNone(self.tool('inbox_panel', meta={'conversationId': other, 'toolCallId': 'test'})['structuredContent']['chat'])
        self.assertIsNone(self.tool('inbox_panel', meta={'conversationId': other, 'threadId': CHAT})['structuredContent']['chat'])
        self.assertEqual(self.tool('inbox_panel', meta={'conversationId': CHAT, 'toolCallId': 'test'})['structuredContent']['chat'], CHAT)
        self.assertEqual(self.tool('inbox_panel', meta={'conversationId': other})['structuredContent']['chat'], other)

    def test_finish_only_applies_to_the_reserving_chat(self):
        other = '99999999-0000-0000-0000-000000000000'
        self.store.snapshot(CHAT, host='cursor')
        mid = self.send('unaddressed', to=None)
        self.store.reserve(mid, CHAT, 'manual')
        self.assertTrue(self.tool('inbox_finish', {'chat': other, 'id': mid, 'status': 'submitted'})['isError'])
        self.assertEqual(self.status(mid), 'submitting')
        self.assertFalse(self.tool('inbox_finish', {'chat': CHAT, 'id': mid, 'status': 'submitted'}).get('isError', False))

    def test_other_tools_do_not_touch_the_panel_record(self):
        self.hook('beforeMCPExecution', {'tool_name': 'some_other_tool'})
        self.assertFalse((self.runtime / 'cursor' / 'panel-call.json').exists())

    def test_known_host_context_cannot_be_overridden_by_panel_arguments(self):
        other = '99999999-0000-0000-0000-000000000000'
        self.assertTrue(self.tool('inbox_list', {'chat': other}, meta={'conversationId': CHAT})['isError'])
        self.assertEqual(self.store.sessions(), [])
        self.assertEqual(self.tool('inbox_list', {'chat': CHAT}, meta={'conversationId': CHAT})['structuredContent']['session']['threadId'], CHAT)

    def test_panel_tools_need_a_chat_id(self):
        self.assertTrue(self.tool('inbox_list', {})['isError'])
        self.assertTrue(self.tool('inbox_list', {'chat': '../../etc'})['isError'])

    def test_panel_delivery_is_refused_while_the_agent_works_and_marks_busy_after(self):
        self.hook('sessionStart', {})
        mid = self.send('hello')
        snap = self.tool('inbox_list', {'chat': CHAT})['structuredContent']
        self.assertFalse(snap['chat']['busy'])
        self.hook('beforeSubmitPrompt', {})
        self.assertTrue(self.tool('inbox_list', {'chat': CHAT})['structuredContent']['chat']['busy'])
        refused = self.tool('inbox_reserve', {'chat': CHAT, 'id': mid, 'mode': 'manual'})
        self.assertIn('agent is working', refused['content'][0]['text'])
        self.assertEqual(self.status(mid), 'pending')
        # Held instead; the stop hook enters it.
        self.assertFalse(self.tool('inbox_approve', {'chat': CHAT, 'id': mid}).get('isError'))
        self.assertIn('hello', self.hook('stop', {'status': 'completed', 'loop_count': 0})['followup_message'])
        # An idle chat: the panel reserves, enters it, finishes; the chat is then busy.
        other = self.send('second')
        self.hook('stop', {'status': 'completed', 'loop_count': 1})
        reserved = self.tool('inbox_reserve', {'chat': CHAT, 'id': other, 'mode': 'manual'})
        self.assertIn('second', reserved['structuredContent']['message']['deliveryText'])
        self.tool('inbox_finish', {'chat': CHAT, 'id': other, 'status': 'submitted'})
        self.assertEqual(self.status(other), 'submitted')
        self.assertTrue(self.busy())

    def test_messages_for_another_chat_are_refused(self):
        other = '99999999-0000-0000-0000-000000000000'
        self.store.snapshot(other, host='cursor')
        mid = self.send('not yours', to=other)
        self.assertTrue(self.tool('inbox_reserve', {'chat': CHAT, 'id': mid, 'mode': 'manual'})['isError'])
        self.assertTrue(self.tool('inbox_approve', {'chat': CHAT, 'id': mid})['isError'])


class BusyTests(World):
    def test_busy_from_a_panel_delivery_ends_by_itself_but_hook_busy_does_not(self):
        sys.path.insert(0, str(ROOT / 'bin'))
        os.environ['AGENT_INBOX_CURSOR_CONFIG'] = self.env['AGENT_INBOX_CURSOR_CONFIG']
        try:
            import cursor_inbox as ci
            ci.set_busy(CHAT, True, now=1000, ttl=120)
            self.assertTrue(ci.chat_state(CHAT, now=1100)['busy'])
            self.assertFalse(ci.chat_state(CHAT, now=1121)['busy'])
            ci.set_busy(CHAT, True, now=1000)
            self.assertTrue(ci.chat_state(CHAT, now=99999)['busy'])
        finally:
            os.environ.pop('AGENT_INBOX_CURSOR_CONFIG', None)


class SettingsAndTeamTests(World):
    def register(self):
        self.hook('sessionStart', {})

    def test_team_without_a_relay_lists_this_machine_only(self):
        self.register()
        team = self.tool('inbox_team', {'chat': CHAT})['structuredContent']['team']
        self.assertEqual(team['spaces'], [])
        self.assertIn(CHAT, [s['threadId'] for s in team['local'] if s['current']])

    def test_summary_sharing_and_front_desk_change_the_store(self):
        self.register()
        self.assertFalse(self.tool('inbox_summary', {'chat': CHAT, 'summary': 'Builds the Cursor side'}).get('isError'))
        self.assertFalse(self.tool('inbox_share', {'chat': CHAT, 'on': True}).get('isError'))
        snap = self.tool('inbox_list', {'chat': CHAT})['structuredContent']
        self.assertEqual(snap['session']['summary'], 'Builds the Cursor side')
        self.assertIn(snap['session']['visibility'], ('shared', 'front'))
        self.assertFalse(self.tool('inbox_front_desk', {'chat': CHAT, 'target': 'none'}).get('isError'))
        self.assertIsNone(self.store.overview()['desk'].get('threadId'))
        self.assertFalse(self.tool('inbox_front_desk', {'chat': CHAT, 'target': CHAT}).get('isError'))
        self.assertEqual(self.store.overview()['desk']['threadId'], CHAT)

    def test_display_name_rejects_over_64_utf8_bytes_before_connecting(self):
        self.register()
        for name in ('a' * 65, '机' * 22, '😀' * 17):
            result = self.tool('inbox_relay', {'chat': CHAT, 'action': 'set-name', 'args': [name]})
            self.assertTrue(result.get('isError'))
            self.assertIn('64 UTF-8 bytes', result['content'][0]['text'])
        # Exactly 64 bytes passes the local validation, then this test's isolated relay lookup fails.
        for name in ('a' * 64, '机' * 21 + 'a', '😀' * 16):
            result = self.tool('inbox_relay', {'chat': CHAT, 'action': 'set-name', 'args': [name]})
            self.assertTrue(result.get('isError'))
            self.assertNotIn('64 UTF-8 bytes', result['content'][0]['text'])

    def test_relay_actions_without_a_relay_are_refused_plainly(self):
        self.register()
        out = self.tool('inbox_relay', {'chat': CHAT, 'action': 'invite', 'args': ['member']})
        self.assertTrue(out.get('isError'))
        self.assertTrue(self.tool('inbox_relay', {'chat': CHAT, 'action': 'drop-tables'}).get('isError'))


class SidePageTests(World):
    """The page beside the chat: the same tools over HTTP on 127.0.0.1, with a key for one chat."""

    def setUp(self):
        super().setUp()
        self.procs = []
        self.hook('sessionStart', {})
        self.open_panel()

    def tearDown(self):
        for proc in self.procs:
            self.stop(proc)
        super().tearDown()

    def stop(self, proc):
        if proc.poll() is None:
            proc.stdin.close()
            proc.wait(timeout=10)
        proc.stdout.close()

    def open_panel(self, chat=CHAT):
        proc = subprocess.Popen([sys.executable, str(ROOT / 'bin' / 'server.py')], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, encoding='utf-8', env=self.env)
        self.procs.append(proc)
        proc.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
            'name': 'inbox_panel', 'arguments': {}, '_meta': {'conversation_id': chat}}}) + '\n')
        proc.stdin.flush()
        result = json.loads(proc.stdout.readline())['result']
        self.text = result['content'][0]['text']
        self.assertTrue(result['structuredContent']['side'])
        self.url = re.search(r'http://\S+#\S+', self.text).group()
        u = urllib.parse.urlparse(self.url)
        self.port, self.key = u.port, u.fragment
        return proc

    def http(self, method, path, body=None, key=None, ctype='application/json', **headers):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        headers = dict({'Host': '127.0.0.1:%d' % self.port, 'Content-Type': ctype, 'X-Inbox-Key': self.key if key is None else key}, **headers)
        conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, data

    def rpc(self, name, args=None, chat=CHAT, **kw):
        status, data = self.http('POST', '/rpc', {'name': name, 'arguments': dict({'chat': chat}, **(args or {}))}, **kw)
        return status, json.loads(data)

    def test_the_opener_tells_the_agent_to_open_the_page_beside_the_chat(self):
        self.assertTrue(self.url.startswith('http://127.0.0.1:%d/inbox?chat=%s#' % (self.port, CHAT)))
        self.assertIn('browser_navigate', self.text)
        self.assertIn('position "side", in a new tab', self.text)
        status, page = self.http('GET', '/inbox?chat=' + CHAT, key='')
        self.assertEqual(status, 200)
        self.assertNotIn(self.key.encode(), page)
        self.rpc('inbox_list')
        self.open_panel()
        self.assertIn('viewId', self.text)  # the page is open already: no second tab

    def test_a_key_opens_only_its_own_chat(self):
        self.assertEqual(self.rpc('inbox_list')[0], 200)
        self.assertEqual(self.rpc('inbox_list', chat=OTHER)[0], 403)
        self.assertEqual(self.rpc('inbox_list', key='')[0], 403)
        self.assertEqual(self.rpc('inbox_list', chat='../../x')[0], 403)
        mine = self.key
        self.open_panel(OTHER)
        self.assertNotEqual(self.key, mine)
        self.assertEqual(self.rpc('inbox_list', chat=OTHER)[0], 200)

    def test_other_sites_and_plain_forms_are_refused(self):
        self.assertEqual(self.rpc('inbox_list', Host='evil.example:%d' % self.port)[0], 403)
        self.assertEqual(self.rpc('inbox_list', Origin='https://evil.example')[0], 403)
        self.assertEqual(self.http('GET', '/inbox', Host='localhost.evil.example')[0], 403)
        self.assertEqual(self.http('POST', '/rpc', {'name': 'inbox_list'}, ctype='text/plain')[0], 415)
        self.assertEqual(self.http('POST', '/rpc', ['x'])[0], 400)
        self.assertEqual(self.http('GET', '/side.json')[0], 404)
        self.assertEqual(self.rpc('inbox_list', Origin='http://127.0.0.1:%d' % self.port)[0], 200)

    def test_what_types_into_the_chat_is_not_served(self):
        mid = self.send('hi')
        for name in ('inbox_reserve', 'inbox_finish', 'inbox_check_auto_handoff', 'inbox_panel'):
            self.assertEqual(self.rpc(name, {'id': mid, 'mode': 'manual', 'status': 'submitted'})[0], 403)
        self.assertEqual(self.status(mid), 'pending')

    def test_deliver_beside_the_chat_reaches_it_through_the_stop_hook(self):
        mid = self.send('给这个对话')
        self.assertFalse(self.rpc('inbox_approve', {'id': mid})[1].get('isError'))
        self.assertIn('给这个对话', self.hook('stop', {'status': 'completed', 'loop_count': 0})['followup_message'])

    def test_the_page_knows_whether_the_bar_in_the_chat_runs_and_takes_its_theme(self):
        snap = self.rpc('inbox_list')[1]['structuredContent']
        self.assertEqual(snap['views'], {'panel': False, 'side': True, 'listener': False})
        self.tool('inbox_list', {'chat': CHAT, 'theme': 'dark'})
        snap = self.rpc('inbox_list')[1]['structuredContent']
        self.assertEqual((snap['views'], snap['theme']), ({'panel': True, 'side': True, 'listener': False}, 'dark'))
        self.assertIn(b'<html data-theme="dark">', self.http('GET', '/inbox')[1])

    def test_the_address_survives_a_restart_and_a_second_window_takes_over(self):
        url, first = self.url, self.procs[0]
        self.open_panel()
        self.assertEqual(self.url, url)
        self.stop(first)
        deadline = time.time() + 15
        while True:
            try:
                self.assertEqual(self.rpc('inbox_list')[0], 200)
                break
            except OSError:
                self.assertLess(time.time(), deadline, 'no process took the page over')
                time.sleep(0.3)
        self.stop(self.procs[1])
        self.open_panel()
        self.assertEqual(self.url, url)

    def test_only_a_session_link_from_the_inbox_is_opened(self):
        self.assertTrue(self.rpc('inbox_open', {'session': 'nobody'})[1]['isError'])


class NativePanelTests(World):
    def test_the_panel_page_is_served_as_utf8_and_holds_no_key(self):
        self.hook('beforeMCPExecution', {'tool_name': 'inbox_panel'})
        result = self.tool('inbox_panel')
        self.assertEqual(result['structuredContent']['chat'], CHAT)
        uri = result['_meta']['ui']['resourceUri']
        self.env.update(PYTHONIOENCODING='ascii', PYTHONUTF8='0')
        page = self.mcp({'id': 1, 'method': 'resources/read', 'params': {'uri': uri}})[0]['result']['contents'][0]
        self.assertIn('手动', page['text'])
        self.assertNotIn(json.loads((self.runtime / 'cursor' / 'side.json').read_text())['secret'], page['text'])

    def test_manual_and_reenable_revoke_old_reserved_auto_without_disabling_new_auto(self):
        self.hook('sessionStart', {})
        mid = self.send('original')
        grant = self.tool('auto_enable', {'chat': CHAT})['structuredContent']['auto']['epoch']
        self.assertFalse(self.tool('inbox_reserve', {'chat': CHAT, 'id': mid, 'mode': 'auto', 'epoch': grant}).get('isError'))
        args = {'chat': CHAT, 'id': mid, 'epoch': grant}
        self.assertTrue(self.tool('inbox_check_auto_handoff', args)['structuredContent']['checked'])
        self.tool('auto_disable', {'chat': CHAT})
        self.assertTrue(self.tool('inbox_check_auto_handoff', args)['isError'])
        newer = self.tool('auto_enable', {'chat': CHAT})['structuredContent']['auto']['epoch']
        self.assertNotEqual(newer, grant)
        self.assertTrue(self.tool('auto_disable', {'chat': CHAT, 'epoch': grant})['isError'])
        self.assertEqual(self.store.snapshot(CHAT)['auto']['epoch'], newer)
        self.assertFalse(self.tool('inbox_finish', {'chat': CHAT, 'id': mid, 'status': 'unknown'}).get('isError'))
        self.assertEqual(self.status(mid), 'unknown')


class NewWindowTests(World):
    """The new Agents Window: hooks only from ~/.cursor/hooks.json, no MCP App in the chat, listen.py wakes the chat."""

    def setUp(self):
        super().setUp()
        self.listeners = []

    def tearDown(self):
        for out in self.listeners:
            out.kill()
            out.wait()
            out.stdout.close()
        super().tearDown()

    def listener(self):
        out = subprocess.Popen([sys.executable, str(ROOT / 'bin' / 'listen.py'), CHAT], stdout=subprocess.PIPE, encoding='utf-8', env=self.env)
        self.listeners.append(out)
        self.assertIn('listens', out.stdout.readline())
        return out

    def open_inbox(self, version):
        self.hook('beforeMCPExecution', {'tool_name': 'MCP:inbox_panel', 'cursor_version': version})
        return self.tool('inbox_panel')['content'][0]['text']

    def test_only_the_new_window_is_asked_for_a_listener_and_only_once(self):
        self.assertNotIn('listen.py', self.open_inbox('3.35.19'))
        text = self.open_inbox('headless')
        self.assertIn('listen.py ' + CHAT, text)
        self.assertIn('notify_on_output', text)
        self.listener()
        self.assertNotIn('listen.py', self.open_inbox('headless'))
        self.assertNotIn('listen.py', self.open_inbox('3.35.19'))

    def test_listener_brings_in_what_the_user_let_in_and_nothing_while_the_agent_works(self):
        self.hook('sessionStart', {})
        out = self.listener()
        self.hook('beforeSubmitPrompt', {'prompt': 'x'})
        waiting, first = self.send('not approved'), self.send('你好 approved')
        self.tool('inbox_approve', {'chat': CHAT, 'id': first})
        time.sleep(3)
        self.assertEqual(self.status(first), 'pending')
        self.hook('stop', {'status': 'aborted', 'loop_count': 0})
        self.assertEqual(out.stdout.readline(), 'AGENT_INBOX_MESSAGE %s\n' % first)
        lines = []
        while not lines or lines[-1] != 'AGENT_INBOX_END\n':
            lines.append(out.stdout.readline())
        self.assertIn('你好 approved', ''.join(lines))
        self.assertEqual((self.status(first), self.status(waiting)), ('submitting', 'pending'))
        self.assertTrue(self.busy())
        self.hook('stop', {'status': 'completed', 'loop_count': 0})
        self.assertEqual((self.status(first), self.status(waiting)), ('submitted', 'pending'))

    def test_listener_brings_in_auto_messages_and_leaves_them_to_a_bar_in_the_chat(self):
        self.hook('sessionStart', {})
        self.tool('auto_enable', {'chat': CHAT})
        self.assertEqual(self.store.consumer(CHAT)['consumer'], 'unknown')
        out = self.listener()
        time.sleep(1)
        self.assertEqual(self.store.consumer(CHAT)['consumer'], 'live')
        self.tool('inbox_list', {'chat': CHAT})  # the bar in the chat runs
        mid = self.send('auto')
        time.sleep(3)
        self.assertEqual(self.status(mid), 'pending')
        (self.runtime / 'cursor' / ('view-panel-%s' % CHAT)).unlink()
        self.assertEqual(out.stdout.readline(), 'AGENT_INBOX_MESSAGE %s\n' % mid)

    def test_the_listener_ends_with_the_shell_that_ran_it(self):
        code = ('import subprocess,sys,time\n'
                'p=subprocess.Popen(sys.argv[1:],stdout=subprocess.PIPE)\nprint(p.pid,p.stdout.readline(),flush=True)\ntime.sleep(60)')
        shell = subprocess.Popen([sys.executable, '-c', code, sys.executable, str(ROOT / 'bin' / 'listen.py'), CHAT],
                                 stdout=subprocess.PIPE, encoding='utf-8', env=self.env)
        self.listeners.append(shell)
        self.assertIn('listens', shell.stdout.readline())
        seen = self.runtime / 'cursor' / ('view-listener-%s' % CHAT)
        shell.kill()
        shell.wait()
        time.sleep(3)
        mid = self.send('after Cursor closed')
        self.store.approve(mid, CHAT)
        last = seen.read_text()
        time.sleep(6)
        self.assertEqual((self.status(mid), seen.read_text()), ('pending', last))

    def test_a_second_listener_ends_at_once(self):
        self.listener()
        again = subprocess.run([sys.executable, str(ROOT / 'bin' / 'listen.py'), CHAT], capture_output=True, encoding='utf-8', env=self.env, timeout=10)
        self.assertEqual((again.returncode, again.stdout), (0, 'Agent Msg Inbox already listens for this chat.\n'))


class InstallTests(unittest.TestCase):
    def install(self, home, *more):
        dest = Path(home) / '.cursor' / 'plugins' / 'local' / 'agent-inbox'
        return dest, subprocess.run([sys.executable, str(ROOT / 'install.py'), '--store-code', STORE_CODE, '--runtime', str(Path(home) / 'inbox'),
                                     '--dest', str(dest), *more], capture_output=True, encoding='utf-8', timeout=60)

    def test_install_adds_user_hooks_once_and_keeps_other_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = str(Path(tmp).resolve())
            path = Path(tmp) / '.cursor' / 'hooks.json'
            path.parent.mkdir()
            other = {'version': 1, 'hooks': {'stop': [{'command': 'other-tool'}], 'afterFileEdit': [{'command': 'fmt'}]}}
            path.write_text(json.dumps(other))
            for _ in range(2):
                dest, result = self.install(tmp)
                self.assertEqual(result.returncode, 0, result.stderr)
            hooks = json.loads(path.read_text())['hooks']
            self.assertEqual(hooks['afterFileEdit'], other['hooks']['afterFileEdit'])
            self.assertEqual([len(hooks[e]) for e in ('stop', 'sessionStart', 'beforeSubmitPrompt', 'postToolUse', 'beforeMCPExecution')], [2, 1, 1, 1, 1])
            self.assertEqual((hooks['stop'][0], hooks['stop'][1]['loop_limit']), ({'command': 'other-tool'}, 10))
            self.assertEqual(json.loads((path.parent / 'hooks.json.before-agent-inbox').read_text()), other)
            env = dict(os.environ, AGENT_MSG_DELIVERY_NO_NOTIFY='1', AGENT_MSG_DELIVERY_HOME=str(Path(tmp) / 'home'))
            state = Path(tmp) / 'inbox' / 'cursor' / ('chat-%s.json' % CHAT)

            def run(command):
                return subprocess.run(command, shell=True, input=json.dumps({'conversation_id': CHAT}), capture_output=True, encoding='utf-8', env=env, timeout=20)
            # The plugin's own hook leaves the event to the one in hooks.json, which does the work.
            own = json.loads((dest / 'hooks' / 'hooks.json').read_text())['hooks']['beforeSubmitPrompt'][0]['command']
            self.assertEqual(json.loads(run(own).stdout), {'continue': True})
            self.assertFalse(state.exists())
            ours = hooks['beforeSubmitPrompt'][0]['command']
            self.assertEqual(json.loads(run(ours).stdout), {'continue': True})
            self.assertTrue(json.loads(state.read_text())['busy'])
            # Without the plugin the hook does nothing; exit code 2 would block every prompt.
            (dest / 'bin' / 'hook.py').unlink()
            self.assertEqual(run(ours).returncode, 0)

    def test_install_does_not_touch_a_hooks_file_it_cannot_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp).resolve() / '.cursor' / 'hooks.json'
            path.parent.mkdir()
            path.write_text('{not json')
            _dest, result = self.install(path.parent.parent)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(path.read_text(), '{not json')

    def test_install_writes_absolute_hook_paths_and_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'agent-inbox'
            result = subprocess.run([sys.executable, str(ROOT / 'install.py'), '--store-code', STORE_CODE,
                                     '--runtime', str(Path(tmp) / 'inbox'), '--dest', str(dest)],
                                    capture_output=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            hooks = json.loads((dest / 'hooks' / 'hooks.json').read_text())
            self.assertEqual(sorted(hooks['hooks']), sorted(['sessionStart', 'beforeSubmitPrompt', 'postToolUse', 'beforeMCPExecution', 'stop']))
            self.assertIn(str(dest.resolve() / 'bin' / 'hook.py'), hooks['hooks']['stop'][0]['command'])
            self.assertEqual(hooks['hooks']['stop'][0]['loop_limit'], 10)
            self.assertEqual(json.loads((dest / 'config.json').read_text())['runtime'], str((Path(tmp) / 'inbox').resolve()))
            self.assertTrue((dest / '.cursor-plugin' / 'plugin.json').exists())
            self.assertFalse((dest / 'bin' / '__pycache__').exists())


if __name__ == '__main__':
    unittest.main()
