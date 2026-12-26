"""The Cloudflare relay, run locally by `wrangler dev` (workerd, the same runtime as Cloudflare), tested over HTTP and
with the real connector and send.py. Needs `npm install` in server/relay-cloudflare first.

    cd server/relay-cloudflare && python3 -m unittest discover -s tests
"""
import base64
import hashlib
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
CORE = HERE.parents[1] / 'core'
ADMIN = 'test-admin-token-0123456789'
sys.path.insert(0, str(CORE))
import autostart  # noqa: E402
from inbox_store import Store  # noqa: E402
from relay_client import RelayClient, RelayError  # noqa: E402
from relay_socket import Doorbell  # noqa: E402


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@unittest.skipUnless((HERE / 'node_modules' / '.bin' / 'wrangler').exists(), 'run npm install in server/relay-cloudflare')
class CloudflareRelayHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.port = free_port()
        cls.url = 'http://127.0.0.1:%d' % cls.port
        cls.log = open(Path(cls.tmp.name) / 'wrangler.log', 'w')
        cls.proc = subprocess.Popen(
            ['node', str(HERE / 'node_modules' / 'wrangler' / 'bin' / 'wrangler.js'), 'dev', '--local', '--ip', '127.0.0.1', '--port', str(cls.port),
             '--persist-to', str(Path(cls.tmp.name) / 'state'), '--var', 'ADMIN_TOKEN:' + ADMIN,
             '--show-interactive-dev-session=false'],
            cwd=str(HERE), stdout=cls.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            env=dict(os.environ, WRANGLER_SEND_METRICS='false', CI='1'))
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                urllib.request.urlopen(cls.url + '/v1/health', timeout=2).read()
                return
            except OSError:
                time.sleep(0.5)
        cls.tearDownClass()
        raise RuntimeError('wrangler dev did not start; see its log')

    @classmethod
    def tearDownClass(cls):
        if os.name == 'nt':     # terminate() would leave wrangler's own children running
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(cls.proc.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            cls.proc.terminate()
        try:
            cls.proc.wait(20)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.log.close()
        for _ in range(20):     # Windows frees the files a moment after the processes end
            try:
                return cls.tmp.cleanup()
            except OSError:
                time.sleep(0.25)

    # --- helpers -----------------------------------------------------------------------------------------------
    def call(self, method, path, body=None, token=None, timeout=40):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method, headers={'Content-Type': 'application/json'})
        if token:
            req.add_header('Authorization', 'Bearer ' + token)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def invite(self):
        code, out = self.call('POST', '/v1/admin/invite', {'hours': 1, 'uses': 1}, ADMIN)
        self.assertEqual(code, 200, out)
        return out['invite']

    def join(self, name):
        code, out = self.call('POST', '/v1/join', {'invite': self.invite(), 'name': name})
        self.assertEqual(code, 200, out)
        return out['token']

    def pair(self, a, b):
        ta, tb = self.join(a), self.join(b)
        self.call('PUT', '/v1/sessions', {'sessions': [{'name': 'claude-4a6b8c', 'host': 'claude'}]}, ta)
        self.call('PUT', '/v1/sessions', {'sessions': [{'name': 'codex-0f12ab', 'host': 'codex'}]}, tb)
        return ta, tb

    def send(self, token, to, msg_id, body='hello', attachments=None):
        return self.call('POST', '/v1/messages', {'id': msg_id, 'to': to, 'sender': 'codex-frontend', 'body': body,
                                                  'attachments': attachments or []}, token)

    def fresh_relay(self):
        """Revoke every device, so the next to join is master whatever ran before."""
        for d in self.call('GET', '/v1/admin/devices', token=ADMIN)[1]['devices']:
            if not d['revoked']:
                self.call('POST', '/v1/admin/revoke', {'device': d['name']}, ADMIN)

    def join_with(self, inviter, name, role='member'):
        code, inv = self.call('POST', '/v1/invites', {'role': role, 'hours': 1}, inviter)
        self.assertEqual(code, 200, inv)
        code, out = self.call('POST', '/v1/join', {'invite': inv['invite'], 'name': name})
        self.assertEqual(code, 200, out)
        self.assertEqual(out['role'], role)
        return out['token']


class CloudflareRelay(CloudflareRelayHarness):
    # --- tests -------------------------------------------------------------------------------------------------
    def test_health_says_cloudflare(self):
        self.assertEqual(self.call('GET', '/v1/health'), (200, {
            'ok': True, 'version': '0.7.5', 'platform': 'cloudflare',
            'capabilities': {'inboxSocket': True, 'replyOnly': True, 'frontDesk': True, 'webAdmin': True, 'ackReceipts': True, 'onboardingProbes': True},
        }))

    def test_admin_needs_the_secret_and_invites_work_once(self):
        self.assertEqual(self.call('GET', '/v1/admin/devices', token='wrong')[0], 401)
        self.assertEqual(self.call('GET', '/v1/admin/devices')[0], 401)
        code = self.invite()
        self.assertRegex(code, r'^[0-9a-f]{32}$')
        self.assertEqual(self.call('POST', '/v1/join', {'invite': code, 'name': 'a1'})[0], 200)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': code, 'name': 'a2'})[0], 403)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.invite(), 'name': 'a1'})[0], 409)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.invite(), 'name': 'Bad Name'})[0], 400)
        names = [d['name'] for d in self.call('GET', '/v1/admin/devices', token=ADMIN)[1]['devices']]
        self.assertIn('a1', names)

    def test_tokens_display_names_and_directory(self):
        ta, tb = self.pair('b1', 'b2')
        self.assertEqual(self.call('GET', '/v1/me', token=ta)[1]['displayName'], '')
        self.assertEqual(self.call('GET', '/v1/me', token='nope')[0], 401)
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': ' Alex 的\n PC '}, tb)[1]['displayName'], 'Alex 的 PC')
        for bad in ('a@b', 'a\u202eb', 'a\x00b', 'a\ud800b', 42):
            self.assertEqual(self.call('PUT', '/v1/me', {'displayName': bad}, tb)[0], 400, bad)
        devices = {d['name']: d for d in self.call('GET', '/v1/directory', token=ta)[1]['devices']}
        self.assertEqual(devices['b2']['displayName'], 'Alex 的 PC')
        self.assertEqual([s['name'] for s in devices['b2']['sessions']], ['codex-0f12ab'])

    def test_directory_presence_uses_session_observations_without_changing_routes(self):
        observer, peer = self.pair('presence-viewer', 'presence-peer')
        t = time.time()
        sessions = [
            {'name': 'stale-session', 'state': 'online', 'seen': t - 600, 'front': True},
            {'name': 'fresh-session', 'state': 'away', 'seen': t - 5},
            {'name': 'small-skew', 'state': 'online', 'seen': t + 15},
            {'name': 'future-session', 'state': 'online', 'seen': t + 3600},
            {'name': 'legacy-session', 'state': 'online'},
            {'name': 'invalid-session', 'state': 'online', 'seen': 'not-numeric'},
            {'name': 'reply-only', 'state': 'online', 'seen': t, 'listed': False},
        ]
        self.assertEqual(self.call('PUT', '/v1/sessions', {'sessions': sessions}, peer), (200, {'count': len(sessions)}))
        status, out = self.call('GET', '/v1/directory', token=observer)
        self.assertEqual(status, 200)
        device = next(d for d in out['devices'] if d['name'] == 'presence-peer')
        found = {s['name']: s for s in device['sessions']}
        self.assertEqual(device['frontDesk'], 'stale-session')
        self.assertEqual(found['stale-session']['state'], 'away')
        self.assertEqual(found['stale-session']['seen'], t - 600)
        self.assertEqual(found['fresh-session']['state'], 'online')
        self.assertEqual(found['small-skew']['state'], 'online')
        self.assertLess(found['small-skew']['seen'], t + 15)
        for name in ('legacy-session', 'future-session', 'invalid-session'):
            self.assertEqual(found[name]['state'], 'unknown')
            self.assertIsNone(found[name]['seen'])
        self.assertNotIn('reply-only', found)
        self.assertEqual(self.send(observer, 'stale-session@presence-peer', 'a001a001a001')[0], 200)
        self.assertEqual(self.send(observer, '@presence-peer', 'a001a001a002')[0], 200)
        self.assertEqual(self.send(observer, 'reply-only@presence-peer', 'a001a001a003')[0], 200)
        status, inbox = self.call('GET', '/v1/inbox', token=peer)
        self.assertEqual(status, 200)
        self.assertEqual([m['to'] for m in inbox['messages'] if not m['notice']], ['stale-session', '', 'reply-only'])

    def test_display_name_limit_uses_normalized_utf8_bytes(self):
        device = self.join('display-bytes')
        for valid, too_long in (('x' * 64, 'x' * 65), ('中' * 21 + 'x', '中' * 21 + 'xy'),
                                ('😀' * 16, '😀' * 16 + 'x')):
            with self.subTest(valid=valid):
                self.assertEqual(len(valid.encode('utf-8')), 64)
                self.assertEqual(len(too_long.encode('utf-8')), 65)
                padded = '  \n' + valid + '\t  '
                self.assertEqual(self.call('PUT', '/v1/me', {'displayName': padded}, device),
                                 (200, {'device': 'display-bytes', 'displayName': valid}))
                status, out = self.call('PUT', '/v1/me', {'displayName': too_long}, device)
                self.assertEqual((status, out['error']), (400, 'displayName must be at most 64 UTF-8 bytes'))
                self.assertEqual(self.call('GET', '/v1/me', token=device)[1]['displayName'], valid)
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': '\t \n '}, device)[1]['displayName'], '')

    def test_message_lifecycle_dedupe_and_sender_from_token(self):
        ta, tb = self.pair('c1', 'c2')
        status, first = self.send(ta, 'codex-0f12ab@c2', 'aaaa00000001')
        self.assertEqual((status, first['duplicate']), (200, False))
        self.assertEqual(self.send(ta, 'codex-0f12ab@c2', 'aaaa00000001')[1]['duplicate'], True)
        self.assertEqual(self.send(tb, 'claude-4a6b8c@c1', 'aaaa00000001')[0], 409)
        self.assertEqual(self.send(ta, 'nope@c2', 'aaaa00000002')[0], 404)
        self.assertEqual(self.send(ta, 'codex-0f12ab@nowhere', 'aaaa00000003')[0], 404)
        msgs = self.call('GET', '/v1/inbox', token=tb)[1]['messages']
        self.assertEqual([(m['from'], m['to'], m['body']) for m in msgs], [('c1', 'codex-0f12ab', 'hello')])
        self.assertEqual(self.call('POST', '/v1/ack', {'ids': [msgs[0]['id']]}, ta)[1], {'acked': 0})
        self.assertEqual(self.call('POST', '/v1/ack', {'ids': [msgs[0]['id']]}, tb)[1], {'acked': 1})
        self.assertEqual(self.call('GET', '/v1/inbox', token=tb)[1]['messages'], [])
        self.assertEqual(self.send(ta, 'codex-0f12ab@c2', 'aaaa00000001'), (200, dict(first, duplicate=True)))
        self.assertEqual(self.send(tb, 'claude-4a6b8c@c1', 'aaaa00000001')[0], 409)
        self.assertEqual(self.call('POST', '/v1/leave', {}, ta)[0], 200)
        self.assertEqual(self.send(self.join('c1'), 'codex-0f12ab@c2', 'aaaa00000001')[0], 409)
        self.assertEqual(self.call('GET', '/v1/inbox', token=tb)[1]['messages'], [])

    def test_malformed_utf8_does_not_mutate_a_profile(self):
        device = self.join('bad-utf8-fixture')
        req = urllib.request.Request(self.url + '/v1/me', data=b'{"displayName":"synthetic \xff"}', method='PUT',
                                     headers={'Authorization': 'Bearer ' + device, 'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=5).close()
        with caught.exception as error:
            self.assertEqual(error.code, 400)
            self.assertEqual(json.load(error), {'error': 'body must be valid UTF-8'})
        self.assertEqual(self.call('GET', '/v1/me', token=device)[1]['displayName'], '')

    def test_large_attachments_are_chunked_and_come_back_intact(self):
        ta, tb = self.pair('d1', 'd2')
        raw = os.urandom(2500000)  # 2.5 MB: several stored chunks
        ok = [{'name': 'big.bin', 'data': base64.b64encode(raw).decode()}, {'name': '中文.md', 'data': base64.b64encode(b'hi').decode()}]
        self.assertEqual(self.send(ta, 'codex-0f12ab@d2', 'bbbb00000001', attachments=ok)[0], 200)
        atts = self.call('GET', '/v1/inbox', token=tb)[1]['messages'][0]['attachments']
        self.assertEqual([(a['name'], a['size']) for a in atts], [('big.bin', len(raw)), ('中文.md', 2)])
        self.assertEqual(base64.b64decode(atts[0]['data']), raw)
        self.assertEqual(atts[0]['sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(self.send(ta, 'codex-0f12ab@d2', 'bbbb00000002', attachments=[{'name': '../x', 'data': ''}])[0], 400)
        self.assertEqual(self.send(ta, 'codex-0f12ab@d2', 'bbbb00000003', attachments=[{'name': 'a', 'data': '!!no'}])[0], 400)
        big = base64.b64encode(b'x' * (5 * 1024 * 1024 + 1)).decode()
        self.assertEqual(self.send(ta, 'codex-0f12ab@d2', 'bbbb00000004', attachments=[{'name': 'big', 'data': big}])[0], 413)

    def test_empty_attachments_and_byte_bounded_fifo_pages(self):
        mac, win = self.pair('page-source', 'page-target')
        target = 'codex-0f12ab@page-target'
        bad = ({'name': 'empty.txt'}, {'name': 'empty.txt', 'data': None}, {'name': 'empty.txt', 'data': False})
        for index, attachment in enumerate(bad):
            self.assertEqual(self.send(mac, target, f'{index:012x}', attachments=[attachment])[0], 400)
        encoded = base64.b64encode(b'x' * (5 * 1024 * 1024)).decode()
        files = [{'name': 'part-%d.txt' % i, 'data': encoded} for i in range(4)]
        ids = ['ddaa00000001', 'ddaa00000002']
        self.assertEqual(self.send(mac, target, ids[0], body='\"' * (256 * 1024), attachments=files)[0], 200)
        self.assertEqual(self.send(mac, target, ids[1], attachments=files[:1] + [{'name': 'empty.txt', 'data': ''}])[0], 200)
        req = urllib.request.Request(self.url + '/v1/inbox', headers={'Authorization': 'Bearer ' + win})
        for expected in ids:
            with urllib.request.urlopen(req, timeout=40) as res:
                data = res.read()
            self.assertLessEqual(len(data), 32 * 1024 * 1024)
            page = json.loads(data)['messages']
            self.assertEqual([m['id'] for m in page], [expected])
            if expected == ids[0]:
                self.assertEqual([a['data'] for a in page[0]['attachments']], [encoded] * len(files))
            else:
                self.assertEqual(page[0]['attachments'][1], {'name': 'empty.txt', 'data': '', 'size': 0,
                                                             'sha256': hashlib.sha256(b'').hexdigest()})
            self.assertEqual(self.call('POST', '/v1/ack', {'ids': [expected]}, win)[1], {'acked': 1})
        self.assertEqual(self.call('GET', '/v1/inbox', token=win)[1]['messages'], [])

    def test_a_waiting_poll_gets_a_message_at_the_next_check(self):
        # The wait happens in the Worker, which asks the Durable Object every CHECK_EVERY (15) seconds.
        ta, tb = self.pair('e1', 'e2')
        got = {}

        def poll():
            t = time.time()
            got['out'] = self.call('GET', '/v1/inbox?wait=20', token=tb)[1]
            got['took'] = time.time() - t
        th = threading.Thread(target=poll)
        th.start()
        time.sleep(1)
        self.send(ta, 'codex-0f12ab@e2', 'cccc00000001')
        th.join(30)
        self.assertEqual(len(got['out']['messages']), 1)
        self.assertLess(got['took'], 19)

    def test_an_empty_wait_returns_when_it_runs_out(self):
        _, tb = self.pair('e3', 'e4')
        t = time.time()
        status, out = self.call('GET', '/v1/inbox?wait=3', token=tb)
        self.assertEqual((status, out['messages']), (200, []))
        self.assertGreater(time.time() - t, 2.5)
        self.assertEqual(self.call('GET', '/v1/inbox?wait=3')[0], 401)  # no token: refused at once

    def bell(self, token):
        bell = Doorbell(RelayClient(self.url, token))
        self.addCleanup(bell.close)
        return bell

    def test_the_socket_rings_for_messages_probes_and_what_is_left_after_an_ack(self):
        ta, tb = self.pair('s1', 's2')
        self.call('GET', '/v1/inbox', token=tb)
        bell, quiet = self.bell(tb), self.bell(ta)
        self.assertEqual(bell.wait(0.5), set())
        self.assertEqual(self.send(ta, 'codex-0f12ab@s2', 'c' * 16)[0], 200)
        started = time.time()
        self.assertEqual(bell.wait(10), {'inbox'})
        self.assertLess(time.time() - started, 5)
        self.assertEqual(self.send(ta, 'codex-0f12ab@s2', 'c' * 16)[1]['duplicate'], True)
        self.assertEqual(bell.wait(0.5), set())         # a retry of the same message is not news
        self.send(ta, 'codex-0f12ab@s2', 'd' * 16)
        self.assertEqual(bell.wait(10), {'inbox'})
        self.call('POST', '/v1/ack', {'ids': ['c' * 16]}, tb)
        self.assertEqual(bell.wait(10), {'inbox'})      # one still waits
        self.call('POST', '/v1/ack', {'ids': ['d' * 16]}, tb)
        self.assertEqual(bell.wait(0.5), set())
        probe = {'id': 'e' * 16, 'session': 'claude-4a6b8c', 'peer': {'device': 's2', 'session': 'codex-0f12ab'}}
        self.assertEqual(self.call('POST', '/v1/onboarding/probes', probe, ta)[0], 200)
        self.assertEqual(bell.wait(10), {'probe'})
        self.assertEqual(quiet.wait(0.5), set())        # the sender's own machine hears nothing

    def test_the_socket_answers_pings_and_only_rings(self):
        ta, _ = self.pair('p1', 'p2')
        bell = self.bell(ta)
        bell._send(9, b'')
        bell.pinged = bell.clock()
        bell.wait(3)
        self.assertIsNone(bell.pinged)                  # answered
        bell._send(1, b'hello')
        with self.assertRaisesRegex(RelayError, 'closed'):
            bell.wait(10)

    def test_the_socket_needs_a_device_and_ends_with_it(self):
        ta, tb = self.pair('k1', 'k2')
        self.assertEqual(self.call('GET', '/v1/socket', token=ta)[0], 426)
        with self.assertRaises(RelayError) as refused:
            Doorbell(RelayClient(self.url, 'wrong'))
        self.assertEqual(refused.exception.status, 401)
        bell = self.bell(tb)
        self.call('POST', '/v1/admin/revoke', {'device': 'k2'}, ADMIN)
        with self.assertRaisesRegex(RelayError, '4001|closed'):
            for _ in range(5):
                bell.wait(2)
        with self.assertRaises(RelayError) as refused:
            self.bell(tb)
        self.assertEqual(refused.exception.status, 401)

    def test_a_device_keeps_only_its_newest_sockets(self):
        ta, tb = self.pair('n1', 'n2')
        bells = [self.bell(tb) for _ in range(5)]
        with self.assertRaisesRegex(RelayError, 'closed'):
            bells[0].wait(5)
        self.send(ta, 'codex-0f12ab@n2', 'f' * 16)
        for bell in bells[1:]:
            self.assertEqual(bell.wait(10), {'inbox'})

    def test_a_running_connector_gets_messages_at_once_over_the_socket(self):
        homes = {n: Path(self.tmp.name) / ('ws-' + n) for n in ('mac', 'win')}
        threads = {'mac': '01a1a4a2-0000-7000-8000-0000004a6b8d', 'win': '01a1a4a2-0000-7000-8000-0000000f12ac'}
        envs = {n: dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(h), AGENT_INBOX_RUNTIME=str(h / 'inbox'), AGENT_MSG_DELIVERY_NO_NOTIFY='1',
                        AGENT_MSG_DELIVERY_NO_WAKE='1', AGENT_MSG_DELIVERY_RELAY_CONFIG='', PYTHONUTF8='1') for n, h in homes.items()}

        def run(n, script, *args):
            p = subprocess.run([sys.executable, str(CORE / script), *args], env=envs[n], capture_output=True, encoding='utf-8', timeout=90)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            return p.stdout

        for n in homes:
            store = Store(str(homes[n] / 'inbox'))
            store.snapshot(threads[n], host='claude')
            store.rename(threads[n], 'ws-session-' + n)
            run(n, 'connector.py', 'join', '--relay', self.url, '--invite', self.invite(), '--name', 'ws-' + n)
            run(n, 'connector.py', 'share', 'ws-session-' + n)
        log = open(Path(self.tmp.name) / 'ws-connector.log', 'w', encoding='utf-8')
        self.addCleanup(log.close)
        proc = subprocess.Popen([sys.executable, '-u', str(CORE / 'connector.py'), 'run'], env=envs['win'], stdout=log, stderr=log)
        self.addCleanup(proc.wait, 20)
        self.addCleanup(proc.terminate)
        read = lambda: Path(log.name).read_text(encoding='utf-8')  # noqa: E731

        def until(check, seconds, what):
            end = time.time() + seconds
            while not check():
                self.assertLess(time.time(), end, '%s; connector said:\n%s' % (what, read()))
                time.sleep(0.05)

        until(lambda: 'waiting on a WebSocket' in read(), 30, 'no WebSocket')
        time.sleep(1)
        for i in range(3):
            run('mac', 'send.py', '--one-way', '--to', 'ws-session-win@ws-win', 'ws-session-mac', 'over the socket %d' % i)
            sent = time.time()
            until(lambda: read().count(' received ') > i, 10, 'message %d did not arrive' % i)
            self.assertLess(time.time() - sent, 5)      # a long-poll would take up to 15 s
        store = Store(str(homes['win'] / 'inbox'))
        with store._locked():
            self.assertEqual([m['body'] for m in store._load()[0]], ['over the socket %d' % i for i in range(3)])

    def test_revoked_device_is_cut_off_and_its_name_stays_taken(self):
        ta, _ = self.pair('f1', 'f2')
        self.assertEqual(self.call('POST', '/v1/admin/revoke', {'device': 'f1'}, ADMIN)[1], {'revoked': True})
        self.assertEqual(self.call('GET', '/v1/me', token=ta)[0], 401)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.invite(), 'name': 'f1'})[0], 409)

    def test_real_connector_and_send_py_between_two_machines(self):
        homes = {n: Path(self.tmp.name) / n for n in ('mac', 'win')}

        def env(n):
            return dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(homes[n]), AGENT_INBOX_RUNTIME=str(homes[n] / 'inbox'),
                        AGENT_MSG_DELIVERY_NO_NOTIFY='1', AGENT_MSG_DELIVERY_RELAY_CONFIG='')

        def run(n, script, *args):
            p = subprocess.run([sys.executable, str(CORE / script), *args], env=env(n), capture_output=True, text=True, encoding='utf-8', timeout=90)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            return p.stdout

        for n, thread, session in (('mac', '01a1a4a2-0000-7000-8000-0000004a6b8c', 'claude-4a6b8c'),
                                   ('win', '01a1a4a2-0000-7000-8000-0000000f12ab', 'codex-0f12ab')):
            s = Store(str(homes[n] / 'inbox'))
            s.snapshot(thread, host='claude')
            s.rename(thread, session)
            line = subprocess.run([sys.executable, str(HERE / 'admin.py'), '--url', self.url, '--token', ADMIN, 'invite'],
                                  capture_output=True, text=True, encoding='utf-8', check=True).stdout.split()
            code = line[line.index('--invite') + 1]
            run(n, 'connector.py', 'join', '--relay', self.url, '--invite', code, '--name', 'g-' + n)
            run(n, 'connector.py', 'share', session)  # automatic names are local only until shared
            run(n, 'connector.py', 'run', '--once')
        run('win', 'connector.py', 'set-name', 'DeskPC')
        note = Path(self.tmp.name) / 'notes.md'
        note.write_text(''.join('line %06d 中文 review notes\n' % i for i in range(60000)), encoding='utf-8')  # ~1.7 MB of text
        out = run('mac', 'send.py', '--one-way', '--to', 'codex-0f12ab@g-win', '--file', str(note), 'claude', 'via cloudflare')
        self.assertIn('relayed to codex-0f12ab@g-win', out)
        self.assertIn('took 1 message', run('win', 'connector.py', 'run', '--once'))
        s = Store(str(homes['win'] / 'inbox'))
        with s._locked():
            m = s._load()[0][0]
        self.assertEqual((m['sender'], m['body']), ('claude@g-mac', 'via cloudflare'))
        self.assertEqual(Path(m['attachments'][0]['path']).read_bytes(), note.read_bytes())
        run('win', 'send.py', '--one-way', '--to', 'claude-4a6b8c@g-mac', 'codex', 'reply')
        run('mac', 'connector.py', 'run', '--once')
        s = Store(str(homes['mac'] / 'inbox'))
        with s._locked():
            self.assertEqual([(x['sender'], x['body']) for x in s._load()[0]], [('codex@g-win (DeskPC)', 'reply')])
        devices = subprocess.run([sys.executable, str(HERE / 'admin.py'), '--url', self.url, '--token', ADMIN, 'devices'],
                                 capture_output=True, text=True, encoding='utf-8', check=True).stdout
        self.assertIn('DeskPC', devices)

    def test_only_shared_sessions_are_reachable_the_front_desk_takes_the_rest_and_replies_get_through(self):
        homes = {n: Path(self.tmp.name) / ('v-' + n) for n in ('mac', 'win')}

        def env(n):
            return dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(homes[n]), AGENT_INBOX_RUNTIME=str(homes[n] / 'inbox'),
                        AGENT_MSG_DELIVERY_NO_NOTIFY='1', AGENT_MSG_DELIVERY_RELAY_CONFIG='')

        def run(n, script, *args, ok=True):
            p = subprocess.run([sys.executable, str(CORE / script), *args], env=env(n), capture_output=True, text=True, encoding='utf-8', timeout=90)
            if ok:
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            return p.stdout + p.stderr

        threads = {'desk': '01a1a4a2-0000-7000-8000-00000000d35c', 'review': '01a1a4a2-0000-7000-8000-0000000e71e3',
                   'dsh': '01a1a4a2-0000-7000-8000-000000ab0123', 'asker': '01a1a4a2-0000-7000-8000-0000005a5c3d'}
        mac = Store(str(homes['mac'] / 'inbox'))
        for k, t in threads.items():
            mac.snapshot(t, host='dsh' if k == 'dsh' else 'claude')
        mac.rename(threads['desk'], 'mac-desk')
        mac.rename(threads['review'], 'review')
        win = Store(str(homes['win'] / 'inbox'))
        win.snapshot('01a1a4a2-0000-7000-8000-0000000c0dee', host='codex')
        win.rename('01a1a4a2-0000-7000-8000-0000000c0dee', 'win-codex')
        for n in ('mac', 'win'):
            line = subprocess.run([sys.executable, str(HERE / 'admin.py'), '--url', self.url, '--token', ADMIN, 'invite'],
                                  capture_output=True, text=True, encoding='utf-8', check=True).stdout.split()
            run(n, 'connector.py', 'join', '--relay', self.url, '--invite', line[line.index('--invite') + 1], '--name', 'v-' + n)
        run('win', 'connector.py', 'share', 'win-codex')
        # The first session on mac took the free front desk; a new name alone shares nothing else.
        self.assertEqual([(p['name'], p['front']) for p in mac.published()], [('mac-desk', True)])
        self.assertIn('the front desk is mac-desk', run('mac', 'connector.py', 'front-desk', 'review', ok=False))
        run('mac', 'connector.py', 'front-desk', 'mac-desk')
        run('mac', 'connector.py', 'share', 'review')
        self.assertIn('(published to the relay)', run('mac', 'connector.py', 'describe', 'review', 'Reviews pull requests'))
        listing = run('mac', 'connector.py', 'sessions')
        self.assertRegex(listing, r'review +claude +shared +Reviews pull requests')
        self.assertIn('front desk: mac-desk', listing)

        devices = {d['name']: d for d in self.call('GET', '/v1/directory', token=json.loads(
            (homes['win'] / 'relay.json').read_text())['token'])[1]['devices']}
        seen = devices['v-mac']
        self.assertEqual(seen['frontDesk'], 'mac-desk')
        self.assertEqual([(s['name'], s['front'], s['summary']) for s in seen['sessions']],
                         [('mac-desk', True, ''), ('review', False, 'Reviews pull requests')])
        self.assertEqual({s['state'] for s in seen['sessions']}, {'online'})

        # The local dsh session cannot be reached; the machine's own address goes to the front desk.
        self.assertIn('no session', run('win', 'send.py', '--one-way', '--to', 'dsh-ab0123@v-mac', 'win-codex', 'hi', ok=False))
        run('win', 'send.py', '--one-way', '--to', '@v-mac', 'win-codex', 'who reviews here?')
        run('win', 'send.py', '--one-way', '--to', 'review@v-mac', 'win-codex', 'please review PR 7')
        run('mac', 'connector.py', 'run', '--once')
        with mac._locked():
            got = {m['body'].split('\n')[-1]: m['toName'] for m in mac._load()[0]}
        self.assertEqual(got, {'who reviews here?': 'mac-desk', 'please review PR 7': 'review'})

        # A local session that writes to another machine can be answered, without being listed.
        run('mac', 'send.py', '--one-way', '--to', 'win-codex@v-win', 'dsh-ab0123', 'question from dsh')
        run('win', 'connector.py', 'run', '--once')
        devices = {d['name']: d for d in self.call('GET', '/v1/directory', token=json.loads(
            (homes['win'] / 'relay.json').read_text())['token'])[1]['devices']}
        self.assertNotIn('dsh-ab0123', [s['name'] for s in devices['v-mac']['sessions']])
        run('win', 'send.py', '--one-way', '--to', 'dsh-ab0123@v-mac', 'win-codex', 'answer for dsh')
        # Stop sharing review: it drops off the relay; a message already on its way lands at the front desk.
        run('win', 'send.py', '--one-way', '--to', 'review@v-mac', 'win-codex', 'one more for review')
        run('mac', 'connector.py', 'share', 'review', '--off')
        self.assertIn('no session', run('win', 'send.py', '--one-way', '--to', 'review@v-mac', 'win-codex', 'too late', ok=False))
        run('mac', 'connector.py', 'run', '--once')
        with mac._locked():
            msgs = mac._load()[0]
        to = {m['body'].split('\n')[-1]: (m['toName'], m['body'].split('\n')[0]) for m in msgs}
        self.assertEqual(to['answer for dsh'][0], 'dsh-ab0123')
        self.assertEqual(to['one more for review'], ('mac-desk', '(sent to review@v-mac, which is not open to other machines)'))

    # --- roles, handover, notices, invites, web --------------------------------------------------------------------
    def notices(self, token):
        msgs = self.call('GET', '/v1/inbox', token=token)[1]['messages']
        self.call('POST', '/v1/ack', {'ids': [m['id'] for m in msgs]}, token)
        self.assertTrue(all(m['notice'] and m['from'] == 'relay' and m['to'] == '' for m in msgs), msgs)
        return [m['body'] for m in msgs]

    def roles(self, token):
        return {d['name']: d['role'] for d in self.call('GET', '/v1/directory', token=token)[1]['devices']}

    def test_roles_kick_handover_and_notices(self):
        self.fresh_relay()
        master = self.join('r-master')
        self.assertEqual(self.call('GET', '/v1/me', token=master)[1]['role'], 'master')  # first in: master
        admin = self.join_with(master, 'r-admin', 'admin')
        mem1 = self.join_with(admin, 'r-mem1')
        mem2 = self.join_with(admin, 'r-mem2')
        self.assertEqual(self.roles(master), {'r-master': 'master', 'r-admin': 'admin', 'r-mem1': 'member', 'r-mem2': 'member'})
        got = self.notices(master)
        self.assertEqual(len(got), 3)
        self.assertIn('r-mem1 joined this relay as member, with an invite from r-admin', got[1])
        self.assertEqual(len(self.notices(admin)), 2)
        self.assertEqual(self.notices(mem1), [])

        # who may do what
        self.assertEqual(self.call('POST', '/v1/invites', {}, mem1)[0], 403)
        self.assertEqual(self.call('GET', '/v1/invites', token=mem1)[0], 403)
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'r-mem2'}, mem1)[0], 403)
        self.assertEqual(self.call('POST', '/v1/invites', {'role': 'admin'}, admin)[0], 403)
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'r-master'}, admin)[0], 403)
        self.assertEqual(self.call('POST', '/v1/role', {'device': 'r-mem1', 'role': 'admin'}, admin)[0], 403)
        self.assertEqual(self.call('POST', '/v1/role', {'device': 'r-master', 'role': 'member'}, master)[0], 400)
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': 'Mem One'}, mem1)[0], 200)  # anyone, any time
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'r-mem2'}, admin), (200, {'kicked': 'r-mem2'}))
        self.assertEqual(self.call('GET', '/v1/me', token=mem2)[0], 401)
        self.assertIn('r-mem2 was removed from this relay by r-admin.', self.notices(master))

        # roles
        self.assertEqual(self.call('POST', '/v1/role', {'device': 'r-mem1', 'role': 'admin'}, master)[0], 200)
        self.assertIn('made this machine an admin', self.notices(mem1)[0])
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'r-admin'}, mem1)[0], 403)  # admin cannot kick admin
        _, named = self.call('POST', '/v1/invites', {}, mem1)  # the address to send to has no display name in it
        self.assertIn('To reach r-mem1 (Mem One), send to @r-mem1 (its front desk)', named['message'])
        self.assertEqual(self.call('POST', '/v1/invites', {'role': 'admin'}, mem1)[0], 403)
        self.assertEqual(self.call('POST', '/v1/role', {'device': 'r-mem1', 'role': 'member'}, master)[0], 200)

        # invites: list, info, cancel
        _, inv = self.call('POST', '/v1/invites', {'note': 'pat@example.com'}, admin)
        self.assertIn('connector.py connect <conversation> --relay %s --invite %s --machine <machine>' % (self.url, inv['invite']), inv['message'])
        self.assertEqual(inv['url'], '%s/join#%s' % (self.url, inv['invite']))
        _, info = self.call('POST', '/v1/invite-info', {'invite': inv['invite']})
        self.assertEqual((info['role'], info['from'], info['note'], info['message']), ('member', 'r-admin', 'pat@example.com', inv['message']))
        self.assertEqual(self.call('POST', '/v1/invite-info', {'invite': '0' * 32})[0], 403)
        _, by_master = self.call('POST', '/v1/invites', {'role': 'admin'}, master)
        ids = [i['id'] for i in self.call('GET', '/v1/invites', token=admin)[1]['invites']]
        self.assertTrue({inv['id'], by_master['id']} <= set(ids))
        self.assertEqual(self.call('POST', '/v1/invites/cancel', {'id': by_master['id']}, admin)[0], 403)
        self.assertEqual(self.call('POST', '/v1/invites/cancel', {'id': inv['id']}, admin)[0], 200)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': inv['invite'], 'name': 'r-late'})[0], 403)
        self.assertEqual(self.call('POST', '/v1/invites/cancel', {'id': by_master['id']}, master)[0], 200)

        # handover
        self.assertEqual(self.call('POST', '/v1/leave', {}, master)[0], 409)  # hand over first
        self.assertEqual(self.call('POST', '/v1/handover', {'device': 'r-mem1'}, admin)[0], 403)
        self.assertEqual(self.call('POST', '/v1/handover', {'device': 'r-mem1'}, master)[0], 200)
        self.assertTrue(any('offers to hand master over to this machine' in b for b in self.notices(mem1)))
        self.assertEqual(self.call('GET', '/v1/me', token=mem1)[1]['handover']['from'], 'r-master')
        self.assertEqual(self.call('POST', '/v1/handover/accept', {}, admin)[0], 404)
        self.assertEqual(self.call('POST', '/v1/handover/accept', {}, mem1)[1], {'master': 'r-mem1', 'previous': 'r-master'})
        self.assertEqual(self.roles(admin), {'r-master': 'admin', 'r-admin': 'admin', 'r-mem1': 'master'})
        for token in (master, admin, mem1):
            got = self.notices(token)
            self.assertTrue(any('r-mem1 (Mem One) is now master' in b and 'Cloudflare account' in b for b in got), got)
        self.assertEqual(self.call('POST', '/v1/leave', {}, master), (200, {'left': 'r-master'}))  # now it may

        # the owner removes the master: the oldest admin takes over
        self.assertTrue(self.call('POST', '/v1/admin/revoke', {'device': 'r-mem1'}, ADMIN)[1]['revoked'])
        self.assertEqual(self.roles(admin), {'r-admin': 'master'})
        self.assertTrue(any('r-admin is now master' in b for b in self.notices(admin)))
        self.assertEqual(self.call('POST', '/v1/admin/role', {'device': 'r-admin', 'role': 'member'}, ADMIN)[0], 400)

    def test_web_login_can_manage_but_not_read_or_send(self):
        token = self.join('w-one')
        code, link = self.call('POST', '/v1/web/link', {}, token)
        self.assertEqual(code, 200, link)
        self.assertTrue(link['url'].startswith(self.url + '/admin#login='))
        secret = link['url'].split('#login=')[1]
        code, web = self.call('POST', '/v1/web/session', {'link': secret})
        self.assertEqual((code, web['device']), (200, 'w-one'))
        self.assertEqual(self.call('POST', '/v1/web/session', {'link': secret})[0], 403)  # once only
        w = web['token']
        self.assertEqual(self.call('GET', '/v1/me', token=w)[1]['device'], 'w-one')
        status, out = self.call('PUT', '/v1/me', {'displayName': '😀' * 16 + 'x'}, w)
        self.assertEqual((status, out['error']), (400, 'displayName must be at most 64 UTF-8 bytes'))
        label = '😀' * 16
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': label}, w)[1]['displayName'], label)
        self.assertEqual(self.call('GET', '/v1/directory', token=w)[0], 200)
        for method, path, body in (('GET', '/v1/inbox', None), ('POST', '/v1/ack', {'ids': []}),
                                   ('PUT', '/v1/sessions', {'sessions': []}), ('POST', '/v1/web/link', {}),
                                   ('POST', '/v1/leave', {})):
            self.assertEqual(self.call(method, path, body, w)[0], 403, path)
        for path in ('/admin', '/join'):
            with urllib.request.urlopen(self.url + path, timeout=10) as res:
                csp = res.headers['Content-Security-Policy']
                html = res.read().decode()
            self.assertIn("script-src 'nonce-", csp)
            nonce = csp.split("'nonce-")[1].split("'")[0]
            self.assertIn('<script nonce="%s">' % nonce, html)
            self.assertNotIn('unsafe-inline', csp)
            if path == '/admin':
                self.assertIn('Up to 64 UTF-8 bytes after whitespace normalization.', html)
                self.assertNotRegex(html, r'const nameInput = .*maxlength')

    def test_web_logout_revokes_only_current_browser_session(self):
        device = self.join('logout-fixture')
        grants = []
        for _ in range(2):
            link = self.call('POST', '/v1/web/link', {}, device)[1]['url'].split('#login=', 1)[1]
            grants.append(self.call('POST', '/v1/web/session', {'link': link})[1]['token'])
        old, other = grants
        self.assertEqual(self.call('POST', '/v1/web/logout', {}, device)[0], 403)
        self.assertEqual(self.call('POST', '/v1/web/logout', {}, old), (200, {'signedOut': True}))
        self.assertEqual(self.call('GET', '/v1/me', token=old)[0], 401)
        self.assertEqual(self.call('GET', '/v1/me', token=other)[0], 200)
        self.assertEqual(self.call('GET', '/v1/me', token=device)[0], 200)
        with urllib.request.urlopen(self.url + '/admin', timeout=5) as res:
            self.assertIn("fetch('/v1/web/logout', { method: 'POST'", res.read().decode())

    def test_web_grants_end_when_a_device_leaves_and_rejoins(self):
        old = self.join('web-rejoin')
        def link(device):
            status, result = self.call('POST', '/v1/web/link', {}, device)
            self.assertEqual(status, 200)
            return result['url'].split('#login=', 1)[1]
        past_link = link(old)
        status, past_session = self.call('POST', '/v1/web/session', {'link': link(old)})
        self.assertEqual(status, 200)
        self.assertEqual(self.call('POST', '/v1/leave', {}, old)[0], 200)
        current = self.join('web-rejoin')
        self.assertEqual(self.call('GET', '/v1/directory', token=old)[0], 401)
        self.assertEqual(self.call('GET', '/v1/directory', token=past_session['token'])[0], 401)
        self.assertEqual(self.call('POST', '/v1/web/session', {'link': past_link})[0], 403)
        status, current_session = self.call('POST', '/v1/web/session', {'link': link(current)})
        self.assertEqual(status, 200)
        self.assertEqual(self.call('GET', '/v1/me', token=current_session['token'])[1]['device'], 'web-rejoin')

    def test_invite_message_is_enough_for_an_agent_to_join(self):
        home = Path(self.tmp.name) / 'invitee'
        env = dict(os.environ, AGENT_MSG_DELIVERY_HOME=str(home), AGENT_INBOX_RUNTIME=str(home / 'inbox'),
                   AGENT_MSG_DELIVERY_NO_NOTIFY='1', AGENT_MSG_DELIVERY_RELAY_CONFIG='')
        inviter = Path(self.tmp.name) / 'inviter'
        ienv = dict(env, AGENT_MSG_DELIVERY_HOME=str(inviter), AGENT_INBOX_RUNTIME=str(inviter / 'inbox'))
        self.fresh_relay()
        subprocess.run([sys.executable, str(CORE / 'connector.py'), 'join', '--relay', self.url, '--invite', self.invite(),
                        '--name', 'i-master'], env=ienv, check=True, capture_output=True)
        out = subprocess.run([sys.executable, str(CORE / 'connector.py'), 'invite', '--note', 'for the test'], env=ienv,
                             capture_output=True, text=True, encoding='utf-8', check=True).stdout
        self.assertIn('Note from the inviter: for the test', out)
        self.assertNotIn('no panels yet', out)
        self.assertNotIn('connector.py join', out)  # one command, no list of single steps
        line = next(line.strip() for line in out.splitlines() if 'connector.py connect' in line)
        for asked, answer in (('<conversation>', 'guest-review'), ('<machine>', 'i-guest'), ('<shown name>', 'Guest PC')):
            line = line.replace(asked, answer)
        args = shlex.split(line)[2:]  # drop "python3 ~/.agent-msg-delivery/core/connector.py"
        # Its login item is there and its connector runs, so that the test installs nothing on the real machine.
        env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / 'appdata'), XDG_CONFIG_HOME=str(home / 'config'),
                   CLAUDE_CODE_SESSION_ID='', CODEX_THREAD_ID='01a1a4a2-0000-7000-8000-0000000c0dee')
        item = Path(subprocess.run([sys.executable, '-c', 'import sys;sys.path.insert(0,sys.argv[1]);import autostart;'
                                    'print(autostart.target_path())', str(CORE)], env=env, capture_output=True,
                                   text=True, encoding='utf-8', check=True).stdout.strip())
        self.assertIn(home, item.parents)
        item.parent.mkdir(parents=True)
        item.touch()
        proc = subprocess.Popen([sys.executable, str(CORE / 'connector.py'), 'run'], env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait, 20)
        self.addCleanup(proc.terminate)
        end = time.time() + 20
        while autostart.running(home) is None and time.time() < end:
            time.sleep(0.05)
        p = subprocess.run([sys.executable, str(CORE / 'connector.py'), *args], env=env, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn('ok   2/4 connector: running and connected', p.stdout)
        self.assertIn('STOP 3/4', p.stdout)  # nobody opened an inbox in this conversation: joined is not connected
        self.assertIn('NOT CONNECTED', p.stdout)
        status = subprocess.run([sys.executable, str(CORE / 'connector.py'), 'status'], env=env, capture_output=True,
                                text=True, encoding='utf-8', check=True).stdout
        self.assertIn('role:    member', status)
        self.assertIn('role:    master', subprocess.run([sys.executable, str(CORE / 'connector.py'), 'status'], env=ienv,
                                                         capture_output=True, text=True, encoding='utf-8', check=True).stdout)
        # the join notice reaches the master's inbox, unaddressed, from "relay"
        subprocess.run([sys.executable, str(CORE / 'connector.py'), 'run', '--once'], env=ienv, check=True, capture_output=True)
        s = Store(str(inviter / 'inbox'))
        with s._locked():
            msgs = s._load()[0]
        self.assertEqual([(m['sender'], m.get('to')) for m in msgs], [('relay', None)])
        self.assertIn('i-guest joined this relay as member', msgs[0]['body'])
        listing = subprocess.run([sys.executable, str(CORE / 'connector.py'), 'invites'], env=ienv, capture_output=True,
                                 text=True, encoding='utf-8', check=True).stdout
        self.assertNotIn('from i-master', listing)  # used up, so no longer listed

    def test_onboarding_probe_exact_peer_and_idempotent_receipt(self):
        path = '/v1/onboarding/probes'
        sender, peer = self.pair('pr-sender', 'pr-peer')
        other = self.join('pr-other')
        data = {'id': 'abcdef12345670', 'session': 'claude-4a6b8c', 'peer': {'device': 'pr-peer', 'session': 'codex-0f12ab'}}
        queued = {'status': 'queued', 'peer': data['peer']}
        delivered = {'status': 'delivered', 'peer': data['peer']}
        status_path = path + '/' + data['id']
        self.assertEqual(self.call('POST', path, dict(data, body='not supported'), sender)[0], 400)
        self.assertEqual(self.call('POST', path, dict(data, session='unpublished'), sender)[0], 409)
        self.assertEqual(self.call('POST', path, data, sender), (200, queued))
        self.assertEqual(self.call('POST', path, data, sender), (200, queued))
        self.assertEqual(self.call('POST', path, dict(data, peer={'device': 'pr-other', 'session': 'missing'}), sender)[0], 409)
        self.assertEqual(self.call('GET', status_path, token=sender), (200, queued))
        self.assertEqual(self.call('GET', status_path, token=peer)[0], 404)
        self.assertEqual(self.call('GET', path + '/inbox', token=other), (200, {'probes': []}))
        self.assertEqual(self.call('GET', path + '/inbox', token=peer), (200, {'probes': [dict(id=data['id'], session='codex-0f12ab')]}))
        self.assertEqual(self.call('GET', '/v1/inbox', token=peer), (200, {'messages': []}))
        ack = {'id': data['id'], 'session': 'codex-0f12ab'}
        self.assertEqual(self.call('POST', path + '/ack', ack, other)[0], 404)
        self.assertEqual(self.call('POST', path + '/ack', dict(ack, session='wrong-session'), peer)[0], 404)
        self.assertEqual(self.call('POST', path + '/ack', ack, peer), (200, delivered))
        self.assertEqual(self.call('POST', path + '/ack', ack, peer), (200, delivered))
        self.assertEqual(self.call('GET', path + '/inbox', token=peer), (200, {'probes': []}))
        self.assertEqual(self.call('POST', path, data, sender), (200, delivered))
        self.assertEqual(self.call('GET', status_path, token=sender), (200, delivered))

    def test_onboarding_probe_rechecks_visibility_generations_and_web_grants(self):
        path = '/v1/onboarding/probes'
        sender, peer = self.pair('pg-sender', 'pg-peer')
        data = {'id': 'abcdef12345671', 'session': 'claude-4a6b8c', 'peer': {'device': 'pg-peer', 'session': 'codex-0f12ab'}}
        ack = {'id': data['id'], 'session': 'codex-0f12ab'}
        self.assertEqual(self.call('POST', path, data, sender)[0], 200)
        code, ticket = self.call('POST', '/v1/web/link', {}, peer)
        self.assertEqual(code, 200)
        code, browser = self.call('POST', '/v1/web/session', {'link': ticket['url'].split('#login=')[1]})
        self.assertEqual(code, 200)
        for method, suffix, body in [('POST', '', data), ('GET', '/inbox', None), ('GET', '/' + data['id'], None), ('POST', '/ack', ack)]:
            self.assertEqual(self.call(method, path + suffix, body, browser['token'])[0], 403)
        session = {'name': 'codex-0f12ab', 'host': 'codex', 'listed': False}
        self.assertEqual(self.call('PUT', '/v1/sessions', {'sessions': [session]}, peer)[0], 200)
        self.assertEqual(self.call('GET', path + '/inbox', token=peer), (200, {'probes': []}))
        self.assertEqual(self.call('POST', path, dict(data, id='abcdef12345672'), sender)[0], 404)
        self.assertEqual(self.call('POST', path + '/ack', ack, peer)[0], 404)
        self.assertEqual(self.call('GET', path + '/' + data['id'], token=sender)[0], 404)
        self.assertEqual(self.call('POST', '/v1/leave', {}, peer)[0], 200)
        replacement = self.join('pg-peer')
        self.assertEqual(self.call('PUT', '/v1/sessions', {'sessions': [dict(session, listed=True)]}, replacement)[0], 200)
        self.assertEqual(self.call('POST', path + '/ack', ack, replacement)[0], 404)
        self.assertEqual(self.call('GET', path + '/' + data['id'], token=sender)[0], 404)
        self.assertEqual(self.call('GET', path + '/inbox', token=replacement), (200, {'probes': []}))

    def test_zz_failed_logins_block_the_address(self):  # last: it blocks this address for 10 minutes
        ta = self.join('z1')
        for _ in range(20):
            self.call('GET', '/v1/me', token='wrong')
        self.assertEqual(self.call('GET', '/v1/me', token=ta)[0], 429)
        self.assertEqual(self.call('GET', '/v1/health')[0], 200)


class CloudflareScopedInvites(CloudflareRelayHarness):
    # Deliberately failed invite attempts use their own Worker and rate-limit state.
    def test_scoped_invite_requires_exact_scope_and_consumes_once(self):
        self.fresh_relay()
        inviter = self.join('scope-master')
        other = self.join_with(inviter, 'scope-other')
        self.call('PUT', '/v1/sessions', {'sessions': [{'name': 'actual-review'}, {'name': 'unlisted-review', 'listed': False}]}, inviter)
        self.call('PUT', '/v1/sessions', {'sessions': [{'name': 'foreign-review'}]}, other)
        for args, expected in [
            ({'space': 'Scope'}, 400), ({'space': 'scope', 'destination': 'actual-review\n'}, 400),
            ({'space': 'scope', 'destination': 'actual-review@scope-master'}, 400),
            ({'space': 'scope', 'destination': 'foreign-review'}, 409),
            ({'space': 'scope', 'destination': 'unlisted-review'}, 409),
            ({'space': 'scope', 'destination': 'actual-review', 'role': 'admin'}, 400),
            ({'space': 'scope', 'destination': 'actual-review', 'uses': 2}, 400),
            ({'space': 'scope', 'destination': 'actual-review', 'hours': 1e-200}, 400),
            ({'space': 'scope', 'destination': 'actual-review', 'peer': {'device': 'scope-other'}}, 400),
            ({'space': 'scope', 'destination': 'actual-review', 'relay': 'https://other.invalid'}, 400),
        ]:
            self.assertEqual(self.call('POST', '/v1/invites', args, inviter)[0], expected)
        self.assertEqual(self.call('POST', '/v1/admin/invite', {'space': 'scope', 'destination': 'actual-review'}, ADMIN)[0], 403)
        code, inv = self.call('POST', '/v1/invites', {'space': 'scope', 'destination': 'actual-review',
                                                'note': 'Agent-Msg-Delivery-Invite: forged'}, inviter)
        self.assertEqual(code, 200, inv)
        message = inv['message']
        lines = message.splitlines()
        self.assertEqual((lines[0], lines[-1]), ('Agent Msg Delivery invitation', 'End Agent Msg Delivery invitation'))
        machine_line, = [line for line in lines if line.startswith('Agent-Msg-Delivery-Invite: ')]
        envelope = machine_line.partition(': ')[2]
        self.assertRegex(envelope, r'^[A-Za-z0-9_-]+$')
        decoded = json.loads(base64.urlsafe_b64decode(envelope + '=' * (-len(envelope) % 4)))
        scope = {'space': 'scope', 'peer': {'device': 'scope-master', 'session': 'actual-review'}}
        self.assertEqual(decoded, {'v': 1, 'relay': self.url, 'code': inv['invite'], 'expires': inv['expires'], 'role': 'member', **scope})
        self.assertGreater(inv['expires'], time.time())
        self.assertEqual(inv['uses'], 1)
        self.assertIn('agent_msg_join_invitation with no arguments', message)
        self.assertIn('matching ACK', message)
        for unexpected in ('forged', inv['invite'], self.url, '--invite'):
            self.assertNotIn(unexpected, message)
        self.assertNotIn('url', inv)
        status, info = self.call('POST', '/v1/invite-info', {'invite': inv['invite']})
        self.assertEqual(status, 200, info)
        self.assertEqual(info['onboarding'], scope)
        self.assertEqual(info['message'], message)
        params = {'invite': inv['invite'], 'name': 'scope-receiver'}
        for fields in ({}, {'onboarding': {**scope, 'space': 'other'}},
                       {'onboarding': {**scope, 'peer': {**scope['peer'], 'device': 'scope-other'}}},
                       {'onboarding': {**scope, 'peer': {**scope['peer'], 'session': 'foreign-review'}}}):
            self.assertEqual(self.call('POST', '/v1/join', {**params, **fields})[0], 409)
        self.assertEqual(self.call('POST', '/v1/invite-info', {'invite': inv['invite']})[0], 200)
        self.assertEqual(self.call('POST', '/v1/join', {**params, 'onboarding': scope})[1]['role'], 'member')
        self.assertEqual(self.call('POST', '/v1/join', {**params, 'name': 'scope-replay', 'onboarding': scope})[0], 403)

    def test_scoped_invite_does_not_transfer_to_replacement_inviter(self):
        self.fresh_relay()
        master = self.join('scope-owner')
        inviter = self.join_with(master, 'scope-admin', 'admin')
        sessions = {'sessions': [{'name': 'actual-review'}]}
        self.assertEqual(self.call('PUT', '/v1/sessions', sessions, inviter)[0], 200)
        status, inv = self.call('POST', '/v1/invites', {'space': 'scope', 'destination': 'actual-review'}, inviter)
        self.assertEqual(status, 200, inv)
        info = {'invite': inv['invite']}
        join = {**info, 'name': 'scope-guest', 'onboarding': inv['onboarding']}
        self.assertEqual(self.call('PUT', '/v1/sessions', {'sessions': []}, inviter)[0], 200)
        self.assertEqual(self.call('POST', '/v1/invite-info', info)[0], 409)
        self.assertEqual(self.call('POST', '/v1/join', join)[0], 409)
        self.assertEqual(self.call('PUT', '/v1/sessions', sessions, inviter)[0], 200)
        self.assertEqual(self.call('POST', '/v1/invite-info', info)[0], 200)
        self.assertEqual(self.call('POST', '/v1/leave', {}, inviter)[0], 200)
        replacement = self.join_with(master, 'scope-admin', 'admin')
        self.assertEqual(self.call('PUT', '/v1/sessions', sessions, replacement)[0], 200)
        self.assertEqual(self.call('POST', '/v1/invite-info', info)[0], 409)
        self.assertEqual(self.call('POST', '/v1/join', join)[0], 409)


if __name__ == '__main__':
    unittest.main()
