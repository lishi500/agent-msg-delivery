"""observe.py: delivery latency per mode/target, unknown results, and the snapshot log."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import observe  # noqa: E402
from inbox_store import Store  # noqa: E402


class ObserveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / 'inbox'
        self.store = Store(self.root)
        self.now = 1_800_000_000
        self.store.snapshot('t-claude-1', now=self.now, host='claude')
        self.store.rename('t-claude-1', 'cl', now=self.now)
        p = patch.dict('os.environ', {'AGENT_MSG_DELIVERY_HOME': str(self.home)})
        p.start()
        self.addCleanup(p.stop)

    def test_latency_is_received_to_taken_and_unknowns_are_listed(self):
        a = self.store.add('peer', 'one', to='cl', now=self.now)
        b = self.store.add('peer', 'two', to='cl', now=self.now)
        self.store.reserve(a['id'], 't-claude-1', 'manual', now=self.now + 4)
        self.store.finish(a['id'], 'submitted', now=self.now + 5)
        self.store.reserve(b['id'], 't-claude-1', 'manual', now=self.now + 100)
        self.store.finish(b['id'], 'unknown', now=self.now + 101, reason='dropped')
        r = observe.report(self.root, 1, now=self.now + 200)
        self.assertEqual(r['taken'], 2)
        self.assertEqual(r['byTarget']['cl']['max'], 100.0)
        self.assertEqual([u['id'] for u in r['unknown']], [b['id']])
        self.assertEqual([x['id'] for x in r['over60s']], [b['id']])

    def test_looking_never_repairs_a_damaged_store(self):
        self.store.add('peer', 'one', to='cl', now=self.now)
        (self.root / 'state.json').write_text('{broken', encoding='utf-8')
        self.assertEqual(observe.report(self.root, 1, now=self.now + 5)['stillWaiting'], 1)
        observe.snapshot(self.root, now=self.now + 5)
        self.assertEqual((self.root / 'state.json').read_text(encoding='utf-8'), '{broken')

    def test_snapshot_is_written_to_a_daily_log_and_read_back(self):
        rec = observe.snapshot(self.root, now=self.now)
        path = observe.write(self.root, rec)
        self.assertTrue(path.name.startswith('observe-') and path.parent == self.home / 'observe')
        if sys.platform != 'win32':
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(observe.read_records(self.root, self.now - 1)), 1)


if __name__ == '__main__':
    unittest.main()
