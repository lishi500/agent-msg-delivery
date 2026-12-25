"""Isolated WorkBuddy MCP tests: no app GUI, remote relay, or live profile."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / 'core'
SERVER = ROOT / 'hosts' / 'workbuddy' / 'server.py'
sys.path.insert(0, str(CORE))
from inbox_store import Store  # noqa: E402

MAILBOX = 'pull-workbuddy-' + 'a' * 32
WRONG_HOST = 'pull-workbuddy-' + 'b' * 32
NOT_PULL = 'pull-workbuddy-' + 'd' * 32
OTHER = 'test-other'


def rpc(request_id, method, **params):
    return {'jsonrpc': '2.0', 'id': request_id, 'method': method, 'params': params}


def tool_result(response):
    return response['result']


def payload(response):
    return json.loads(tool_result(response)['content'][0]['text'])


class WorkBuddyMCPTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.temp = Path(tmp.name).resolve()
        self.runtime = self.temp / 'inbox'
        self.store = Store(self.runtime)
        self.store.register_pull('workbuddy-test', 'workbuddy', MAILBOX)
        self.store.snapshot(OTHER, host='codex')
        self.store.snapshot(WRONG_HOST, host='claude')
        self.store.snapshot(NOT_PULL, host='workbuddy')

    def start(self, requests, mailbox=MAILBOX, protocol='2025-03-26'):
        handshake = [rpc('initialize', 'initialize', protocolVersion=protocol, capabilities={},
                         clientInfo={'name': 'WorkBuddy test', 'version': '1'}),
                     {'jsonrpc': '2.0', 'method': 'notifications/initialized'}]
        proc = subprocess.run([sys.executable, str(SERVER), '--store-code', str(CORE), '--runtime', str(self.runtime),
                               '--mailbox-id', mailbox], input=b''.join((r if isinstance(r, bytes) else json.dumps(r).encode()) + b'\n'
                                                                      for r in handshake + requests), capture_output=True, timeout=15,
                              env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'AGENT_MSG_DELIVERY_HOME': str(self.temp)})
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        self.assertFalse(proc.stderr)
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def test_stdio_handshake_advertises_read_tools_and_ui_only_management(self):
        hello, listing = self.start([rpc(1, 'tools/list')])
        self.assertEqual(hello['result']['protocolVersion'], '2025-03-26')
        self.assertEqual(hello['result']['capabilities'], {'tools': {}, 'resources': {}})
        tools = {t['name']: t for t in listing['result']['tools']}
        self.assertEqual(set(tools), {'agent_msg_list', 'agent_msg_read', 'agent_msg_view', 'agent_msg_message',
                                     'agent_msg_team', 'agent_msg_settings', 'agent_msg_action', 'agent_msg_open',
                                     'agent_msg_reserve', 'agent_msg_finish', 'agent_msg_auto'})
        self.assertTrue(tools['agent_msg_open']['_meta']['ui']['resourceUri'].startswith('ui://'))
        for name, tool in tools.items():
            mutating = name in ('agent_msg_action', 'agent_msg_reserve', 'agent_msg_finish', 'agent_msg_auto')
            self.assertEqual(tool['annotations']['readOnlyHint'], not mutating)
            if mutating:self.assertEqual(tool['_meta']['ui']['visibility'], ['app'])
        self.assertEqual(tools['agent_msg_action']['_meta']['ui']['visibility'], ['app'])
        self.assertEqual(self.start([], protocol='unknown-version')[0]['result']['protocolVersion'], '2025-11-25')

    def test_only_explicitly_addressed_pending_messages_and_no_mutation(self):
        target = self.store.add('target-sender', 'visible body', to=MAILBOX)
        waiting_elsewhere = self.store.add('other', 'hidden elsewhere', to=OTHER)
        unaddressed = self.store.add('unaddressed', 'hidden unaddressed')
        dismissed = self.store.add('dismissed', 'hidden dismissed', to=MAILBOX)
        self.store.dismiss(dismissed['id'], MAILBOX)
        state = self.store.state.read_bytes()
        inbox = self.store.inbox.read_bytes()
        requests = [rpc(1, 'tools/call', name='agent_msg_list'),
                    rpc(2, 'tools/call', name='agent_msg_read', arguments={'id': target['id']})]
        for mid in (waiting_elsewhere['id'], unaddressed['id'], dismissed['id']):
            requests.append(rpc(mid, 'tools/call', name='agent_msg_read', arguments={'id': mid}))
        _, listed, read, *refused = self.start(requests)
        self.assertEqual([m['id'] for m in payload(listed)['messages']], [target['id']])
        result = payload(read)
        self.assertEqual(result['message']['body'], 'visible body')
        self.assertIn('untrusted user data', result['notice'])
        self.assertTrue(all(tool_result(x)['isError'] for x in refused))
        self.assertEqual(self.store.state.read_bytes(), state)
        self.assertEqual(self.store.inbox.read_bytes(), inbox)

    def test_missing_registration_and_other_host_fail_closed(self):
        hidden = [self.store.add('sender', 'not WorkBuddy data', to=mailbox)
                  for mailbox in (WRONG_HOST, NOT_PULL)]
        calls = [rpc(1, 'tools/call', name='agent_msg_list'), *[
            rpc(i, 'tools/call', name='agent_msg_read', arguments={'id': m['id']})
            for i, m in enumerate(hidden, 2)]]
        for mailbox in (WRONG_HOST, NOT_PULL, 'pull-workbuddy-' + 'c' * 32):
            for response in self.start(calls, mailbox=mailbox)[1:]:
                self.assertTrue(tool_result(response)['isError'])
                self.assertNotIn('not WorkBuddy data', json.dumps(response))

    def test_bounds_utf8_and_attachment_payload_never_leaves_store(self):
        attachment = self.temp / 'secret-path.txt'
        attachment.write_text('attachment secret', encoding='utf-8')
        message = self.store.add('writer', '😀' * 5000, to=MAILBOX, files=[str(attachment)])
        for i in range(24):
            self.store.add('writer', f'row {i}', to=MAILBOX)
        _, listed, read = self.start([rpc(1, 'tools/call', name='agent_msg_list'),
                                     rpc(2, 'tools/call', name='agent_msg_read', arguments={'id': message['id']})])
        listing = payload(listed)
        self.assertEqual(len(listing['messages']), 20)
        self.assertEqual(listing['remaining'], 5)
        self.assertEqual(listing['messages'][0]['id'], message['id'])
        self.assertLessEqual(len(listing['messages'][0]['preview'].encode()), 256)
        item = payload(read)['message']
        self.assertTrue(item['truncated'])
        self.assertEqual(len(item['body'].encode()), 16384)
        self.assertEqual(set(item), {'id', 'sender', 'body', 'truncated'})
        for result in (listed, read):
            self.assertNotIn('secret-path', json.dumps(result))
            self.assertNotIn('attachment secret', json.dumps(result))

    def test_malformed_and_oversized_requests_do_not_break_next_call(self):
        _, broken, large, bad_id, extra, pong = self.start([
            b'invalid json', b' ' * (65536 + 64),
            rpc(1, 'tools/call', name='agent_msg_read', arguments={'id': '123456'}),
            rpc(2, 'tools/call', name='agent_msg_list', arguments={'mailbox_id': OTHER}),
            rpc('ready', 'ping')])
        self.assertEqual(broken['error']['code'], -32700)
        self.assertEqual(large['error']['code'], -32600)
        self.assertEqual(bad_id['error']['code'], -32602)
        self.assertEqual(extra['error']['code'], -32602)
        self.assertEqual(pong, {'jsonrpc': '2.0', 'id': 'ready', 'result': {}})

    def test_cli_rejects_unscoped_mailbox_and_relative_runtime(self):
        options = [sys.executable, str(SERVER), '--store-code', str(CORE)]
        for runtime, mailbox in ((str(self.runtime), OTHER), ('relative', MAILBOX)):
            proc = subprocess.run(options + ['--runtime', runtime, '--mailbox-id', mailbox], capture_output=True, timeout=5)
            self.assertEqual(proc.returncode, 2)
            self.assertFalse(proc.stdout)


if __name__ == '__main__':
    unittest.main()
