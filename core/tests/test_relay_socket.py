import base64
import hashlib
import select
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import connector
import relay_socket
from relay_client import RelayClient, RelayError
from relay_socket import MAGIC, Doorbell

CFG = {'space': 'work', 'url': 'https://relay.example', 'device': 'local', 'token': 'test-secret-value'}
RING, PROBE = b'\x81\x10{"type":"inbox"}', b'\x81\x10{"type":"probe"}'


class Server:
    """One WebSocket handshake on a local port; then the test holds the relay's end of the connection."""
    def __init__(self, test, answer=None, tail=b''):
        self.listener = socket.create_server(('127.0.0.1', 0)) if hasattr(socket, 'create_server') else socket.socket()
        if not hasattr(socket, 'create_server'):
            self.listener.bind(('127.0.0.1', 0))
            self.listener.listen(1)
        self.url = 'http://127.0.0.1:%d' % self.listener.getsockname()[1]
        self.answer, self.tail, self.request, self.conn = answer, tail, b'', None
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()
        test.addCleanup(self.close)

    def serve(self):
        self.conn, _ = self.listener.accept()
        self.conn.settimeout(5)
        while b'\r\n\r\n' not in self.request:
            self.request += self.conn.recv(4096)
        key = [line.split(b': ')[1] for line in self.request.split(b'\r\n') if line.startswith(b'Sec-WebSocket-Key')][0]
        accept = base64.b64encode(hashlib.sha1(key + MAGIC).digest())
        self.conn.sendall(self.answer or b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                                         b'Sec-WebSocket-Accept: ' + accept + b'\r\n\r\n' + self.tail)

    def frame(self):
        head = self.conn.recv(6)
        size = head[1] & 0x7F
        payload = self.conn.recv(size) if size else b''
        return head[0], head[1] >> 7, bytes(b ^ head[2 + i % 4] for i, b in enumerate(payload))

    def close(self):
        self.thread.join(5)
        for s in (self.conn, self.listener):
            if s is not None:
                s.close()


class DoorbellTest(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(relay_socket.urllib.request, 'getproxies', return_value={})
        patcher.start()
        self.addCleanup(patcher.stop)

    def open(self, server, **kwargs):
        bell = Doorbell(RelayClient(server.url, 'the-token'), **kwargs)
        self.addCleanup(bell.close)
        server.thread.join(5)
        return bell

    def test_a_ring_ends_the_wait_and_the_token_travels_in_a_header(self):
        server = Server(self, tail=RING)        # arrived together with the handshake
        bell = self.open(server)
        self.assertEqual(bell.wait(5), {'inbox'})
        self.assertEqual(bell.wait(0.1), set())
        self.assertTrue(server.request.startswith(b'GET /v1/socket HTTP/1.1\r\n'))
        self.assertIn(b'\r\nAuthorization: Bearer the-token\r\n', server.request)
        server.conn.sendall(PROBE + RING)
        self.assertEqual(bell.wait(5), {'inbox', 'probe'})

    def test_split_frames_and_unknown_news(self):
        server = Server(self)
        bell = self.open(server)
        server.conn.sendall(RING[:7])
        self.assertEqual(bell.wait(0.2), set())
        server.conn.sendall(RING[7:])
        self.assertEqual(bell.wait(5), {'inbox'})
        server.conn.sendall(b'\x81\x02hi')      # a later relay's news: look
        self.assertEqual(bell.wait(5), {'inbox'})

    def test_pings_both_ways(self):
        server = Server(self)
        bell = self.open(server)
        server.conn.sendall(b'\x89\x02ok')
        self.assertEqual(bell.wait(0.2), set())
        self.assertEqual(server.frame(), (0x8A, 1, b'ok'))
        bell.heard -= relay_socket.PING_EVERY
        self.assertEqual(bell.wait(0.2), set())
        self.assertEqual(server.frame(), (0x89, 1, b''))
        # Its answer arrived while the connector was busy for longer than the allowance: still alive.
        server.conn.sendall(b'\x8a\x00')
        self.assertTrue(select.select([bell.sock], [], [], 5)[0])   # it has arrived, not only been sent
        bell.pinged -= 60
        self.assertEqual(bell.wait(0.2), set())
        self.assertIsNone(bell.pinged)

    def test_a_silent_connection_is_given_up(self):
        bell = self.open(Server(self))
        bell.heard -= relay_socket.PING_EVERY
        with patch.object(relay_socket, 'PONG_WAIT', 0.2), self.assertRaisesRegex(RelayError, 'timed out'):
            bell.wait(5)

    def test_closed_or_wrong_data(self):
        for data, message in ((b'\x88\x02\x0f\xa1', '4001'), (b'\x01\x02hi', 'unexpected'), (b'\x81\x7f' + b'\x00\x00\x00\x01' * 2, 'unexpected')):
            with self.subTest(data=data):
                server = Server(self, tail=data)
                with self.assertRaisesRegex(RelayError, message):
                    self.open(server).wait(5)
        server = Server(self)
        bell = self.open(server)
        server.conn.close()
        with self.assertRaises(RelayError):
            bell.wait(5)

    def test_refusals(self):
        for answer, status in ((b'HTTP/1.1 401 Unauthorized\r\n\r\n', 401), (b'HTTP/1.1 101 OK\r\nSec-WebSocket-Accept: no\r\n\r\n', None),
                               (b'nonsense\r\n\r\n', None)):
            with self.subTest(answer=answer), self.assertRaises(RelayError) as refused:
                self.open(Server(self, answer))
            self.assertEqual(refused.exception.status, status)
            self.assertNotIn('the-token', str(refused.exception))
        with self.assertRaises(RelayError):
            Doorbell(RelayClient('http://127.0.0.1:9', 'the-token'))

    def test_proxy_settings_are_the_ones_of_the_https_requests(self):
        with patch.object(relay_socket.urllib.request, 'getproxies', return_value={'https': 'http://me:p%40ss@proxy:3128'}), \
             patch.object(relay_socket.urllib.request, 'proxy_bypass', side_effect=lambda host: host == 'local'):
            self.assertEqual(relay_socket._proxy('https', 'relay.example'),
                             ('proxy', 3128, {'Proxy-Authorization': 'Basic ' + base64.b64encode(b'me:p@ss').decode()}))
            self.assertIsNone(relay_socket._proxy('https', 'local'))
        with patch.object(relay_socket.urllib.request, 'getproxies', return_value={'https': 'socks5://proxy:1'}), \
             patch.object(relay_socket.urllib.request, 'proxy_bypass', return_value=False), self.assertRaises(RelayError):
            relay_socket._proxy('https', 'relay.example')


class WorkerTest(unittest.TestCase):
    """The receive loop with a scripted doorbell and a fake clock."""
    def setUp(self):
        self.now, self.takes, self.log = 0, [], []
        self.client = Mock()
        self.client.supports.side_effect = lambda feature, kept=0: feature == 'inboxSocket'
        self.worker = connector.SpaceWorker(CFG, Mock(), 25, lambda: False, clock=lambda: self.now)
        self.worker.stopping = Mock(is_set=lambda: self.now >= self.end, wait=self.pause)
        for p in (patch.object(connector, 'load_spaces', lambda **kwargs: [CFG]), patch.object(threading.Thread, 'start'),
                  patch.object(connector.RelayClient, 'for_space', return_value=self.client),
                  patch.object(connector.random, 'uniform', side_effect=lambda a, b: b),
                  patch.object(connector, 'log', side_effect=lambda text: self.log.append(text)),
                  patch.object(connector, 'take', side_effect=self.take)):
            p.start()
            self.addCleanup(p.stop)

    def pause(self, seconds):
        self.now += seconds
        return False

    def take(self, store, client, cfg, wait, *args, polled=None, **kwargs):
        self.takes.append((self.now, wait))
        self.now += wait
        if self.failures:
            raise self.failures.pop(0)
        polled()
        return 0

    def run_worker(self, bells, end, failures=()):
        """`bells`: what each connection does, as {time: set of rings or an error}, or an error instead of a connection."""
        self.end, self.failures = end, list(failures)
        made = []

        def connect(client):
            script = bells.pop(0) if bells else RelayError('no route')
            if isinstance(script, Exception):
                raise script

            def wait(seconds):
                due = [t for t in sorted(script) if t <= self.now + seconds]
                if not due:
                    self.now += seconds
                    return set()
                self.now = max(self.now, due[0])
                event = script.pop(due[0])
                if isinstance(event, Exception):
                    raise event
                return event
            made.append(Mock(wait=wait))
            return made[-1]

        with patch.object(connector.relay_socket, 'Doorbell', side_effect=connect):
            self.worker.run()
        return made

    def test_the_inbox_is_fetched_on_connect_on_a_ring_and_now_and_then(self):
        bell, = self.run_worker([{40: {'inbox'}}], 1300)
        self.assertEqual(self.takes, [(0, 0), (40, 0), (640, 0), (1240, 0)])
        bell.close.assert_called()

    def test_a_failed_fetch_is_repeated_without_another_ring(self):
        self.run_worker([{40: {'inbox'}}], 100, [RelayError('x', 500), RelayError('x', 500)])
        self.assertEqual(self.takes, [(0, 0), (2, 0), (6, 0), (40, 0)])

    def test_a_steady_socket_is_replaced_at_once_and_the_inbox_looked_at(self):
        self.run_worker([{100: RelayError('closed')}, {}], 200)
        self.assertEqual(self.takes, [(0, 0), (100, 3), (103, 0)])

    def test_polling_covers_until_a_socket_works(self):
        self.run_worker([RelayError('no route'), RelayError('no route'), {}], 60)
        self.assertEqual(self.takes, [(0, 6), (6, 12), (18, 0)])
        self.assertEqual(sum('polling until it works' in line for line in self.log), 1)

    def test_a_socket_that_keeps_breaking_is_tried_less_and_less(self):
        bells = [{1: RelayError('closed')} for _ in range(100)]
        self.run_worker(bells, 3600)
        self.assertLess(100 - len(bells), 20)       # 5 s, 10 s, ... then every 5 or 6 minutes
        self.assertTrue(all(wait >= 1 for at, wait in self.takes if wait))

    def test_older_relays_are_long_polled(self):
        self.client.supports.side_effect = lambda feature, kept=0: False
        self.run_worker([], 100)
        self.assertEqual(self.takes, [(0, 25), (25, 25), (50, 25), (75, 25)])

    def test_a_removed_device_stops(self):
        self.run_worker([RelayError('refused', 401)], 100)
        self.assertTrue(self.worker.removed)
        self.assertEqual(self.takes, [])

    def test_a_probe_ring_is_followed_up_without_fetching_messages(self):
        self.client.supports.side_effect = lambda feature, kept=0: True
        checks = []
        with patch.object(connector, 'confirm_onboarding_probes', side_effect=lambda *a: checks.append(self.now)):
            self.run_worker([{40: {'probe'}, 500: {'inbox'}}], 560)
        self.assertEqual(self.takes, [(0, 0), (500, 0)])
        self.assertEqual(checks[:3], [0, 40, 65])
        self.assertLess(checks[-1], 40 + connector.PROBE_FOLLOW_UP + 1)


if __name__ == '__main__':
    unittest.main()
