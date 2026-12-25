"""Relay over real HTTP, in-process, on a random port. Run: python3 -m unittest discover -s tests"""
import contextlib
import base64
import hashlib
import http.client
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import relay as R  # noqa: E402


@contextlib.contextmanager
def database(path):
    """Like `with sqlite3.connect(path)`, but closed after it: Windows cannot delete an open file."""
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        yield db


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'relay.db'
        self.relay = R.Relay(self.db)
        R.log = lambda *parts: None
        self.guard = R.Guard()
        self.server = R.make_server(self.relay, '127.0.0.1', 0, guard=self.guard)
        self.url = 'http://127.0.0.1:%d' % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, token=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method, headers={'Content-Type': 'application/json'})
        if token:
            req.add_header('Authorization', 'Bearer ' + token)
        try:
            with urllib.request.urlopen(req, timeout=40) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def join(self, name):
        code, out = self.call('POST', '/v1/join', {'invite': self.relay.invite(), 'name': name})
        self.assertEqual(code, 200, out)
        return out['token']

    def two_devices(self):
        mac, win = self.join('mac'), self.join('win')
        self.call('PUT', '/v1/sessions', {'sessions': [{'name': 'claude-4a6b8c', 'host': 'claude'}]}, mac)
        self.call('PUT', '/v1/sessions', {'sessions': [{'name': 'codex-0f12ab', 'host': 'codex'}]}, win)
        return mac, win

    def send(self, token, to, body='hello', msg_id=None, attachments=None, sender='codex-frontend'):
        return self.call('POST', '/v1/messages', {'id': msg_id or 'a1b2c3d4e5f6', 'to': to, 'sender': sender,
                                                  'body': body, 'attachments': attachments or []}, token)

    # --- joining and auth --------------------------------------------------------------------------------------
    def test_invite_is_single_use_and_names_are_unique(self):
        code = self.relay.invite()
        self.assertEqual(self.call('POST', '/v1/join', {'invite': code, 'name': 'mac'})[0], 200)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': code, 'name': 'mac2'})[0], 403)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.relay.invite(), 'name': 'mac'})[0], 409)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.relay.invite(), 'name': 'Bad Name'})[0], 400)

    def test_expired_invite_is_refused(self):
        code = self.relay.invite(hours=1, now=time.time() - 7200)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': code, 'name': 'mac'})[0], 403)

    def test_tokens_are_stored_hashed_and_checked(self):
        token = self.join('mac')
        with database(str(self.db)) as db:
            stored = db.execute('SELECT token_hash FROM devices').fetchone()[0]
        self.assertNotEqual(stored, token)
        self.assertEqual(stored, hashlib.sha256(token.encode()).hexdigest())
        self.assertEqual(self.call('GET', '/v1/me', token=token), (200, {'device': 'mac', 'displayName': '', 'admin': True}))
        self.assertEqual(self.call('GET', '/v1/me')[0], 401)
        self.assertEqual(self.call('GET', '/v1/me', token='nope')[0], 401)
        self.relay.revoke('mac')
        self.assertEqual(self.call('GET', '/v1/me', token=token)[0], 401)

    def test_captured_credential_expires_when_device_is_revoked_or_replaced(self):
        revoked = self.join('retired-device')
        removed = self.relay.auth('Bearer ' + revoked)
        self.assertTrue(self.relay.revoke('retired-device'))
        with self.assertRaises(R.Fail) as error:
            self.relay.directory(removed)
        self.assertEqual(error.exception.status, 401)

        old_token = self.join('rejoined-device')
        old = self.relay.auth('Bearer ' + old_token)
        self.assertEqual(self.call('POST', '/v1/leave', {}, old_token)[0], 200)
        new = self.join('rejoined-device')
        for op in (lambda: self.relay.inbox(old), lambda: self.relay.set_display_name(old, {'displayName': 'Old'})):
            with self.assertRaises(R.Fail) as error:
                op()
            self.assertEqual(error.exception.status, 401)
        self.assertEqual(self.call('GET', '/v1/me', token=new)[1]['displayName'], '')

    # --- directory and messages --------------------------------------------------------------------------------
    def test_directory_lists_each_devices_sessions(self):
        mac, _ = self.two_devices()
        code, out = self.call('GET', '/v1/directory', token=mac)
        self.assertEqual(code, 200)
        self.assertEqual({d['name']: [s['name'] for s in d['sessions']] for d in out['devices']},
                         {'mac': ['claude-4a6b8c'], 'win': ['codex-0f12ab']})

    def test_reply_only_routes_without_listing_or_hints(self):
        mac, win = self.two_devices()
        self.call('PUT', '/v1/sessions', {'sessions': [
            {'name': 'listed-session', 'host': 'codex'},
            {'name': 'reply-hidden', 'host': 'codex', 'listed': False},
        ]}, win)
        directory = self.call('GET', '/v1/directory', token=mac)[1]
        self.assertEqual(next(d['sessions'] for d in directory['devices'] if d['name'] == 'win'),
                         [{'name': 'listed-session', 'host': 'codex'}])
        status, out = self.send(mac, 'missing@win')
        self.assertEqual(status, 404)
        self.assertNotIn('reply-hidden', out['error'])
        self.assertIn('listed-session', out['error'])
        self.assertEqual(self.send(mac, 'reply-hidden@win')[0], 200)
        self.assertEqual(self.call('GET', '/v1/inbox', token=win)[1]['messages'][0]['to'], 'reply-hidden')

    def test_ingress_accepts_only_whole_string_identifiers(self):
        invite = self.relay.invite()
        for name in ('fixture\n', 1234):
            with self.subTest(name=name), self.assertRaises(R.Fail) as error:
                self.relay.join({'invite': invite, 'name': name})
            self.assertEqual(error.exception.status, 400)
        self.relay.join({'invite': invite, 'name': 'fixture'})  # invalid requests did not consume it
        mac, _ = self.two_devices()
        credential = self.relay.auth('Bearer ' + mac)
        for name in ('replacement\n', 1234):
            with self.subTest(session=name), self.assertRaises(R.Fail) as error:
                self.relay.put_sessions(credential, {'sessions': [{'name': name}]})
            self.assertEqual(error.exception.status, 400)
        directory = self.relay.directory(credential)['devices']
        self.assertEqual(next(d['sessions'] for d in directory if d['name'] == 'mac'),
                         [{'name': 'claude-4a6b8c', 'host': 'claude'}])
        for message_id, target in (('0123456789ab\n', 'codex-0f12ab@win'), (123456789012, 'codex-0f12ab@win'),
                                   ('0123456789ab', 'codex-0f12ab\n@win'), ('0123456789ab', 'codex-0f12ab@win\n')):
            with self.subTest(message_id=message_id, target=target), self.assertRaises(R.Fail) as error:
                self.relay.post_message(credential, {'id': message_id, 'to': target, 'sender': 'fixture', 'body': 'hello'})
            self.assertEqual(error.exception.status, 400)
        with self.relay.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)

    def test_legacy_invalid_envelopes_are_preserved_without_blocking_good_fifo(self):
        mac, win = self.two_devices()
        source = self.relay.auth('Bearer ' + mac)
        target = self.relay.auth('Bearer ' + win)
        # Seed old rows directly in the temporary database, never through a running relay.
        with self.relay.db() as db:
            db.executemany('INSERT INTO messages (id, from_device, to_device, to_session, sender, body, attachments, created) '
                           'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                           [('%012x\n' % i, 'mac', 'win', 'codex-0f12ab', 'fixture', 'keep this', '[]', 1)
                            for i in range(55)] + [('ffffffffffff', 'mac', 'win', 'old-session\n', 'fixture', 'keep this', '[]', 1)])
        ids = ['aabb00000001', 'aabb00000002']
        for message_id in ids:
            self.relay.post_message(source, {'id': message_id, 'to': 'codex-0f12ab@win', 'sender': 'fixture', 'body': 'valid'})
        page = self.relay.inbox(target)
        self.assertEqual([row['id'] for row in page['messages']], ids)
        self.assertEqual(page['quarantined'], 56)
        self.assertEqual(self.relay.inbox(source), {'messages': []})  # quarantine count is inbox-scoped
        with self.assertRaises(R.Fail) as error:
            self.relay.post_message(source, {'id': 'ffffffffffff', 'to': 'codex-0f12ab@win', 'sender': 'fixture', 'body': 'valid'})
        self.assertEqual(error.exception.status, 409)  # never report quarantined data as successfully queued
        with self.assertRaises(R.Fail) as error:
            self.relay.ack(target, {'ids': [ids[0], '000000000000\n']})
        self.assertEqual(error.exception.status, 400)
        self.assertEqual(self.relay.ack(target, {'ids': ids + ['ffffffffffff']}), {'acked': 2})
        self.assertEqual(self.relay.inbox(target), {'messages': [], 'quarantined': 56})
        self.relay.purge(now=2 + R.KEEP_UNACKED)
        with self.relay.db() as db:
            rows = db.execute('SELECT body, attachments FROM messages ORDER BY seq').fetchall()
        self.assertEqual([tuple(row) for row in rows], [('keep this', '[]')] * 56)

    def test_legacy_invalid_device_and_session_are_not_advertised(self):
        mac, _ = self.two_devices()
        source = self.relay.auth('Bearer ' + mac)
        with self.relay.db() as db:
            db.execute('INSERT INTO devices (name, token_hash, created) VALUES (?, ?, ?)',
                       ('legacy\n', R.digest('synthetic'), 1))
            db.execute('INSERT INTO sessions (device, name, host, updated) VALUES (?, ?, ?, ?)',
                       ('win', 'old-session\n', 'fixture', 1))
        with self.assertRaises(R.Fail) as error:
            self.relay.auth('Bearer synthetic')
        self.assertEqual(error.exception.status, 401)
        devices = self.relay.directory(source)['devices']
        self.assertEqual([d['name'] for d in devices], ['mac', 'win'])
        self.assertEqual(devices[1]['sessions'], [{'name': 'codex-0f12ab', 'host': 'codex'}])
        with self.assertRaises(R.Fail) as error:
            self.relay.post_message(source, {'id': 'aabb00000001', 'to': 'missing@win', 'sender': 'fixture', 'body': 'valid'})
        self.assertNotIn('old-session', str(error.exception))
        with self.relay.db() as db:
            self.assertIsNotNone(db.execute('SELECT 1 FROM devices WHERE name=?', ('legacy\n',)).fetchone())
            self.assertIsNotNone(db.execute('SELECT 1 FROM sessions WHERE name=?', ('old-session\n',)).fetchone())

    def test_legacy_schema_migration_keeps_sessions_and_queued_messages(self):
        legacy = Path(self.tmp.name) / 'legacy.db'
        with database(str(legacy)) as db:
            db.executescript("""
              CREATE TABLE sessions (device TEXT NOT NULL, name TEXT NOT NULL, host TEXT, updated REAL NOT NULL,
                                     PRIMARY KEY(device, name));
              CREATE TABLE messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                                     from_device TEXT NOT NULL, to_device TEXT NOT NULL, to_session TEXT NOT NULL,
                                     sender TEXT NOT NULL, body TEXT NOT NULL, attachments TEXT NOT NULL,
                                     created REAL NOT NULL);
              INSERT INTO sessions VALUES ('win', 'legacy', 'codex', 1);
              INSERT INTO messages VALUES (1, 'aabb00000001', 'mac', 'win', 'legacy', 'client', 'legacy body', '[]', 1);
            """)
        relay = R.Relay(legacy)
        R.Relay(legacy)  # idempotent across concurrent CLI/server startup boundaries
        mac, win = [relay.auth('Bearer ' + relay.join({'name': name, 'invite': relay.invite()})['token'])
                    for name in ('mac', 'win')]
        self.assertEqual(relay.directory(mac)['devices'][1]['sessions'][0]['name'], 'legacy')
        self.assertEqual(relay.inbox(win)['messages'][0]['body'], 'legacy body')
        relay.ack(win, {'ids': ['aabb00000001']}, now=100)
        self.assertEqual(relay.post_message(mac, {'id': 'aabb00000001', 'to': 'legacy@win',
                                                  'body': 'legacy body', 'sender': 'client'}, now=101),
                         {'id': 'aabb00000001', 'seq': 1, 'duplicate': True})

    def test_ack_receipts_are_expiring_and_count_bounded(self):
        mac, win = [self.relay.auth('Bearer ' + token) for token in self.two_devices()]
        def post(i, now):
            return self.relay.post_message(mac, {'id': '%012x' % i, 'to': 'codex-0f12ab@win',
                                                 'body': 'fixture', 'sender': 'client'}, now=now)
        with patch.object(R, 'MAX_ACK_RECEIPTS', 2):
            for i in range(1, 4):
                post(i, 99)
            self.relay.ack(win, {'ids': ['%012x' % i for i in range(1, 4)]}, now=100)
            self.assertFalse(post(1, 101)['duplicate'])
            self.assertTrue(post(2, 101)['duplicate'])
            self.assertFalse(post(3, 100 + R.KEEP_ACK_RECEIPTS)['duplicate'])
            with database(str(self.db)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM ack_receipts').fetchone()[0], 1)

    def test_leave_with_json_body_keeps_connection_reusable(self):
        mac = self.join('mac')
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        try:
            conn.request('POST', '/v1/leave', body='{}', headers={'Authorization': 'Bearer ' + mac})
            response = conn.getresponse()
            self.assertEqual((response.status, json.loads(response.read())), (200, {'left': 'mac'}))
            original_socket = conn.sock
            self.assertIsNotNone(original_socket)
            conn.request('GET', '/v1/health')
            self.assertIs(conn.sock, original_socket)
            response = conn.getresponse()
            self.assertEqual((response.status, json.loads(response.read())['capabilities']), (200, R.CAPABILITIES))
        finally:
            conn.close()

    def test_message_goes_to_the_target_device_once_then_is_deleted_on_ack(self):
        mac, win = self.two_devices()
        code, out = self.send(mac, 'codex-0f12ab@win')
        self.assertEqual((code, out['duplicate']), (200, False))
        self.assertEqual(self.send(mac, 'codex-0f12ab@win')[1]['duplicate'], True)  # a retried send is a no-op
        self.assertEqual(self.call('GET', '/v1/inbox', token=mac)[1]['messages'], [])
        msgs = self.call('GET', '/v1/inbox', token=win)[1]['messages']
        self.assertEqual(len(msgs), 1)
        self.assertEqual((msgs[0]['from'], msgs[0]['to'], msgs[0]['sender'], msgs[0]['body']),
                         ('mac', 'codex-0f12ab', 'codex-frontend', 'hello'))
        self.assertEqual(self.call('POST', '/v1/ack', {'ids': [msgs[0]['id']]}, mac)[1], {'acked': 0})  # not mac's
        self.assertEqual(self.call('POST', '/v1/ack', {'ids': [msgs[0]['id']]}, win)[1], {'acked': 1})
        self.assertEqual(self.call('GET', '/v1/inbox', token=win)[1]['messages'], [])
        self.assertEqual(self.send(mac, 'codex-0f12ab@win'), (200, dict(out, duplicate=True)))
        self.assertEqual(self.send(win, 'claude-4a6b8c@mac')[0], 409)
        self.assertEqual(self.call('POST', '/v1/leave', {}, mac)[0], 200)
        self.assertEqual(self.send(self.join('mac'), 'codex-0f12ab@win')[0], 409)
        self.assertEqual(self.call('GET', '/v1/inbox', token=win)[1]['messages'], [])
        with database(str(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)

    def test_the_sending_device_comes_from_its_token_not_the_body(self):
        mac, win = self.two_devices()
        self.call('POST', '/v1/messages', {'id': 'b1b2c3d4e5f6', 'to': 'codex-0f12ab@win', 'sender': 'x',
                                           'body': 'hi', 'from': 'evil'}, mac)
        self.assertEqual(self.call('GET', '/v1/inbox', token=win)[1]['messages'][0]['from'], 'mac')

    def test_unknown_targets_and_reused_ids_are_refused(self):
        mac, win = self.two_devices()
        code, out = self.send(mac, 'nope@win')
        self.assertEqual(code, 404)
        self.assertIn('known: codex-0f12ab', out['error'])
        self.assertEqual(self.send(mac, 'codex-0f12ab@nowhere')[0], 404)
        self.assertEqual(self.send(mac, 'no-at-sign')[0], 400)
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id='../etc')[0], 400)
        self.send(mac, 'codex-0f12ab@win', msg_id='c1b2c3d4e5f6')
        self.assertEqual(self.send(win, 'claude-4a6b8c@mac', msg_id='c1b2c3d4e5f6')[0], 409)

    def test_attachments_round_trip_with_checks(self):
        mac, win = self.two_devices()
        raw = 'notes 中文\n'.encode()
        ok = [{'name': 'notes.md', 'data': base64.b64encode(raw).decode()}]
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', attachments=ok)[0], 200)
        att = self.call('GET', '/v1/inbox', token=win)[1]['messages'][0]['attachments'][0]
        self.assertEqual((att['name'], att['size'], att['sha256']), ('notes.md', len(raw), hashlib.sha256(raw).hexdigest()))
        self.assertEqual(base64.b64decode(att['data']), raw)
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id='d1b2c3d4e5f6',
                                   attachments=[{'name': '../x', 'data': ''}])[0], 400)
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id='d2b2c3d4e5f6',
                                   attachments=[{'name': 'a', 'data': '!!notbase64'}])[0], 400)
        big = base64.b64encode(b'x' * (R.MAX_FILE + 1)).decode()
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id='d3b2c3d4e5f6',
                                   attachments=[{'name': 'big', 'data': big}])[0], 413)

    def test_empty_attachment_is_preserved_but_data_must_be_text(self):
        mac, win = self.two_devices()
        for index, attachment in enumerate(({'name': 'empty.txt'}, {'name': 'empty.txt', 'data': None},
                                            {'name': 'empty.txt', 'data': False})):
            self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id=f'{index:012x}', attachments=[attachment])[0], 400)
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', attachments=[{'name': 'empty.txt', 'data': ''}])[0], 200)
        row = self.call('GET', '/v1/inbox', token=win)[1]['messages'][0]
        self.assertEqual(row['attachments'], [{'name': 'empty.txt', 'data': '', 'size': 0,
                                              'sha256': hashlib.sha256(b'').hexdigest()}])

    def test_inbox_page_fits_maximum_message_and_drains_in_order(self):
        mac, win = self.two_devices()
        encoded = base64.b64encode(b'x' * R.MAX_FILE).decode()
        files = [{'name': 'part-%d.txt' % i, 'data': encoded} for i in range(R.MAX_FILES_TOTAL // R.MAX_FILE)]
        ids = ['aabb00000001', 'aabb00000002']
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', body='\"' * R.MAX_BODY, msg_id=ids[0], attachments=files)[0], 200)
        self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id=ids[1], attachments=files[:1])[0], 200)
        req = urllib.request.Request(self.url + '/v1/inbox', headers={'Authorization': 'Bearer ' + win})
        for expected in ids:
            with urllib.request.urlopen(req, timeout=40) as res:
                data = res.read()
            self.assertLessEqual(len(data), R.MAX_INBOX_BYTES)
            page = json.loads(data)['messages']
            self.assertEqual([m['id'] for m in page], [expected])
            if expected == ids[0]:
                self.assertEqual([a['data'] for a in page[0]['attachments']], [encoded] * len(files))
            self.assertEqual(self.call('POST', '/v1/ack', {'ids': [expected]}, win)[1], {'acked': 1})
        self.assertEqual(self.call('GET', '/v1/inbox', token=win)[1]['messages'], [])

    def test_inbox_long_poll_wakes_when_a_message_arrives(self):
        mac, win = self.two_devices()
        got = {}

        def poll():
            t = time.time()
            got['out'] = self.call('GET', '/v1/inbox?wait=20', token=win)[1]
            got['took'] = time.time() - t
        th = threading.Thread(target=poll)
        th.start()
        time.sleep(0.5)
        self.send(mac, 'codex-0f12ab@win')
        th.join(30)
        self.assertEqual(len(got['out']['messages']), 1)
        self.assertLess(got['took'], 5)

    def test_empty_long_poll_returns_after_wait(self):
        mac, _ = self.two_devices()
        t = time.time()
        self.assertEqual(self.call('GET', '/v1/inbox?wait=1', token=mac)[1], {'messages': []})
        self.assertGreaterEqual(time.time() - t, 0.9)

    def test_old_unacknowledged_messages_expire(self):
        mac, win = self.two_devices()
        self.send(mac, 'codex-0f12ab@win')
        self.relay.purge(now=time.time() + R.KEEP_UNACKED + 10)
        self.assertEqual(self.call('GET', '/v1/inbox', token=win)[1]['messages'], [])

    def test_errors_are_json_and_never_tracebacks(self):
        mac = self.join('mac')
        req = urllib.request.Request(self.url + '/v1/messages', data=b'not json', method='POST',
                                     headers={'Authorization': 'Bearer ' + mac})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(cm.exception.code, 400)
        self.assertEqual(json.loads(cm.exception.read()), {'error': 'body is not JSON'})
        self.assertEqual(self.call('GET', '/v1/nothing', token=mac)[0], 404)


    # --- leaving, kicking and the admin device ------------------------------------------------------------------
    def three(self):
        a, b, c = self.join('first'), self.join('second'), self.join('third')
        for t, n in ((a, 'first-s'), (b, 'second-s'), (c, 'third-s')):
            self.call('PUT', '/v1/sessions', {'sessions': [{'name': n, 'host': 'claude'}]}, t)
        return a, b, c

    def admins(self, token):
        return [d['name'] for d in self.call('GET', '/v1/directory', token=token)[1]['devices'] if d['admin']]

    def test_the_first_device_is_admin_and_only_it_may_kick(self):
        a, b, c = self.three()
        self.assertEqual(self.admins(b), ['first'])
        self.assertEqual([self.call('GET', '/v1/me', token=t)[1]['admin'] for t in (a, b, c)], [True, False, False])
        code, out = self.call('POST', '/v1/kick', {'device': 'third'}, b)
        self.assertEqual(code, 403)
        self.assertIn('(first)', out['error'])
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'first'}, a)[0], 400)  # leave, not kick, for itself
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'nobody'}, a)[0], 404)
        self.call('POST', '/v1/messages', {'id': 'e1e2e3e4e5e6', 'to': 'third-s@third', 'sender': 'x', 'body': 'hi'}, b)
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'third'}, a), (200, {'kicked': 'third'}))
        self.assertEqual(self.call('GET', '/v1/me', token=c)[0], 401)
        self.assertEqual([d['name'] for d in self.call('GET', '/v1/directory', token=a)[1]['devices']], ['first', 'second'])
        with database(str(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE to_device='third'").fetchone()[0], 0)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.relay.invite(), 'name': 'third'})[0], 409)

    def test_leaving_deletes_the_device_frees_its_name_and_passes_admin_on(self):
        a, b, c = self.three()
        self.call('POST', '/v1/messages', {'id': 'f1e2e3e4e5e6', 'to': 'first-s@first', 'sender': 'x', 'body': 'hi'}, b)
        self.assertEqual(self.call('POST', '/v1/leave', {}, a), (200, {'left': 'first'}))
        self.assertEqual(self.call('GET', '/v1/me', token=a)[0], 401)
        self.assertEqual(self.admins(b), ['second'])  # the next oldest
        self.assertTrue(self.call('GET', '/v1/me', token=b)[1]['admin'])
        self.assertEqual(self.call('POST', '/v1/kick', {'device': 'third'}, b)[0], 200)
        with database(str(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE to_device='first'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM devices WHERE name='first'").fetchone()[0], 0)
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.relay.invite(), 'name': 'first'})[0], 200)
        self.assertEqual(self.admins(b), ['second'])  # rejoining makes it the newest, not admin again
        self.assertEqual(self.call('POST', '/v1/leave', {}, b)[0], 200)
        self.assertEqual(self.relay.admin_device(), 'first')

    def test_server_revoke_also_passes_admin_on_and_drops_waiting_messages(self):
        a, b, _ = self.three()
        self.call('POST', '/v1/messages', {'id': 'a9e2e3e4e5e6', 'to': 'first-s@first', 'sender': 'x', 'body': 'hi'}, b)
        self.assertTrue(self.relay.revoke('first'))
        self.assertFalse(self.relay.revoke('first'))
        self.assertEqual(self.relay.admin_device(), 'second')
        with database(str(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE to_device='first'").fetchone()[0], 0)

    # --- display names ------------------------------------------------------------------------------------------
    def test_a_device_labels_itself_and_others_see_the_label_next_to_its_name(self):
        mac, win = self.two_devices()
        code, out = self.call('PUT', '/v1/me', {'displayName': '  Alex 的\n 台式机 '}, win)
        self.assertEqual((code, out), (200, {'device': 'win', 'displayName': 'Alex 的 台式机'}))
        self.assertEqual(self.call('GET', '/v1/me', token=win)[1]['displayName'], 'Alex 的 台式机')
        names = {d['name']: d['displayName'] for d in self.call('GET', '/v1/directory', token=mac)[1]['devices']}
        self.assertEqual(names, {'mac': '', 'win': 'Alex 的 台式机'})
        self.send(win, 'claude-4a6b8c@mac', sender='codex')
        msg = self.call('GET', '/v1/inbox', token=mac)[1]['messages'][0]
        self.assertEqual((msg['from'], msg['fromDisplayName']), ('win', 'Alex 的 台式机'))
        self.assertEqual(self.relay.devices()[1]['display_name'], 'Alex 的 台式机')
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': ''}, win)[1]['displayName'], '')

    def test_display_names_cannot_route_or_carry_tricks(self):
        mac, win = self.two_devices()
        self.call('PUT', '/v1/me', {'displayName': 'laptop'}, win)
        self.assertEqual(self.send(mac, 'codex-0f12ab@laptop')[0], 404)  # labels are not addresses
        for bad in ('codex@mac', 'a\u202eb', 'a\x00b', 'a\ud800b', 42):
            self.assertEqual(self.call('PUT', '/v1/me', {'displayName': bad}, win)[0], 400, bad)
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': 'x'})[0], 401)

    def test_display_name_limit_uses_normalized_utf8_bytes(self):
        win = self.join('win')
        for valid, too_long in (('x' * 64, 'x' * 65), ('中' * 21 + 'x', '中' * 21 + 'xy'),
                                ('😀' * 16, '😀' * 16 + 'x')):
            with self.subTest(valid=valid):
                self.assertEqual(len(valid.encode('utf-8')), 64)
                self.assertEqual(len(too_long.encode('utf-8')), 65)
                padded = '  \n' + valid + '\t  '
                self.assertEqual(self.call('PUT', '/v1/me', {'displayName': padded}, win),
                                 (200, {'device': 'win', 'displayName': valid}))
                status, out = self.call('PUT', '/v1/me', {'displayName': too_long}, win)
                self.assertEqual((status, out['error']), (400, 'displayName must be at most 64 UTF-8 bytes'))
                self.assertEqual(self.call('GET', '/v1/me', token=win)[1]['displayName'], valid)
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': '\t \n '}, win)[1]['displayName'], '')

    def test_existing_display_name_is_not_changed_by_the_new_limit(self):
        win = self.join('win')
        legacy = '中' * 40  # valid under the previous 40-character rule; 120 bytes
        with self.relay.db() as db:
            db.execute('UPDATE devices SET display_name=? WHERE name=?', (legacy, 'win'))
        self.assertEqual(self.call('GET', '/v1/me', token=win)[1]['displayName'], legacy)
        self.assertEqual(self.call('GET', '/v1/directory', token=win)[1]['devices'][0]['displayName'], legacy)
        self.assertEqual(self.call('PUT', '/v1/me', {'displayName': legacy}, win)[0], 400)
        self.assertEqual(self.call('GET', '/v1/me', token=win)[1]['displayName'], legacy)

    def test_an_old_database_gains_the_column(self):
        old = Path(self.tmp.name) / 'old.db'
        with database(str(old)) as db:
            db.executescript(R.SCHEMA)  # the 0.1 schema: devices has no display_name
            db.execute("INSERT INTO devices (name, token_hash, created) VALUES ('mac', 'h', 1)")
        with database(str(old)) as db:
            self.assertNotIn('display_name', [r[1] for r in db.execute('PRAGMA table_info(devices)')])
        self.assertEqual(R.Relay(old).devices()[0]['display_name'], '')

    # --- limits for a relay on the internet ----------------------------------------------------------------------
    def test_repeated_bad_tokens_and_invites_block_the_address(self):
        mac = self.join('mac')
        for _ in range(R.FAILURES_ALLOWED):
            self.call('GET', '/v1/me', token='wrong')
        self.assertEqual(self.call('GET', '/v1/me', token=mac)[0], 429)  # even a good token, from that address
        self.assertEqual(self.call('POST', '/v1/join', {'invite': self.relay.invite(), 'name': 'win'})[0], 429)
        self.assertEqual(self.call('GET', '/v1/health')[0], 200)
        self.guard.now = lambda: time.time() + R.FAILURE_WINDOW + 1
        self.assertEqual(self.call('GET', '/v1/me', token=mac)[0], 200)

    def raw(self, head):
        """Send only the request line and headers (no body) and return the status line the relay answers with."""
        import socket
        with socket.create_connection(self.server.server_address, timeout=10) as sock:
            sock.sendall(head.encode())
            return sock.recv(200).split(b'\r\n')[0]

    def test_oversized_and_bad_lengths_are_refused_before_reading(self):
        self.assertIn(b' 413 ', self.raw('POST /v1/join HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n'
                                         % (R.MAX_JOIN_REQUEST + 1)))
        mac = self.join('mac')
        auth = 'Authorization: Bearer %s\r\n' % mac
        self.assertIn(b' 413 ', self.raw('PUT /v1/sessions HTTP/1.1\r\nHost: x\r\n%sContent-Length: %d\r\n\r\n'
                                         % (auth, R.MAX_SMALL_REQUEST + 1)))
        self.assertIn(b' 400 ', self.raw('PUT /v1/sessions HTTP/1.1\r\nHost: x\r\n%sContent-Length: -5\r\n\r\n' % auth))
        self.assertIn(b' 400 ', self.raw('PUT /v1/sessions HTTP/1.1\r\nHost: x\r\n%sContent-Length: abc\r\n\r\n' % auth))

    def test_unauthenticated_uploads_are_not_read(self):
        # A huge Content-Length without a token is answered 401 at once, without waiting for the body.
        import socket
        with socket.create_connection(self.server.server_address, timeout=10) as sock:
            sock.sendall(b'POST /v1/messages HTTP/1.1\r\nHost: x\r\nContent-Length: 30000000\r\n\r\n')
            self.assertIn(b' 401 ', sock.recv(200))

    def test_connections_per_address_are_capped(self):
        import socket
        old = R.MAX_PER_ADDRESS
        R.MAX_PER_ADDRESS = 2
        try:
            held = [socket.create_connection(self.server.server_address, timeout=5) for _ in range(2)]
            time.sleep(0.3)
            with socket.create_connection(self.server.server_address, timeout=5) as extra:
                extra.sendall(b'GET /v1/health HTTP/1.1\r\nHost: x\r\n\r\n')
                try:
                    self.assertEqual(extra.recv(100), b'')  # closed without an answer
                except ConnectionResetError:
                    pass
            for h in held:
                h.close()
            time.sleep(0.3)
            self.assertEqual(self.call('GET', '/v1/health')[0], 200)
        finally:
            R.MAX_PER_ADDRESS = old

    def test_undelivered_messages_per_device_are_capped(self):
        mac, win = self.two_devices()
        old = R.MAX_PENDING_PER_DEVICE
        R.MAX_PENDING_PER_DEVICE = 2
        try:
            self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id='f1b2c3d4e5f6')[0], 200)
            self.assertEqual(self.send(mac, 'codex-0f12ab@win', msg_id='f2b2c3d4e5f6')[0], 200)
            code, out = self.send(mac, 'codex-0f12ab@win', msg_id='f3b2c3d4e5f6')
            self.assertEqual(code, 507)
            self.assertIn('connector running', out['error'])
        finally:
            R.MAX_PENDING_PER_DEVICE = old

    def test_plain_http_is_refused_off_loopback(self):
        with self.assertRaises(SystemExit):
            R.make_server(self.relay, '0.0.0.0', 0)


if __name__ == '__main__':
    unittest.main()
