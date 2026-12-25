#!/usr/bin/env python3
"""Agent Msg Delivery relay: forwards Agent Msg Inbox messages between a team's machines.

Python 3.7+ standard library and SQLite only. On 127.0.0.1 it can serve plain HTTP (for tests, or behind a TLS
proxy on the same host). On any other address it serves HTTPS itself and refuses to start without a certificate.
Clients refuse plain http:// to anything but localhost.

    python3 relay.py serve  --db relay.db [--host 127.0.0.1] [--port 8787] [--tls-cert cert.pem --tls-key key.pem]
    python3 relay.py invite --db relay.db [--hours 24] [--uses 1] [--url https://host:port --cert cert.pem]
                                          # prints a one-time join code (and the full join command)
    python3 relay.py devices --db relay.db
    python3 relay.py revoke --db relay.db <device>

Admin actions are this command line, run on the server; there is no admin API for the server's operator.

Among the devices, the one that joined first (and is still in) is the relay's admin: it may kick other devices.
When it leaves or is removed, the next oldest device becomes admin. There is no stored role, so this cannot get out
of step. A device that leaves frees its name (it can join again with a new invite); a kicked or revoked device's
name stays taken, so nobody else can pick it up and receive messages meant for it.

Exposed to the internet, it limits: open connections (in all and per address), failed logins per address,
concurrent large uploads, long-polls per device, and how much waits undelivered per device and in all.

HTTP API (JSON; every call but health and join needs `Authorization: Bearer <device token>`):

    GET  /v1/health
    POST /v1/join        {invite, name}                  -> {device, token}
    GET  /v1/me                                          -> {device, displayName}
    PUT  /v1/me          {displayName}                   -> {device, displayName}   a label only; "" clears it
    POST /v1/leave                                       -> {left}      this device leaves: token, sessions and
                                                                        messages waiting for it are deleted
    POST /v1/kick        {device}                        -> {kicked}    only the relay's admin device
    PUT  /v1/sessions    {sessions: [{name, host}]}      -> {count}     this device's sessions (replaces the list)
    GET  /v1/directory                                   -> {devices: [{name, lastSeen, sessions: [...]}]}
    POST /v1/messages    {id, to: "session@device", sender, body, attachments: [{name, data (base64)}]}
                                                         -> {id, seq, duplicate}
    GET  /v1/inbox?wait=25                               -> {messages: [...]}   long-polls until one arrives
    POST /v1/ack         {ids: [...]}                    -> {acked}     the relay then deletes those messages

A message is stored once per id (a retried send is a no-op), kept until the receiving device acknowledges it,
and deleted after that. Unacknowledged messages expire after 30 days. The relay records which device sent a
message from its token; the sender's display name is the client's.
"""
import argparse
import base64
import binascii
import hashlib
import json
import math
import os
import re
import secrets
import socket
import sqlite3
import ssl
import sys
import threading
import time
import unicodedata
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

VERSION = '0.2.1'
CAPABILITIES = {'replyOnly': True, 'frontDesk': False, 'webAdmin': False, 'ackReceipts': True}
NAME_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,31}$')
SESSION_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,63}$')
MSG_ID_RE = re.compile(r'^[0-9a-f]{12,32}$')
MAX_REQUEST = 32 * 1024 * 1024
MAX_BODY = 256 * 1024
MAX_INBOX_BYTES = 32 * 1024 * 1024  # includes JSON and base64; fits one maximum-sized message
MAX_FILES = 10
MAX_FILE = 5 * 1024 * 1024
MAX_FILES_TOTAL = 20 * 1024 * 1024
MAX_SESSIONS = 200
MAX_WAIT = 30
KEEP_UNACKED = 30 * 24 * 3600
KEEP_ACK_RECEIPTS = 7 * 24 * 3600
MAX_ACK_RECEIPTS = 50_000
MAX_DISPLAY_NAME_BYTES = 64
FILE_NAME_RE = re.compile(r'^[^/\\:\x00]{1,128}$')

# Limits for a relay that is reachable from the internet.
MAX_SMALL_REQUEST = 1024 * 1024          # every request but POST /v1/messages
MAX_JOIN_REQUEST = 8 * 1024
MAX_CONNECTIONS = 64                     # open connections in all
MAX_PER_ADDRESS = 16                     # open connections from one IP address
MAX_BIG_UPLOADS = 4                      # requests over 1 MB being read at once (bounds memory)
MAX_WAITS_PER_DEVICE = 4                 # concurrent long-polls per device
MAX_PENDING_PER_DEVICE = 1000            # undelivered messages waiting for one device
MAX_PENDING_BYTES_PER_DEVICE = 200 * 1024 * 1024
MAX_STORE_BYTES = 1024 * 1024 * 1024     # undelivered messages in all
FAILURES_ALLOWED = 20                    # failed logins / joins per IP address ...
FAILURE_WINDOW = 600                     # ... per 10 minutes, then 429 until the window ends
SOCKET_TIMEOUT = 45                      # seconds a client may stay silent mid-request (incl. the TLS handshake)

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (name TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, created REAL NOT NULL,
                                    last_seen REAL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS invites (code_hash TEXT PRIMARY KEY, expires REAL NOT NULL, uses_left INTEGER NOT NULL,
                                    created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (device TEXT NOT NULL, name TEXT NOT NULL, host TEXT, updated REAL NOT NULL,
                                     PRIMARY KEY (device, name));
CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
                                     from_device TEXT NOT NULL, to_device TEXT NOT NULL, to_session TEXT NOT NULL,
                                     sender TEXT NOT NULL, body TEXT NOT NULL, attachments TEXT NOT NULL,
                                     created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS messages_to ON messages (to_device, seq);
CREATE TABLE IF NOT EXISTS ack_receipts (receipt_order INTEGER PRIMARY KEY AUTOINCREMENT,
                                        seq INTEGER NOT NULL, id TEXT UNIQUE NOT NULL, from_device TEXT NOT NULL,
                                        from_generation TEXT, expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ack_receipts_expiry ON ack_receipts (expires);
"""


def valid_identifier(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def valid_envelope(message_id, source, target, session):
    return (valid_identifier(MSG_ID_RE, message_id) and valid_identifier(NAME_RE, source)
            and valid_identifier(NAME_RE, target) and valid_identifier(SESSION_RE, session))


# Internal SQL predicate; values come from the row, not request SQL.
VALID_ENVELOPE = 'relay_valid_envelope(id, from_device, to_device, to_session)'


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


class Fail(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status


DeviceCredential = namedtuple('DeviceCredential', ('name', 'token_hash'))


class Relay:
    def __init__(self, db_path):
        self.db_path = str(db_path)
        self.arrived = threading.Condition()
        with self.db() as db:
            db.executescript(SCHEMA)
            db.execute('BEGIN IMMEDIATE')
            for table, column, declaration in (
                ('devices', 'display_name', "TEXT NOT NULL DEFAULT ''"),
                ('sessions', 'listed', 'INTEGER NOT NULL DEFAULT 1'),
                ('messages', 'from_generation', 'TEXT'),
            ):
                if column not in {r['name'] for r in db.execute('PRAGMA table_info(%s)' % table)}:
                    db.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, declaration))
            db.execute('COMMIT')

    def db(self):
        conn = sqlite3.connect(self.db_path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.create_function('relay_valid_envelope', 4, valid_envelope)
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA busy_timeout=15000')
        return _Closing(conn)

    # --- admin (command line) -------------------------------------------------------------------------------
    def invite(self, hours=24, uses=1, now=None):
        now = time.time() if now is None else now
        code = secrets.token_hex(16)  # hex: never starts with '-', so it is safe as a command-line argument
        with self.db() as db:
            db.execute('INSERT INTO invites VALUES (?,?,?,?)', (digest(code), now + hours * 3600, int(uses), now))
        return code

    def devices(self):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT name, display_name, created, last_seen, revoked FROM devices '
                                                'ORDER BY name')]

    def revoke(self, name):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            n = db.execute('UPDATE devices SET revoked=1 WHERE name=? AND revoked=0', (name,)).rowcount
            db.execute('DELETE FROM sessions WHERE device=?', (name,))
            db.execute('DELETE FROM messages WHERE to_device=?', (name,))  # never readable now
            db.execute('COMMIT')
        with self.arrived:
            self.arrived.notify_all()
        return bool(n)

    @staticmethod
    def _admin(db):
        """The relay's admin device: the oldest one still in. None if there are no devices."""
        # A legacy invalid admin cannot authenticate, but do not silently transfer its role.
        row = db.execute('SELECT name FROM devices WHERE revoked=0 ORDER BY created, rowid LIMIT 1').fetchone()
        return row['name'] if row else None

    def admin_device(self):
        with self.db() as db:
            return self._admin(db)

    def leave(self, credential):
        """The device removes itself: its token, sessions and the messages still waiting for it. Its name is free
        again. If it was the admin, the next oldest device is admin from now on."""
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            device = self._require_device(db, credential)
            db.execute('DELETE FROM sessions WHERE device=?', (device,))
            db.execute('DELETE FROM messages WHERE to_device=?', (device,))
            db.execute('DELETE FROM devices WHERE name=?', (device,))
            admin = self._admin(db)
            db.execute('COMMIT')
        with self.arrived:
            self.arrived.notify_all()
        return {'left': device, 'admin': admin}

    def kick(self, credential, data):
        """The admin device removes another device. Like revoke: its name stays taken."""
        target = data.get('device')
        if not valid_identifier(NAME_RE, target):
            raise Fail(400, 'invalid device name')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                device = self._require_device(db, credential)
                if self._admin(db) != device:
                    raise Fail(403, 'only the relay\'s admin device (%s) may kick' % self._admin(db))
                if target == device:
                    raise Fail(400, 'use leave to remove this device')
                if not db.execute('SELECT 1 FROM devices WHERE name=? AND revoked=0', (target,)).fetchone():
                    raise Fail(404, 'no device named %r' % target)
                db.execute('UPDATE devices SET revoked=1 WHERE name=?', (target,))
                db.execute('DELETE FROM sessions WHERE device=?', (target,))
                db.execute('DELETE FROM messages WHERE to_device=?', (target,))
                db.execute('COMMIT')
            except Exception:
                db.execute('ROLLBACK')
                raise
        with self.arrived:
            self.arrived.notify_all()
        return {'kicked': target}

    def purge(self, now=None):
        now = time.time() if now is None else now
        with self.db() as db:
            # Leave quarantined legacy rows intact for an operator to recover from a backup.
            db.execute('DELETE FROM messages WHERE created < ? AND ' + VALID_ENVELOPE, (now - KEEP_UNACKED,))
            db.execute('DELETE FROM invites WHERE expires < ? OR uses_left <= 0', (now,))
            db.execute('DELETE FROM ack_receipts WHERE expires <= ?', (now,))

    # --- API ------------------------------------------------------------------------------------------------
    def join(self, data, now=None):
        now = time.time() if now is None else now
        code, name = str(data.get('invite') or ''), data.get('name')
        if not valid_identifier(NAME_RE, name):
            raise Fail(400, 'device name must be 2-32 lowercase letters, digits or -')
        token = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT uses_left, expires FROM invites WHERE code_hash=?', (digest(code),)).fetchone()
            if row is None or row['uses_left'] <= 0 or row['expires'] < now:
                db.execute('ROLLBACK')
                raise Fail(403, 'invite is unknown, used up or expired')
            if db.execute('SELECT 1 FROM devices WHERE name=?', (name,)).fetchone():
                db.execute('ROLLBACK')
                raise Fail(409, 'a device named %r already exists; pick another name' % name)
            db.execute('UPDATE invites SET uses_left = uses_left - 1 WHERE code_hash=?', (digest(code),))
            db.execute('INSERT INTO devices (name, token_hash, created, last_seen) VALUES (?,?,?,?)',
                       (name, digest(token), now, now))
            db.execute('COMMIT')
        return {'device': name, 'token': token}

    def auth(self, header, now=None):
        if not header or not header.startswith('Bearer '):
            raise Fail(401, 'missing device token')
        token_hash = digest(header[7:].strip())
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT name FROM devices WHERE token_hash=? AND revoked=0', (token_hash,)).fetchone()
            if row is None or not valid_identifier(NAME_RE, row['name']):
                raise Fail(401, 'unknown or revoked device token')
            db.execute('UPDATE devices SET last_seen=? WHERE token_hash=?', (time.time() if now is None else now, token_hash))
            db.execute('COMMIT')
        return DeviceCredential(row['name'], token_hash)

    @staticmethod
    def _require_device(db, credential):
        # This check and the operation use the same transaction/snapshot, including each long-poll read.
        if not valid_identifier(NAME_RE, credential.name) or not db.execute(
                'SELECT 1 FROM devices WHERE name=? AND token_hash=? AND revoked=0', credential).fetchone():
            raise Fail(401, 'unknown or revoked device token')
        return credential.name

    def put_sessions(self, credential, data, now=None):
        now = time.time() if now is None else now
        items = data.get('sessions')
        if not isinstance(items, list) or len(items) > MAX_SESSIONS:
            raise Fail(400, 'sessions must be a list of at most %d' % MAX_SESSIONS)
        rows = []
        for s in items:
            name = s.get('name') if isinstance(s, dict) else None
            if not valid_identifier(SESSION_RE, name):
                raise Fail(400, 'bad session name %r' % (name,))
            rows.append((name, str(s.get('host') or '')[:32], now, int(s.get('listed') is not False)))
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            device = self._require_device(db, credential)
            db.execute('DELETE FROM sessions WHERE device=?', (device,))
            db.executemany('INSERT OR REPLACE INTO sessions (device, name, host, updated, listed) VALUES (?,?,?,?,?)',
                           [(device, *row) for row in rows])
            db.execute('COMMIT')
        return {'count': len(rows)}

    def me(self, credential):
        with self.db() as db:
            db.execute('BEGIN')
            device = self._require_device(db, credential)
            row = db.execute('SELECT display_name FROM devices WHERE name=?', (device,)).fetchone()
            admin = self._admin(db)
        return {'device': device, 'displayName': row['display_name'] if row else '', 'admin': admin == device}

    def set_display_name(self, credential, data):
        """A device labels itself, e.g. "Alex's PC". The label is shown next to the device name, never instead of
        it, and is never used for routing, so it cannot be used to pass as another device."""
        name = data.get('displayName')
        if not isinstance(name, str):
            raise Fail(400, 'displayName must be text')
        name = ' '.join(name.split())  # one line, single spaces
        if '@' in name or any(unicodedata.category(c)[0] == 'C' for c in name):
            raise Fail(400, 'displayName may not contain @ or control characters')
        if len(name.encode('utf-8')) > MAX_DISPLAY_NAME_BYTES:
            raise Fail(400, 'displayName must be at most %d UTF-8 bytes' % MAX_DISPLAY_NAME_BYTES)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            device = self._require_device(db, credential)
            db.execute('UPDATE devices SET display_name=? WHERE name=?', (name, device))
            db.execute('COMMIT')
        return {'device': device, 'displayName': name}

    def directory(self, credential):
        with self.db() as db:
            db.execute('BEGIN')
            self._require_device(db, credential)
            devices = {r['name']: {'name': r['name'], 'displayName': r['display_name'], 'lastSeen': r['last_seen'],
                                   'sessions': []}
                       for r in db.execute('SELECT name, display_name, last_seen FROM devices WHERE revoked=0 ORDER BY name')
                       if valid_identifier(NAME_RE, r['name'])}
            admin = self._admin(db)
            for d in devices.values():
                d['admin'] = d['name'] == admin
            for r in db.execute('SELECT device, name, host FROM sessions WHERE listed=1 ORDER BY device, name'):
                if r['device'] in devices and valid_identifier(SESSION_RE, r['name']):
                    devices[r['device']]['sessions'].append({'name': r['name'], 'host': r['host']})
        return {'devices': list(devices.values())}

    def post_message(self, credential, data, now=None):
        now = time.time() if now is None else now
        msg_id, to = data.get('id'), data.get('to')
        sender, body = data.get('sender'), data.get('body')
        if not valid_identifier(MSG_ID_RE, msg_id):
            raise Fail(400, 'id must be 12-32 lowercase hex characters')
        if not isinstance(to, str) or '@' not in to:
            raise Fail(400, 'to must be session@device')
        session, target = to.rsplit('@', 1)
        if not valid_identifier(SESSION_RE, session) or not valid_identifier(NAME_RE, target):
            raise Fail(400, 'to must be session@device with valid names')
        if not isinstance(sender, str) or not sender.strip() or len(sender) > 64:
            raise Fail(400, 'sender must be 1-64 characters')
        try:
            body_size = len(body.encode()) if isinstance(body, str) else MAX_BODY + 1
            sender.encode()
        except UnicodeEncodeError:
            raise Fail(400, 'sender and body must be valid UTF-8 text') from None
        if body_size > MAX_BODY:
            raise Fail(400, 'body must be text of at most %d bytes' % MAX_BODY)
        items = data.get('attachments')
        attachments = self._check_attachments([] if items is None else items)
        packed = json.dumps(attachments)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            device = self._require_device(db, credential)
            # Keep the existing global wire-ID namespace (inbox ACK is by ID alone).
            # Only the original sender generation may claim a duplicate receipt.
            old = db.execute('SELECT seq, from_device, from_generation, ' + VALID_ENVELOPE +
                             ' AS deliverable FROM messages WHERE id=?', (msg_id,)).fetchone()
            if old is None:
                old = db.execute('SELECT seq, from_device, from_generation, 1 AS deliverable FROM ack_receipts '
                                 'WHERE id=? AND expires> ?', (msg_id, now)).fetchone()
            if old is not None:
                db.execute('ROLLBACK')
                if not old['deliverable'] or old['from_device'] != device or (
                        old['from_generation'] is not None and old['from_generation'] != credential.token_hash):
                    raise Fail(409, 'message id already used')
                return {'id': msg_id, 'seq': old['seq'], 'duplicate': True}
            db.execute('DELETE FROM ack_receipts WHERE id=?', (msg_id,))  # expired receipt, if any
            dev = db.execute('SELECT revoked FROM devices WHERE name=?', (target,)).fetchone()
            if dev is None or dev['revoked']:
                db.execute('ROLLBACK')
                raise Fail(404, 'no device named %r' % target)
            if not db.execute('SELECT 1 FROM sessions WHERE device=? AND name=?', (target, session)).fetchone():
                known = [r['name'] for r in db.execute('SELECT name FROM sessions WHERE device=? AND listed=1 ORDER BY name',
                                                       (target,)) if valid_identifier(SESSION_RE, r['name'])]
                db.execute('ROLLBACK')
                raise Fail(404, 'no session %r on %s; known: %s' % (session, target, ', '.join(known) or 'none'))
            size = body_size + len(packed)  # packed is ASCII, including escaped names
            db_size = 'length(CAST(body AS BLOB)) + length(CAST(attachments AS BLOB))'
            n, waiting = db.execute('SELECT count(*), coalesce(sum(' + db_size + '), 0) FROM messages '
                                    'WHERE to_device=?', (target,)).fetchone()
            total = db.execute('SELECT coalesce(sum(' + db_size + '), 0) FROM messages').fetchone()[0]
            if n >= MAX_PENDING_PER_DEVICE or waiting + size > MAX_PENDING_BYTES_PER_DEVICE:
                db.execute('ROLLBACK')
                raise Fail(507, '%s has too many undelivered messages; is its connector running?' % target)
            if total + size > MAX_STORE_BYTES:
                db.execute('ROLLBACK')
                raise Fail(507, 'the relay is full; try again later')
            cur = db.execute('INSERT INTO messages (id, from_device, to_device, to_session, sender, body, attachments, created, from_generation) '
                             'VALUES (?,?,?,?,?,?,?,?,?)', (msg_id, device, target, session, sender.strip(), body,
                                                          packed, now, credential.token_hash))
            seq = cur.lastrowid
            db.execute('COMMIT')
        with self.arrived:
            self.arrived.notify_all()
        return {'id': msg_id, 'seq': seq, 'duplicate': False}

    @staticmethod
    def _check_attachments(items):
        if not isinstance(items, list) or len(items) > MAX_FILES:
            raise Fail(400, 'at most %d attachments' % MAX_FILES)
        out, total = [], 0
        for a in items:
            name, data = (a.get('name'), a.get('data')) if isinstance(a, dict) else (None, None)
            if not isinstance(name, str) or not FILE_NAME_RE.fullmatch(name) or name in ('.', '..'):
                raise Fail(400, 'bad attachment name %r' % (name,))
            try:
                name.encode()
            except UnicodeEncodeError:
                raise Fail(400, 'attachment name must be valid UTF-8 text') from None
            try:
                if not isinstance(data, str):
                    raise TypeError('base64 text required')
                raw = base64.b64decode(data, validate=True)
            except (binascii.Error, TypeError, ValueError):
                raise Fail(400, 'attachment %r is not base64' % name)
            total += len(raw)
            if len(raw) > MAX_FILE or total > MAX_FILES_TOTAL:
                raise Fail(413, 'attachments too large (%d MB each, %d MB in all)' % (MAX_FILE >> 20, MAX_FILES_TOTAL >> 20))
            out.append({'name': name, 'data': base64.b64encode(raw).decode('ascii'),
                        'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
        return out

    @staticmethod
    def _inbox_message(row):
        # Older relays admitted absent/null attachment data as an empty file but stored that invalid value.
        # Do not let an otherwise readable legacy message prevent delivery of it or the messages behind it.
        try:
            stored = json.loads(row['attachments'])
        except (TypeError, ValueError):
            stored = None
        attachments = [a for a in stored if isinstance(a, dict) and isinstance(a.get('data'), str)] if isinstance(stored, list) else []
        body = row['body']
        if not isinstance(stored, list) or len(attachments) != len(stored):
            body += '\n\n(Agent Msg Delivery: one or more legacy attachments were unavailable.)'
        return {'id': row['id'], 'seq': row['seq'], 'from': row['from_device'], 'fromDisplayName': row['from_display'],
                'to': row['to_session'], 'sender': row['sender'], 'body': body,
                'attachments': attachments, 'created': row['created']}

    def inbox(self, credential, wait=0):
        deadline = time.monotonic() + max(0, min(float(wait), MAX_WAIT))
        while True:
            with self.db() as db:
                db.execute('BEGIN')
                device = self._require_device(db, credential)
                # Select a FIFO page before fetching the attachment blobs. The stored attachment JSON is
                # ASCII-escaped; the other text may require up to six output bytes per input byte.
                candidates = db.execute("""SELECT m.seq, length(CAST(m.attachments AS BLOB)) +
                    6 * (length(CAST(m.body AS BLOB)) + length(CAST(m.sender AS BLOB)) +
                         length(CAST(coalesce(d.display_name, '') AS BLOB))) + 512 AS wire_bound
                    FROM messages m LEFT JOIN devices d ON d.name=m.from_device
                    WHERE m.to_device=? AND relay_valid_envelope(m.id, m.from_device, m.to_device, m.to_session)
                    ORDER BY m.seq LIMIT 50""", (device,)).fetchall()
                # Filter before the FIFO page limit. These rows stay in SQLite unchanged;
                # a count alerts the intended recipient without exposing invalid contents.
                quarantined = db.execute('SELECT count(*) FROM messages WHERE to_device=? AND NOT ' + VALID_ENVELOPE,
                                         (device,)).fetchone()[0]
                result = {'messages': []}
                if quarantined:
                    result['quarantined'] = quarantined
                seqs, budget = [], 64 if quarantined else 32
                for seq, bound in candidates:
                    if seqs and budget + bound > MAX_INBOX_BYTES:
                        break
                    seqs.append(seq)
                    budget += bound
                if seqs:
                    rows = db.execute("SELECT m.*, coalesce(d.display_name, '') AS from_display FROM messages m "
                                      "LEFT JOIN devices d ON d.name=m.from_device WHERE m.seq IN (" +
                                      ','.join('?' for _ in seqs) + ') ORDER BY m.seq', seqs)
                    result['messages'] = [self._inbox_message(row) for row in rows]
                    return result
            left = deadline - time.monotonic()
            if left <= 0:
                return result
            with self.arrived:
                self.arrived.wait(min(5, left))

    def ack(self, credential, data, now=None):
        now = time.time() if now is None else now
        ids = data.get('ids')
        if not isinstance(ids, list) or not all(valid_identifier(MSG_ID_RE, i) for i in ids):
            raise Fail(400, 'ids must be a list of valid message ids')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            device = self._require_device(db, credential)
            ids = list(dict.fromkeys(ids))
            # Copy only receipt metadata, in the same transaction as queue deletion.
            db.executemany('INSERT OR REPLACE INTO ack_receipts (seq, id, from_device, from_generation, expires) '
                           'SELECT seq, id, from_device, from_generation, ? FROM messages WHERE to_device=? AND id=? AND '
                           + VALID_ENVELOPE, [(now + KEEP_ACK_RECEIPTS, device, i) for i in ids])
            n = db.executemany('DELETE FROM messages WHERE to_device=? AND id=? AND ' + VALID_ENVELOPE,
                               [(device, i) for i in ids]).rowcount
            if n:
                db.execute('DELETE FROM ack_receipts WHERE expires <= ?', (now,))
                db.execute('DELETE FROM ack_receipts WHERE receipt_order <= '
                           '(SELECT max(receipt_order) FROM ack_receipts) - ?', (MAX_ACK_RECEIPTS,))
            db.execute('COMMIT')
        return {'acked': n}


class Guard:
    """Per-process limits on connections, failed logins, big uploads and long-polls. Thread-safe."""

    def __init__(self, now=time.time):
        self.lock = threading.Lock()
        self.now = now
        self.open, self.by_address, self.failures, self.waits = 0, {}, {}, {}
        self.big = threading.BoundedSemaphore(MAX_BIG_UPLOADS)

    def connect(self, address):
        with self.lock:
            if self.open >= MAX_CONNECTIONS or self.by_address.get(address, 0) >= MAX_PER_ADDRESS:
                return False
            self.open += 1
            self.by_address[address] = self.by_address.get(address, 0) + 1
            return True

    def disconnect(self, address):
        with self.lock:
            self.open -= 1
            left = self.by_address.get(address, 1) - 1
            if left:
                self.by_address[address] = left
            else:
                self.by_address.pop(address, None)

    def blocked(self, address):
        with self.lock:
            start, n = self.failures.get(address, (0, 0))
            if self.now() - start > FAILURE_WINDOW:
                self.failures.pop(address, None)
                return False
            return n >= FAILURES_ALLOWED

    def failed(self, address):
        with self.lock:
            start, n = self.failures.get(address, (0, 0))
            if self.now() - start > FAILURE_WINDOW:
                start, n = self.now(), 0
            self.failures[address] = (start, n + 1)
            if len(self.failures) > 10000:  # forget the oldest rather than grow without bound
                for key in sorted(self.failures, key=lambda k: self.failures[k][0])[:5000]:
                    del self.failures[key]

    def wait_start(self, device):
        with self.lock:
            if self.waits.get(device, 0) >= MAX_WAITS_PER_DEVICE:
                return False
            self.waits[device] = self.waits.get(device, 0) + 1
            return True

    def wait_end(self, device):
        with self.lock:
            self.waits[device] -= 1


def log(*parts):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *parts, file=sys.stderr, flush=True)


class _Closing:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self.conn

    def __exit__(self, *exc):
        self.conn.close()


def make_handler(relay, guard=None):
    guard = guard or Guard()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        server_version = 'agent-msg-relay'
        sys_version = ''

        def setup(self):
            self.request.settimeout(SOCKET_TIMEOUT)
            if isinstance(self.request, ssl.SSLSocket):
                self.request.do_handshake()  # here, in this connection's thread, under the timeout
            BaseHTTPRequestHandler.setup(self)

        def log_message(self, fmt, *args):
            pass

        @property
        def address(self):
            return self.client_address[0]

        def reply(self, status, data):
            raw = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(raw)))
            if status >= 400:  # the request body may be unread; do not reuse this connection
                self.send_header('Connection', 'close')
                self.close_connection = True
            self.end_headers()
            self.wfile.write(raw)

        def body(self, limit=MAX_SMALL_REQUEST):
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                raise Fail(400, 'bad Content-Length')
            if length < 0:
                raise Fail(400, 'bad Content-Length')
            if length > limit:
                raise Fail(413, 'request too large')
            big = length > MAX_SMALL_REQUEST
            if big and not guard.big.acquire(timeout=30):
                raise Fail(503, 'busy; try again')
            try:
                raw = self.rfile.read(length) if length else b''
            finally:
                if big:
                    guard.big.release()
            if len(raw) < length:
                raise Fail(400, 'request body cut short')
            try:
                data = json.loads(raw.decode()) if raw else {}
            except ValueError:
                raise Fail(400, 'body is not JSON')
            if not isinstance(data, dict):
                raise Fail(400, 'body must be a JSON object')
            return data

        def route(self, method):
            url = urlparse(self.path)
            path = url.path.rstrip('/')
            try:
                if method == 'GET' and path == '/v1/health':
                    return self.reply(200, {'ok': True, 'version': VERSION, 'platform': 'self-hosted',
                                            'capabilities': CAPABILITIES})
                if guard.blocked(self.address):
                    raise Fail(429, 'too many failed attempts from this address; wait 10 minutes')
                if method == 'POST' and path == '/v1/join':
                    try:
                        out = relay.join(self.body(MAX_JOIN_REQUEST))
                    except Fail as error:
                        if error.status in (400, 403, 409):
                            guard.failed(self.address)
                            log('join refused from %s: %s' % (self.address, error))
                        raise
                    log('device %s joined from %s' % (out['device'], self.address))
                    return self.reply(200, out)
                try:
                    credential = relay.auth(self.headers.get('Authorization'))
                except Fail:
                    guard.failed(self.address)
                    raise
                if method == 'GET' and path == '/v1/me':
                    return self.reply(200, relay.me(credential))
                if method == 'PUT' and path == '/v1/me':
                    return self.reply(200, relay.set_display_name(credential, self.body(MAX_JOIN_REQUEST)))
                if method == 'PUT' and path == '/v1/sessions':
                    return self.reply(200, relay.put_sessions(credential, self.body()))
                if method == 'GET' and path == '/v1/directory':
                    return self.reply(200, relay.directory(credential))
                if method == 'POST' and path == '/v1/messages':
                    return self.reply(200, relay.post_message(credential, self.body(MAX_REQUEST)))
                if method == 'GET' and path == '/v1/inbox':
                    wait = (parse_qs(url.query).get('wait') or ['0'])[0]
                    try:
                        wait = float(wait)
                    except ValueError:
                        raise Fail(400, 'wait must be a number of seconds')
                    if not math.isfinite(wait):
                        raise Fail(400, 'wait must be a number of seconds')
                    if not guard.wait_start(credential.name):
                        # this device already has enough long-polls open; answer at once
                        return self.reply(200, relay.inbox(credential, 0))
                    try:
                        return self.reply(200, relay.inbox(credential, wait))
                    finally:
                        guard.wait_end(credential.name)
                if method == 'POST' and path == '/v1/leave':
                    self.body(MAX_JOIN_REQUEST)  # Drain the bounded request before replying on a reusable connection.
                    out = relay.leave(credential)
                    log('device %s left (admin now %s)' % (credential.name, out['admin']))
                    return self.reply(200, {'left': out['left']})
                if method == 'POST' and path == '/v1/kick':
                    out = relay.kick(credential, self.body(MAX_JOIN_REQUEST))
                    log('device %s kicked %s' % (credential.name, out['kicked']))
                    return self.reply(200, out)
                if method == 'POST' and path == '/v1/ack':
                    return self.reply(200, relay.ack(credential, self.body()))
                raise Fail(404, 'no such endpoint')
            except Fail as error:
                return self.reply(error.status, {'error': str(error)})
            except (socket.timeout, ConnectionError, ssl.SSLError):
                self.close_connection = True
            except Exception as error:  # never leak a traceback to a client
                log('relay error on %s %s: %r' % (method, path, error))
                return self.reply(500, {'error': 'internal error'})

        def do_GET(self):
            self.route('GET')

        def do_POST(self):
            self.route('POST')

        def do_PUT(self):
            self.route('PUT')
    return Handler


LOOPBACK = ('127.0.0.1', 'localhost', '::1')


class Server(ThreadingHTTPServer):
    """Threaded HTTP(S) server that caps connections and keeps scanners' noise out of the log."""
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, address, handler, guard, tls=None):
        self.guard = guard
        ThreadingHTTPServer.__init__(self, address, handler)
        if tls is not None:
            # The handshake is done later, in each connection's own thread (see Handler.setup).
            self.socket = tls.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)

    def process_request(self, request, client_address):
        if not self.guard.connect(client_address[0]):
            self.shutdown_request(request)
            return
        try:
            ThreadingHTTPServer.process_request(self, request, client_address)
        except Exception:
            self.guard.disconnect(client_address[0])
            raise

    def process_request_thread(self, request, client_address):
        try:
            ThreadingHTTPServer.process_request_thread(self, request, client_address)
        finally:
            self.guard.disconnect(client_address[0])

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (socket.timeout, ConnectionError, ssl.SSLError, OSError)):
            log('error serving %s: %r' % (client_address[0], error))


def tls_context(cert, key):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    except (AttributeError, ValueError):  # Python built against OpenSSL 1.0.2
        ctx.options |= ssl.OP_NO_SSLv2 | ssl.OP_NO_SSLv3 | ssl.OP_NO_TLSv1 | ssl.OP_NO_TLSv1_1
    ctx.load_cert_chain(cert, key)
    return ctx


def cert_sha256(cert_path):
    with open(cert_path) as f:
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest()


def make_server(relay, host, port, tls_cert=None, tls_key=None, guard=None):
    if not tls_cert and host not in LOOPBACK:
        raise SystemExit('refusing to serve plain HTTP on %s; pass --tls-cert and --tls-key' % host)
    guard = guard or Guard()
    tls = tls_context(tls_cert, tls_key) if tls_cert else None
    return Server((host, port), make_handler(relay, guard), guard, tls)


def serve(relay, host, port, tls_cert=None, tls_key=None):
    server = make_server(relay, host, port, tls_cert, tls_key)

    def purger():
        while True:
            try:
                relay.purge()
            except Exception as error:
                print('purge failed: %r' % error, file=sys.stderr, flush=True)
            time.sleep(3600)
    threading.Thread(target=purger, daemon=True).start()
    scheme = 'https' if tls_cert else 'http'
    log('agent-msg-delivery relay %s listening on %s://%s:%d' % (VERSION, scheme, host, server.server_address[1]))
    if tls_cert:
        log('certificate sha256 %s' % cert_sha256(tls_cert))
    server.serve_forever()


def main(argv=None):
    p = argparse.ArgumentParser(description='Agent Msg Delivery relay')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('serve')
    s.add_argument('--db', required=True)
    s.add_argument('--host', default='127.0.0.1')
    s.add_argument('--port', type=int, default=8787)
    s.add_argument('--tls-cert')
    s.add_argument('--tls-key')
    i = sub.add_parser('invite')
    i.add_argument('--db', required=True)
    i.add_argument('--hours', type=float, default=24)
    i.add_argument('--uses', type=int, default=1)
    i.add_argument('--url', help='the relay\'s public URL, to print the whole join command')
    i.add_argument('--cert', help='the relay\'s certificate, so the join command pins it')
    d = sub.add_parser('devices')
    d.add_argument('--db', required=True)
    r = sub.add_parser('revoke')
    r.add_argument('--db', required=True)
    r.add_argument('device')
    opts = p.parse_args(argv)
    relay = Relay(opts.db)
    if opts.cmd == 'serve':
        if bool(opts.tls_cert) != bool(opts.tls_key):
            raise SystemExit('--tls-cert and --tls-key go together')
        serve(relay, opts.host, opts.port, opts.tls_cert, opts.tls_key)
    elif opts.cmd == 'invite':
        code = relay.invite(opts.hours, opts.uses)
        if not opts.url:
            print(code)
        else:
            pin = ' --cert-sha256 %s' % cert_sha256(opts.cert) if opts.cert else ''
            print('python3 ~/.agent-msg-delivery/core/connector.py join --relay %s --invite %s%s --name <this-machine>'
                  % (opts.url, code, pin))
    elif opts.cmd == 'devices':
        admin = relay.admin_device()
        for d in relay.devices():
            print('%-20s %-42s %s%s' % (d['name'], d['display_name'] or '-',
                                        time.strftime('%Y-%m-%d %H:%M', time.localtime(d['last_seen'] or d['created'])),
                                        '  REVOKED' if d['revoked'] else '  ADMIN' if d['name'] == admin else ''))
    elif opts.cmd == 'revoke':
        ok = relay.revoke(opts.device)
        print('revoked' if ok else 'no such device')
        return 0 if ok else 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
