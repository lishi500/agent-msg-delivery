import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import connector
import connector_health
from inbox_store import StoreError
from relay_client import RelayError

CFG = {'space': 'work', 'url': 'https://relay.example', 'device': 'local', 'token': 'test-secret-value'}


class Steps:
    """A fake-clock stop event so timeouts/retries cost no wall time."""
    def __init__(self, on_wait):
        self.stop = False
        self.elapsed = 0
        self.delays = []
        self.on_wait = on_wait

    def is_set(self):
        return self.stop

    def set(self):
        self.stop = True

    def wait(self, delay):
        self.delays.append(delay)
        self.elapsed += delay
        self.on_wait(self)
        return self.stop


class DirectoryWorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = [CFG]
        patcher = patch.object(connector, 'load_spaces', lambda **kwargs: self.config)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = 10000
        self.health = connector_health.Health(self.tmp.name, clock=lambda: self.clock)
        self.row = self.health.attach('work')
        self.store = Mock()
        self.client = Mock()
        patcher = patch.object(connector.RelayClient, 'for_space', return_value=self.client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def snapshot(self):
        self.health.flush()
        return connector_health.read(self.tmp.name, pid=os.getpid(), now=self.clock)

    def test_material_changes_publish_early_but_heartbeat_does_not(self):
        directory = {'name': 'target', 'state': 'away', 'listed': True, 'seen': 10}
        sent = []
        self.store.published.side_effect = lambda now, space: [directory.copy()]

        def wait(step):
            self.clock += step.delays[-1]
            directory['seen'] += 1
            if step.elapsed == 2:
                directory['state'] = 'online'
            if step.elapsed == 6:
                directory['front'] = True
            if step.elapsed >= 14:
                step.set()

        event = Steps(wait)
        self.client.put_sessions.side_effect = lambda values: sent.append((event.elapsed, values[0]))
        worker = connector.SpaceWorker(CFG, self.store, 25, lambda: False, self.row, clock=lambda: event.elapsed)
        worker.stopping = event
        worker.publish_loop()
        self.assertEqual([(at, v['state'], v.get('front')) for at, v in sent],
                         [(0, 'away', None), (4, 'online', None), (8, 'online', True)])
        self.assertTrue(all(call.kwargs['space'] == 'work' for call in self.store.published.call_args_list))
        self.assertEqual(self.snapshot()['spaces']['work']['lastPublishedAt'], 10008)
        self.client.inbox.assert_not_called()

    def test_poll_transport_recovers_without_rejoin_and_requests_early_republish(self):
        worker = connector.SpaceWorker(CFG, self.store, 25, lambda: False, self.row)
        self.client.supports.return_value = False
        self.client.inbox.side_effect = [RelayError('timeout, test-secret-value'), []]
        seen = []

        def wait(step):
            if len(step.delays) == 1:
                seen.append(self.snapshot()['spaces']['work'])

        worker.stopping = Steps(wait)

        def take(*args, **kwargs):
            n = real_take(*args, **kwargs)
            worker.stopping.set()
            return n

        real_take = connector.take
        with patch.object(threading.Thread, 'start'), patch.object(connector, 'take', side_effect=take):
            worker.run()
        self.assertEqual(seen[0]['transport'], 'retrying')
        self.assertEqual(seen[0]['lastError']['category'], 'timeout')
        self.assertEqual(worker.stopping.delays, [2])
        self.assertTrue(worker.republish.is_set())
        self.assertEqual(self.snapshot()['spaces']['work']['lastPolledAt'], self.clock)
        self.assertNotIn('test-secret-value', self.health.path.read_text())
        self.client.join.assert_not_called()

    def test_auth_rejection_stops_only_its_space_and_late_success_cannot_override(self):
        self.health.attach('other').ok('poll')
        worker = connector.SpaceWorker(CFG, self.store, 25, lambda: False, self.row)
        self.store.published.return_value = []
        self.client.put_sessions.side_effect = RelayError('nope test-secret-value', 401)
        worker.publish_loop()
        self.assertTrue(worker.removed)
        self.assertTrue(worker.stopping.is_set())
        self.row.ok('poll')
        result = self.snapshot()
        self.assertEqual(result['process']['state'], 'running')
        self.assertEqual(result['spaces']['work']['worker'], 'stopped')
        self.assertEqual(result['spaces']['work']['transport'], 'auth_rejected')
        self.assertEqual(result['spaces']['work']['lastError']['operation'], 'publish')
        self.assertEqual(result['spaces']['other']['transport'], 'connected')
        self.client.join.assert_not_called()

    def test_publish_reply_after_replacement_is_not_reported_as_current(self):
        self.store.published.return_value = []

        def publish(_):
            self.assertTrue(connector.SPACE_TRANSITION_LOCK.acquire(blocking=False))
            try:
                self.config[:] = [dict(CFG, token='replacement')]
                self.health.attach('work')
            finally:
                connector.SPACE_TRANSITION_LOCK.release()

        self.client.put_sessions.side_effect = publish
        worker = connector.SpaceWorker(CFG, self.store, 25, lambda: False, self.row)
        worker.publish_loop()
        self.assertTrue(worker.stopping.is_set())
        current = self.snapshot()['spaces']['work']
        self.assertEqual(current['transport'], 'unverified')
        self.assertIsNone(current['lastPublishedAt'])

    def test_corrupt_local_store_is_separate_from_successful_relay_poll(self):
        self.store.spaces.side_effect = StoreError('bad file containing private path')
        self.client.inbox.return_value = [{'id': '000000000000'}]
        self.client.supports.return_value = False
        worker = connector.SpaceWorker(CFG, self.store, 25, lambda: False, self.row)
        seen = []

        def wait(step):
            seen.append(self.snapshot()['spaces']['work'])
            step.set()

        worker.stopping = Steps(wait)
        with patch.object(threading.Thread, 'start'):
            worker.run()
        self.assertEqual(seen[0]['lastPolledAt'], self.clock)
        self.assertEqual(seen[0]['transport'], 'connected')
        self.assertEqual(seen[0]['store'], 'unreadable')
        self.assertEqual(seen[0]['lastError']['category'], 'store_unreadable')
        self.client.ack.assert_not_called()

    def test_supervisor_recovers_from_startup_store_error_without_restart(self):
        self.store.set_spaces.side_effect = [StoreError('damaged'), None]
        states = []

        def delay(_):
            states.append(connector_health.read(self.tmp.name, pid=os.getpid()))

        with patch.object(connector, 'relay_home', return_value=Path(self.tmp.name)), \
             patch.object(connector.autostart, 'acquire', return_value=True), \
             patch.object(connector.autostart, 'stop_requested', side_effect=[False, False, True]), \
             patch.object(connector.inbox_store, 'Store', return_value=self.store), \
             patch.object(connector, 'SpaceWorker', wraps=connector.SpaceWorker) as create, \
             patch.object(threading.Thread, 'start'), patch.object(connector.time, 'sleep', side_effect=delay):
            self.assertEqual(connector.run(), 0)
        self.assertEqual(create.call_count, 1)
        self.assertEqual(states[0]['process']['state'], 'running')
        self.assertEqual(states[0]['store'], 'unreadable')
        self.assertEqual(states[0]['spaces']['work']['worker'], 'stopped')
        self.assertEqual(states[1]['store'], 'ok')
        self.assertEqual(states[1]['spaces']['work']['worker'], 'running')
        self.assertEqual(connector_health.read(self.tmp.name, pid=None)['process']['state'], 'stopped')

    def test_supervisor_never_restarts_a_rejected_binding_without_config_change(self):
        starts = []
        self.store.published.return_value = []
        self.client.put_sessions.side_effect = RelayError('rejected', 401)

        def start(worker):
            starts.append(worker.key())
            worker.publish_loop()

        def delay(_):
            if len(starts) == 1 and delay.calls == 1:
                self.config[:] = [dict(CFG, token='replacement')]
            delay.calls += 1

        delay.calls = 0
        with patch.object(connector, 'relay_home', return_value=Path(self.tmp.name)), \
             patch.object(connector.autostart, 'acquire', return_value=True), \
             patch.object(connector.autostart, 'stop_requested', side_effect=[False, False, False, True]), \
             patch.object(connector.inbox_store, 'Store', return_value=self.store), \
             patch.object(connector.SpaceWorker, 'start', start), patch.object(connector.time, 'sleep', side_effect=delay), \
             patch.object(connector, 'SPACE_TRANSITION_LOCK', threading.RLock()):
            self.assertEqual(connector.run(), 0)
        self.assertEqual(starts, [connector.space_binding(CFG), connector.space_binding(dict(CFG, token='replacement'))])
        self.client.join.assert_not_called()

    def test_diagnostic_reads_never_create_files_and_only_expose_whitelisted_values(self):
        self.assertEqual(connector_health.read(self.tmp.name)['process']['state'], 'stopped')
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])
        self.row.ok('poll')
        self.health.flush()
        payload = json.loads(self.health.path.read_text())
        payload['spaces']['work']['token'] = CFG['token']
        payload['spaces']['work']['lastError'] = {'category': CFG['token'], 'operation': 'poll', 'at': self.clock}
        self.health.path.write_text(json.dumps(payload))
        original = self.health.path.read_bytes()
        old = connector_health.read(self.tmp.name, pid=os.getpid(), now=self.clock + 31)
        self.assertEqual(old['process']['state'], 'stale')
        self.assertEqual(old['spaces']['work']['transport'], 'unknown')
        self.assertIsNone(old['spaces']['work']['lastError'])
        self.assertNotIn(CFG['token'], json.dumps(old))
        self.assertEqual(self.health.path.read_bytes(), original)
        self.assertEqual(connector_health.read(self.tmp.name, pid=os.getpid()+1, now=self.clock)['spaces'], {})
        unverified = connector_health.read(self.tmp.name, pid=-1, now=self.clock)
        self.assertEqual(unverified['process']['state'], 'unknown')
        self.assertEqual(unverified['process']['unverifiedHeartbeat'], {'pid': os.getpid(), 'updatedAt': self.clock})
        self.assertEqual(unverified['spaces'], {})
        self.assertNotIn('unverifiedHeartbeat', connector_health.read(self.tmp.name, pid=-1, now=self.clock+31)['process'])
