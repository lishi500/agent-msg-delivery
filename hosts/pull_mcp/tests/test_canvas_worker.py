import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from core import inbox_store
from hosts.pull_mcp import server
from hosts.pull_mcp.canvas_delivery import CanvasDelivery


class CanvasWorkerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = inbox_store.Store(Path(temporary.name))
        self.mid = 'pull-copilot-' + 'd' * 32
        self.store.register_pull('copilot', 'copilot', self.mid)
        self.channel, self.host = socket.socketpair()
        self.addCleanup(self.channel.close)
        self.addCleanup(self.host.close)
        self.tools = server.InboxTools(inbox_store, self.store.root, self.mid, 'copilot')

    def fake_worker(self):
        worker = CanvasDelivery(self.tools, self.channel, start_worker=False)
        self.addCleanup(worker.close)
        calls = []
        available = [True]
        def request(fields, admit=None):
            if admit is not None and not admit():
                raise ValueError('Cancelled before handoff')
            calls.append(fields)
            if fields['method'] == 'status':
                return {'ok': True, 'available': available[0]}
            _, messages = self.store.pull_view(self.mid, 'copilot')
            message = next(m for m in messages if m['id'] == fields['messageId'])
            self.assertEqual(message['status'], 'submitting')
            return {'ok': True, 'messageId': 'admitted'}
        worker._request = request
        return worker, calls, available

    def test_ui_state_and_heartbeat_do_not_send_or_renew(self):
        worker, calls, _ = self.fake_worker()
        message = self.store.add('sender', 'not submitted by UI read', to=self.mid)
        self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['state'], 'off')
        enabled = worker.auto_call({'operation': 'enable'})['auto']
        with self.store._locked():
            _, state = self.store._load()
            before = state['auto'][self.mid]['nativeHeartbeat']
        for operation in ('state', 'heartbeat'):
            self.assertEqual(worker.auto_call({'operation': operation})['auto']['lease'], enabled['lease'])
        with self.store._locked():
            _, state = self.store._load()
            self.assertEqual(state['auto'][self.mid]['nativeHeartbeat'], before)
        self.assertEqual([c['method'] for c in calls], ['status'])
        self.assertEqual(self.store.pull_view(self.mid, 'copilot')[1][0]['status'], 'pending')
        worker.worker_tick()
        self.assertEqual(self.store.pull_view(self.mid, 'copilot')[1][0]['status'], 'submitted')
        worker.worker_tick()
        self.assertEqual(sum(c['method'] == 'deliver' for c in calls), 1)

    def test_expired_same_owner_resumes_only_after_fresh_sdk_status(self):
        worker, calls, available = self.fake_worker()
        auto = worker.auto_call({'operation': 'enable'})['auto']
        with self.store._locked():
            _, state = self.store._load()
            state['auto'][self.mid]['nativeHeartbeat'] = time.time() - 60
            self.store._save_state(state)
        self.store.add('sender', 'after UI background suspension', to=self.mid)
        available[0] = False
        worker.worker_tick()
        self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['state'], 'paused')
        self.assertEqual(self.store.pull_view(self.mid, 'copilot')[1][0]['status'], 'pending')
        available[0] = True
        worker.worker_tick()
        self.assertEqual(self.store.pull_view(self.mid, 'copilot')[1][0]['status'], 'submitted')
        self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['lease'], auto['lease'])
        self.assertEqual(sum(c['method'] == 'deliver' for c in calls), 1)

    def test_replaced_lease_cannot_resume_or_disable_new_owner(self):
        worker, calls, _ = self.fake_worker()
        old = worker.auto_call({'operation': 'enable'})['auto']
        new = self.store.pull_auto(self.mid, 'copilot', 'enable')
        self.store.add('sender', 'another owner must handle this', to=self.mid)
        worker.worker_tick()
        self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['state'], 'paused')
        self.assertFalse(any(c['method'] == 'deliver' for c in calls))
        worker.close()
        self.assertEqual(self.store.pull_auto(self.mid, 'copilot', 'state', epoch=new['epoch'], lease=new['lease'])['state'], 'active')
        self.assertNotEqual(old['lease'], new['lease'])

    def test_unknown_send_pauses_without_retry_or_retrying_another_pending_message(self):
        worker, calls, _ = self.fake_worker()
        original = worker._request
        def uncertain(fields, admit=None):
            if admit is not None and not admit():
                raise ValueError('Cancelled before handoff')
            if fields['method'] == 'deliver':
                calls.append(fields)
                return {'ok': False, 'uncertain': True}
            return original(fields)
        worker._request = uncertain
        worker.auto_call({'operation': 'enable'})
        first = self.store.add('sender', 'unknown outcome', to=self.mid)
        second = self.store.add('sender', 'do not continue after uncertainty', to=self.mid)
        worker.worker_tick()
        self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['state'], 'paused')
        for _ in range(3):
            worker.worker_tick()
        messages = {m['id']: m for m in self.store.pull_view(self.mid, 'copilot')[1]}
        self.assertEqual(messages[first['id']]['status'], 'unknown')
        self.assertEqual(messages[second['id']]['status'], 'pending')
        self.assertEqual(sum(c['method'] == 'deliver' for c in calls), 1)

    def test_state_and_disable_are_responsive_while_sdk_send_is_blocked(self):
        worker, calls, _ = self.fake_worker()
        first = self.store.add('sender', 'in flight', to=self.mid)
        second = self.store.add('sender', 'must stay pending after Manual', to=self.mid)
        enabled = worker.auto_call({'operation': 'enable'})['auto']
        entered, release = threading.Event(), threading.Event()
        original = worker._request
        def blocked(fields, admit=None):
            if fields['method'] == 'deliver':
                if admit is not None and not admit():
                    raise ValueError('Cancelled')
                entered.set()
                self.assertTrue(release.wait(2))
                calls.append(fields)
                return {'ok': True, 'messageId': 'admitted-before-cancel'}
            return original(fields, admit=admit)
        worker._request = blocked
        thread = threading.Thread(target=worker.worker_tick)
        thread.start()
        try:
            self.assertTrue(entered.wait(1))
            started = time.monotonic()
            self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['state'], 'active')
            self.assertEqual(worker.auto_call({'operation': 'disable', 'epoch': enabled['epoch'], 'lease': enabled['lease']})['auto']['state'], 'off')
            self.assertLess(time.monotonic() - started, .2)
        finally:
            release.set()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        worker.worker_tick()
        states = {m['id']: m['status'] for m in self.store.pull_view(self.mid, 'copilot')[1]}
        self.assertEqual(states[first['id']], 'submitted')
        self.assertEqual(states[second['id']], 'pending')
        self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['state'], 'off')
        self.assertEqual(sum(c['method'] == 'deliver' for c in calls), 1)

    def test_cancelled_queued_handoff_never_writes_to_private_sdk_channel(self):
        worker = CanvasDelivery(self.tools, self.channel, start_worker=False)
        self.addCleanup(worker.close)
        worker._status = lambda: True
        lease = worker.auto_call({'operation': 'enable'})['auto']
        message = self.store.add('sender', 'queued behind slow private I/O', to=self.mid)
        waiting = threading.Event()
        original = worker._send
        def queued(*args, **kwargs):
            waiting.set()
            return original(*args, **kwargs)
        worker._send = queued
        worker.lock.acquire()
        thread = threading.Thread(target=worker.worker_tick)
        thread.start()
        try:
            self.assertTrue(waiting.wait(1))
            self.assertEqual(worker.auto_call({'operation': 'disable', 'epoch': lease['epoch'], 'lease': lease['lease']})['auto']['state'], 'off')
        finally:
            worker.lock.release()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.host.settimeout(.01)
        with self.assertRaises(socket.timeout):
            self.host.recv(4096)
        result = next(m for m in self.store.pull_view(self.mid, 'copilot')[1] if m['id'] == message['id'])
        self.assertEqual(result['status'], 'unknown')
        self.assertEqual(worker.auto_call({'operation': 'state'})['auto']['state'], 'off')

    def test_slow_enable_status_cannot_reenable_after_manual_cancel(self):
        worker, _, _ = self.fake_worker()
        entered, release = threading.Event(), threading.Event()
        original = worker._request
        def blocked(fields, admit=None):
            entered.set()
            self.assertTrue(release.wait(2))
            return original(fields, admit=admit)
        worker._request = blocked
        responses = []
        thread = threading.Thread(target=lambda: responses.append(worker.auto_call({'operation': 'enable'})))
        thread.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertEqual(worker.auto_call({'operation': 'disable'})['auto']['state'], 'off')
        finally:
            release.set()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(responses[0]['auto']['state'], 'off')
        self.assertFalse(worker.desired)
        self.assertIsNone(worker.auto_lease)

    def test_old_send_failure_cannot_clear_a_new_explicit_auto_grant(self):
        worker, _, _ = self.fake_worker()
        self.store.add('sender', 'old in flight', to=self.mid)
        old = worker.auto_call({'operation': 'enable'})['auto']
        entered, release = threading.Event(), threading.Event()
        original = worker._request
        def blocked(fields, admit=None):
            if fields['method'] == 'deliver':
                if admit is not None and not admit():
                    raise ValueError('Cancelled')
                entered.set()
                self.assertTrue(release.wait(2))
                return {'ok': False, 'uncertain': True}
            return original(fields, admit=admit)
        worker._request = blocked
        thread = threading.Thread(target=worker.worker_tick)
        thread.start()
        try:
            self.assertTrue(entered.wait(1))
            worker.auto_call({'operation': 'disable', 'epoch': old['epoch'], 'lease': old['lease']})
            new = worker.auto_call({'operation': 'enable'})['auto']
        finally:
            release.set()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        current = worker.auto_call({'operation': 'state'})['auto']
        self.assertEqual(current['state'], 'active')
        self.assertEqual(current['lease'], new['lease'])
        self.assertNotEqual(current['lease'], old['lease'])

    def test_daemon_delivers_without_any_renderer_poll(self):
        sent = threading.Event()
        stop = threading.Event()
        self.host.settimeout(.1)
        def sdk():
            pending = b''
            while not stop.is_set():
                try:
                    block = self.host.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not block:
                    break
                pending += block
                while b'\n' in pending:
                    line, pending = pending.split(b'\n', 1)
                    request = json.loads(line)
                    if request['method'] == 'status':
                        reply = {'id': request['id'], 'ok': True, 'available': True}
                    else:
                        reply = {'id': request['id'], 'ok': True, 'messageId': 'native-admitted'}
                        sent.set()
                    self.host.sendall(json.dumps(reply).encode() + b'\n')
        thread = threading.Thread(target=sdk)
        thread.start()
        finished = threading.Event()
        class DoneWorker(CanvasDelivery):
            def _deliver(inner, *args, **kwargs):
                try:
                    return super()._deliver(*args, **kwargs)
                finally:
                    finished.set()
        worker = DoneWorker(self.tools, self.channel, interval=.02, timeout=1)
        try:
            worker.auto_call({'operation': 'enable'})
            message = self.store.add('sender', 'no renderer timers required', to=self.mid)
            self.assertTrue(sent.wait(15))
            self.assertTrue(finished.wait(15))
            # Renderer state queries are independent from in-flight SDK waits.
            state = worker.auto_call({'operation': 'state'})
            self.assertTrue(state['workerOwned'])
            actual = next(m for m in self.store.pull_view(self.mid, 'copilot')[1] if m['id'] == message['id'])
            self.assertEqual(actual['status'], 'submitted')
            self.assertEqual(actual['attempt']['mode'], 'auto')
        finally:
            worker.close()
            stop.set()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertFalse(worker.worker.is_alive())
