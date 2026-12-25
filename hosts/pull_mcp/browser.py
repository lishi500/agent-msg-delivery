#!/usr/bin/env python3
"""Open a read-only local Inbox window for a configured Agent Msg Delivery pull mailbox."""
import argparse
import hmac
import json
import re
import secrets
import socket
import socketserver
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from server import HOSTS, UI_TEMPLATE, InboxTools, MailboxUnavailable, RpcError

CORE = Path(__file__).resolve().parents[2] / 'core'
SURFACE_MARKER = "const SURFACE = /* INBOX_SURFACE */ 'mcp';"
ROUTES = {f'/api/{name}': name for name in ('agent_msg_list', 'agent_msg_read', 'agent_msg_view', 'agent_msg_message',
                                                     'agent_msg_team', 'agent_msg_settings', 'agent_msg_action', 'agent_msg_deliver', 'agent_msg_auto')}
CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def browser_html(*, canvas=False):
    html = UI_TEMPLATE.read_text(encoding='utf-8')
    if html.count(SURFACE_MARKER) != 1:
        raise ValueError('Inbox HTML is missing its transport marker')
    return html.replace(SURFACE_MARKER, SURFACE_MARKER.replace("'mcp'", "'canvas'" if canvas else "'browser'")).encode('utf-8')


def handler_for(tools, token, html, *, canvas=False, delivery=None):
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(8)
            super().setup()

        def log_message(self, *_):
            pass  # Never log URLs, headers or message items.

        def send(self, code, data, content_type='application/json; charset=utf-8'):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=True).encode()
            self.send_response(code)
            policy = CSP
            if canvas:
                policy = policy.replace("; frame-ancestors 'none'", '').replace("connect-src 'self'", f'connect-src http://127.0.0.1:{self.server.server_port}')
            headers = {'Content-Type': content_type, 'Content-Length': str(len(data)),
                       'Cache-Control': 'no-store', 'Content-Security-Policy': policy,
                       'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff',
                       'Cross-Origin-Resource-Policy': 'cross-origin' if canvas else 'same-origin'}
            if canvas and self.headers.get_all('Origin') == ['null']:
                headers.update({'Access-Control-Allow-Origin': 'null', 'Vary': 'Origin'})
            if not canvas:
                headers['X-Frame-Options'] = 'DENY'
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def reject(self, code, text):
            self.send(code, {'error': text})

        def local_origin(self):
            host = f'127.0.0.1:{self.server.server_port}'
            origins = self.headers.get_all('Origin') or []
            return self.headers.get_all('Host') == [host] and (not origins or origins == [f'http://{host}'] or (canvas and origins == ['null']))

        def do_OPTIONS(self):
            if not canvas or not self.local_origin() or self.headers.get_all('Origin') != ['null']:
                return self.reject(403, 'Canvas origin required.')
            if self.path not in ROUTES or self.headers.get_all('Access-Control-Request-Method') != ['POST']:
                return self.reject(403, 'Canvas API required.')
            requested = self.headers.get_all('Access-Control-Request-Headers') or []
            if len(requested) != 1 or {h.strip().lower() for h in requested[0].split(',')} != {'authorization', 'content-type'}:
                return self.reject(403, 'Unsupported Canvas headers.')
            self.send_response(204)
            for name, value in {'Access-Control-Allow-Origin': 'null', 'Access-Control-Allow-Methods': 'POST',
                                'Access-Control-Allow-Headers': 'authorization, content-type',
                                'Vary': 'Origin', 'Cache-Control': 'no-store', 'Content-Length': '0'}.items():
                self.send_header(name, value)
            self.end_headers()

        def do_GET(self):
            if not self.local_origin():
                return self.reject(403, 'Local origin required.')
            if self.path not in ('/', '/index.html'):
                return self.reject(404, 'Not found.')
            self.send(200, html, 'text/html; charset=utf-8')

        def do_POST(self):
            if not self.local_origin():
                return self.reject(403, 'Local origin required.')
            auth = self.headers.get_all('Authorization') or []
            if len(auth) != 1 or not hmac.compare_digest(auth[0].encode('utf-8'), f'Bearer {token}'.encode()):
                return self.reject(401, 'Open the private link printed by the launcher.')
            name = ROUTES.get(self.path)
            if name is None:
                return self.reject(404, 'Not found.')
            if len(self.headers.get_all('Content-Type') or []) != 1 or self.headers.get_content_type() != 'application/json':
                return self.reject(415, 'Expected a JSON request.')
            length = self.headers.get_all('Content-Length') or []
            if (len(length) != 1 or not length[0].isascii() or not length[0].isdigit()
                    or len(length[0]) > 4 or self.headers.get_all('Transfer-Encoding')):
                return self.reject(400, 'Expected a bounded request body.')
            try:
                size = int(length[0])
                if not 1 <= size <= 4096:
                    return self.reject(413, 'Request body is too large or empty.')
                body = self.rfile.read(size)
                if len(body) != size:
                    return self.reject(400, 'Incomplete inbox request.')
                args = json.loads(body.decode('utf-8'))
                if name in ('agent_msg_deliver', 'agent_msg_auto'):
                    if delivery is None:
                        return self.reject(403, 'Native session delivery is unavailable.')
                    value = delivery.call(args) if name == 'agent_msg_deliver' else delivery.auto_call(args)
                    reply = {'content': [{'type': 'text', 'text': json.dumps(value)}], 'structuredContent': value}
                else:
                    reply = tools.call(name, args)
                    if delivery is not None and not reply.get('isError') and name in ('agent_msg_view', 'agent_msg_settings'):
                        payload = reply.get('structuredContent') or json.loads(reply['content'][0]['text'])
                        if name == 'agent_msg_settings':
                            payload['settings']['capabilities'].update(delivery=True, auto=True)
                        else:
                            payload['capabilities'] = {'delivery': True, 'auto': True}
                            payload['deliveryContext'] = 'copilot-sdk-canvas'
                        reply = {'content': [{'type': 'text', 'text': json.dumps(payload)}], 'structuredContent': payload}
            except (UnicodeError, ValueError, RecursionError, RpcError, tools.core.Refused):
                return self.reject(400, 'Invalid inbox request.')
            except TimeoutError:
                return self.reject(408, 'Request timed out.')
            self.send(200, reply)

    return Handler


class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        """Bind without HTTPServer's reverse name lookup, which can take many seconds on a Mac."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def open_server(tools, *, canvas=False, delivery=None):
    tools.messages()  # Refuse a missing or mismatched mailbox before opening a window.
    token = secrets.token_urlsafe(32)
    server = LocalServer(('127.0.0.1', 0), handler_for(tools, token, browser_html(canvas=canvas), canvas=canvas, delivery=delivery))
    return server, f'http://127.0.0.1:{server.server_port}/#token={token}'


def private_canvas_channel(bootstrap, timeout=5):
    """Accept the one-shot bootstrap only from private stdin, never the HTTP UI."""
    try:
        line = bootstrap.readline(257)
        if len(line) > 256 or not line.endswith(b'\n'):
            raise ValueError
        config = json.loads(line)
        if not isinstance(config, dict) or set(config) != {'port', 'nonce'}:
            raise ValueError
        port, nonce = config['port'], config['nonce']
        if type(port) is not int or not 1 <= port <= 65535 or not isinstance(nonce, str) or not re.fullmatch('[0-9a-f]{64}', nonce):
            raise ValueError
    except (ValueError, RecursionError):
        raise ValueError('Invalid private Canvas bootstrap.') from None
    key = bytes.fromhex(nonce)

    def proof(direction):
        return hmac.new(key, b'agentconnect-canvas-v1/' + direction, 'sha256').hexdigest().encode('ascii') + b'\n'

    deadline = time.monotonic() + timeout
    channel = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        def set_deadline():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Canvas authentication timed out.')
            channel.settimeout(remaining)

        set_deadline()
        channel.connect(('127.0.0.1', port))
        set_deadline()
        channel.sendall(proof(b'child'))
        expected = proof(b'parent')
        reply = bytearray()
        while len(reply) < len(expected):
            set_deadline()
            block = channel.recv(len(expected) - len(reply))
            if not block:
                raise OSError('Canvas authentication channel closed.')
            reply.extend(block)
        if not hmac.compare_digest(reply, expected):
            raise ValueError('Canvas authentication failed.')
        return channel
    except BaseException:
        channel.close()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', choices=HOSTS, required=True)
    parser.add_argument('--name', help='existing local address (defaults to the host name)')
    parser.add_argument('--mailbox-id', help='fixed registered mailbox ID (for native adapters)')
    parser.add_argument('--runtime', type=Path, help='existing inbox path (defaults to Agent Msg Delivery runtime)')
    parser.add_argument('--no-open', action='store_true', help='print the private URL without opening a browser')
    parser.add_argument('--canvas', action='store_true', help='serve inside a native Canvas; require --no-open and exit on stdin EOF')
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument('--canvas-delivery-fd', type=int, help=argparse.SUPPRESS)
    transport.add_argument('--canvas-delivery-stdin', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    native_delivery = args.canvas_delivery_fd is not None or args.canvas_delivery_stdin
    if native_delivery and (not args.canvas or args.host != 'copilot' or not args.mailbox_id):
        parser.error('native delivery requires a fixed Copilot Canvas mailbox')
    if args.canvas_delivery_fd is not None and args.canvas_delivery_fd != 3:
        parser.error('native delivery requires inherited channel 3')
    if args.canvas and not args.no_open:
        parser.error('--canvas requires --no-open')
    sys.path.insert(0, str(CORE))
    import inbox_store
    path = Path(args.runtime or inbox_store.default_runtime()).expanduser().resolve()
    delivery = channel = None
    try:
        if not path.is_dir() or not (path / 'state.json').is_file() or not (path / '.store.lock').is_file():
            raise ValueError('The configured Agent Msg Delivery inbox is unavailable.')
        if args.mailbox_id and not re.fullmatch('pull-' + re.escape(args.host) + '-[0-9a-f]{32}', args.mailbox_id):
            raise ValueError('Mailbox ID does not match this host.')
        mailbox = args.mailbox_id or inbox_store.Store(path).find(args.name or args.host)
        if not mailbox:
            raise ValueError('No such local Agent Msg Delivery mailbox. Configure the host first.')
        tools = InboxTools(inbox_store, path, mailbox, args.host)
        if native_delivery:
            from canvas_delivery import CanvasDelivery, inherited_channel
            channel = (private_canvas_channel(sys.stdin.buffer) if args.canvas_delivery_stdin
                       else inherited_channel(args.canvas_delivery_fd))
            delivery = CanvasDelivery(tools, channel)
        server, url = open_server(tools, canvas=args.canvas, delivery=delivery)
    except (ValueError, OSError, inbox_store.StoreError, MailboxUnavailable) as error:
        if delivery is not None:
            delivery.close()
        if channel is not None:
            channel.close()
        parser.exit(1, f'Agent Msg Delivery: {error}\n')
    with server:
        print(f'Private Inbox URL (do not share): {url}\nPress Ctrl+C to close the local Inbox.', flush=True)
        if not args.no_open:
            webbrowser.open(url)
        if args.canvas:
            import threading
            # shutdown runs on a separate thread and waits until serve_forever starts.
            def watch_parent():
                while sys.stdin.buffer.read(1):
                    pass
                if delivery is not None:
                    delivery.close()
                server.shutdown()
            threading.Thread(target=watch_parent, daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if channel is not None:
                channel.close()
            if delivery is not None:
                delivery.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
