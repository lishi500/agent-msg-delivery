"""The inbox page beside the chat: the same panel and tools, over HTTP on 127.0.0.1, for Cursor's side Browser.

- One address per machine user, kept in `cursor/side.json` (port and secret, readable by this user only), so a tab
  that Cursor restores after a restart works again. Every Cursor window starts a server process; one of them serves
  the page and another takes over within seconds when it ends.
- A key per chat, HMAC(secret, chat id), carried in the URL fragment (never sent in a request line or a Referer) and
  sent by the page as a header. It opens that chat only: the page cannot act for another chat.
- The Host header must be 127.0.0.1:<port>, requests from another origin are refused, there are no CORS headers and no
  page may frame it: another web site can neither read nor press anything here.
- Not served: what types into the chat (reserve, finish). Only the bar inside the chat can do that; Deliver here
  approves the message, and the bar, the listener (listen.py) or the stop hook puts it in.
"""
import hashlib
import hmac
import http.client
import http.server
import json
import os
import re
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlparse

import cursor_inbox as ci
from host_lock import exclusive_lock

TOOLS = {'inbox_list', 'inbox_team', 'inbox_attachment', 'inbox_reveal', 'inbox_dismiss', 'inbox_restore', 'inbox_approve',
         'inbox_rename', 'inbox_summary', 'inbox_share', 'inbox_front_desk', 'inbox_relay', 'inbox_open', 'auto_enable',
         'auto_disable'}
MAX_BODY = 1 << 20
TAKE_OVER_SECONDS = 3
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
_ready = threading.Event()


def _path():
    return ci.chat_dir() / 'side.json'


def _settings():
    data = ci._read_json(_path())
    if isinstance(data, dict) and re.fullmatch(r'[0-9a-f]{64}', str(data.get('secret'))) and type(data.get('port')) is int:
        return data
    return None


def _mac(secret, text):
    return hmac.new(bytes.fromhex(secret), text.encode(), hashlib.sha256).hexdigest()


def key(settings, chat):
    return _mac(settings['secret'], 'chat:' + chat.lower())


def url(chat, wait=3):
    """The chat's page, or None when no server process could open a port."""
    _ready.wait(wait)
    s = _settings()
    return 'http://127.0.0.1:%d/inbox?chat=%s#%s' % (s['port'], chat, key(s, chat)) if s and _ready.is_set() else None


def _served(settings):
    """Whether one of our processes answers on the port (it proves that it knows the secret)."""
    nonce = secrets.token_hex(16)
    conn = http.client.HTTPConnection('127.0.0.1', settings['port'], timeout=1)
    try:
        conn.request('GET', '/hello?n=' + nonce)
        body = conn.getresponse().read(200).decode('ascii', 'replace')
        return hmac.compare_digest(body, _mac(settings['secret'], 'hello:' + nonce))
    except (OSError, http.client.HTTPException, TypeError):
        return False
    finally:
        conn.close()


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # set in server_bind: on Windows it would let two processes share the port

    def server_bind(self):
        if os.name == 'nt':
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:  # or the port stays taken for a while after the last server ended, and open pages lose their address
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)  # without HTTPServer's reverse name lookup, which can take seconds
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address):
        pass  # a page that went away; stdout and stderr belong to the MCP channel


def handler(settings, call_tool, panel):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version, sys_version = 'agent-inbox', ''
        timeout = 30

        def log_message(self, *args):
            pass

        def reply(self, code, body, ctype='application/json'):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            for k, v in (('Content-Type', ctype + '; charset=utf-8'), ('Content-Length', str(len(data))),
                         ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'),
                         ('Referrer-Policy', 'no-referrer'), ('Content-Security-Policy', CSP)):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def local(self):
            origin = self.headers.get('Origin')
            here = '127.0.0.1:%d' % self.server.server_port
            return self.headers.get('Host') == here and origin in (None, 'http://' + here)

        def do_GET(self):
            if not self.local():
                return self.reply(403, {'error': 'wrong host'})
            u = urlparse(self.path)
            if u.path == '/hello':
                nonce = (parse_qs(u.query).get('n') or [''])[0]
                if not re.fullmatch(r'[0-9a-f]{32}', nonce):
                    return self.reply(400, {'error': 'bad request'})
                return self.reply(200, _mac(settings['secret'], 'hello:' + nonce).encode(), 'text/plain')
            if u.path != '/inbox':
                return self.reply(404, {'error': 'not found'})
            page = panel()
            if ci.theme():  # the Browser reports the system's light or dark, which may not be Cursor's
                page = page.replace('<html>', '<html data-theme="%s">' % ci.theme(), 1)
            self.reply(200, page.encode('utf-8'), 'text/html')

        def do_POST(self):
            if not self.local():
                return self.reply(403, {'error': 'wrong host'})
            if urlparse(self.path).path != '/rpc':
                return self.reply(404, {'error': 'not found'})
            if (self.headers.get('Content-Type') or '').split(';')[0].strip() != 'application/json':
                return self.reply(415, {'error': 'JSON only'})
            try:
                length = int(self.headers.get('Content-Length') or 0)
                if not 0 <= length <= MAX_BODY:
                    return self.reply(413, {'error': 'too large'})
                req = json.loads(self.rfile.read(length) or b'{}')
                name, args = req['name'], req.get('arguments') or {}
                chat = args['chat']
            except (ValueError, KeyError, TypeError, AttributeError):
                return self.reply(400, {'error': 'bad request'})
            given = (self.headers.get('X-Inbox-Key') or '').encode('utf-8', 'replace')
            if not ci.valid_chat(chat) or not hmac.compare_digest(given, key(settings, chat).encode()):
                return self.reply(403, {'error': 'This page does not belong to that chat. Type /inbox in the chat.'})
            if name not in TOOLS:
                return self.reply(403, {'error': 'not available beside the chat'})
            try:
                self.reply(200, call_tool(name, args))
            except ConnectionError:
                pass
            except Exception as error:
                ci.log_error('side %s' % name, repr(error))
                self.reply(500, {'error': str(error)})
    return Handler


def _open(call_tool, panel):
    """A server on the kept port, None when another process of ours has it."""
    with exclusive_lock(ci.chat_dir() / '.side.lock'):
        s = _settings()
        if s and _served(s):
            return None
        s = s or {'secret': secrets.token_hex(32), 'port': 0}
        try:
            httpd = Server(('127.0.0.1', s['port']), handler(s, call_tool, panel))
        except OSError:  # someone else's program has the port now
            httpd = Server(('127.0.0.1', 0), handler(s, call_tool, panel))
        if s['port'] != httpd.server_port:
            s['port'] = httpd.server_port
            ci._write_json(_path(), s)
        return httpd


def _keep(call_tool, panel):
    said = None
    while True:
        try:
            httpd = _open(call_tool, panel)
            _ready.set()
            if httpd is not None:
                with httpd:
                    httpd.serve_forever()
        except Exception as error:  # the inbox in the chat works without this page
            if repr(error) != said:
                said = repr(error)
                ci.log_error('side page', said)
        time.sleep(TAKE_OVER_SECONDS)


def start(call_tool, panel):
    threading.Thread(target=_keep, args=(call_tool, panel), name='side-page', daemon=True).start()
