"""Native sleep recovery preserves original consent, not global always-on Auto."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import inbox_store
from hosts.pull_mcp import server


class NativeAutoResumeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='native-auto-resume-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.store = inbox_store.Store(self.root)
        self.mid = 'pull-opencode-' + 'a' * 32
        self.store.register_pull('opencode', 'opencode', self.mid, now=100)
        self.message = self.store.add('sender', 'resume fixture', to=self.mid, now=101)
        self.tools = server.InboxTools(inbox_store, self.root, self.mid, 'opencode')

    def bytes(self):
        return self.store.state.read_bytes(), self.store.inbox.read_bytes()

    def operation(self, operation, auth, now):
        return self.store.pull_auto(self.mid, 'opencode', operation,
                                    epoch=auth['epoch'], lease=auth['lease'], now=now)

    def test_expired_original_active_lease_can_resume_but_not_admit_before_resume(self):
        auth = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        before = self.bytes()
        self.assertEqual(self.operation('state', auth, 200)['state'], 'off')
        with self.assertRaises(inbox_store.Refused): self.operation('heartbeat', auth, 200)
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_reserve(self.mid, 'opencode', self.message['id'], 'auto',
                                    epoch=auth['epoch'], lease=auth['lease'], now=200)
        self.assertEqual(before, self.bytes())
        resumed = self.operation('resume', auth, 200)
        self.assertEqual(resumed, auth)
        with self.store._locked():
            _, state = self.store._load()
            auto = state['auto'][self.mid]
            self.assertEqual(auto['nativeHeartbeat'], 200)
            self.assertEqual(auto['heartbeat'], 200)
            self.assertEqual(auto['enabledAt'], 110)
            self.assertEqual(state['autoEpoch'][self.mid], auth['epoch'])
        reserved = self.store.pull_reserve(self.mid, 'opencode', self.message['id'], 'auto',
                                          epoch=auth['epoch'], lease=auth['lease'], now=201)
        self.assertEqual(reserved['status'], 'submitting')
        # The normal admission TTL remains exactly 30 seconds after recovery.
        later = self.store.add('sender', 'later fixture', to=self.mid, now=202)
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_reserve(self.mid, 'opencode', later['id'], 'auto',
                                    epoch=auth['epoch'], lease=auth['lease'], now=230)

    def test_expired_current_owner_can_manually_disable_and_never_resume(self):
        auth = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        result = self.operation('disable', auth, 200)
        self.assertEqual(result['state'], 'off')
        self.assertGreater(result['epoch'], auth['epoch'])
        before = self.bytes()
        for operation in ('resume', 'heartbeat', 'disable'):
            with self.assertRaises(inbox_store.Refused): self.operation(operation, auth, 201)
            self.assertEqual(before, self.bytes())
        with self.assertRaises(inbox_store.Refused):
            self.store.pull_reserve(self.mid, 'opencode', self.message['id'], 'auto',
                                    epoch=auth['epoch'], lease=auth['lease'], now=201)

    def test_manual_disable_revokes_original_consent_permanently(self):
        auth = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        self.operation('disable', auth, 111)
        before = self.bytes()
        with self.assertRaises(inbox_store.Refused): self.operation('resume', auth, 200)
        self.assertEqual(before, self.bytes())
        self.assertEqual(self.store.pull_auto(self.mid, 'opencode', 'state', now=201)['state'], 'off')

    def test_old_or_other_token_cannot_touch_replacement_even_after_sleep(self):
        old = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        current = self.store.pull_auto(self.mid, 'opencode', 'enable', now=120)
        before = self.bytes()
        for operation in ('resume', 'heartbeat', 'disable'):
            for auth in (old, dict(current, lease=old['lease']), dict(current, epoch=old['epoch'])):
                with self.subTest(operation=operation, auth=auth['epoch']):
                    with self.assertRaises(inbox_store.Refused): self.operation(operation, auth, 200)
                    self.assertEqual(before, self.bytes())
        self.assertEqual(self.operation('resume', current, 201), current)

    def test_no_registration_or_front_desk_claim_on_resume_or_bad_identity(self):
        auth = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        with self.store._locked():
            _, state = self.store._load()
            sessions = json.dumps(state['sessions'], sort_keys=True)
            front = json.dumps({k:v for k,v in state.items() if 'desk' in k.lower()}, sort_keys=True)
        for mid, host in ((self.mid, 'copilot'), ('pull-opencode-'+'b'*32, 'opencode')):
            before = self.bytes()
            with self.assertRaises(inbox_store.Refused):
                self.store.pull_auto(mid, host, 'resume', epoch=auth['epoch'], lease=auth['lease'], now=200)
            self.assertEqual(before, self.bytes())
        self.operation('resume', auth, 200)
        with self.store._locked():
            _, state = self.store._load()
            self.assertEqual(json.dumps(state['sessions'], sort_keys=True), sessions)
            self.assertEqual(json.dumps({k:v for k,v in state.items() if 'desk' in k.lower()}, sort_keys=True), front)

    def test_views_do_not_expose_private_token_or_resume_without_credentials(self):
        auth = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        self.operation('resume', auth, 200)
        for tool in ('agent_msg_view', 'agent_msg_settings', 'agent_msg_list'):
            result = self.tools.call(tool, {})
            self.assertNotIn(auth['lease'], json.dumps(result))
            self.assertNotIn('nativeLease', json.dumps(result))
        with self.assertRaises(server.RpcError): self.tools.call('agent_msg_auto', {'operation':'resume'})
        with self.assertRaises(server.RpcError):
            self.tools.call('agent_msg_auto', {'operation':'resume', **{k:auth[k] for k in ('epoch','lease')}, 'sessionId':'other'})
        self.assertEqual(self.store.pull_auto(self.mid, 'opencode', 'state', now=201)['state'], 'off')

    def test_resume_tool_contract_and_clock_or_pause_fail_closed(self):
        auth = self.store.pull_auto(self.mid, 'opencode', 'enable', now=110)
        before = self.bytes()
        with self.assertRaises(inbox_store.Refused): self.operation('resume', auth, 109)
        self.assertEqual(before, self.bytes())
        with patch.object(inbox_store.time, 'time', return_value=200):
            result = self.tools.call('agent_msg_auto', {'operation':'resume', 'epoch':auth['epoch'], 'lease':auth['lease']})
        self.assertEqual(result['structuredContent'], {'auto':auth})
        definition = next(tool for tool in server.UI_TOOLS if tool['name']=='agent_msg_auto')
        self.assertIn('resume', definition['inputSchema']['properties']['operation']['enum'])
        self.assertEqual(definition['_meta']['ui']['visibility'], ['app'])
        with self.store._locked():
            _, state = self.store._load()
            state['auto'][self.mid]['state'] = 'paused'
            self.store._save_state(state)
        before = self.bytes()
        with self.assertRaises(inbox_store.Refused): self.operation('resume', auth, 300)
        self.assertEqual(before, self.bytes())
