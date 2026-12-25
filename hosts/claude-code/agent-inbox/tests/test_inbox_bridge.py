"""Exercise the relay bridge with temporary storage and fake relay clients only."""
import importlib.util
import os
import json
import re
import subprocess
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Event
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[4]
BRIDGE = Path(__file__).resolve().parents[1] / 'bin' / 'inbox_bridge.py'


def space(name):
    return {'space': name, 'url': f'https://{name}.test', 'device': name}


class ClaudePackagingTests(unittest.TestCase):
    def test_settings_version_matches_plugin_manifest(self):
        plugin = BRIDGE.parents[1]
        manifest = json.loads((plugin / '.claude-plugin' / 'plugin.json').read_text(encoding='utf-8'))
        hook = (plugin / 'hooks' / 'register.tsx').read_text(encoding='utf-8')
        self.assertEqual(re.findall(r"^const VERSION = '([^']+)'", hook, re.MULTILINE), [manifest['version']])


class ClaudeBridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {'AGENT_INBOX_STORE_CODE': str(ROOT / 'core'), 'AGENT_INBOX_RUNTIME': tmp.name})
        env.start()
        self.addCleanup(env.stop)
        saved_path = sys.path[:]
        self.addCleanup(sys.path.__setitem__, slice(None), saved_path)
        spec = importlib.util.spec_from_file_location('claude_inbox_bridge', BRIDGE)
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)

    def test_a_running_desktop_session_takes_up_a_request_to_start_another(self):
        import watchdog
        root, bridge = os.environ['AGENT_INBOX_RUNTIME'], self.bridge
        with patch.object(bridge, 'spaces', lambda: []), patch.dict(os.environ, {'CLAUDE_CODE_HOST_SESSION_ID': 'local_me'}):
            self.assertIsNone(bridge.main(['snapshot', 'thread-me', 'can-wake'])['wake'])
            watchdog.ask(root, 'local_dead', 'dead', watchdog.time.time())
            self.assertIsNone(bridge.main(['snapshot', 'thread-me'])['wake'], 'only when the app can do it')
            with patch.dict(os.environ, {'CLAUDE_CODE_HOST_SESSION_ID': ''}):
                self.assertIsNone(bridge.main(['snapshot', 'thread-cli', 'can-wake'])['wake'], 'a terminal session')
            self.assertEqual(bridge.main(['snapshot', 'thread-me', 'can-wake'])['wake'], {'session': 'local_dead', 'name': 'dead'})
            self.assertIsNone(bridge.main(['snapshot', 'thread-me', 'can-wake'])['wake'])
            self.assertEqual(bridge.main(['woke', 'thread-me', 'local_dead', 'ok', 'delivery: delivered']), {'recorded': True})
        state, done = watchdog.ask_view(root, 'local_dead')
        self.assertEqual((state, done['detail']), ('started', 'delivery: delivered'))
        self.assertTrue(done['by'].startswith('claude-'))

    def test_team_reads_spaces_concurrently_and_keeps_each_partial_result(self):
        joined = [space('one'), space('two')]
        simultaneous = Barrier(2)
        bridge = self.bridge
        import relay_client

        class FakeClient:
            def __init__(self, name):
                self.name = name

            def me(self):
                simultaneous.wait(timeout=2)
                return {'device': self.name, 'role': 'member'}

            def directory(self):
                if self.name == 'one':
                    raise relay_client.RelayError('offline')
                return [{'name': 'remote'}]

        with patch.object(bridge, 'spaces', return_value=joined), patch.object(bridge, 'client_for', side_effect=lambda cfg: FakeClient(cfg['space'])):
            result = bridge.team(bridge.Store(bridge.RUNTIME), 'session', 0)
        one, two = result['spaces']
        self.assertEqual([one['space'], two['space']], ['one', 'two'])
        self.assertEqual(one['me']['device'], 'one')
        self.assertEqual(one['relayError'], 'offline')
        self.assertEqual(two['machines'][0]['name'], 'remote')

    def test_publishing_happens_concurrently_after_local_commit(self):
        joined = [space('one'), space('two')]
        bridge = self.bridge
        simultaneous = Barrier(2)
        published_spaces = []

        class FakeClient:
            def __init__(self, name):
                self.name = name

            def put_sessions(self, rows):
                simultaneous.wait(timeout=2)
                published_spaces.append(self.name)
                if self.name == 'one':
                    raise OSError('offline')

        store = bridge.Store(bridge.RUNTIME)
        store.snapshot('session', host='claude')
        with patch.object(bridge, 'spaces', return_value=joined), patch.object(bridge, 'client_for', side_effect=lambda cfg: FakeClient(cfg['space'])):
            result = bridge.main(['summary', 'session', 'saved before publish'])
        self.assertEqual(result['profile']['summary'], 'saved before publish')
        self.assertEqual(store.status('session')['summary'], 'saved before publish')
        self.assertFalse(result['published'])
        self.assertCountEqual(published_spaces, ['one', 'two'])

    def test_deadline_returns_fast_spaces_when_another_space_does_not_respond(self):
        bridge = self.bridge
        joined = [space('slow'), space('fast')]
        release = Event()
        stopped = Event()

        def read(cfg):
            if cfg['space'] == 'slow':
                release.wait(3)
                stopped.set()
            return {'space': cfg['space'], 'ok': True}

        try:
            with patch.object(bridge, 'spaces', return_value=joined), patch.object(bridge, 'space_view', side_effect=read), patch.object(bridge, 'RELAY_BUDGET', 0.25):
                view = bridge.team(bridge.Store(bridge.RUNTIME), 'session', 0)
            slow, fast = view['spaces']
            self.assertIn('Timed out', slow['relayError'])
            self.assertEqual(fast, {'space': 'fast', 'ok': True})
            self.assertFalse(stopped.is_set())
        finally:
            release.set()
            self.assertTrue(stopped.wait(2))

    def test_real_store_auto_cutoff_starts_at_zero_and_covers_backlog(self):
        bridge = self.bridge
        store = bridge.Store(bridge.RUNTIME)
        store.snapshot('session', host='claude')
        waiting = store.add('tester', 'already waiting', to='session')
        with patch.object(bridge, 'spaces', return_value=[]):
            auto = bridge.main(['auto-on', 'session'])['auto']
            result = bridge.main(['reserve', 'session', waiting['id'], 'auto', str(auto['epoch'])])
        self.assertEqual(auto['cutoff'], 0)
        self.assertEqual(result['message']['id'], waiting['id'])
        self.assertEqual(result['message']['status'], 'submitting')


    def test_auto_revalidates_after_reservation_and_fails_closed_on_old_core(self):
        bridge = self.bridge
        store = bridge.Store(bridge.RUNTIME)
        store.snapshot('session', host='claude')
        message = store.add('tester', 'automatic delivery', to='session')
        auto = store.enable_auto('session')
        store.reserve(message['id'], 'session', 'auto', epoch=auto['epoch'])
        args = ['check-auto-reservation', 'session', message['id']]
        with patch.object(bridge, 'spaces', return_value=[]):
            self.assertEqual(bridge.main(args), {})
            def legacy_resume(_store, message_id, session_id):
                self.fail('Legacy resume must not be invoked for Auto')
            with patch.object(bridge.Store, 'resume_reservation', legacy_resume):
                with self.assertRaisesRegex(bridge.Refused, 'Update the Agent Msg Delivery core'):
                    bridge.main(args)
            store.disable_auto('session')
            with self.assertRaises(bridge.Refused):
                bridge.main(args)
            result = bridge.main(['finish', 'session', message['id'], 'unknown'])
            self.assertEqual(result['message']['status'], 'unknown')

    def test_finish_is_bound_to_actual_reserving_session(self):
        bridge = self.bridge
        store = bridge.Store(bridge.RUNTIME)
        store.snapshot('owner', host='claude')
        message = store.add('tester', 'unaddressed message')
        store.reserve(message['id'], 'owner', 'manual')
        with patch.object(bridge, 'spaces', return_value=[]):
            with self.assertRaisesRegex(bridge.Refused, 'another session'):
                bridge.main(['finish', 'different', message['id'], 'submitted'])
            result = bridge.main(['finish', 'owner', message['id'], 'submitted'])
        self.assertEqual(result['message']['status'], 'submitted')

    def test_relay_link_must_match_admin_origin_and_path(self):
        bridge = self.bridge
        accepted = 'https://team.test/root/admin#login=example_123'
        self.assertEqual(bridge.relay_web_url(accepted, 'https://team.test:443/root'), accepted)
        loopback = 'http://[::1]:8787/admin#login=example'
        self.assertEqual(bridge.relay_web_url(loopback, 'http://[::1]:8787'), loopback)
        for candidate in ('file:///admin#login=x', 'https://other.test/root/admin#login=x',
                          'https://team.test:444/root/admin#login=x', 'https://x@team.test/root/admin#login=x',
                          'https://team.test/root/admin?value=x#login=x', 'https://team.test/root/other#login=x',
                          'https://team.test/root/admin#login=one&extra=two', 'https://team.test/root/admin#login=x\n'):
            with self.subTest(candidate=candidate), self.assertRaisesRegex(bridge.Refused, 'trusted admin login link'):
                bridge.relay_web_url(candidate, 'https://team.test/root')

    def test_windows_profile_from_known_folder_populates_missing_shell_environment(self):
        profile = r'D:\Users\Read Only User'
        bridge = self.bridge
        with patch.dict(os.environ, {}, clear=True), patch.object(bridge, 'windows_profile', return_value=profile) as lookup:
            self.assertEqual(bridge.bridge_core_paths('nt'), (profile + r'\.agent-msg-delivery\core',) * 2)
            lookup.assert_called_once_with()
            self.assertEqual(os.environ['USERPROFILE'], profile)
            self.assertEqual(os.environ['HOME'], profile)

    def test_windows_preserves_explicit_home_and_store_override_without_profile(self):
        bridge = self.bridge
        home, store = r'D:\data\Inbox', r'E:\tools\Core'
        with patch.dict(os.environ, {'AGENT_MSG_DELIVERY_HOME': home, 'AGENT_INBOX_STORE_CODE': store}, clear=True), patch.object(bridge, 'windows_profile') as lookup:
            self.assertEqual(bridge.bridge_core_paths('nt'), (store, home + r'\core'))
            lookup.assert_not_called()
            self.assertEqual(os.environ['AGENT_MSG_DELIVERY_HOME'], home)
            self.assertNotIn('USERPROFILE', os.environ)

    def test_windows_profile_failure_does_not_infer_home_from_a_claude_ancestor(self):
        bridge = self.bridge
        with patch.dict(os.environ, {}, clear=True), patch.object(bridge, '__file__', r'C:\untrusted\.claude\plugins\bridge.py'):
            for invalid in (None, r'C:relative', r'\not-a-fully-qualified-root'):
                with self.subTest(profile=invalid), patch.object(bridge, 'windows_profile', return_value=invalid):
                    with self.assertRaisesRegex(RuntimeError, 'set AGENT_MSG_DELIVERY_HOME'):
                        bridge.bridge_core_paths('nt')
                    self.assertNotIn('USERPROFILE', os.environ)

    def test_windows_valid_userprofile_does_not_need_known_folder(self):
        bridge = self.bridge
        profile = r'C:\Users\Actual'
        with patch.dict(os.environ, {'USERPROFILE': profile, 'HOME': r'D:\ShellHome'}, clear=True), patch.object(bridge, 'windows_profile') as lookup:
            self.assertEqual(bridge.bridge_core_paths('nt'), (profile + r'\.agent-msg-delivery\core',) * 2)
            lookup.assert_not_called()
            self.assertEqual(os.environ['HOME'], r'D:\ShellHome')

    def test_piped_bridge_preserves_unicode_even_with_legacy_codepage(self):
        bridge = self.bridge
        text = '中文消息 📨'
        store = bridge.Store(bridge.RUNTIME)
        store.snapshot('owner', host='claude')
        msg = store.add('tester', text, to='owner')
        result = subprocess.run([sys.executable, str(BRIDGE), 'reserve', 'owner', msg['id'], 'manual'],
                                env={**os.environ, 'PYTHONIOENCODING': 'cp1252',
                                     'AGENT_MSG_DELIVERY_HOME': str(Path(bridge.RUNTIME) / 'private-home')},
                                capture_output=True, check=True, timeout=10)
        reply = json.loads(result.stdout.decode('utf-8'))
        self.assertTrue(reply['ok'])
        self.assertIn(text, reply['message']['deliveryText'])

    def test_legacy_finish_checks_attempt_owner_even_when_unaddressed(self):
        class LegacyStore:
            def snapshot(self, session_id):
                return {'messages': [], 'unaddressed': [{'id': 'one', 'attempt': {'threadId': 'owner'}}]}

            def finish(self, message_id, status):
                return {'id': message_id, 'status': status}

        bridge = self.bridge
        legacy = LegacyStore()
        with self.assertRaisesRegex(bridge.Refused, 'another session'):
            bridge.finish_delivery(legacy, 'not-owner', 'one', 'submitted')
        self.assertEqual(bridge.finish_delivery(legacy, 'owner', 'one', 'submitted')['status'], 'submitted')
