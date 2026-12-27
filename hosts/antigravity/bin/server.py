#!/usr/bin/env python3
"""The Agent Msg Inbox sidecar: the side panel and its API, and the delivery worker (deliver.py).

Antigravity opens the panel with the conversation's ID and the sidecar's token in the page address, as it does for
its own panels. The token proves that a request comes from a panel of this plugin, not which conversation it is in.
So a request reaches only conversations that Antigravity's hooks named (`bound`), the panel always shows the name of
the conversation it acts on, and no request sends anything: Deliver records the decision, the worker sends.
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ag_inbox as ag  # noqa: E402
import deliver  # noqa: E402

PANEL = ag.ROOT / 'panel.html'
BODY_MAX = 64 * 1024
UNBOUND = 'this conversation has not run with the Agent Msg Inbox plugin yet'
WORKER = deliver.Worker()


class Unbound(Exception):
    """A conversation Antigravity's hooks have not named: nothing is shown or changed."""


class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        """Bind without HTTPServer's reverse name lookup, which can take many seconds on a Mac."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def panel():
    """The page and a policy that runs only its own scripts and talks only to this sidecar."""
    page = PANEL.read_bytes().replace(b'\r\n', b'\n')
    hashes = ' '.join("'sha256-%s'" % base64.b64encode(hashlib.sha256(script).digest()).decode()
                      for script in re.findall(rb'<script>(.*?)</script>', page, re.S))
    return page, ("default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'; "
                  "connect-src 'self'; script-src %s" % hashes)


def bound(conv):
    """The store, once `conv` is a conversation that Antigravity's hooks registered."""
    if not ag.valid_conv(conv) or not ag.conv_state(conv)['known']:
        raise Unbound(UNBOUND)
    store = ag.store()
    try:
        if store.status(conv)['host'] == ag.HOST:
            return store
    except ag.store_module().Refused:
        pass
    raise Unbound(UNBOUND)


def message_id(a):
    if not isinstance(a.get('id'), str) or not re.fullmatch('[0-9a-f]{12,32}', a['id']):
        raise ValueError('a message id is needed')
    return a['id']


def inbox_list(store, conv, a):
    snap = store.snapshot(conv, host=ag.HOST)
    state = ag.conv_state(conv)
    keep = ('id', 'seq', 'sender', 'displaySender', 'origin', 'body', 'preview', 'status', 'receivedAt', 'to', 'approvedBy',
            'noAuto', 'outcomeReason')
    def view(m):
        return dict({k: m[k] for k in keep if k in m}, attempt={'at': (m.get('attempt') or {}).get('at')},
                    attachments=[{'name': f['name'], 'size': f['size']} for f in m.get('attachments') or []])
    def recent(messages):   # everything that waits, and the newest finished ones
        waiting = [m for m in messages if m['status'] in ('pending', 'submitting')]
        done = sorted((m for m in messages if m['status'] not in ('pending', 'submitting')), key=lambda m: m.get('seq', 0))
        return [view(m) for m in waiting + done[-30:]]
    return {'session': {'name': snap['session']['name'], 'threadId': conv}, 'auto': snap['auto'],
            'busy': state['busy'], 'problem': WORKER.failing.get(conv),
            'messages': recent(snap['messages']),
            'unaddressed': [view(m) for m in snap['unaddressed'] if m['status'] == 'pending'],    # old ones are nobody's news
            'otherSessions': [{'name': o['name'], 'pending': o['pending'],
                               'conversation': o['threadId'] if o.get('host') == ag.HOST else None}
                              for o in snap['otherSessions']]}


def inbox_deliver(store, conv, a):
    store.approve(message_id(a), conv)
    WORKER.nudge(conv)
    return {}


def inbox_attachment(store, conv, a):
    f = store.read_attachment(message_id(a), a.get('index'), conv)
    return {'text': f['text'], 'truncated': f['truncated']}


def inbox_reveal(store, conv, a):
    ag.store_module().reveal_file(store.read_attachment(message_id(a), a.get('index'), conv, limit=0)['path'])
    return {}


def auto(store, conv, a):
    if not isinstance(a.get('on'), bool):
        raise ValueError('on must be true or false')
    return {'auto': store.enable_auto(conv) if a['on'] else store.disable_auto(conv)}


ACTIONS = {
    'inbox_list': inbox_list, 'inbox_deliver': inbox_deliver, 'inbox_attachment': inbox_attachment,
    'inbox_reveal': inbox_reveal, 'auto': auto,
    'inbox_dismiss': lambda store, conv, a: store.dismiss(message_id(a), conv) and {},
    'inbox_restore': lambda store, conv, a: store.restore(message_id(a), conv) and {},
    'inbox_rename': lambda store, conv, a: {'name': store.rename(conv, str(a.get('name') or ''))['name']},
}


def retire_outbox():
    """Explicit local maintenance only: retire matching legacy reservations, never send.

    Keep unrecognized journals for inspection. This is not reachable over HTTP.
    """
    store = ag.store()
    refused = ag.store_module().Refused
    retired = 0
    for path in sorted(ag.outbox_dir().iterdir()):
        if path.suffix not in ('.json', '.sending') or not re.fullmatch('[0-9a-f]{12,32}', path.stem):
            continue
        if path.is_symlink() or not path.is_file():
            continue
        entry = ag.read_json(path)
        if not isinstance(entry, dict) or not ag.valid_conv(entry.get('conversation')) or entry.get('id') != path.stem:
            continue
        conv = entry['conversation']
        with ag.conversation_lock(conv, transport=True) as owner:
            if not owner:
                continue
            with ag.conversation_lock(conv):
                if path.is_symlink() or ag.read_json(path) != entry:
                    continue
                try:
                    if store.status(conv)['host'] != ag.HOST:
                        continue
                    store.finish(path.stem, 'unknown', thread_id=conv, reason='Antigravity native delivery is disabled')
                    path.unlink(missing_ok=True)
                    retired += 1
                except refused:
                    continue
    return {'retired': retired}


class Handler(BaseHTTPRequestHandler):
    token = None

    def log_message(self, fmt, *args):
        pass  # Avoid logging sidecar URL query fields sent by older hosts.

    def reply(self, status, body, ctype='application/json', policy="default-src 'none'"):
        self.close_connection = True
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', policy)
        self.send_header('Connection', 'close')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def local_request(self):
        # Antigravity's gateway listens on a port of its own and passes its Host on, so any loopback port is accepted.
        supplied = self.headers.get_all('Host') or []
        if (self.client_address[0] != '127.0.0.1' or len(supplied) != 1
                or not re.fullmatch(r'(127\.0\.0\.1|localhost):[0-9]{1,5}', supplied[0])):
            return False
        origins = self.headers.get_all('Origin') or []
        return not origins or origins == ['http://' + supplied[0]]

    def do_GET(self):
        if not self.local_request():
            return self.reply(403, {'error': 'local host and origin required'})
        path = self.path.split('?', 1)[0]
        if path in ('/', '/index.html'):
            page, policy = panel()
            return self.reply(200, page, 'text/html; charset=utf-8', policy)
        if path == '/health':
            return self.reply(200, {'ok': True})
        return self.reply(404, {'error': 'not found'})

    def do_POST(self):
        # Take the body in first, also for a request that is refused: closing with it unread can drop the answer (Windows).
        length = self.headers.get('Content-Length') or ''
        length = int(length) if re.fullmatch('[0-9]{1,9}', length) else 0
        self.connection.settimeout(10)
        try:
            body = self.rfile.read(length) if length <= BODY_MAX else b''
        except OSError:
            self.close_connection = True
            return
        self.connection.settimeout(None)
        if not self.local_request():
            return self.reply(403, {'error': 'local host and origin required'})
        # The gateway may add the token to the one the page sends.
        tokens = self.headers.get_all('X-Sidecar-Token') or []
        if not self.token or not tokens or not all(
                hmac.compare_digest(t.encode('utf-8'), self.token.encode('utf-8')) for t in tokens):
            return self.reply(401, {'error': 'unauthorized'})
        path = self.path.split('?', 1)[0]
        action = ACTIONS.get(path[len('/api/'):]) if path.startswith('/api/') else None
        if action is None:
            return self.reply(404, {'error': 'unknown action'})
        try:
            if not 0 < length <= BODY_MAX:
                raise ValueError('a JSON body is needed')
            a = json.loads(body.decode('utf-8'))
            if not isinstance(a, dict):
                raise ValueError('the body must be a JSON object')
            return self.reply(200, action(bound(a.get('conversation')), a.get('conversation'), a))
        except Unbound as error:
            return self.reply(409, {'error': str(error), 'unbound': True})
        except Exception as error:  # noqa: BLE001 - the page shows it; details stay in the log
            refused = getattr(sys.modules.get('inbox_store'), 'Refused', ValueError)    # not loaded if the setup is broken
            if isinstance(error, (ValueError, refused)):
                return self.reply(400, {'error': str(error)})
            ag.log_error('panel %s' % path, repr(error))
            return self.reply(500, {'error': 'the inbox could not be read or changed; see antigravity/errors.log'})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=int(os.environ.get('ANTIGRAVITY_SIDECAR_WEB_PORT') or 0))
    parser.add_argument('--no-outbox', action='store_true', help='serve the panel only; do not send anything')
    parser.add_argument('--retire-outbox', action='store_true', help='mark owned legacy queued deliveries unknown; stop the old sidecar first')
    opts = parser.parse_args()
    if opts.retire_outbox:
        print(json.dumps(retire_outbox()))
        return
    if not opts.port:
        sys.exit('ANTIGRAVITY_SIDECAR_WEB_PORT is not set; Antigravity starts this sidecar.')
    Handler.token = os.environ.get('ANTIGRAVITY_SIDECAR_UI_TOKEN') or None
    with LocalServer(('127.0.0.1', opts.port), Handler) as server:
        if not opts.no_outbox:
            threading.Thread(target=WORKER.run, daemon=True).start()
        print('[agent-inbox] page listening on 127.0.0.1:%d' % server.server_address[1], flush=True)
        server.serve_forever()


if __name__ == '__main__':
    main()
