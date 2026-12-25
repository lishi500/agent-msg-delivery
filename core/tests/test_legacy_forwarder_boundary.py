"""Legacy forwarder files never authorize dispatch in the public connector."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

import connector
import relay_client
from inbox_store import Store


class LegacyForwarderBoundaryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.legacy = self.home / 'forwarders.json'
        self.legacy.write_text('synthetic private token (do not read)', encoding='utf-8')
        self.runtime = self.home / 'inbox'
        self.store = Store(self.runtime)
        self.core_send = str(CORE / 'send.py')
        self.env = {'AGENT_MSG_DELIVERY_HOME': str(self.home), 'AGENT_INBOX_RUNTIME': str(self.runtime),
                    'AGENT_MSG_DELIVERY_RELAY_CONFIG': '', 'AGENT_MSG_DELIVERY_FORWARDERS': '', 'AGENT_MSG_DELIVERY_NO_NOTIFY': '1'}
        self.team = {'space': 'team', 'device': 'localbox'}
        self.other = {'space': 'other', 'device': 'localbox'}

    def dispatch(self, address, configs, *, receipt=False):
        open_file = Path.open

        def guarded_open(path, *args, **kwargs):
            self.assertNotEqual(path, self.legacy, 'legacy config content must never be read')
            return open_file(path, *args, **kwargs)

        stdout = io.StringIO()
        args = [self.core_send, '--to', address] + (['--receipt'] if receipt else []) + ['tester', 'synthetic body']
        with (patch.dict(os.environ, self.env), patch.object(sys, 'argv', args), contextlib.redirect_stdout(stdout),
              patch.object(relay_client, 'load_spaces', return_value=configs), patch.object(Path, 'open', guarded_open),
              patch.object(subprocess, 'Popen', side_effect=AssertionError('no forward command')),
              patch.object(relay_client.RelayClient, 'request', side_effect=AssertionError('no Relay traffic'))):
            try:
                runpy.run_path(self.core_send, run_name='__main__')
            except SystemExit as exc:
                return str(exc), stdout.getvalue()
        return None, stdout.getvalue()

    def test_missing_local_destination_never_becomes_forward_or_fallback(self):
        self.store.set_spaces(['team', 'other'])
        desk = self.store.register_named('desk-demo', space='team')
        self.store.set_front_desk(desk, space='team')
        for address, configs, receipt in [('adapter-demo', [self.team, self.other], False),
                                          ('adapter-demo@localbox.team', [self.team, self.other], True),
                                          ('adapter-demo@localbox', [self.team], False)]:
            with self.subTest(address=address):
                error, output = self.dispatch(address, configs, receipt=receipt)
                self.assertIn('does not use legacy forwarder configuration', error)
                self.assertNotIn('synthetic private token', error)
                self.assertEqual(output, '')
                self.assertFalse(self.store.inbox.exists())

    def test_real_matching_local_name_is_not_shadowed_by_legacy_config(self):
        self.store.set_spaces(['team', 'other'])
        real = self.store.register_named('adapter-demo', space='team')
        error, output = self.dispatch('adapter-demo@localbox.team', [self.team, self.other], receipt=True)
        self.assertIsNone(error)
        self.assertIn('Queued in the local inbox for adapter-demo', output)
        queued, = json.loads(self.store.inbox.read_text(encoding='utf-8'))
        self.assertEqual(queued['to'], real)
        self.assertEqual([row['name'] for row in connector.local_sessions(self.store, space='team')], ['adapter-demo'])
        self.assertNotIn('forward', [row['host'] for row in connector.local_sessions(self.store, space='team')])

    def test_ambiguous_and_unknown_space_not_treated_as_local(self):
        for address, reason in [('adapter-demo@localbox', 'in several spaces'),
                                ('adapter-demo@localbox.missing', 'no space called')]:
            with self.subTest(address=address):
                error, _ = self.dispatch(address, [self.team, self.other])
                self.assertIn(reason, error)
                self.assertNotIn('forwarder configuration', error)
                self.assertFalse(self.store.inbox.exists())


if __name__ == '__main__':
    unittest.main()
