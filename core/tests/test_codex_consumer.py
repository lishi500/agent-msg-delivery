"""Codex-specific Auto consumer expiry and reconnect; no host/network access."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from inbox_store import Refused, Store


class CodexConsumerTests(unittest.TestCase):
    def test_expired_consumer_keeps_preference_but_releases_notifications(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Store(tmp)
            t = 'codex-preview-000abc'
            s.snapshot(t, now=100, host='codex')
            s.enable_auto(t, now=101)
            m = s.add('synthetic', 'ping', to=t, now=103)
            view = s.snapshot(t, now=104, host='codex', auto_consumer=True)['auto']
            self.assertTrue(view['consumerActive'])
            self.assertEqual(s.take_notifications(t, now=105), [])
            manual = s.add('synthetic', 'manual only', to=t, now=105)
            s.dismiss(manual['id'], t, now=105)
            s.restore(manual['id'], t, now=105)
            self.assertEqual([row['id'] for row in s.take_notifications(t, now=105)], [manual['id']])
            held = s.reserve(m['id'], t, 'auto', epoch=view['epoch'], now=106)
            self.assertEqual(held['id'], m['id'])
            queued = s.add('synthetic', 'second', to=t, now=110)
            self.assertTrue(s.snapshot_auto(t, now=193))
            stale = s.snapshot(t, now=194, host='codex')['auto']
            self.assertEqual(stale['state'], 'active')
            self.assertFalse(stale['consumerActive'])
            self.assertIn('offline', stale['pausedReason'])
            with self.assertRaises(Refused):
                s.reserve(queued['id'], t, 'auto', epoch=view['epoch'], now=195)
            self.assertEqual([row['id'] for row in s.take_notifications(t, now=195)], [queued['id']])
            fresh = s.snapshot(t, now=196, host='codex', auto_consumer=True)['auto']
            self.assertTrue(fresh['consumerActive'])
            self.assertGreater(fresh['epoch'], view['epoch'])
            with self.assertRaises(Refused):
                s.resume_reservation(m['id'], t, now=197, check_auto=True)
            self.assertEqual(s.reserve(queued['id'], t, 'auto', epoch=fresh['epoch'], now=197)['id'], queued['id'])
