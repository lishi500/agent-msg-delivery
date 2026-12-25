"""Local, credential-free connector diagnostics; never a session presence signal."""
import json
import math
import os
import re
import tempfile
import threading
import time
from pathlib import Path

FILENAME = 'connector-health.json'
STALE_AFTER = 30
MAX_BYTES = 1024 * 1024
SPACE = re.compile(r'[a-z0-9][a-z0-9-]{0,31}')
STORES = {'ok', 'unreadable', 'unknown'}
TRANSPORTS = {'unverified', 'connected', 'retrying', 'auth_rejected', 'unknown'}
ERRORS = {'authorization', 'forbidden', 'rate_limited', 'relay_server', 'relay_rejected', 'timeout', 'network',
          'store_unreadable', 'local_io', 'internal'}
OPERATIONS = {'publish', 'poll', 'ack', 'probe', 'startup'}
_UNSET = object()


def _finite(value):
    return value if type(value) in (int, float) and 0 <= value < 10**12 and math.isfinite(value) else None


def _choice(value, options, default):
    return value if isinstance(value, str) and value in options else default


def _error(value):
    if not isinstance(value, dict):
        return None
    category = _choice(value.get('category'), ERRORS, None)
    operation = _choice(value.get('operation'), OPERATIONS, None)
    at = _finite(value.get('at'))
    return {'category': category, 'operation': operation, 'at': at} if category and operation and at is not None else None


def read(home, *, pid=_UNSET, now=None):
    """Read diagnostics without network access or writing any state or health file.

    `pid` is the currently verified Connector PID from autostart.running(home),
    or None if stopped. Omit to check automatically. No transport is considered
    live unless the running process owns a fresh snapshot.
    """
    if pid is _UNSET:
        import autostart
        try:
            pid = autostart.running(home)
        except OSError:
            pid = -1
    now = time.time() if now is None else now
    try:
        path = Path(home) / FILENAME
        if path.is_symlink() or not path.is_file():
            raise ValueError('missing diagnostics')
        with path.open('rb') as source:
            raw = source.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError('oversized diagnostics')
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get('version') != 1:
            raise ValueError('invalid diagnostics')
    except (OSError, ValueError, RecursionError):
        data = {}
    valid_pid = type(pid) is int and pid > 0
    matched = valid_pid and type(data.get('pid')) is int and data['pid'] == pid
    timestamp = _finite(data.get('updatedAt')) if matched else None
    active = matched and data.get('running') is True and timestamp is not None and 0 <= now - timestamp <= STALE_AFTER
    if pid is None:
        state = 'stopped'
    elif active:
        state = 'running'
    elif matched and timestamp is not None and data.get('running') is True:
        state = 'stale'
    else:
        state = 'unknown'
    result = {'process': {'state': state, 'pid': pid if valid_pid else None, 'updatedAt': timestamp},
              'spaces': {}, 'store': 'unknown'}
    if pid == -1 and not matched:
        # A Windows inspection failure is not evidence that the process stopped.
        # Expose only an explicitly unverified heartbeat, never live Space status.
        observed_pid = data.get('pid')
        observed_at = _finite(data.get('updatedAt'))
        if (type(observed_pid) is int and observed_pid > 0 and data.get('running') is True
                and observed_at is not None and 0 <= now - observed_at <= STALE_AFTER):
            result['process']['unverifiedHeartbeat'] = {'pid': observed_pid, 'updatedAt': observed_at}
    if active:
        result['store'] = _choice(data.get('store'), STORES, 'unknown')
    # Only use a snapshot from the same process. A stale snapshot can provide
    # timestamps (clearly marked stale), not a current link or worker state.
    spaces = data.get('spaces')
    if not matched or not isinstance(spaces, dict):
        return result
    for name, value in spaces.items():
        if not SPACE.fullmatch(name) or not isinstance(value, dict):
            continue
        transport = _choice(value.get('transport'), TRANSPORTS, 'unknown') if active else 'unknown'
        worker = _choice(value.get('worker'), {'running', 'stopped'}, 'stopped') if active else 'stopped'
        result['spaces'][name] = {
            'worker': worker, 'transport': transport,
            'lastPublishedAt': _finite(value.get('lastPublishedAt')), 'lastPolledAt': _finite(value.get('lastPolledAt')),
            'lastError': _error(value.get('lastError')),
            'store': _choice(value.get('store'), STORES, 'unknown') if active else 'unknown',
            'publish': _choice(value.get('publish'), TRANSPORTS, 'unknown') if active else 'unknown',
            'poll': _choice(value.get('poll'), TRANSPORTS, 'unknown') if active else 'unknown',
        }
    return result


class _SpaceHealth:
    def __init__(self, owner, running=True):
        self.owner = owner
        self.running = running
        self.stores = {'publish': 'unknown', 'poll': 'unknown'}
        self.transport = {'publish': 'unverified', 'poll': 'unverified'}
        self.success = {'publish': None, 'poll': None}
        self.last_error = None
        self.auth_rejected = False

    def ok(self, operation):
        with self.owner.lock:
            if self.running and not self.auth_rejected:
                self.transport[operation] = 'connected'
                self.success[operation] = self.owner.clock()

    def store(self, operation, status):
        with self.owner.lock:
            if self.running and status in STORES:
                self.stores[operation] = status

    def fail(self, lane, operation, category):
        error = _error({'category': category, 'operation': operation, 'at': self.owner.clock()})
        with self.owner.lock:
            if not self.running or self.auth_rejected or error is None:
                return
            self.last_error = error
            if category == 'authorization':
                self.auth_rejected = True
                self.running = False
            elif category in ('store_unreadable', 'local_io'):
                self.stores[lane] = 'unreadable'
            else:
                self.transport[lane] = 'retrying'

    def stop(self):
        with self.owner.lock:
            self.running = False

    def _row(self, now):
        # A stuck channel or an expired pre-sleep successful poll is not proof of
        # connectivity. Use a little more than the bounded default long poll.
        lanes = {k: ('unknown' if v == 'connected' and not 0 <= now - self.success[k] <= 90 else v)
                 for k, v in self.transport.items()}
        if self.auth_rejected:
            transport = 'auth_rejected'
        elif not self.running:
            transport = 'unknown'
        else:
            transport = next((v for v in ('retrying', 'connected', 'unknown') if v in lanes.values()), 'unverified')
        return {'worker': 'running' if self.running else 'stopped', 'transport': transport,
                'lastPublishedAt': self.success['publish'], 'lastPolledAt': self.success['poll'],
                'lastError': self.last_error, 'store': ('unreadable' if 'unreadable' in self.stores.values() else
                                                       'ok' if 'ok' in self.stores.values() else 'unknown'),
                **lanes}


class Health:
    """Supervisor-owned diagnostics. Worker handles from old generations stay detached."""
    def __init__(self, home, *, clock=time.time):
        self.path = Path(home) / FILENAME
        self.clock = clock
        self.lock = threading.Lock()
        self.spaces = {}
        self.store = 'unknown'
        self.pid = os.getpid()

    def attach(self, space):
        record = _SpaceHealth(self)
        with self.lock:
            if isinstance(space, str) and SPACE.fullmatch(space):
                self.spaces[space] = record
        return record

    def blocked(self, space):
        if SPACE.fullmatch(space):
            with self.lock:
                if space not in self.spaces:
                    record = self.spaces[space] = _SpaceHealth(self, running=False)
                    record.stores['publish'] = 'unreadable'

    def detach(self, space):
        with self.lock:
            self.spaces.pop(space, None)

    def flush(self, *, running=True):
        now = self.clock()
        with self.lock:
            data = {'version': 1, 'pid': self.pid, 'updatedAt': now, 'running': running,
                    'store': self.store, 'spaces': {name: value._row(now) for name, value in self.spaces.items()}}
        payload = json.dumps(data, sort_keys=True, separators=(',', ':')).encode('utf-8')
        if len(payload) > MAX_BYTES:
            raise ValueError('oversized connector diagnostics')
        # Never reuse a shared temp name. Diagnostics are best-effort, so an
        # NTFS sharing violation on replace must not stall message traffic.
        fd, temp = tempfile.mkstemp(prefix='.connector-health-', dir=self.path.parent)
        try:
            with os.fdopen(fd, 'wb') as output:
                output.write(payload)
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
