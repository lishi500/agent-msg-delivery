import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
import health_watch
from inbox_store import Store


class HealthWatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agent-msg-health-test-')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'installation with spaces'
        self.root = self.home / 'inbox'
        self.env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.home), AGENT_INBOX_RUNTIME=str(self.root),
                        AGENT_MSG_DELIVERY_RELAY_CONFIG='', AGENT_MSG_DELIVERY_NO_NOTIFY='1', PYTHONDONTWRITEBYTECODE='1')

    def cli(self, *args, module='connector.py', installed=False):
        location = (self.home / 'core' if installed else CORE) / module
        return subprocess.run([sys.executable, str(location), *args], env=self.env, text=True,
                              encoding='utf-8', capture_output=True, timeout=10)

    def choose(self, session='reader'):
        store = Store(self.root)
        self.thread = store.register_named(session, host='claude', now=100)
        return store

    def file_fingerprint(self):
        return {str(p.relative_to(self.home)): (p.stat().st_mtime_ns, p.read_bytes()) if p.is_file() else None
                for p in self.home.rglob('*')}

    def test_empty_health_inbox_and_watch_never_create_a_store(self):
        for args in [('health', '--json'), ('status', '--offline'), ('sessions',),
                     ('watch', 'reader', '--max-wait', '0'), ('inbox', 'reader')]:
            result = self.cli(*args)
            self.assertNotIn('Traceback', result.stderr)
            self.assertFalse(self.home.exists(), args)
        self.assertEqual(json.loads(self.cli('health', '--json').stdout)['state']['status'], 'uninitialized')

    def test_health_watch_plain_inbox_and_doctor_never_restore_damaged_state(self):
        store = self.choose()
        pending = store.add('example-sender', 'example-message', to=self.thread, now=103)
        (self.root / 'state.bak').write_bytes(store.state.read_bytes())
        store.state.write_bytes(bytes(10270))
        before = self.file_fingerprint()
        result = self.cli('health', '--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report['state']['status'], 'recoverable')
        self.assertEqual(report['state']['managedBackup'], 'verified')
        self.assertEqual(report['state']['manualBackup'], 'valid_unmanaged')
        self.assertEqual(report['inbox']['pending'], 1)
        self.assertEqual(report['sessions'], [])
        observer = self.cli('watch', 'reader', '--max-wait', '0')
        self.assertEqual(observer.returncode, 1)
        self.assertEqual(json.loads(observer.stdout), {'event': 'store_unavailable'})
        self.assertNotIn(pending['id'], observer.stdout)
        self.assertNotEqual(self.cli('inbox', 'reader').returncode, 0)
        self.assertNotEqual(self.cli('sessions').returncode, 0)
        doctor = json.loads(self.cli('--offline', '--json', module='doctor.py').stdout)
        self.assertIn('recoverable', next(check for check in doctor if check['check'] == 'inbox')['detail'])
        self.assertEqual(before, self.file_fingerprint())

    def test_cli_registration_does_not_claim_desk_or_prove_consumer_activity(self):
        result = self.cli('register', 'example-reader', '--address-only')
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads((self.root / 'state.json').read_text(encoding='utf-8'))
        self.assertIsNone(state.get('frontDesk'))
        report = json.loads(self.cli('health', '--json').stdout)
        entry, = report['sessions']
        self.assertTrue(entry['connectorMaintainsRegistration'])
        self.assertEqual(entry['activity'], 'unknown')
        self.assertEqual(entry['auto'], 'off')

    def test_health_is_local_only_and_reports_only_safe_semantics(self):
        store = self.choose()
        store.set_spaces(['test-space'])
        store.set_profile(self.thread, summary='sensitive-summary', now=104)
        store.add('peer', 'never-print-body', to=self.thread, now=105)
        store.add('peer', 'still-secret', now=110)
        store.record_read(self.thread, now=111)
        config = {'space': 'test-space', 'device': 'demo-device', 'url': 'https://relay.example', 'token': 'never-print-token'}
        self.home.mkdir(exist_ok=True)
        self.home.joinpath('relay.json').write_text(json.dumps(config), encoding='utf-8')
        with patch.dict(os.environ, self.env), patch('relay_client.RelayClient.request', side_effect=AssertionError('no requests')):
            report = health_watch.snapshot(self.root, self.home, now=120)
        self.assertEqual(report['process']['state'], 'stopped')
        self.assertEqual(report['spaces']['test-space']['transport'], 'unknown')
        self.assertEqual(report['inbox']['pending'], 2)
        entry, = report['sessions']
        self.assertEqual((entry['pending'], entry['oldestPendingSeconds'], entry['lastExplicitReadAt']), (1, 15, 111))
        self.assertEqual(entry['spaces']['test-space']['exactAddress'], 'reader@demo-device.test-space')
        self.assertEqual(report['spaces']['test-space']['publication'], 'local_policy_only')
        for raw in ('never-print-body', 'never-print-token', 'https://relay.example', 'sensitive-summary'):
            self.assertNotIn(raw, json.dumps(report))
        self.assertFalse(self.home.joinpath('spaces').exists())

    def test_installed_watch_reads_utf8_and_explicit_read_does_not_finish(self):
        setup = self.cli('--home', str(self.home), module='install.py')
        self.assertEqual(setup.returncode, 0, setup.stderr)
        store = self.choose()
        item = store.add('peer', '中文 synthetic', to=self.thread)
        before = self.file_fingerprint()
        self.env.pop('PYTHONDONTWRITEBYTECODE', None)  # installed diagnostics must also be read-only without this override
        marker = self.home / 'core' / '__pycache__'
        self.assertFalse(marker.exists())
        out = self.cli('watch', 'reader', '--max-wait', '0', installed=True)
        self.assertFalse(marker.exists())
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual([row['event'] for row in map(json.loads, out.stdout.splitlines())], ['watching', 'pending'])
        self.assertIn(item['id'], out.stdout)
        self.assertNotIn('synthetic', out.stdout)
        no_ack = self.cli('inbox', 'reader', installed=True)
        self.assertIn('中文 synthetic', no_ack.stdout)
        self.assertEqual(before, self.file_fingerprint())
        self.assertEqual(self.cli('inbox', 'reader', '--ack-read', installed=True).returncode, 0)
        report = json.loads(self.cli('health', '--json', installed=True).stdout)
        self.assertGreater(report['sessions'][0]['lastExplicitReadAt'], 0)
        self.assertEqual(report['sessions'][0]['pending'], 1)

    def test_continuous_watch_handles_multiple_events_without_rebinding(self):
        store = self.choose()
        first = store.add('peer', 'one', to=self.thread, now=103)
        store.add('peer', 'unaddressed', now=104)
        rows, clock, second = [], [0.0], []

        def step(seconds):
            clock[0] += seconds
            if clock[0] == 1:
                store.mark_read(first['id'], self.thread)
                second.append(store.add('peer', 'two', to=self.thread)['id'])
            if clock[0] == 2:
                # Simulate a different session replacing the original name; a
                # running observer never falls back from its exact bound ID.
                data = json.loads(store.state.read_text(encoding='utf-8'))
                data['sessions']['replacement-id'] = data['sessions'].pop(self.thread)
                store.state.write_text(json.dumps(data), encoding='utf-8')
                store.add('peer', 'wrong target', to='replacement-id')

        result = health_watch.watch(self.root, 'reader', interval=1, max_wait=3, monotonic=lambda: clock[0], sleep=step,
                                    output=lambda row, **kw: rows.append(json.loads(row)))
        self.assertEqual(result, 1)
        self.assertEqual([r['event'] for r in rows], ['watching', 'pending', 'pending', 'no_longer_pending', 'session_unavailable'])
        self.assertEqual([r['id'] for r in rows if r['event'] == 'pending'], [first['id'], second[0]])

    def test_interrupt_exits_cleanly_without_touching_store(self):
        self.choose()
        before = self.file_fingerprint()
        with patch('health_watch.time.sleep', side_effect=AssertionError('injected clock actually used')):
            def interrupt(_):
                raise KeyboardInterrupt
            self.assertEqual(health_watch.watch(self.root, 'reader', sleep=interrupt, output=lambda *args, **kwargs: None), 0)
        self.assertEqual(before, self.file_fingerprint())


if __name__ == '__main__':
    unittest.main()
