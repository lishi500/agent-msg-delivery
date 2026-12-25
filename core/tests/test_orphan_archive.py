import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))
from inbox_store import Store


class OrphanArchive(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'inbox'
        self.store = Store(self.root)
        self.old = self.store.register_named('old-target')
        self.still = self.store.register_named('still-here', now=100)
        self.item = self.store.add('sender', 'private payload', to=self.old)
        self.good = self.store.add('sender', 'still pending', to=self.still)
        self.unaddressed = self.store.add('sender', 'unaddressed')
        with self.store._locked():
            _, state = self.store._load()
            del state['sessions'][self.old]
            self.store._save_state(state)

    def cli(self, *args):
        env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(self.root.parent), AGENT_INBOX_RUNTIME=str(self.root), AGENT_MSG_DELIVERY_RELAY_CONFIG='', AGENT_MSG_DELIVERY_NO_NOTIFY='1')
        return subprocess.run([sys.executable, str(CORE/'connector.py'), *args], env=env,
                              capture_output=True, encoding='utf-8', timeout=10)

    def test_preview_then_archive_without_deleting_anything(self):
        original = self.store.inbox.read_bytes()
        p = self.cli('orphans')
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.store.inbox.read_bytes(), original)
        self.assertNotIn('private payload', p.stdout)
        self.assertEqual([r['id'] for r in json.loads(p.stdout)['candidates']], [self.item['id']])
        p = self.cli('orphans', '--archive', self.item['id'])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)['archived'], [self.item['id']])
        rows = {r['id']: r for r in json.loads(self.store.inbox.read_bytes())}
        self.assertEqual(rows[self.item['id']]['body'], 'private payload')
        self.assertIs(rows[self.item['id']]['noAuto'], True)
        self.assertEqual(rows[self.good['id']]['status'], 'pending')
        self.assertEqual(rows[self.unaddressed['id']]['status'], 'pending')
        self.assertEqual(json.loads(self.cli('message', self.item['id'], '--json').stdout)['status'], 'archived_orphan')
        self.assertEqual(json.loads(self.cli('orphans').stdout)['candidates'], [])

    def test_mixed_batch_and_restored_target_refuse_without_writes(self):
        baseline = self.store.inbox.read_bytes()
        p = self.cli('orphans', '--archive', self.item['id'], self.good['id'])
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.store.inbox.read_bytes(), baseline)
        self.assertEqual(self.store.register_named('old-target'), self.old)
        p = self.cli('orphans', '--archive', self.item['id'])
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.store.inbox.read_bytes(), baseline)

    def test_corrupt_state_is_not_recovered_by_preview_or_archive(self):
        bad = bytes(10270)
        self.store.state.write_bytes(bad)
        baseline = self.store.inbox.read_bytes()
        for args in ((), ('--archive', self.item['id'])):
            self.assertNotEqual(self.cli('orphans', *args).returncode, 0)
        self.assertEqual(self.store.state.read_bytes(), bad)
        self.assertEqual(self.store.inbox.read_bytes(), baseline)
