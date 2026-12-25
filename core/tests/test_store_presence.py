"""Store write coalescing and separation of CLI reachability from consumer evidence."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inbox_store import HEARTBEAT_WRITE_INTERVAL, ONLINE_SECONDS, PUBLISH_FRESH, Store


class PresenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.now = 1_800_000_000
        self.thread = 't-main-abcdef'

    def state(self):
        return json.loads(self.store.state.read_text(encoding='utf-8'))

    def test_snapshot_only_persists_due_heartbeat_across_store_instances(self):
        s, now, t = self.store, self.now, self.thread
        with patch.object(Store, '_atomic_bytes', wraps=Store._atomic_bytes) as write:
            s.snapshot(t, now=now, host='dsh')
            self.assertEqual(write.call_count, 3)
            s.enable_auto(t, now=now)
            write.reset_mock()
            for delta in range(3, HEARTBEAT_WRITE_INTERVAL, 3):
                Store(s.root).snapshot(t, now=now + delta, host='dsh')
            self.assertEqual(write.call_count, 0)
            s.snapshot(t, now=now + HEARTBEAT_WRITE_INTERVAL, host='dsh')
            self.assertEqual(write.call_count, 3)
        state = self.state()
        self.assertEqual(state['sessions'][t]['lastSeen'], now + HEARTBEAT_WRITE_INTERVAL)
        self.assertEqual(state['auto'][t]['heartbeat'], now + HEARTBEAT_WRITE_INTERVAL)

    def test_snapshot_metadata_and_expired_reservation_persist_immediately(self):
        s, now, t = self.store, self.now, self.thread
        s.snapshot(t, now=now, host='dsh')
        s.snapshot(t, now=now + 1, host='dsh', link='https://example.invalid/current')
        self.assertEqual(self.state()['sessions'][t]['link'], 'https://example.invalid/current')
        s.snapshot(t, now=now + 2, host='claude')
        self.assertEqual(self.state()['sessions'][t]['host'], 'claude')
        msg = s.add('sender', 'test content', to=t, now=now)
        s.reserve(msg['id'], t, 'manual', now=now)
        state = s.state.read_bytes()
        # A just-written heartbeat must not defer repairing the separate inbox.
        with patch.object(s, '_reservation_expiry', return_value=now + 3):
            result = s.snapshot(t, now=now + 3, host='claude')
        self.assertEqual(result['messages'][0]['status'], 'unknown')
        self.assertEqual(json.loads(s.inbox.read_text(encoding='utf-8'))[0]['status'], 'unknown')
        self.assertEqual(s.state.read_bytes(), state)

    def test_owned_reachability_does_not_signal_consumer_presence(self):
        s, now = self.store, self.now
        t = s.register_named('cli-worker', now=now)
        s.set_front_desk(t, now=now)
        self.assertEqual(s.published(now=now)[0]['state'], 'unknown')
        later = now + PUBLISH_FRESH + 1
        self.assertEqual(s.published(now=later), [])
        with patch.object(s, '_save_state', wraps=s._save_state) as save:
            self.assertEqual(s.touch_owned(now=later), 1)
            self.assertEqual(s.touch_owned(now=later + HEARTBEAT_WRITE_INTERVAL - 1), 1)
            save.assert_called_once()
        row = self.state()['sessions'][t]
        self.assertEqual(row['lastSeen'], now)
        self.assertEqual(row['connectorSeenAt'], later)
        self.assertNotIn('lastReadAt', row)
        remote, = s.published(now=later)
        self.assertTrue(remote['front'])
        self.assertEqual((remote['state'], remote['seen']), ('unknown', None))
        self.assertEqual(s.route('', now=later), (t, None))
        s.record_read(t, now=later + 1)
        remote, = s.published(now=later + 2)
        self.assertEqual((remote['state'], remote['seen']), ('online', later + 1))
        self.assertEqual(s.touch_owned(now=later + 1 + ONLINE_SECONDS), 1)
        remote, = s.published(now=later + 1 + ONLINE_SECONDS)
        self.assertEqual((remote['state'], remote['seen']), ('away', later + 1))


if __name__ == '__main__':
    unittest.main()
