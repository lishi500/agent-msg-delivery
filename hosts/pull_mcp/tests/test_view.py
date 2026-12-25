"""Read-only UI snapshot and exact-message isolation, using synthetic mailboxes."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'core'))
import inbox_store

spec = importlib.util.spec_from_file_location('pull_view_server', ROOT / 'hosts/pull_mcp/server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class PullViewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='agent-msg-pull-view-')
        self.addCleanup(temporary.cleanup)
        self.runtime = Path(temporary.name).resolve()
        self.store = inbox_store.Store(self.runtime)
        self.host = 'copilot'
        self.mid = 'pull-copilot-' + 'a' * 32
        self.other = 'pull-workbuddy-' + 'b' * 32
        self.store.register_pull('copilot', self.host, self.mid)
        self.store.register_pull('workbuddy', 'workbuddy', self.other)
        self.tools = server.InboxTools(inbox_store, self.runtime, self.mid, self.host)

    def populate(self):
        pending = [self.store.add('writer', 'pending %d' % i, to=self.mid) for i in range(25)]
        recent = []
        for i in range(35):
            item = self.store.add('writer', 'finished %d' % i, to=self.mid)
            if i % 3 == 0:
                self.store.dismiss(item['id'], self.mid)
            else:
                self.store.reserve(item['id'], self.mid, 'manual')
                self.store.finish(item['id'], 'submitted' if i % 3 == 1 else 'unknown', thread_id=self.mid)
            recent.append(item)
        outside = self.store.add('other', 'hidden elsewhere', to=self.other)
        unaddressed = self.store.add('writer', 'hidden unaddressed')
        return pending, recent, outside, unaddressed

    def test_view_is_bounded_ordered_and_old_pending_apis_remain_pending_only(self):
        pending, recent, outside, unaddressed = self.populate()
        before = self.store.state.read_bytes(), self.store.inbox.read_bytes()
        result = self.tools.call('agent_msg_view', {})
        view = result['structuredContent']
        self.assertEqual(json.loads(result['content'][0]['text']), view)
        self.assertEqual(view['session'], {'name': 'copilot', 'host': 'copilot'})
        self.assertEqual(view['unaddressed'], [])
        self.assertEqual(view['remaining'], 5)
        self.assertEqual(view['pendingCount'], 25)
        self.assertEqual(view['nextAutoId'], pending[0]['id'])
        self.assertTrue(all(x['autoEligible'] for x in view['messages'][:20]))
        self.assertFalse(any(x['autoEligible'] for x in view['messages'][20:]))
        self.assertEqual([x['id'] for x in view['messages'][:20]], [x['id'] for x in pending[:20]])
        self.assertEqual([x['id'] for x in view['messages'][20:]], [x['id'] for x in reversed(recent[-30:])])
        self.assertNotIn(outside['id'], str(view))
        self.assertNotIn(unaddressed['id'], str(view))
        old = self.tools.call('agent_msg_list', {})
        self.assertNotIn('structuredContent', old)
        self.assertEqual([x['id'] for x in json.loads(old['content'][0]['text'])['messages']], [x['id'] for x in pending[:20]])
        self.assertTrue(self.tools.call('agent_msg_read', {'id': recent[-1]['id']})['isError'])
        # Exact lookup may read an addressed message outside the displayed cap.
        for message in (pending[-1], recent[0]):
            response = self.tools.call('agent_msg_message', {'id': message['id']})
            self.assertEqual(response['structuredContent']['message']['id'], message['id'])
        self.assertEqual(before, (self.store.state.read_bytes(), self.store.inbox.read_bytes()))

    def test_expired_submitting_projects_to_unknown_without_requeue_or_writes(self):
        stale = self.store.add('writer', 'stale submitting', to=self.mid)
        self.store.pull_reserve(self.mid, self.host, stale['id'], now=1)
        before = self.store.state.read_bytes(), self.store.inbox.read_bytes()
        expires = 1 + inbox_store.SUBMITTING_TTL
        self.assertEqual(self.store.pull_view(self.mid, self.host, now=expires - 1)[1][0]['status'], 'submitting')
        name, messages = self.store.pull_view(self.mid, self.host, now=expires)
        self.assertEqual(name, 'copilot')
        self.assertEqual(messages[0]['status'], 'unknown')
        self.assertEqual(messages[0]['outcomeReason'], 'reservation-expired')
        view = self.tools.call('agent_msg_view', {})['structuredContent']
        self.assertEqual(view['messages'][0]['status'], 'unknown')
        self.assertEqual(view['pendingCount'], 0)
        self.assertIsNone(view['nextAutoId'])
        self.assertEqual(self.tools.call('agent_msg_message', {'id': stale['id']})['structuredContent']['message']['status'], 'unknown')
        with self.assertRaisesRegex(inbox_store.Refused, 'no retry'):
            self.store.pull_reserve(self.mid, self.host, stale['id'], now=expires)
        self.assertEqual(before, (self.store.state.read_bytes(), self.store.inbox.read_bytes()))
        with self.assertRaisesRegex(inbox_store.Refused, 'expired'):
            self.store.pull_finish(self.mid, self.host, stale['id'], 'submitted', now=expires)
        self.assertEqual(json.loads(self.store.inbox.read_bytes())[0]['status'], 'unknown')

    def test_next_auto_crosses_visible_limit_and_skips_ineligible_items(self):
        fixture = self.runtime / 'attachment.txt'
        fixture.write_text('attachment fixture')
        self.store.add('writer', 'with a file', to=self.mid, files=[fixture])
        self.store.add('writer', 'x' * (96 * 1024), to=self.mid)
        self.store.add('writer', '\\' * (64 * 1024), to=self.mid)
        for i in range(server.LIST_LIMIT):
            item = self.store.add('writer', 'manual %d' % i, to=self.mid)
            self.store.dismiss(item['id'], self.mid)
            self.store.restore(item['id'], self.mid)
        self.store.add('writer', 'unaddressed')
        self.store.add('writer', 'other mailbox', to=self.other)
        view = self.tools.call('agent_msg_view', {})['structuredContent']
        self.assertIsNone(view['nextAutoId'])
        eligible = self.store.add('writer', 'eligible after the cap', to=self.mid)
        view = self.tools.call('agent_msg_view', {})['structuredContent']
        self.assertEqual(len(view['messages']), server.LIST_LIMIT)
        self.assertEqual(view['nextAutoId'], eligible['id'])
        self.assertFalse(any(row['autoEligible'] for row in view['messages']))
        self.assertEqual(self.store.pull_next_auto_id(self.mid, self.host), eligible['id'])

    def test_wrong_host_marker_and_address_fail_closed(self):
        own = self.store.add('writer', 'own', to=self.mid)
        other = self.store.add('writer', 'other', to=self.other)
        loose = self.store.add('writer', 'unaddressed')
        before = self.store.state.read_bytes(), self.store.inbox.read_bytes()
        for wrong in ('not-a-pull-id', self.other):
            with self.assertRaises(inbox_store.Refused):
                self.store.pull_view(wrong, self.host)
        for id in (other['id'], loose['id']):
            self.assertTrue(self.tools.call('agent_msg_message', {'id': id})['isError'])
        with self.assertRaises(server.RpcError):
            self.tools.call('agent_msg_message', {'id': own['id'][:6]})
        with self.assertRaises(server.RpcError):
            self.tools.call('agent_msg_view', {'host': 'workbuddy'})
        self.assertTrue(server.InboxTools(inbox_store, self.runtime, self.mid, 'workbuddy').call('agent_msg_view', {})['isError'])
        self.assertEqual(before, (self.store.state.read_bytes(), self.store.inbox.read_bytes()))
        state = json.loads(self.store.state.read_bytes())
        state['sessions'][self.mid]['pullMailbox'] = 'yes'
        self.store.state.write_text(json.dumps(state))
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_view(self.mid, self.host)

    def test_messages_keep_raw_label_but_allowlist_metadata_and_bound_text(self):
        origin = {'device': 'laptop', 'space': 'team', 'to': 'copilot@desktop', 'displayName': '人看的名',
                  'token': 'never expose', 'path': '/private/path', 'sender': 'raw-agent'}
        raw = 'raw-agent@laptop.team (人看的名)'
        own = self.store.add(raw, '🙂' * 5000, to=self.mid, origin=origin)
        file = self.runtime / 'private.txt'
        file.write_text('private attachment')
        self.store.add('writer', 'attachment', to=self.mid, files=[str(file)])
        self.store.dismiss(own['id'], self.mid)
        result = self.tools.call('agent_msg_message', {'id': own['id']})['structuredContent']['message']
        self.assertEqual(result['sender'], raw)
        self.assertEqual(result['displaySender'], '人看的名')
        self.assertEqual(result['origin'], {'device': 'laptop', 'space': 'team', 'to': 'copilot@desktop'})
        self.assertEqual(result['status'], 'dismissed')
        self.assertEqual(result['seq'], own['seq'])
        self.assertEqual(result['receivedAt'], own['receivedAt'])
        self.assertTrue(result['truncated'])
        self.assertLessEqual(len(result['body'].encode('utf-8')), server.MAX_BODY_BYTES)
        view = self.tools.call('agent_msg_view', {})['structuredContent']
        for message in view['messages']:
            self.assertNotIn('attachments', message)
            self.assertNotIn('body', message)
        self.assertNotIn('never expose', str(view))
        self.assertNotIn('/private/path', str(view))
        self.assertNotIn('private attachment', str(view))

    def test_metadata_byte_limits_are_separate_from_lazy_body(self):
        item = self.store.add('s' * 1000, '🙂' * 5000, to=self.mid,
                              origin={'device': 'd' * 1000, 'space': 't' * 1000, 'to': 'a' * 1000})
        view = self.tools.call('agent_msg_view', {})['structuredContent']['messages'][0]
        self.assertEqual(len(view['sender'].encode('utf-8')), 128)
        self.assertLessEqual(len(view['displaySender'].encode('utf-8')), 64)
        self.assertLessEqual(len(view['preview'].encode('utf-8')), 256)
        self.assertEqual({key: len(value.encode('utf-8')) for key, value in view['origin'].items()},
                         {'device': 64, 'space': 32, 'to': 128})
        self.assertNotIn('body', view)
        detail = self.tools.call('agent_msg_message', {'id': item['id']})['structuredContent']['message']
        self.assertLessEqual(len(detail['body'].encode('utf-8')), 16 * 1024)
        self.assertTrue(detail['truncated'])

    def test_ui_tools_are_app_only_when_available_including_workbuddy_legacy(self):
        for host, capabilities in [('copilot', {'extensions': {server.UI_EXTENSION: {'mimeTypes': [server.UI_MIME]}}}),
                                   ('workbuddy', {})]:
            mid = self.mid if host == 'copilot' else self.other
            rpc = server.MCPServer(server.InboxTools(inbox_store, self.runtime, mid, host))
            rpc.dispatch('initialize', {'protocolVersion': '2025-11-25', 'capabilities': capabilities})
            listed = {x['name']: x for x in rpc.dispatch('tools/list', {})['tools']}
            for name in ('agent_msg_view', 'agent_msg_message'):
                self.assertEqual(listed[name]['_meta']['ui']['visibility'], ['app'])
                self.assertTrue(listed[name]['annotations']['readOnlyHint'])
            for name in ('agent_msg_list', 'agent_msg_read'):
                self.assertNotIn('_meta', listed[name])
            self.assertEqual(rpc.dispatch('tools/call', {'name': 'agent_msg_view'})['structuredContent']['session']['host'], host)
