"""Native adapter capabilities are scoped to one verified pull mailbox; no real host/model."""
import json
import tempfile
import unittest
from pathlib import Path

from core import inbox_store
from hosts.pull_mcp import server


class NativePullHandoffTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='native-pull-handoff-')
        self.addCleanup(temp.cleanup)
        self.runtime = Path(temp.name).resolve()
        self.store = inbox_store.Store(self.runtime)
        self.mid = 'pull-opencode-' + 'a' * 32
        self.other = 'pull-copilot-' + 'b' * 32
        self.store.register_pull('opencode', 'opencode', self.mid, now=100)
        self.store.register_pull('copilot', 'copilot', self.other, now=100)
        self.message = self.store.add('raw-sender@source', '原始中文正文', to=self.mid, now=101)
        self.tools = server.InboxTools(inbox_store, self.runtime, self.mid, 'opencode')

    def bytes(self):
        return self.store.state.read_bytes(), self.store.inbox.read_bytes()

    def test_manual_reservation_is_bound_exactly_once_and_unknown_cannot_retry(self):
        state = self.store.state.read_bytes()
        reserved = self.store.pull_reserve(self.mid, 'opencode', self.message['id'], now=110)
        self.assertEqual(set(reserved), {'id', 'status', 'deliveryText'})
        self.assertIn('raw-sender@source', reserved['deliveryText'])
        self.assertIn('原始中文正文', reserved['deliveryText'])
        self.assertEqual(reserved['deliveryText'], inbox_store.delivery_text(self.message))
        self.assertEqual(self.store.state.read_bytes(), state, 'reservation must not register/claim a front desk')
        with self.assertRaisesRegex(inbox_store.Refused, 'no retry'):
            self.store.pull_reserve(self.mid, 'opencode', self.message['id'], now=111)
        self.assertEqual(self.store.pull_finish(self.mid, 'opencode', self.message['id'], 'unknown', now=112)['status'], 'unknown')
        self.assertEqual(self.store.pull_finish(self.mid, 'opencode', self.message['id'], 'unknown', now=113)['status'], 'unknown')
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_finish(self.mid, 'opencode', self.message['id'], 'submitted', now=114)
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_reserve(self.mid, 'opencode', self.message['id'], now=115)

    def test_unknown_host_identity_marker_and_unaddressed_refuse_without_writes(self):
        unaddressed = self.store.add('sender', 'unaddressed fixture', now=101)
        foreign = self.store.add('sender', 'foreign fixture', to=self.other, now=101)
        for thread, host, message in ((self.mid, 'copilot', self.message),
                                      ('pull-opencode-'+'c'*32, 'opencode', self.message),
                                      (self.mid, 'opencode', unaddressed),
                                      (self.mid, 'opencode', foreign)):
            before = self.bytes()
            with self.assertRaises(inbox_store.Refused):
                self.store.pull_reserve(thread, host, message['id'], now=110)
            self.assertEqual(self.bytes(), before)
        with self.store._locked():
            _, state = self.store._load()
            state['sessions'][self.mid]['pullMailbox'] = 1
            self.store._save_state(state)
        before = self.bytes()
        with self.assertRaises(inbox_store.Refused): self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        with self.assertRaises(inbox_store.Refused): self.store.pull_reserve(self.mid, 'opencode', self.message['id'], now=110)
        self.assertEqual(self.bytes(), before)

    def test_attachment_and_prompt_limits_refuse_before_reservation(self):
        fixture = self.runtime/'file.txt';fixture.write_text('fixture attachment')
        attached = self.store.add('sender', 'attachment fixture', to=self.mid, files=[str(fixture)], now=101)
        too_large = self.store.add('sender', 'x' * (96*1024), to=self.mid, now=101)
        escaped = self.store.add('sender', '\\' * (64*1024), to=self.mid, now=101)
        for message in (attached, too_large, escaped):
            before = self.bytes()
            with self.assertRaises(inbox_store.Refused):
                self.store.pull_reserve(self.mid, 'opencode', message['id'], now=110)
            self.assertEqual(self.bytes(), before)
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_finish(self.mid, 'opencode', self.message['id'], 'submitted', now=111)

    def test_auto_default_off_explicit_enable_epoch_lease_revocation(self):
        before = self.bytes()
        self.assertEqual(self.store.pull_auto(self.mid, 'opencode', 'state', now=110)['state'], 'off')
        self.assertEqual(self.bytes(), before)
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_reserve(self.mid, 'opencode', self.message['id'], mode='auto', epoch=0, now=110)
        self.assertEqual(self.bytes(), before)
        lease = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        self.assertEqual(lease['state'], 'active')
        self.assertRegex(lease['lease'], '^[0-9a-f]{32}$')
        self.assertEqual(self.store.pull_auto(self.mid, 'opencode', 'state', now=111)['state'], 'off')
        for wrong in ({'epoch':lease['epoch']-1, 'lease':lease['lease']},
                      {'epoch':lease['epoch'], 'lease':'f'*32}):
            before = self.bytes()
            with self.assertRaises(inbox_store.Refused):
                self.store.pull_reserve(self.mid, 'opencode', self.message['id'], mode='auto', now=111, **wrong)
            self.assertEqual(self.bytes(), before)
        credentials = {'epoch':lease['epoch'], 'lease':lease['lease']}
        self.store.pull_auto(self.mid, 'opencode', 'heartbeat', now=120, **credentials)
        reserved = self.store.pull_reserve(self.mid, 'opencode', self.message['id'], mode='auto', now=121, **credentials)
        self.assertEqual(reserved['status'], 'submitting')
        self.store.pull_finish(self.mid, 'opencode', self.message['id'], 'submitted', now=122)
        self.store.pull_auto(self.mid, 'opencode', 'disable', now=123, **credentials)
        self.assertEqual(self.store.pull_auto(self.mid, 'opencode', 'state', now=124, **credentials)['state'], 'off')
        with self.assertRaises(inbox_store.Refused): self.store.pull_auto(self.mid, 'opencode', 'heartbeat', now=124, **credentials)

    def test_two_native_visits_cannot_disable_or_renew_replacement_lease(self):
        first = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        second = self.store.pull_auto(self.mid, 'opencode', 'enable', now=111)
        self.assertNotEqual(first['lease'], second['lease'])
        self.assertGreater(second['epoch'], first['epoch'])
        for operation in ('disable', 'heartbeat'):
            before = self.bytes()
            with self.assertRaises(inbox_store.Refused):
                self.store.pull_auto(self.mid, 'opencode', operation, epoch=first['epoch'], lease=first['lease'], now=112)
            self.assertEqual(self.bytes(), before)
        self.assertEqual(self.store.pull_auto(self.mid, 'opencode', 'state', epoch=second['epoch'], lease=second['lease'], now=113)['state'], 'active')
        before = self.bytes()
        with self.assertRaises(inbox_store.Refused): self.store.pull_auto(self.other, 'opencode', 'disable', epoch=second['epoch'], lease=second['lease'], now=113)
        self.assertEqual(self.bytes(), before)

    def test_expired_lease_cannot_be_kept_alive_by_legacy_snapshot(self):
        lease = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        view = self.store.snapshot(self.mid, host='opencode', now=139)
        self.assertNotIn(lease['lease'], json.dumps(view))
        self.assertNotIn(lease['lease'], json.dumps(self.store.overview()))
        before = self.bytes()
        self.assertEqual(self.store.pull_auto(self.mid, 'opencode', 'state', epoch=lease['epoch'], lease=lease['lease'], now=140)['state'], 'off')
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_reserve(self.mid, 'opencode', self.message['id'], mode='auto', epoch=lease['epoch'], lease=lease['lease'], now=140)
        self.assertEqual(self.bytes(), before)
        self.assertNotIn(lease['lease'], json.dumps(self.tools.call('agent_msg_view', {})))
        self.assertNotIn(lease['lease'], json.dumps(self.tools.call('agent_msg_list', {})))

    def test_native_auto_tool_wrapper_is_off_without_private_lease(self):
        before = self.bytes()
        response = self.tools.call('agent_msg_auto', {'operation':'state'})
        self.assertEqual(response['structuredContent']['auto']['state'], 'off')
        self.assertNotIn('lease', response['structuredContent']['auto'])
        self.assertEqual(self.bytes(), before)
        enabled = self.tools.call('agent_msg_auto', {'operation':'enable'})['structuredContent']['auto']
        self.assertEqual(enabled['state'], 'active')
        self.assertRegex(enabled['lease'], '^[0-9a-f]{32}$')
        without = self.tools.call('agent_msg_auto', {'operation':'state'})['structuredContent']['auto']
        self.assertEqual(without['state'], 'off')
        self.assertNotIn('lease', without)
        disabled = self.tools.call('agent_msg_auto', {'operation':'disable', 'epoch':enabled['epoch'], 'lease':enabled['lease']})
        self.assertEqual(disabled['structuredContent']['auto']['state'], 'off')

    def test_manual_cannot_carry_auto_credentials_and_noauto_cannot_auto_reserve(self):
        lease = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        with self.store._locked():
            msgs, _ = self.store._load();msgs[0]['noAuto'] = True;self.store._write(self.store.inbox, msgs)
        before = self.bytes()
        credentials = {'epoch':lease['epoch'], 'lease':lease['lease']}
        with self.assertRaises(inbox_store.Refused): self.store.pull_reserve(self.mid, 'opencode', self.message['id'], mode='manual', now=111, **credentials)
        with self.assertRaises(inbox_store.Refused): self.store.pull_reserve(self.mid, 'opencode', self.message['id'], mode='auto', now=111, **credentials)
        self.assertEqual(self.bytes(), before)
        self.assertEqual(self.store.pull_reserve(self.mid, 'opencode', self.message['id'], mode='manual', now=111)['status'], 'submitting')

    def test_finished_foreign_or_legacy_attempts_cannot_be_recorded(self):
        self.store.reserve(self.message['id'], self.mid, 'manual', now=110)
        before = self.bytes()
        with self.assertRaises(inbox_store.Refused): self.store.pull_finish(self.mid, 'opencode', self.message['id'], 'submitted', now=111)
        self.assertEqual(self.bytes(), before)

    def test_tools_are_ui_only_and_reject_caller_target_and_bad_mode(self):
        rpc = server.MCPServer(self.tools)
        rpc.dispatch('initialize', {'protocolVersion':'2025-11-25','capabilities':{}})
        tools = {t['name']:t for t in rpc.dispatch('tools/list', {})['tools']}
        for name in ('agent_msg_reserve', 'agent_msg_finish', 'agent_msg_auto'):
            self.assertEqual(tools[name]['_meta']['ui']['visibility'], ['app'])
            self.assertFalse(tools[name]['annotations']['readOnlyHint'])
        for name, args in (('agent_msg_reserve', {'id':self.message['id'],'sessionId':'another'}),
                           ('agent_msg_reserve', {'id':self.message['id'],'mode':'automatic'}),
                           ('agent_msg_reserve', {'id':self.message['id'],'epoch':False}),
                           ('agent_msg_auto', {'operation':'enable','lease':'a'*32}),
                           ('agent_msg_finish', {'id':self.message['id'],'status':'pending'})):
            before = self.bytes()
            with self.assertRaises(server.RpcError): self.tools.call(name, args)
            self.assertEqual(self.bytes(), before)
        reply = self.tools.call('agent_msg_reserve', {'id':self.message['id']})
        self.assertFalse(reply.get('isError', False))
        self.assertLessEqual(len(json.dumps(reply, ensure_ascii=False).encode()),128*1024)
        self.assertEqual(reply['structuredContent']['message']['status'], 'submitting')
        finished = self.tools.call('agent_msg_finish', {'id':self.message['id'],'status':'unknown'})
        self.assertEqual(finished['structuredContent']['message']['status'],'unknown')
        self.assertTrue(self.tools.call('agent_msg_reserve', {'id':self.message['id']}).get('isError'))


if __name__ == '__main__':
    unittest.main()
