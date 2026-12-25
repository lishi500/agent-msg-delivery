"""Client for an Agent Msg Delivery relay (see server/relay/relay.py). Standard library only.

A machine can join several relays, each a "space" with a short local name (see docs/design-spaces.md). Each space's
settings live in ~/.agent-msg-delivery/spaces/<space>.json ({url, device, token, space, joinedAt}), written by
`connector.py join`. ~/.agent-msg-delivery/relay.json is kept as a copy of the first space, for older code. The tokens are
secrets: the files are readable by this user only (on macOS/Linux).

AGENT_MSG_DELIVERY_RELAY_CONFIG=<file> makes a one-space machine out of that file (tests). To try things without touching
the real relays, point AGENT_MSG_DELIVERY_HOME at a throwaway folder instead.
"""
import base64
from contextlib import contextmanager, nullcontext
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlparse

LOCAL_HOSTS = ('localhost', '127.0.0.1', '::1')
SPACE_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,31}$')


class RelayError(Exception):
    def __init__(self, message, status=None):
        Exception.__init__(self, message)
        self.status = status


def home():
    """The same folder as inbox_store.home_dir (this file is also used beside an older inbox_store)."""
    chosen = os.environ.get('AGENT_MSG_DELIVERY_HOME')
    if chosen:
        return Path(os.path.expanduser(chosen))
    return Path(os.path.expanduser('~')) / '.agent-msg-delivery'


def keep_sent(record):
    """Append a message the relay accepted to ~/.agent-msg-delivery/sent.jsonl. The inbox keeps what arrives here, but nothing
    kept what this machine sent to others, so a conversation could not be read back whole. A retry with the same id is
    recorded again: readers go by id. Never fails the send."""
    try:
        fd = os.open(home() / 'sent.jsonl', os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'a', encoding='utf-8') as f:
            f.write(json.dumps(record, ensure_ascii=False) + '\n')
    except (OSError, ValueError):
        pass


def config_path():
    """The one-relay settings file: AGENT_MSG_DELIVERY_RELAY_CONFIG, else ~/.agent-msg-delivery/relay.json (the first space)."""
    return Path(os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG') or home() / 'relay.json')


def spaces_dir():
    return home() / 'spaces'


def space_name_for(url):
    """A default local name for a relay: the first part of its host name, without "agent-msg-"."""
    host = (urlparse(url).hostname or '').lower()
    if not host or re.match(r'^[0-9.:]+$', host):  # an address, not a name
        return 'team'
    label = host.split('.')[0]
    label = re.sub(r'[^a-z0-9-]', '-', label)
    if label.startswith('agent-msg-'):
        label = label[len('agent-msg-'):]
    label = label.strip('-')[:32]
    return label if SPACE_RE.match(label) and label not in ('relay', 'localhost') else 'team'


def _valid(data):
    return isinstance(data, dict) and data.get('url') and data.get('token') and data.get('device')


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if _valid(data) else None


@contextmanager
def _space_write_lock():
    """Serialize config writers, including legacy migration; never hold this around relay or Store work."""
    config = config_path()
    lock = config.with_name(config.name + '.lock')
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock), os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, 'r+b') as handle:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX)
        else:
            if os.fstat(handle.fileno()).st_size == 0:
                handle.write(b'\x00')
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_UN)
            else:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def _write_secret(path, cfg):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        json.dump(cfg, out, indent=2)
    os.replace(str(tmp), str(path))
    if sys.platform != 'win32':
        os.chmod(str(path), 0o600)
    return path


def _load_spaces(migrate):
    """Every space this machine joined, the first joined first: [{url, device, token, space, ...}]. The first run of
    this version copies relay.json into the spaces folder (relay.json stays, as the copy of the first space);
    `migrate` False only reads (doctor.py)."""
    override = os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG')
    if override:
        cfg = _read(override)
        return [dict(cfg, space=cfg.get('space') or space_name_for(cfg['url']))] if cfg else []
    found = []
    folder = spaces_dir()
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        cfg = _read(path)
        if cfg and SPACE_RE.match(path.stem):
            found.append(dict(cfg, space=path.stem))
    if not found:
        legacy = _read(home() / 'relay.json')
        if legacy:
            name = legacy.get('space') or space_name_for(legacy['url'])
            cfg = dict(legacy, space=name, joinedAt=legacy.get('joinedAt') or 0)
            if migrate:
                _write_secret(folder / ('%s.json' % name), cfg)
            found = [cfg]
    found.sort(key=lambda c: (c.get('joinedAt') or 0, c['space']))
    return found


def load_spaces(migrate=True):
    """Read the local relay list; optional legacy migration is serialized with other writers."""
    if not migrate or os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG'):
        return _load_spaces(False)
    with _space_write_lock():
        return _load_spaces(True)


def _sync_legacy():
    """relay.json follows the first space (older code reads it), or goes when there is none."""
    if os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG'):
        return
    spaces = _load_spaces(False)
    legacy = home() / 'relay.json'
    if spaces:
        _write_secret(legacy, spaces[0])
    else:
        try:
            legacy.unlink()
        except FileNotFoundError:
            pass


def load_config(space=None):
    """One space's settings ({url, device, token, space}), or None. `space` None: the only space, or the first one
    when there are several (use pick_space where the choice matters)."""
    spaces = load_spaces()
    if space is None:
        return spaces[0] if spaces else None
    return next((c for c in spaces if c['space'] == space), None)


def pick_space(space=None):
    """The space a command acts on: the named one, or the only one. Raises RelayError if none, unknown or ambiguous."""
    spaces = load_spaces()
    if not spaces:
        raise RelayError('this machine has not joined a relay; run: connector.py join --relay <url> --invite <code> --name <name>')
    if space is not None:
        cfg = next((c for c in spaces if c['space'] == space), None)
        if cfg is None:
            raise RelayError('no space called %r here (spaces: %s)' % (space, ', '.join(c['space'] for c in spaces)))
        return cfg
    if len(spaces) > 1:
        raise RelayError('this machine is in several spaces (%s): name one with --space'
                         % ', '.join(c['space'] for c in spaces))
    return spaces[0]


def save_space(cfg, *, if_absent=False, _already_locked=False):
    """Add/update a Space, or atomically refuse an existing binding during onboarding."""
    name = cfg['space']
    if not SPACE_RE.fullmatch(name):
        raise RelayError('space names use 1-32 lowercase letters, digits or dashes')
    with nullcontext() if _already_locked else _space_write_lock():
        override = os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG')
        if if_absent:
            known = _load_spaces(False)
            if any(c['space'] == name or c['url'].rstrip('/') == cfg['url'].rstrip('/') for c in known):
                raise RelayError('a local space or relay binding already exists; not replacing it')
            path = Path(override) if override else spaces_dir() / ('%s.json' % name)
            if path.exists() or path.is_symlink():
                raise RelayError('local relay settings already exist; not replacing them')
        if override:
            return _write_secret(override, cfg)
        _load_spaces(True)  # keep the legacy-only space if a second space is being added
        path = _write_secret(spaces_dir() / ('%s.json' % name), cfg)
        _sync_legacy()
        return path


def rename_space(old, new):
    with _space_write_lock():
        spaces = _load_spaces(True)
        cfg = next((item for item in spaces if item['space'] == old), None)
        if cfg is None:
            raise RelayError('no space called %r here' % old)
        if not SPACE_RE.fullmatch(new) or any(item['space'] == new for item in spaces):
            raise RelayError('%r is not a free space name (1-32 lowercase letters, digits or dashes)' % new)
        override = os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG')
        if override:
            _write_secret(override, dict(cfg, space=new))
            return
        folder = spaces_dir()
        source, target = folder / ('%s.json' % old), folder / ('%s.json' % new)
        if target.exists() or target.is_symlink():
            raise RelayError('%r is not a free space name' % new)
        # The filename is authoritative; publish the alias change in one filesystem step.
        os.replace(str(source), str(target))
        _sync_legacy()


def forget_space(name):
    """Delete one space's settings (its token). Returns True if there was one."""
    override = os.environ.get('AGENT_MSG_DELIVERY_RELAY_CONFIG')
    if override:
        return forget_config()
    with _space_write_lock():
        path = spaces_dir() / ('%s.json' % name)
        cfg, legacy = _read(path), home() / 'relay.json'
        mirror = _read(legacy)
        if cfg and mirror and (mirror['url'], mirror['device']) == (cfg['url'], cfg['device']):
            legacy.unlink()  # the copy of this space must not come back as a space of its own
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        _sync_legacy()
        return True


def save_config(cfg):
    """One-relay form (tests, older callers): the first space, or the AGENT_MSG_DELIVERY_RELAY_CONFIG file."""
    return save_space(dict(cfg, space=cfg.get('space') or space_name_for(cfg['url'])))


def forget_config():
    """Delete this machine's relay settings (its token). Returns True if there was a file."""
    with _space_write_lock():
        try:
            config_path().unlink()
            return True
        except FileNotFoundError:
            return False


def parse_address(to):
    """'session@machine.space' -> ('session', 'machine', 'space'); the space part is optional (None), and so is the
    machine part ('session' -> ('session', None, None)). Machine names have no dots, so the space part is
    unambiguous. A display name shown after the address, as in 'review@win2.clientb (Alex's PC)', is ignored."""
    session, device = split_address(to)
    if device and '.' in device:
        device, space = device.split('.', 1)
        return session, device, space
    return session, device, None


def split_address(to):
    """'session@device' -> ('session', 'device'); 'session' -> ('session', None). A display name shown after the
    address, as in 'codex-0f12ab@win2 (Alex's PC)', is ignored, so a sender copied from a message works as is."""
    if to and ' (' in to:
        to = to.split(' (', 1)[0]
    if to and '@' in to:
        session, device = to.rsplit('@', 1)
        return session, device
    return to, None


def check_url(url):
    u = urlparse(url)
    if u.scheme == 'https' or (u.scheme == 'http' and u.hostname in LOCAL_HOSTS):
        return url.rstrip('/')
    raise RelayError('relay URL must be https:// (plain http:// only to localhost): %s' % url)


def fetch_pinned_cert(url, sha256):
    """Fetch the relay's certificate and check it against the SHA-256 fingerprint the admin gave out with the invite.
    Returns the certificate (PEM), which is then the only one this machine trusts for the relay."""
    u = urlparse(url)
    want = sha256.replace(':', '').strip().lower()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # only to read the certificate; it is checked against the fingerprint below
    try:
        with socket.create_connection((u.hostname, u.port or 443), timeout=15) as raw:
            with ctx.wrap_socket(raw, server_hostname=u.hostname) as tls:
                der = tls.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError) as error:
        raise RelayError('cannot reach the relay at %s: %s' % (url, error))
    got = hashlib.sha256(der).hexdigest()
    if got != want:
        raise RelayError('the relay\'s certificate does not match the fingerprint you were given '
                         '(got %s); do not continue, ask the admin' % got)
    return ssl.DER_cert_to_PEM_cert(der)


class _NoRelayRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Even a request without a bearer token may carry an invite in its body.
        return None


def _connect_public(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None):
    """Connect to a checked numeric destination; do not resolve it a second time."""
    host, port = address
    candidates = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    checked = []
    for family, kind, proto, _, sockaddr in candidates:
        ip = ipaddress.ip_address(sockaddr[0].split('%', 1)[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_link_local:
            raise OSError('invitation relay must resolve only to public unicast addresses')
        checked.append((family, kind, proto, sockaddr))
    last_error = OSError('invitation relay has no public addresses')
    for family, kind, proto, sockaddr in checked:
        sock = socket.socket(family, kind, proto)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address is not None:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as error:
            sock.close()
            last_error = error
    raise last_error


class _PublicHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _connect_public  # TLS still verifies the original hostname.


class _PublicHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_PublicHTTPSConnection, request, context=self._context)


class RelayClient:
    def __init__(self, url, token=None, timeout=60, ca=None, *, max_response_bytes=None, public_network_only=False, space=None):
        """`ca`: a pinned certificate (PEM). Then only that certificate is trusted; otherwise the system's CAs."""
        self.url = check_url(url)
        self.token = token
        self.space = space      # its local name here, for sent.jsonl
        self.timeout = timeout
        self.max_response_bytes = max_response_bytes
        self.public_network_only = public_network_only
        if public_network_only and urlparse(self.url).scheme != 'https':
            raise RelayError('invitation onboarding requires public HTTPS')
        self.context = ssl.create_default_context(cadata=ca) if ca else None
        self._info = None       # (when, /v1/health answer), for supports()

    def _read_response(self, response):
        cap = self.max_response_bytes
        raw = response.read() if cap is None else response.read(cap + 1)
        if cap is not None and len(raw) > cap:
            raise RelayError('relay response exceeds the local read limit')
        return raw

    @classmethod
    def from_config(cls, space=None):
        """(client, settings) for the named space, or the only one (RelayError when none, unknown or ambiguous)."""
        cfg = pick_space(space)
        return cls(cfg['url'], cfg['token'], ca=cfg.get('ca'), space=cfg.get('space')), cfg

    @classmethod
    def for_space(cls, cfg, timeout=None, *, max_response_bytes=None, public_network_only=False):
        return cls(cfg['url'], cfg['token'], ca=cfg.get('ca'), space=cfg.get('space'), max_response_bytes=max_response_bytes,
                   public_network_only=public_network_only, **({'timeout': timeout} if timeout else {}))

    def request(self, method, path, body=None, timeout=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={'Content-Type': 'application/json', 'User-Agent': 'agent-msg-delivery/0.1'})
        if self.token:
            req.add_header('Authorization', 'Bearer ' + self.token)
        try:
            # Use a request-local opener; never install a global redirect policy.
            if self.public_network_only:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRelayRedirects(), _PublicHTTPSHandler(context=self.context))
            else:
                opener = urllib.request.build_opener(_NoRelayRedirects(), urllib.request.HTTPSHandler(context=self.context))
            with opener.open(req, timeout=timeout or self.timeout) as res:
                return json.loads(self._read_response(res) or b'{}')
        except urllib.error.HTTPError as error:
            with error:
                if 300 <= error.code < 400:
                    raise RelayError('relay redirected; configure its final API URL directly', error.code) from None
                try:
                    payload = json.loads(self._read_response(error))
                    message = (payload.get('error') if isinstance(payload, dict) else None) or error.reason
                except (ValueError, RelayError):
                    message = error.reason
            raise RelayError('relay refused (%d): %s' % (error.code, message), error.code)
        except (urllib.error.URLError, OSError, ValueError) as error:
            raise RelayError('cannot reach the relay at %s: %s' % (self.url, getattr(error, 'reason', error)))

    def health(self):
        return self.request('GET', '/v1/health', timeout=15)

    def invite_info(self, invite):
        return self.request('POST', '/v1/invite-info', {'invite': invite})

    def join(self, invite, name, *, onboarding=None):
        payload = {'invite': invite, 'name': name}
        if onboarding is not None:
            payload['onboarding'] = onboarding
        return self.request('POST', '/v1/join', payload)

    def onboarding_probe(self, probe_id, peer, session):
        return self.request('POST', '/v1/onboarding/probes', {'id': probe_id, 'peer': peer, 'session': session})

    def onboarding_receipt(self, probe_id):
        if not isinstance(probe_id, str) or not re.fullmatch('[a-f0-9]{12,32}', probe_id):
            raise RelayError('invalid onboarding receipt identifier')
        return self.request('GET', '/v1/onboarding/probes/' + probe_id)

    def onboarding_pending(self):
        return self.request('GET', '/v1/onboarding/probes/inbox')

    def onboarding_ack(self, probe_id, session):
        return self.request('POST', '/v1/onboarding/probes/ack', {'id': probe_id, 'session': session})

    def me(self):
        """{'device', 'displayName', 'role', 'admin', 'master', 'handover'} (role and the rest from relay 0.3.0)"""
        return self.request('GET', '/v1/me')

    def set_display_name(self, name):
        if not isinstance(name, str):
            raise RelayError('Display Name must be text')
        name = ' '.join(name.split())
        try:
            size = len(name.encode('utf-8'))
        except UnicodeEncodeError:
            raise RelayError('Display Name must be valid UTF-8 text') from None
        if size > 64:
            raise RelayError('Display Name must be at most 64 UTF-8 bytes')
        return self.request('PUT', '/v1/me', {'displayName': name})

    def leave(self):
        return self.request('POST', '/v1/leave', {})

    def kick(self, device):
        return self.request('POST', '/v1/kick', {'device': device})

    # roles, handover, invites and the web page (relay 0.3.0 and later)
    def set_role(self, device, role):
        return self.request('POST', '/v1/role', {'device': device, 'role': role})

    def handover(self, device):
        return self.request('POST', '/v1/handover', {'device': device})

    def cancel_handover(self):
        return self.request('POST', '/v1/handover/cancel', {})

    def accept_master(self):
        return self.request('POST', '/v1/handover/accept', {})

    def invite(self, role='member', hours=24, uses=1, note='', *, destination=None, recipient_space=None):
        payload = {'role': role, 'hours': hours, 'uses': uses, 'note': note}
        if destination is not None or recipient_space is not None:
            payload.update(destination=destination, space=recipient_space)
        return self.request('POST', '/v1/invites', payload)

    def invites(self):
        return self.request('GET', '/v1/invites')['invites']

    def cancel_invite(self, invite_id):
        return self.request('POST', '/v1/invites/cancel', {'id': invite_id})

    def supports(self, feature, kept=0):
        """Use an explicit capability; recognize only known older Cloudflare releases.

        In particular, never send an unlisted session to an unknown server: legacy
        self-hosted relays treated every published row as publicly listed. `kept`: an answer up to this many seconds
        old will do (requests count on a free plan); not for what decides who can see a session.
        """
        if self._info is None or time.monotonic() - self._info[0] >= kept:
            self._info = (time.monotonic(), self.health())
        info = self._info[1]
        if not isinstance(info, dict):
            self._info = None
            return False
        capabilities = info.get('capabilities')
        if isinstance(capabilities, dict):
            return capabilities.get(feature) is True
        if info.get('platform') != 'cloudflare':
            return False
        version = re.fullmatch(r'(\d+)\.(\d+)\.(\d+)', str(info.get('version', '')))
        if not version:
            return False
        introduced = {'replyOnly': (0, 4, 0), 'frontDesk': (0, 4, 0), 'webAdmin': (0, 3, 0)}
        return feature in introduced and tuple(map(int, version.groups())) >= introduced[feature]

    def web_link(self):
        if not self.supports('webAdmin'):
            raise RelayError('this relay does not support Web administration; use the self-hosted server CLI or a Web-capable relay')
        return self.request('POST', '/v1/web/link', {})

    def put_sessions(self, sessions):
        rows = list(sessions)
        if any(isinstance(row, dict) and row.get('listed') is False for row in rows):
            try:
                supported = self.supports('replyOnly')
            except RelayError:
                supported = False
            if not supported:
                # Still publish the replacement list so upgraded clients also remove any
                # reply-only entries published by a previous build on an older relay.
                rows = [row for row in rows if not isinstance(row, dict) or row.get('listed') is not False]
        return self.request('PUT', '/v1/sessions', {'sessions': rows})

    def directory(self):
        return self.request('GET', '/v1/directory')['devices']

    def send(self, to, sender, body, files=(), msg_id=None):
        attachments = []
        for f in files or ():
            p = Path(f)
            attachments.append({'name': p.name, 'data': base64.b64encode(p.read_bytes()).decode()})
        msg_id = msg_id or uuid.uuid4().hex[:16]
        out = self.request('POST', '/v1/messages', {'id': msg_id, 'to': to, 'sender': sender, 'body': body,
                                                    'attachments': attachments})
        keep_sent({'id': msg_id, 'sentAt': time.time(), 'space': self.space, 'relay': self.url, 'sender': sender, 'to': to, 'body': body,
                   'files': [a['name'] for a in attachments]})
        return out

    def inbox(self, wait=0):
        return self.request('GET', '/v1/inbox?wait=%d' % int(wait), timeout=int(wait) + 30)['messages']

    def ack(self, ids):
        return self.request('POST', '/v1/ack', {'ids': list(ids)})
