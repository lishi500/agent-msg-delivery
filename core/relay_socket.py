"""A WebSocket to the relay, used only as a doorbell (standard library only, Python 3.7+).

The relay (0.7.0 and later) rings it when a message for this machine arrives. The message itself is still fetched and
acknowledged over HTTPS, so this connection carries no content and nothing is lost when it breaks: the connector polls
until it is back, and looks once after every reconnect.
"""
import base64
import hashlib
import http.client
import json
import os
import socket
import ssl
import struct
import time
import urllib.request
from urllib.parse import unquote, urlparse

from relay_client import RelayError

CONNECT_TIMEOUT = 15
PING_EVERY = 25         # quiet this long: ask whether the connection still works (Cloudflare answers without waking the relay)
PONG_WAIT = 10          # ... and give it this long, so a dead connection is noticed within about 35 s
MAX_HEAD = 16 * 1024
MAX_FRAME = 64 * 1024   # a ring is a few bytes
MAGIC = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
TEXT, CLOSE, PING, PONG = 1, 8, 9, 10


def _proxy(scheme, host):
    """The proxy the HTTPS requests to this relay use too (urllib: environment or system settings), or None."""
    url = urllib.request.getproxies().get(scheme)
    if not url or urllib.request.proxy_bypass(host):
        return None
    proxy = urlparse(url if '://' in url else 'http://' + url)
    if proxy.scheme not in ('http', 'https') or not proxy.hostname:
        raise RelayError('this proxy cannot carry a WebSocket')
    headers = {}
    if proxy.username:
        login = '%s:%s' % (unquote(proxy.username), unquote(proxy.password or ''))
        headers['Proxy-Authorization'] = 'Basic ' + base64.b64encode(login.encode('utf-8')).decode()
    return proxy.hostname, proxy.port or 80, headers


class Doorbell:
    def __init__(self, client, *, clock=time.monotonic):
        """Connect with this client's relay, token and certificate. RelayError (with .status when the relay refused)."""
        self.clock = clock
        self.buffer = b''
        self.pinged = None
        self.sock = None
        url = urlparse(client.url)
        try:
            self._open(url, client)
        except RelayError:
            self.close()
            raise
        except (OSError, http.client.HTTPException, ValueError) as error:
            self.close()
            raise RelayError('cannot open a WebSocket to the relay: %s' % error) from None
        self.opened = self.heard = self.clock()

    def _open(self, url, client):
        secure = url.scheme == 'https'
        port = url.port or (443 if secure else 80)
        proxy = _proxy(url.scheme, url.hostname)
        address = proxy[:2] if proxy else (url.hostname, port)
        if secure:
            conn = http.client.HTTPSConnection(*address, timeout=CONNECT_TIMEOUT,
                                               context=client.context or ssl.create_default_context())
        else:
            conn = http.client.HTTPConnection(*address, timeout=CONNECT_TIMEOUT)
        if proxy:
            conn.set_tunnel(url.hostname, port, proxy[2])
        conn.connect()      # TCP, the proxy's tunnel and TLS with the certificate check
        self.sock = conn.sock
        key = base64.b64encode(os.urandom(16))
        host = '[%s]' % url.hostname if ':' in url.hostname else url.hostname
        if url.port:
            host += ':%d' % url.port
        self.sock.sendall(('GET %s/v1/socket HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                           'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer %s\r\n'
                           'User-Agent: agent-msg-delivery/0.1\r\n\r\n'
                           % (url.path.rstrip('/'), host, key.decode(), client.token)).encode('latin-1'))
        deadline = self.clock() + CONNECT_TIMEOUT
        while b'\r\n\r\n' not in self.buffer:
            if len(self.buffer) > MAX_HEAD or self.clock() > deadline:
                raise RelayError('the relay did not answer the WebSocket request')
            data = self.sock.recv(4096)
            if not data:
                raise RelayError('the relay closed the connection instead of opening a WebSocket')
            self.buffer += data
        head, self.buffer = self.buffer.split(b'\r\n\r\n', 1)
        lines = head.decode('latin-1').split('\r\n')
        parts = lines[0].split(' ', 2)
        if len(parts) < 2 or not parts[0].startswith('HTTP/') or not parts[1].isdigit():
            raise RelayError('the relay did not answer the WebSocket request')
        if parts[1] != '101':
            raise RelayError('relay refused the WebSocket (%s)' % parts[1], int(parts[1]))
        headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(':') for line in lines[1:])}
        if headers.get('sec-websocket-accept') != base64.b64encode(hashlib.sha1(key + MAGIC).digest()).decode():
            raise RelayError('the answer to the WebSocket request is not from a WebSocket server')

    def wait(self, seconds):
        """Up to `seconds` for a ring: the set of what rang ('inbox', 'probe'), empty when nothing did. RelayError when
        the connection is gone or does not answer."""
        deadline = self.clock() + seconds
        rung = set()
        patience = 0        # first take what has already arrived
        try:
            while True:
                more = self._receive(patience)
                for kind, payload in self._frames():
                    self.heard, self.pinged = self.clock(), None
                    if kind == TEXT:
                        rung.add(self._ring(payload))
                    elif kind == PING:
                        self._send(PONG, payload)
                    elif kind == CLOSE:
                        raise RelayError('the relay closed the WebSocket (%s)'
                                         % (struct.unpack('>H', payload[:2])[0] if len(payload) >= 2 else 'no reason'))
                if more:
                    patience = 0
                    continue
                now = self.clock()
                if rung or now >= deadline:
                    return rung
                if self.pinged is not None and now - self.pinged >= PONG_WAIT:
                    raise RelayError('the WebSocket to the relay timed out')
                if self.pinged is None and now - self.heard >= PING_EVERY:
                    self._send(PING, b'')
                    self.pinged = now
                next_check = self.pinged + PONG_WAIT if self.pinged is not None else self.heard + PING_EVERY
                patience = max(0.05, min(deadline, next_check) - now)
        except (OSError, ValueError) as error:
            raise RelayError('the WebSocket to the relay broke: %s' % error) from None

    @staticmethod
    def _ring(payload):
        try:
            data = json.loads(payload.decode('utf-8'))
        except ValueError:
            data = None
        # Whatever a later relay means by something else, looking in the inbox is harmless.
        return 'probe' if isinstance(data, dict) and data.get('type') == 'probe' else 'inbox'

    def _receive(self, patience):
        """Read once into the buffer; False when nothing came in time."""
        self.sock.settimeout(patience)
        try:
            data = self.sock.recv(65536)
        except (socket.timeout, BlockingIOError, ssl.SSLWantReadError):
            return False
        if not data:
            raise RelayError('the relay closed the connection')
        self.buffer += data
        return True

    def _frames(self):
        while len(self.buffer) >= 2:
            first, second = self.buffer[0], self.buffer[1]
            length, at = second & 0x7F, 2
            if length >= 126:
                size = 2 if length == 126 else 8
                if len(self.buffer) < at + size:
                    return
                length = int.from_bytes(self.buffer[at:at + size], 'big')
                at += size
            if not first & 0x80 or first & 0x70 or second & 0x80 or length > MAX_FRAME:
                raise RelayError('unexpected data on the WebSocket')     # never fragmented, compressed or masked
            if len(self.buffer) < at + length:
                return
            payload, self.buffer = self.buffer[at:at + length], self.buffer[at + length:]
            yield first & 0x0F, payload

    def _send(self, kind, payload):
        payload = payload[:125]
        mask = os.urandom(4)
        self.sock.settimeout(CONNECT_TIMEOUT)
        self.sock.sendall(bytes((0x80 | kind, 0x80 | len(payload))) + mask
                          + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def close(self):
        sock, self.sock = self.sock, None
        if sock is None:
            return
        try:
            sock.settimeout(1)
            sock.sendall(b'\x88\x80' + os.urandom(4))
        except (OSError, ValueError):
            pass
        finally:
            sock.close()
