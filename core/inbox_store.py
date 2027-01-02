"""Local inbox store shared by every MCP server process (one per Codex thread) and by senders.

inbox.json: list of messages. state.json: {"sessions": {threadId: {...}}, "auto": {threadId: {...}}, "frontDesk": threadId,
"spaces": [space, ...], "spaceDesks": {space: {...}}}.
All read-modify-write happens under an flock.

Routing: a message is addressed to one session (threadId) or is unaddressed. A session only sees and delivers
its own messages; unaddressed messages can be delivered by hand from any session. Auto is per session and only
delivers messages addressed to that session which arrived after Auto was turned on.
Delivery rule: a message moves pending -> submitting exactly once; nothing ever moves it back.
"""
import contextlib
import errno
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

def home_dir(environ=None):
    """The folder everything is kept in: $AGENT_MSG_DELIVERY_HOME, else ~/.agent-msg-delivery."""
    environ = os.environ if environ is None else environ
    chosen = environ.get('AGENT_MSG_DELIVERY_HOME')
    if chosen:
        return Path(chosen)
    return Path.home() / '.agent-msg-delivery'


HOME = home_dir()


RUNTIME_FILE = HOME / 'inbox-location'  # set by `connector.py join` / `autostart install` when the inbox is elsewhere


def default_runtime():
    """The shared inbox folder: $AGENT_INBOX_RUNTIME (or the older $POC_RUNTIME_DIR); else the folder recorded in
    ~/.agent-msg-delivery/inbox-location, so a shell without the variable uses the same inbox as the connector; else
    ~/.agent-msg-delivery/inbox."""
    chosen = os.environ.get('AGENT_INBOX_RUNTIME') or os.environ.get('POC_RUNTIME_DIR')
    if not chosen:
        try:
            chosen = RUNTIME_FILE.read_text(encoding='utf-8').strip()
        except OSError:
            chosen = ''
    return str(Path(os.path.expanduser(chosen or str(HOME / 'inbox'))))


def remember_runtime(environ=None):
    """Record the inbox chosen by $AGENT_INBOX_RUNTIME for shells that do not set it. Without the variable nothing
    changes (a recorded folder stays); set to the default folder, the record is removed. Returns the folder in use."""
    environ = os.environ if environ is None else environ
    chosen = environ.get('AGENT_INBOX_RUNTIME') or environ.get('POC_RUNTIME_DIR')
    if chosen:
        path = Path(os.path.expanduser(chosen))
        if path == HOME / 'inbox':
            try:
                RUNTIME_FILE.unlink()
            except OSError:
                pass
        else:
            HOME.mkdir(parents=True, exist_ok=True)
            RUNTIME_FILE.write_text(str(path) + '\n', encoding='utf-8')
    return default_runtime()


# Auto has two states only: on or off. While on, every message addressed to the session (including ones already
# waiting when it was turned on) goes in whenever the session's app can deliver it; if the session is closed, as soon
# as it is open again. It stays on until someone turns it off. (Before 2026-11-20 it paused after 90 s without an open
# panel and then waited for a click; such paused states are read as off, see _load.)
OLD_PAUSE_NOTE = ('Auto was paused by an older version of Agent Msg Inbox and is now off. Turn it on again to have every '
                  'message for this session delivered without a click.')
NAME_RE = re.compile(r'^[a-z0-9][a-z0-9-]{1,31}$')
# Who can reach a session from other machines (through the relay). Each session is one of:
#   local    other machines cannot reach it (the default for a session with an automatic name, such as dsh-0000c3)
#   reply    not listed, but answers to a message it sent to another machine get through, for REPLY_DAYS days
#   shared   listed for every machine on the relay, with its summary (the default for a session someone named)
# and one session per machine may be its front desk: listed, and where messages to the machine itself (@machine),
# relay notices, and messages for sessions that are gone or not open to other machines land.
AUTO_NAME_RE = re.compile(r'^[a-z]+-[0-9a-f]{6}(-[0-9]+)?$')
REPLY_DAYS = 7
PUBLISH_FRESH = 7 * 86400    # a session not seen for this long is no longer published (nor a usable front desk)
ONLINE_SECONDS = 120         # seen this recently: shown as online to other machines
HEARTBEAT_WRITE_INTERVAL = 60  # do not rewrite durable state for every panel poll
# 60 s, not 30: each write is three fsynced files under the Store lock; with ~8 Claude sessions on a busy disk the lock
# was held 1-7 s at a time and waits reached the 10 s limit (2026-12-20), failing deliveries' result records. It stays
# well inside CLAUDE_CONSUMER_TTL (180 s) and CODEX_CONSUMER_TTL (90 s).
SUMMARY_MAX = 140
# The front desk is claimed, not overwritten: an agent may take it only when there is none or the holder has been
# away for CLAIM_STALE; a person (the pane) or an explicit take-over replaces a holder; the holder may release it or
# pass it on. Every change is logged, and a session that loses the desk gets a message saying who took it.
CLAIM_STALE = 24 * 3600
DESK_LOG = 10
# What a panel gets to see. Claude Code hands a plugin at most 4 MiB of a program's output: with 2447 delivered messages a
# session's view was larger (2027-01-02), so its plugin read nothing any more and 112 messages waited, although Auto was on
# and it looked alive. Everything stays in inbox.json.
VIEW_DONE = 200
VIEW_BYTES = 1 << 20
BY = ('person', 'agent', 'cli', 'auto')
# With no front desk, the first session that opens its panel takes it ('auto'): on a machine that just joined, that is
# the agent that followed the invite. Not after a person chose "no front desk", and not the session that just let go.
# Spaces (see docs/design-spaces.md): a machine can be on several relays, each a "space" with its own local name. Who can
# reach a session is per space: a session lists the spaces it is shared in (`sharedIn`) and the ones it may be
# answered through (`repliesIn`). `frontDesk` is the machine's default front desk; a space can have its own
# (`spaceDesks`: {space: {threadId or None, by, at}}). The old one-relay keys (`shared`, `repliesUntil`) stay in step for
# the first space, so older code still reads a one-space machine right. With no space joined, space is None.
TRANSITIONS = {'pending': {'submitting'}, 'submitting': {'submitted', 'unknown'}}
# Covers normal bridge/host submission timeouts and Antigravity's 10-minute
# outbox window. Expiration only records uncertainty; it never retries a send. (requeue_lost does, on proof.)
SUBMITTING_TTL = 60 * 60
PULL_AUTO_TTL = 30
CODEX_CONSUMER_TTL = 90
# The Claude Code plugin reads the store at least every 21 s and rewrites its heartbeat at most every
# HEARTBEAT_WRITE_INTERVAL (60 s).
# Older than this, nothing in that session is polling: the desktop app stopped its process (it does that to idle
# sessions after about an hour, scheduled-task sessions after about 15 minutes) or the session was closed.
# Diagnostic only: it does not change who may reserve a message (see _auto_live). 180 s, not 60: during a busy turn
# the beat was seen 30-70 s apart (2026-12-20), and 60 s made the waker reopen a working session and
# alarm the front desk every 2 minutes.
CLAUDE_CONSUMER_TTL = 180
# A reader notes the time first and then waits for the Store lock; a heartbeat written meanwhile is a little "ahead" of it.
BEAT_AHEAD = 60
# Attachments: copied into the inbox when the message is sent, read-only, checked by SHA-256 before delivery.
ATTACH_MAX_FILES = 10
ATTACH_MAX_BYTES = 5 * 1024 * 1024
ATTACH_MAX_TOTAL = 20 * 1024 * 1024
PREVIEW_MAX_BYTES = 64 * 1024
MSG_ID_RE = re.compile(r'^[0-9a-f]{12,32}$')
UNSAFE_NAME = re.compile(r'[^A-Za-z0-9._-]')


def _span(seconds):
    if seconds < 3600:
        return '%d min' % max(1, seconds // 60)
    if seconds < 86400:
        return '%d h' % (seconds // 3600)
    return '%d d' % (seconds // 86400)


def relay_identity(url):
    """Opaque relay namespace, independent of its local Space and credentials."""
    parsed = urlsplit(url)
    scheme, host = parsed.scheme.lower(), (parsed.hostname or '').lower()
    port = parsed.port or {'https': 443, 'http': 80}.get(scheme)
    key = repr((scheme, host, port, parsed.path.rstrip('/'), parsed.query))
    return hashlib.sha256(key.encode('utf-8')).hexdigest()


def display_sender(msg):
    """Human-facing label, derived without rewriting the original sender or origin.

    Old relayed messages already carry the machine's optional Display Name and
    the bare agent name in origin. Clip legacy/local labels at a UTF-8 boundary.
    """
    origin = msg.get('origin')
    origin = origin if isinstance(origin, dict) else {}
    for value in (origin.get('displayName'), origin.get('sender'), msg.get('sender')):
        if not isinstance(value, str):
            continue
        label = ' '.join(value.split())
        if not label:
            continue
        raw = label.encode('utf-8', errors='replace')
        if len(raw) <= 64:
            return raw.decode('utf-8')
        # Keep the ellipsis within the byte budget and never split a codepoint.
        return raw[:61].decode('utf-8', errors='ignore').rstrip() + '…'
    return 'Unknown sender'


def reveal_file(path, platform=sys.platform):
    """Show an attachment copy in Finder or Explorer, never opening it. Explorer exits 1 even when it worked."""
    path = str(path)
    if platform == 'win32':
        if '"' in path or not re.match(r'[A-Za-z]:[\\/]|\\\\', path):
            raise ValueError('expected an absolute attachment path')
        explorer = os.path.join(os.environ.get('SystemRoot') or r'C:\Windows', 'explorer.exe')
        # Explorer reads its own command line: the quotes belong around the path only.
        subprocess.run('"%s" /select,"%s"' % (explorer, path.replace('/', '\\')), timeout=10, capture_output=True)
        return
    argv = ['/usr/bin/open', '-R', path] if platform == 'darwin' else ['xdg-open', os.path.dirname(path) or '/']
    subprocess.run(argv, check=True, timeout=10, capture_output=True)


def codex_spawn_client_id(message_id):
    """A durable correlation between a queued Inbox message and its native user item."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'agent-msg-delivery:codex-input:' + message_id))


def answer_command():
    """How an agent on this computer calls send.py. The connector runs with pythonw, which prints nothing."""
    python = Path(sys.executable or 'python3')
    if python.name.lower() == 'pythonw.exe':
        python = python.with_name('python.exe')
    parts = [str(python), str(Path(__file__).resolve().parent / 'send.py')]
    if os.name != 'nt':
        return ' '.join(shlex.quote(p) for p in parts)
    if not any(c in p for p in parts for c in " '&()"):
        return ' '.join(parts)
    return '& ' + ' '.join("'%s'" % p.replace("'", "''") for p in parts)      # PowerShell, which Codex uses


def delivery_text(msg, answer=''):
    """The text that enters the receiving conversation; one format for Codex and Claude."""
    text = 'Message from %s via Agent Msg Inbox (message id %s):\n\n%s' % (msg['sender'], msg['id'], msg['body'])
    if msg.get('requeues') and isinstance(msg.get('receivedAt'), (int, float)):
        text += ('\n\n(Sent at %s. Its first hand-over was lost when this session was stopped, so messages sent after it '
                 'may have reached you before it.)' % time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(msg['receivedAt'])))
    files = msg.get('attachments') or []
    if files:
        text += ('\n\nAttached files (read-only copies made when the message was sent; '
                 'SHA-256 checked just before delivery):')
        for a in files:
            text += '\n- %s (%d bytes): %s  sha256 %s' % (a['name'], a['size'], a['path'], a['sha256'])
    return text + answer


class StoreError(Exception):
    pass


class Refused(Exception):
    pass


class UnknownSession(Refused):
    """An explicit local inbox destination does not have a registered session."""


class _CorruptState(StoreError):
    def __init__(self, raw):
        super().__init__('state.json is unreadable; deliveries disabled')
        self.raw = raw  # retained only to quarantine the bytes, never in diagnostics


def _protect_windows_temp(path):
    """Do not let a directory's permissive inherited ACL expose replacement bytes."""
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    convert.restype = wintypes.BOOL
    set_security = advapi.SetFileSecurityW
    set_security.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    set_security.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    descriptor = ctypes.c_void_p()
    # Protected DACL: file owner and Local System only, under the same OS-account trust boundary as Store.
    if not convert('D:P(A;;FA;;;OW)(A;;FA;;;SY)', 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not set_security(str(path), 0x80000004, descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel.LocalFree(descriptor)


def _rmtree(path):
    """rmtree that also removes read-only files (attachments are 0o444; Windows refuses to delete those)."""
    def fix(func, p, _exc):
        try:
            os.chmod(p, 0o700)
            func(p)
        except OSError:
            pass
    shutil.rmtree(path, onerror=fix)


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.inbox = self.root / 'inbox.json'
        self.state = self.root / 'state.json'
        self.lockfile = self.root / '.store.lock'
        self._lock_owner = None

    # --- plumbing ----------------------------------------------------------------
    _threads = threading.Lock()  # the connector serves its spaces from threads; one of them in the store at a time

    @contextlib.contextmanager
    def _locked(self):
        with Store._threads, open(self.lockfile, 'a+') as handle:
            if fcntl:
                fcntl.flock(handle, fcntl.LOCK_EX)
            else:
                deadline = time.monotonic() + 10
                while True:
                    handle.seek(0)
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as error:
                        if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise StoreError('could not acquire the inbox file lock') from error
                        if time.monotonic() >= deadline:
                            raise StoreError('inbox file lock is busy; try again') from error
                        time.sleep(0.05)
            try:
                self._lock_owner = threading.get_ident()
                yield
            finally:
                self._lock_owner = None
                if fcntl:
                    fcntl.flock(handle, fcntl.LOCK_UN)
                else:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

    _STATE_BACKUP = 'state.json.lkg'
    _STATE_CHECKPOINT = 'state.json.checkpoint'
    _STATE_SEAL = 'agentconnect-state-v1'  # stored in every inbox, so it stays
    _MAX_EPOCH = (1 << 53) - 1  # The epoch crosses JavaScript tool boundaries as an integer.

    @staticmethod
    def _regular_bytes(path, private=False):
        try:
            st = path.lstat()
        except FileNotFoundError:
            return None
        if (not stat.S_ISREG(st.st_mode) or
                getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
            raise StoreError('%s is not a regular Store file; deliveries disabled' % path.name)
        if private and (st.st_nlink != 1 or (os.name != 'nt' and (st.st_uid != os.geteuid() or st.st_mode & 0o077))):
            raise StoreError('%s does not have private Store ownership; deliveries disabled' % path.name)
        try:
            return path.read_bytes()
        except OSError as exc:
            raise StoreError('%s could not be read; deliveries disabled' % path.name) from exc

    @staticmethod
    def _json_bytes(data, canonical=False):
        if canonical:
            return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
        return json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False).encode('utf-8')

    @staticmethod
    def _sync_directory(path):
        if os.name == 'nt':  # Python cannot open a Windows directory for fsync.
            return
        try:
            descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EBADF):
                raise

    @staticmethod
    def _replace_file(src, dest):
        # Windows readers can briefly deny delete sharing. Only retry that
        # contention, never other write errors. Replacing a file that a reader
        # has open fails with 5 (access denied), not 32: health_watch reads
        # inbox.json without the lock (2026-12-21). A genuine denial also gives
        # 5; it still raises, after the last attempt.
        attempts = 5 if os.name == 'nt' else 1
        for attempt in range(attempts):
            try:
                os.replace(src, dest)
                return
            except OSError as exc:
                if attempt + 1 == attempts or getattr(exc, 'winerror', None) not in (5, 32, 33):
                    raise
                time.sleep(0.075)

    @staticmethod
    def _atomic_bytes(path, data):
        # The same filesystem is required for replacement. Never write to the
        # primary or reuse a predictable temporary file, including on Windows.
        fd, temp = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as handle:
                if os.name == 'nt':
                    _protect_windows_temp(temp)
                else:
                    os.fchmod(handle.fileno(), 0o600)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            Store._replace_file(temp, path)
            Store._sync_directory(path.parent)
        finally:
            # Only clean up the exact temporary path we created.
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temp)

    def _read(self, path, default, kind):
        raw = self._regular_bytes(path)
        if raw is None:
            return default
        try:
            data = json.loads(raw.decode('utf-8'))
        except (ValueError, RecursionError) as exc:
            raise StoreError('%s is unreadable; deliveries disabled' % path.name) from exc
        if not isinstance(data, kind):
            raise StoreError('%s has the wrong shape; deliveries disabled' % path.name)
        return data

    def _write(self, path, data):
        self._atomic_bytes(path, self._json_bytes(data))

    @classmethod
    def _validate_state(cls, state):
        if not isinstance(state, dict):
            raise ValueError('not a state object')
        for key in ('sessions', 'auto', 'autoEpoch', 'autoNote', 'spaceDesks', 'routingTeams', 'relaySpaceAliases'):
            if key in state and not isinstance(state[key], dict):
                raise ValueError('wrong state field type')
        spaces = state.get('spaces', [])
        if not isinstance(spaces, list) or not all(isinstance(s, str) and s for s in spaces):
            raise ValueError('wrong spaces field type')
        for session in state.get('sessions', {}).values():
            if not isinstance(session, dict) or not isinstance(session.get('name'), str) or not session['name']:
                raise ValueError('wrong session field type')
            if 'sharedIn' in session and (not isinstance(session['sharedIn'], list) or
                                          not all(isinstance(s, str) for s in session['sharedIn'])):
                raise ValueError('wrong sharing field type')
            if 'repliesIn' in session and not isinstance(session['repliesIn'], dict):
                raise ValueError('wrong reply visibility field type')
        if not all(isinstance(desk, dict) for desk in state.get('spaceDesks', {}).values()):
            raise ValueError('wrong front desk field type')
        if not all(isinstance(auto, dict) for auto in state.get('auto', {}).values()):
            raise ValueError('wrong Auto field type')
        if not all(type(epoch) is int and 0 <= epoch <= cls._MAX_EPOCH for epoch in state.get('autoEpoch', {}).values()):
            raise ValueError('wrong Auto epoch type')
        return state

    @classmethod
    def _primary_state(cls, root):
        raw = cls._regular_bytes(root / 'state.json')
        if raw is None:
            return None
        try:
            return cls._validate_state(json.loads(raw.decode('utf-8')))
        except (ValueError, RecursionError):
            raise _CorruptState(raw) from None

    @classmethod
    def _state_digest(cls, root, state):
        # A checksum detects accidental damage and ties this copy to its inbox.
        # Like the primary Store, it does not authenticate against its owner.
        identity = os.fsencode(os.path.normcase(os.path.realpath(root)))
        return hashlib.sha256(cls._STATE_SEAL.encode('ascii') + b'\0' + identity + b'\0' +
                              cls._json_bytes(state, canonical=True)).hexdigest()

    @classmethod
    def _managed_state(cls, root):
        try:
            checkpoint = cls._regular_bytes(root / cls._STATE_CHECKPOINT, private=True)
            raw = cls._regular_bytes(root / cls._STATE_BACKUP, private=True)
            if checkpoint is None or raw is None:
                return None
            sealed = json.loads(raw.decode('utf-8'))
            if (not isinstance(sealed, dict) or set(sealed) != {'format', 'digest', 'state'} or
                    sealed.get('format') != cls._STATE_SEAL):
                return None
            state = cls._validate_state(sealed['state'])
            digest = cls._state_digest(root, state)
            if checkpoint == digest.encode('ascii') + b'\n' and sealed['digest'] == digest:
                return state
        except (OSError, StoreError, ValueError, RecursionError, OverflowError):
            pass
        return None

    @classmethod
    def _state_was_initialized(cls, root):
        return any((root / name).exists() or (root / name).is_symlink()
                   for name in (cls._STATE_BACKUP, cls._STATE_CHECKPOINT, 'state.bak'))

    @classmethod
    def inspect_state(cls, root):
        """Read-only health probe; never initializes, takes a lock, or restores State."""
        root = Path(root)
        try:
            state = cls._primary_state(root)
        except _CorruptState:
            return {'status': 'recoverable' if cls._managed_state(root) is not None else 'unavailable'}
        except (StoreError, OSError):
            return {'status': 'unavailable'}
        if state is None:
            if cls._managed_state(root) is not None:
                return {'status': 'recoverable'}
            return {'status': 'unavailable' if cls._state_was_initialized(root) else 'uninitialized'}
        result = {'status': 'ok'}
        recovery = state.get('stateRecovery')
        recovered = recovery.get('at') if isinstance(recovery, dict) else None
        if type(recovered) is int and recovered > 0:
            result['recoveredAt'] = recovered
        return result

    def _recover_state(self, damaged, msgs):
        if self._lock_owner != threading.get_ident():
            raise StoreError('state.json recovery requires the Store lock; deliveries disabled')
        state = self._managed_state(self.root)
        if state is None:
            raise StoreError('state.json is unreadable or missing and no verified current checkpoint is available; deliveries disabled')
        # Never reinstate consent or reuse a known epoch. Inbox transaction and
        # replay records remain in the primary inbox, which is read, not restored.
        epochs = state.setdefault('autoEpoch', {})
        for key in set(state['sessions'] if 'sessions' in state else ()) | set(state.get('auto', {})):
            epochs.setdefault(key, 0)
        for key, auto in state.get('auto', {}).items():
            epoch = auto.get('epoch')
            if type(epoch) is int and epoch >= 0:
                epochs[key] = max(epochs[key], epoch)
        for msg in msgs:
            attempt = msg.get('attempt') if isinstance(msg, dict) else None
            if isinstance(attempt, dict) and isinstance(attempt.get('threadId'), str) and attempt.get('mode') == 'auto':
                key, epoch = attempt['threadId'], attempt.get('epoch')
                if type(epoch) is int and epoch >= 0:
                    epochs[key] = max(epochs.get(key, 0), epoch)
        if any(epoch >= self._MAX_EPOCH for epoch in epochs.values()):
            raise StoreError('cannot fence recovered Auto epochs; deliveries disabled')
        for key in epochs:
            epochs[key] += 1
        state['auto'] = {}
        state['autoNote'] = dict.fromkeys(epochs, 'Auto was turned off after state recovery. Enable it again if needed.')
        state['stateRecovery'] = {'at': int(time.time())}
        try:
            if damaged is not None:
                self._atomic_bytes(self.root / ('state.json.corrupt-' + uuid.uuid4().hex), damaged)
            self._save_state(state)
        except (OSError, StoreError):
            raise StoreError('could not preserve or restore state.json; deliveries disabled') from None
        return state

    def _load(self, *, changes=None):
        msgs = self._read(self.inbox, [], list)
        try:
            state = self._primary_state(self.root)
        except _CorruptState as exc:
            state = self._recover_state(exc.raw, msgs)
        if state is None:
            if (self._state_was_initialized(self.root) or
                    any(isinstance(m, dict) and (m.get('to') or m.get('attempt')) for m in msgs)):
                state = self._recover_state(None, msgs)
            else:
                state = {}
        state.setdefault('sessions', {})
        state.setdefault('auto', {})
        for thread_id in [t for t, a in state['auto'].items() if a.get('state') != 'active']:
            # An Auto paused under the old rule is off now. It is not switched back on by itself: messages that
            # waited meanwhile (possibly old tests) must not go in without someone choosing Auto again.
            del state['auto'][thread_id]
            state.setdefault('autoNote', {})[thread_id] = OLD_PAUSE_NOTE
            if changes is not None:
                changes.add('legacy-auto')
        return msgs, state

    def _save_state(self, state):
        self._validate_state(state)
        digest = self._state_digest(self.root, state)
        primary = self._json_bytes(state)
        sealed = self._json_bytes({'format': self._STATE_SEAL, 'digest': digest, 'state': state})
        # A durable write-ahead checksum prevents the older checkpoint from
        # reviving reachability/Team grants if updating the new sealed copy is
        # interrupted. A good primary remains usable if the checkpoint lags.
        self._atomic_bytes(self.root / self._STATE_CHECKPOINT, digest.encode('ascii') + b'\n')
        self._atomic_bytes(self.state, primary)
        self._atomic_bytes(self.root / self._STATE_BACKUP, sealed)

    @staticmethod
    def _reservation_expiry(msg):
        attempt = msg.get('attempt') or {}
        expires = attempt.get('expiresAt')
        if not isinstance(expires, (int, float)):
            at = attempt.get('at')
            expires = at + SUBMITTING_TTL if isinstance(at, (int, float)) else None
        return expires

    def _recover_submitting(self, msgs, now):
        """Close timed-out attempts under the store lock; never make one sendable again."""
        changed = False
        for msg in msgs:
            if msg.get('status') != 'submitting':
                continue
            expires = self._reservation_expiry(msg)
            if expires is not None and now >= expires:
                msg.update(status='unknown', updatedAt=now, outcomeReason='reservation-expired')
                changed = True
        if changed:
            self._write(self.inbox, msgs)

    @staticmethod
    def _max_seq(msgs):
        return max([m.get('seq', 0) for m in msgs] + [0])

    @staticmethod
    def _session_name(state, thread_id):
        s = state['sessions'].get(thread_id)
        return s['name'] if s else None

    @staticmethod
    def _host(state, thread_id):
        s = state['sessions'].get(thread_id) or {}
        return s.get('host') or 'codex'

    @staticmethod
    def _link(state, thread_id):
        """Where a click should go to open this session in its own app."""
        s = state['sessions'].get(thread_id) or {}
        if s.get('link'):
            return s['link']
        if (s.get('host') or 'codex') == 'codex':
            return 'codex://threads/%s' % thread_id
        if s.get('host') == 'perplexity':
            return 'https://www.perplexity.ai/computer/tasks/%s' % thread_id
        return None

    @staticmethod
    def _spaces(state):
        return list(state.get('spaces') or [])

    def _space(self, state, space):
        """None means the first space (or none, on a machine that joined none). Unknown names are refused."""
        spaces = self._spaces(state)
        if space is None:
            return spaces[0] if spaces else None
        if space not in spaces:
            raise Refused('no space called %r on this machine (spaces: %s)' % (space, ', '.join(spaces) or 'none'))
        return space

    def _shared_in(self, state, s, space):
        if 'sharedIn' in s:
            return space in s['sharedIn']
        spaces = self._spaces(state)
        if spaces and space != spaces[0]:
            return False  # the one-relay flag covers the first space only
        shared = s.get('shared')
        if shared is None:
            shared = not AUTO_NAME_RE.match(s.get('name') or '')
        return bool(shared)

    def _replies_until(self, state, s, space):
        spaces = self._spaces(state)
        if 'repliesIn' in s and space is not None:
            return s['repliesIn'].get(space) or 0
        if space is None or (spaces and space == spaces[0]):
            return s.get('repliesUntil') or 0
        return 0

    def _desk_of(self, state, space):
        """(thread id or None, 'space' | 'none' | 'default'): who takes messages for this space's @machine."""
        own = (state.get('spaceDesks') or {}).get(space) if space is not None else None
        if own is not None:
            t = own.get('threadId')
            return (t, 'space') if t else (None, 'none')
        return state.get('frontDesk'), 'default'

    def _visibility(self, state, thread_id, now, space=None):
        """'front', 'shared', 'reply' or 'local' in one space (None: the first). See AUTO_NAME_RE and the spaces note."""
        s = state['sessions'].get(thread_id) or {}
        if self._desk_of(state, space)[0] == thread_id:
            return 'front'
        if self._shared_in(state, s, space):
            return 'shared'
        if self._replies_until(state, s, space) > now:
            return 'reply'
        return 'local'

    @staticmethod
    def _presence_timestamp(value):
        return value if type(value) in (int, float) and 0 <= value < 10**12 else None

    @staticmethod
    def _reach_seen(session):
        """Freshness for maintaining a routing address, not evidence of consumer activity."""
        values = (session.get('lastSeen'), session.get('connectorSeenAt') if session.get('owned') else None)
        return max((Store._presence_timestamp(v) or 0 for v in values), default=0)

    def _front_desk(self, state, now, space=None):
        """The front desk's thread id for a space (None: the default desk), or None if there is none or it has not been
        seen for PUBLISH_FRESH."""
        t = self._desk_of(state, space)[0]
        s = state['sessions'].get(t) if t else None
        if s and now - self._reach_seen(s) < PUBLISH_FRESH:
            return t
        return None

    def _profile(self, state, thread_id, now):
        s = state['sessions'].get(thread_id) or {}
        spaces = self._spaces(state)
        first = spaces[0] if spaces else None
        out = {'summary': s.get('summary') or '', 'summaryUpdatedAt': s.get('summaryUpdatedAt'),
               'visibility': self._visibility(state, thread_id, now, first),
               'sharedSet': 'shared' in s or 'sharedIn' in s, 'sharedBy': s.get('sharedBy'),
               'repliesUntil': self._replies_until(state, s, first) or None}
        if spaces:
            out['reach'] = {sp: self._visibility(state, thread_id, now, sp) for sp in spaces}
        return out

    def _freeze(self, state, s, first=None):
        """Write the session's per-space sharing out (from the one-relay keys and the name rule), so a change of the
        first space or of its name does not change who can reach it."""
        spaces = self._spaces(state)
        first = first or (spaces[0] if spaces else None)
        if first is None:
            if 'shared' not in s:
                s['shared'] = not AUTO_NAME_RE.match(s.get('name') or '')
            return
        if 'sharedIn' not in s:
            legacy = s.get('shared')
            if legacy is None:
                legacy = not AUTO_NAME_RE.match(s.get('name') or '')
            s['sharedIn'] = [first] if legacy else []
        if 'repliesIn' not in s:
            s['repliesIn'] = {first: s['repliesUntil']} if s.get('repliesUntil') else {}
        self._legacy(state, s)

    def _share(self, state, s, space):
        """Share the session in `space` too (None: this machine has no space yet)."""
        self._freeze(state, s)
        if space is None:
            s['shared'] = True
            return
        if space not in s['sharedIn']:
            s['sharedIn'].append(space)
        self._legacy(state, s)

    def _legacy(self, state, s):
        """Keep the one-relay keys in step with the first space (for older code reading this state)."""
        spaces = self._spaces(state)
        if not spaces:
            return
        if 'sharedIn' in s:
            s['shared'] = spaces[0] in s['sharedIn']
        if 'repliesIn' in s:
            if s['repliesIn'].get(spaces[0]):
                s['repliesUntil'] = s['repliesIn'][spaces[0]]
            else:
                s.pop('repliesUntil', None)

    def set_spaces(self, names):
        """Sync the known Spaces, without discarding permissions during a config rename."""
        names = [str(n) for n in names]
        with self._locked():
            _, state = self._load()
            if state.get('spaceSync'):
                # Any caller (including older host bridges) may have fetched its
                # list before the rename acquired the lock. Refresh under the
                # Store lock instead of trusting that stale list.
                from relay_client import config_path, load_spaces
                if state['spaceSync'] != str(config_path().expanduser().resolve()):
                    return self._spaces(state)
                configs = load_spaces(migrate=False)
                names = [c['space'] for c in configs]
                completed = self._recover_space_rename(state, configs)
            else:
                completed = False
            changed = self._set_spaces(state, names)
            if changed or completed:
                self._save_state(state)
            return names

    def _set_spaces(self, state, names):
        old = self._spaces(state)
        if old == names:
            return False
        first = old[0] if old else (names[0] if names else None)
        for sess in state['sessions'].values():
            self._freeze(state, sess, first)
        state['spaces'] = names
        gone = set(old) - set(names)
        for sess in state['sessions'].values():
            if not names:
                # Leaving a relay must never implicitly authorize a different
                # relay later. An explicit local preference can be set again.
                sess.pop('sharedIn', None)
                sess.pop('repliesIn', None)
                sess.pop('repliesUntil', None)
                sess['shared'] = False
                continue
            if 'sharedIn' in sess:
                sess['sharedIn'] = [x for x in sess['sharedIn'] if x not in gone]
            if 'repliesIn' in sess:
                sess['repliesIn'] = {k: v for k, v in sess['repliesIn'].items() if k not in gone}
            self._legacy(state, sess)
        desks = state.get('spaceDesks') or {}
        for g in gone:
            desks.pop(g, None)
        if desks:
            state['spaceDesks'] = desks
        else:
            state.pop('spaceDesks', None)
        if not names:
            state.pop('spaces', None)
        return True

    def spaces(self):
        with self._locked():
            return self._spaces(self._load()[1])

    def rename_configured_space(self, old, new):
        """Move configuration and permissions together, recoverably, across two files."""
        from relay_client import SPACE_RE, config_path, load_spaces, rename_space
        with self._locked():
            _, state = self._load()
            registry = str(config_path().expanduser().resolve())
            if state.get('spaceSync') not in (None, registry):
                raise Refused('this inbox is bound to a different relay configuration')
            configs = load_spaces(migrate=False)
            names = [c['space'] for c in configs]
            if self._recover_space_rename(state, configs) or self._spaces(state) != names:
                self._set_spaces(state, names)
                self._save_state(state)
            cfg = next((c for c in configs if c['space'] == old), None)
            if cfg is None:
                raise Refused('no space called %r here' % old)
            if not SPACE_RE.fullmatch(new) or new in names:
                raise Refused('%r is not a free space name (1-32 lowercase letters, digits or dashes)' % new)
            state['spaceSync'] = registry
            state['spaceRename'] = {'old': old, 'new': new, 'relayKey': relay_identity(cfg['url']), 'device': cfg['device']}
            self._save_state(state)  # write intent before publishing the config change
            rename_space(old, new)
            configs = load_spaces(migrate=False)
            self._recover_space_rename(state, configs)
            self._set_spaces(state, [c['space'] for c in configs])
            self._save_state(state)

    def _recover_space_rename(self, state, configs):
        intent = state.pop('spaceRename', None)
        if not intent:
            return False
        old, new = intent['old'], intent['new']
        names = {c['space']: c for c in configs}
        cfg = names.get(new)
        if old not in names and cfg and cfg['device'] == intent['device'] and relay_identity(cfg['url']) == intent['relayKey']:
            self._rename_space_state(state, old, new)
            aliases = state.setdefault('relaySpaceAliases', {}).setdefault(intent['relayKey'], [])
            if old not in aliases:
                aliases.append(old)
        return True  # save the completed or rolled-back journal removal

    def rename_space(self, old, new):
        """Move the permissions associated with a local Space name."""
        with self._locked():
            _, state = self._load()
            if not self._rename_space_state(state, old, new):
                return False
            self._save_state(state)
            return True

    def _rename_space_state(self, state, old, new):
        spaces = self._spaces(state)
        if old not in spaces or new in spaces:
            return False
        for sess in state['sessions'].values():
            self._freeze(state, sess)
        state['spaces'] = [new if x == old else x for x in spaces]
        for sess in state['sessions'].values():
            if 'sharedIn' in sess:
                sess['sharedIn'] = [new if x == old else x for x in sess['sharedIn']]
            if old in (sess.get('repliesIn') or {}):
                sess['repliesIn'][new] = sess['repliesIn'].pop(old)
            self._legacy(state, sess)
        desks = state.get('spaceDesks') or {}
        if old in desks:
            desks[new] = desks.pop(old)
        for e in state.get('frontDeskLog') or []:
            if e.get('space') == old:
                e['space'] = new
        return True

    def _desk_view(self, state, now, space=None):
        """The front desk as panels and agents see it: who holds it, since when, set by whom, and recent changes.
        For a space: `source` says whether it has its own ('space'), none ('none') or uses the default ('default')."""
        _, source = self._desk_of(state, space)
        front = self._front_desk(state, now, space)
        held = state.get('frontDeskBy') or {}
        if source != 'default':
            held = state['spaceDesks'][space]
        log = [dict(e, fromName=self._session_name(state, e.get('from')) if e.get('from') else None,
                    toName=self._session_name(state, e.get('to')) if e.get('to') else None)
               for e in (state.get('frontDeskLog') or [])[-5:]]
        s = state['sessions'].get(front) if front else None
        return {'name': s['name'] if s else None, 'threadId': front, 'since': held.get('at') if front else None,
                'by': held.get('by') if front else None,
                'seen': s.get('lastSeen') if s else None, 'log': [e for e in log if e.get('space') == (
                    space if source != 'default' else None)], 'source': source if space is not None else 'default'}

    def _desks(self, state, now):
        return {sp: self._desk_view(state, now, sp) for sp in self._spaces(state)}

    def _set_desk(self, state, thread_id, by, now):
        """Change the holder (under the lock). Returns the previous holder's thread id, if it changed."""
        previous = state.get('frontDesk')
        if previous == thread_id:
            return None
        state['frontDesk'] = thread_id
        state['frontDeskBy'] = {'by': by, 'at': now}
        log = state.setdefault('frontDeskLog', [])
        log.append({'at': now, 'from': previous, 'to': thread_id, 'by': by})
        del log[:-DESK_LOG]
        if thread_id is not None:
            state.pop('frontDeskCleared', None)
            state.pop('frontDeskReleasedBy', None)
        return previous if previous in state['sessions'] else None

    def _set_space_desk(self, state, space, thread_id, by, now, own=True):
        """A space's own front desk (thread_id None with own: none in this space); own False: back to the default.
        Returns the previous holder of this space's desk if it changed (and still exists)."""
        previous = self._desk_of(state, space)[0]
        desks = state.setdefault('spaceDesks', {})
        if own:
            desks[space] = {'threadId': thread_id, 'by': by, 'at': now}
        else:
            desks.pop(space, None)
        if not desks:
            state.pop('spaceDesks', None)
        now_holder = self._desk_of(state, space)[0]
        if now_holder != previous:
            log = state.setdefault('frontDeskLog', [])
            log.append({'at': now, 'from': previous, 'to': now_holder, 'by': by, 'space': space})
            del log[:-DESK_LOG]
        return previous if previous != now_holder and previous in state['sessions'] else None

    def _auto_desk(self, state, thread_id, name, now):
        """Under the lock, at a panel's poll: take the free front desk for this session (see BY)."""
        if (self._front_desk(state, now) is None and not state.get('frontDeskCleared') and NAME_RE.match(name)
                and state.get('frontDeskReleasedBy') != thread_id):
            self._set_desk(state, thread_id, 'auto', now)
            return True
        return False

    def _tell_previous(self, previous, new_name, by, now, space=None):
        """A message for the session that lost the front desk (outside the lock)."""
        if not previous:
            return
        who = {'person': 'the person, from a panel', 'agent': 'its agent', 'cli': 'a command (connector.py)',
               'auto': 'Agent Msg Inbox (the desk was free)'}[by]
        text = ('This session is no longer the front desk of this machine%s: %s. Changed by %s. Messages for the machine '
                'itself (@machine) and relay notices%s now go %s.' % (
                    ' in the space %s' % space if space else '',
                    '%s took it' % new_name if new_name else 'there is none now', who,
                    ' from that space' if space else '',
                    'to %s' % new_name if new_name else 'to every session'))
        try:
            self.add('agent-inbox', text, to=previous, now=now)
        except (Refused, StoreError):
            pass

    @staticmethod
    def _heartbeat_due(previous, now):
        return (Store._presence_timestamp(previous) is None
                or abs(now - previous) >= HEARTBEAT_WRITE_INTERVAL)

    def _register(self, state, thread_id, now, host=None, link=None, *, heartbeat_only=False):
        s = state['sessions'].get(thread_id)
        changed = s is None or bool(s and ((host and host != s.get('host')) or (link and link != s.get('link'))))
        if s is None:
            taken = {v['name'] for v in state['sessions'].values()}
            base = (host or 'codex') + '-' + thread_id.replace('-', '')[-6:].lower()
            name, n = base, 2
            while name in taken:
                name, n = '%s-%d' % (base, n), n + 1
            s = state['sessions'][thread_id] = {'name': name, 'registeredAt': now}
        if host:
            s['host'] = host
        if link:
            s['link'] = link
        if not heartbeat_only or changed or self._heartbeat_due(s.get('lastSeen'), now):
            s['lastSeen'] = now
        return s

    def _auto_view(self, state, thread_id, now=None):
        auto = state['auto'].get(thread_id)
        if not auto:
            return {'state': 'off', 'epoch': state.get('autoEpoch', {}).get(thread_id, 0), 'pausedReason': state.get('autoNote', {}).get(thread_id), 'consumerActive': False}
        now = time.time() if now is None else now
        live = self._auto_live(state, thread_id, now)
        session = state['sessions'].get(thread_id) or {}
        codex = session.get('host') == 'codex'
        awaiting_desktop = session.get('spawnRunner') == 'claude-desktop' and not session.get('claudeDesktopReady')
        only = {'only': [(state['sessions'].get(t) or {}).get('name') or t for t in auto['only']]} if isinstance(auto.get('only'), list) else {}
        if awaiting_desktop:
            return {**only, 'state': 'active', 'epoch': auto['epoch'], 'enabledAt': auto['enabledAt'], 'cutoff': 0,
                    'consumerActive': False, 'pausedReason': 'Waiting for Claude Desktop to start its first turn after import.'}
        return {**only, 'state': 'active', 'epoch': auto['epoch'], 'enabledAt': auto['enabledAt'], 'cutoff': 0,
                'consumerActive': live, 'pausedReason': 'Auto is on, but its delivery panel is offline. Open this conversation’s Inbox to resume.' if codex and not live else None}

    def _stage_attachments(self, files, msg_id):
        """Copy the files into a staging folder (outside the lock). Returns (folder, records) or (None, [])."""
        if not files:
            return None, []
        if len(files) > ATTACH_MAX_FILES:
            raise Refused('at most %d files per message' % ATTACH_MAX_FILES)
        folder = self.root / 'attachments'
        folder.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix='.staging-' + msg_id + '-', dir=str(folder)))
        records, used, total = [], set(), 0
        try:
            for src in files:
                path = Path(src).expanduser()
                if not path.is_file():
                    raise Refused('not a readable file: %s' % src)
                data = path.read_bytes()
                if len(data) > ATTACH_MAX_BYTES:
                    raise Refused('%s is larger than %d MiB' % (path.name, ATTACH_MAX_BYTES // (1024 * 1024)))
                total += len(data)
                if total > ATTACH_MAX_TOTAL:
                    raise Refused('attachments add up to more than %d MiB' % (ATTACH_MAX_TOTAL // (1024 * 1024)))
                if b'\0' in data[:8192]:
                    raise Refused('%s looks like a binary file; only text files can be attached for now' % path.name)
                base = UNSAFE_NAME.sub('_', path.name).lstrip('.') or 'file'
                name, n = base, 2
                while name.casefold() in used:
                    name, n = '%d-%s' % (n, base), n + 1
                used.add(name.casefold())
                dest = staging / name
                dest.write_bytes(data)
                os.chmod(dest, 0o444)
                records.append({'name': name, 'source': str(path.resolve()), 'size': len(data),
                                'sha256': hashlib.sha256(data).hexdigest()})
        except BaseException:
            _rmtree(staging)
            raise
        return staging, records

    @staticmethod
    def _check_attachments(msg):
        for a in msg.get('attachments') or []:
            try:
                digest = hashlib.sha256(Path(a['path']).read_bytes()).hexdigest()
            except OSError:
                raise Refused('attached file %s is missing; not delivered' % a['name'])
            if digest != a['sha256']:
                raise Refused('attached file %s changed after it was sent; not delivered' % a['name'])

    def _resolve(self, state, to):
        if to in state['sessions']:
            return to
        for thread_id, s in state['sessions'].items():
            if s['name'] == to:
                return thread_id
        return None

    def _answer_line(self, state, msg, mode):
        """A session that another one started (spawn.py) is told with each of its messages how to answer."""
        s = state['sessions'].get(msg.get('to')) or {}
        by = self.spawn_requester(state, msg)
        if not by:
            return ''
        if (s.get('spawnReply') == 'codex-final' and mode == 'headless') or s.get('spawnRunner') in ('claude-cli', 'claude-desktop'):
            return '\n\nYour final response in this conversation is returned to the sender by Agent Msg Inbox. Do not run a reply command.'
        return ('\n\nTo answer, run this once, with your answer in place of the dots (a long one: write it to a file and add '
                '--file <path>):\n%s --to %s %s "..."' % (answer_command(), state['sessions'][by]['name'], s['name']))

    # --- senders -----------------------------------------------------------------
    @staticmethod
    def _auto_live(state, thread_id, now):
        auto = state['auto'].get(thread_id)
        if not auto or auto.get('state') != 'active':
            return False
        if 'nativeLease' not in auto and not (state['sessions'].get(thread_id) or {}).get('pullMailbox'):
            if (state['sessions'].get(thread_id) or {}).get('host') == 'codex':
                heartbeat = auto.get('consumerHeartbeat')
                return type(heartbeat) in (int, float) and 0 <= now - heartbeat < CODEX_CONSUMER_TTL
            return True  # Other legacy adapters retain their existing consent contract.
        heartbeat = auto.get('nativeHeartbeat')
        lease = auto.get('nativeLease')
        return (isinstance(lease, str) and re.fullmatch('[0-9a-f]{32}', lease) is not None
                and type(auto.get('epoch')) is int and auto['epoch'] == state.get('autoEpoch', {}).get(thread_id)
                and type(heartbeat) in (int, float) and 0 <= now - heartbeat < PULL_AUTO_TTL)

    def snapshot_auto(self, thread_id, now=None):
        """True if Auto is live for notifications; does not renew or revoke a lease."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            return self._auto_live(state, thread_id, now)

    def sessions(self):
        with self._locked():
            _, state = self._load()
            now = time.time()
            return [dict({'name': s['name'], 'threadId': t, 'lastSeen': s.get('lastSeen'), 'host': self._host(state, t),
                          'link': self._link(state, t)}, **self._profile(state, t, now))
                    for t, s in state['sessions'].items()]

    # --- who other machines can reach ----------------------------------------------
    def set_profile(self, thread_id, summary=None, shared=None, now=None, by='person', space=None):
        """Set a session's summary (what it works on, one line) and/or whether other machines can reach it.
        `shared` None leaves it; True or False sets it in `space` (None: the first space), replacing the default that
        comes from the name. A session made local only in a space stops being that space's front desk."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            if thread_id not in state['sessions']:
                raise Refused('unknown session')
            s = state['sessions'][thread_id]
            sp = self._space(state, space)
            if summary is not None:
                text = ' '.join(str(summary).split())
                if any(ord(c) < 32 for c in text):
                    raise Refused('the summary may not contain control characters')
                if len(text) > SUMMARY_MAX:
                    raise Refused('the summary is at most %d characters (this one has %d)' % (SUMMARY_MAX, len(text)))
                s['summary'] = text
                s['summaryUpdatedAt'] = now
            if shared is not None:
                who = by if by in BY else 'person'
                s['sharedBy'] = who
                s['sharedAt'] = now
                if sp is None:
                    # Old builds left an empty sharedIn/repliesIn after leaving
                    # the last Space. A new local choice must not be shadowed.
                    s.pop('sharedIn', None)
                    s.pop('repliesIn', None)
                    s['shared'] = bool(shared)
                    if not shared:
                        s.pop('repliesUntil', None)
                else:
                    self._freeze(state, s)
                    s['sharedIn'] = [x for x in s['sharedIn'] if x != sp] + ([sp] if shared else [])
                    if not shared:
                        s['repliesIn'].pop(sp, None)
                    self._legacy(state, s)
                if not shared and self._desk_of(state, sp)[0] == thread_id:
                    source = self._desk_of(state, sp)[1]
                    if source == 'space' or len(self._spaces(state)) > 1:
                        self._set_space_desk(state, sp, None, who, now)  # no front desk in that space
                    else:
                        self._set_desk(state, None, who, now)
                        state['frontDeskReleasedBy'] = thread_id  # local only now: it does not take the desk back
            self._save_state(state)
            return dict({'threadId': thread_id, 'name': s['name']}, **self._profile(state, thread_id, now))

    def set_front_desk(self, thread_id, now=None, by='person', space=None, default=False):
        """A person picks the front desk (None: no front desk). Replaces whoever holds it; that session is told.
        With `space`: that space's own front desk; `default` True: that space goes back to the machine's default."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            if thread_id is not None and thread_id not in state['sessions']:
                raise Refused('unknown session')
            who = by if by in BY else 'person'
            if space is not None:
                sp = self._space(state, space)
                previous = self._set_space_desk(state, sp, thread_id, who, now, own=not default)
                holder = self._desk_of(state, sp)[0]
            else:
                previous = self._set_desk(state, thread_id, who, now)
                if thread_id is None:
                    state['frontDeskCleared'] = True  # chosen: no session takes it by itself
                holder = thread_id
            self._save_state(state)
            name = self._session_name(state, holder) if holder else None
        self._tell_previous(previous, name, by, now, space)
        return {'frontDesk': name, 'previous': previous}

    def configure_onboarding_session(self, thread_id, space, *, check_only=False, install_config=None, expected_config=None, now=None):
        """Bind an approved invitation to exactly the supplied host session and Space.

        Only a trusted host adapter supplies the thread ID. Prepare narrow local
        visibility before making a new relay credential visible to the connector.
        No networking is performed while holding this lock.
        """
        from relay_client import SPACE_RE, _space_write_lock, config_path, load_spaces, save_space
        now = time.time() if now is None else now
        if not isinstance(space, str) or not SPACE_RE.fullmatch(space):
            raise Refused('invalid onboarding space')
        if not isinstance(thread_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{5,255}', thread_id):
            raise Refused('invalid trusted session ID')
        if install_config is not None and (check_only or install_config.get('space') != space):
            raise Refused('invalid onboarding configuration')
        with self._locked(), _space_write_lock():
            _, state = self._load()
            configs = load_spaces(migrate=False)
            current = next((c for c in configs if c['space'] == space), None)
            if expected_config is not None and (not current or any(current.get(k) != expected_config.get(k) for k in ('url', 'device', 'token', 'ca'))):
                raise Refused('local relay binding changed during onboarding')
            desk = (state.get('spaceDesks') or {}).get(space) or {}
            if desk.get('threadId') not in (None, thread_id):
                raise Refused('this Space already has a different dedicated front desk')
            existing = state['sessions'].get(thread_id)
            if existing is not None and (existing.get('host') != 'dsh' or existing.get('pullMailbox')):
                raise Refused('this session is already bound to another host')
            if check_only:
                return {'name': (existing or {}).get('name')}
            if install_config is not None:
                if current or any(c['url'].rstrip('/') == install_config['url'].rstrip('/') for c in configs):
                    raise Refused('local relay binding already exists; not replacing it')
                # For a brand-new Space, never inherit any old sharing/reply flags,
                # even if this machine was not previously joined to a relay.
                first = configs[0]['space'] if configs else None
                for other in state['sessions'].values():
                    if first is not None:
                        self._freeze(state, other, first)
                    other['sharedIn'] = [s for s in other.get('sharedIn', []) if s != space]
                    other.setdefault('repliesIn', {}).pop(space, None)
                names = [c['space'] for c in configs] + [space]
            else:
                if current is None:
                    raise Refused('onboarding requires a configured Space')
                names = [c['space'] for c in configs]
            self._set_spaces(state, names)
            s = self._register(state, thread_id, now, host='dsh')
            if existing is None:
                s['sharedIn'], s['repliesIn'] = [], {}
            if not NAME_RE.fullmatch(s['name']):
                raise Refused('the session does not have a valid routing name')
            self._freeze(state, s)
            if space not in s['sharedIn']:
                s['sharedIn'].append(space)
            self._legacy(state, s)
            if desk.get('threadId') != thread_id:
                self._set_space_desk(state, space, thread_id, 'person', now)
            # A connector may have read an earlier list before we acquired the lock.
            # After this point, set_spaces reconciles with the authoritative config.
            state['spaceSync'] = str(config_path().expanduser().resolve())
            self._save_state(state)
            if install_config is not None:
                save_space(install_config, if_absent=True, _already_locked=True)
            return {'name': s['name']}

    def claim_front_desk(self, thread_id, by='agent', take_over=False, now=None, space=None):
        """A session asks to be the front desk (of `space`, None: the machine's default). Granted when there is none,
        when it already is, or when the holder has been away for CLAIM_STALE; otherwise refused unless take_over (a
        person's explicit choice). A space that uses the machine's default desk counts as free for its own desk."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            s = state['sessions'].get(thread_id)
            if s is None:
                raise Refused('unknown session')
            sp = self._space(state, space) if space is not None else None
            holder, source = self._desk_of(state, sp)
            if sp is not None and source == 'default':
                holder = None  # a space that only borrows the default desk is free for its own: the default stays
            h = state['sessions'].get(holder) if holder else None
            if h is not None and holder != thread_id and not take_over:
                away = now - (h.get('lastSeen') or 0)
                if away < CLAIM_STALE:
                    raise Refused('the front desk%s is %s (%s); it can release it or pass it on, or a person can pick '
                                  'another in the Agent Msg Inbox panel' % (
                                      ' of %s' % sp if sp else '', h['name'],
                                      'online' if away < ONLINE_SECONDS else 'away for %s' % _span(away)))
            who = by if by in BY else 'agent'
            if sp is not None:
                previous = self._set_space_desk(state, sp, thread_id, who, now)
            else:
                previous = self._set_desk(state, thread_id, who, now)
            self._save_state(state)
            name = s['name']
        self._tell_previous(previous, name, by, now, sp)
        return {'frontDesk': name, 'previous': previous}

    def release_front_desk(self, thread_id, to=None, by='agent', now=None, space=None):
        """The holder gives the front desk up (of `space`, None: the machine's default), or passes it to the session
        called `to`. In a space, giving it up leaves that space to the default desk, or to none if that is this one."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            sp = self._space(state, space) if space is not None else None
            holder, source = self._desk_of(state, sp)
            if holder != thread_id:
                raise Refused('this session is not the front desk%s' % (' of %s' % sp if sp else ''))
            target = None
            if to:
                target = self._resolve(state, to)
                if target is None:
                    raise Refused('no session named %r' % to)
            who = by if by in BY else 'agent'
            if sp is None:
                self._set_desk(state, target, who, now)
                if target is None:
                    state['frontDeskReleasedBy'] = thread_id  # the next session to open its panel takes it, not this one
                holder = target
            else:
                if target is not None:
                    self._set_space_desk(state, sp, target, who, now)
                elif source == 'space' and state.get('frontDesk') != thread_id:
                    self._set_space_desk(state, sp, None, who, now, own=False)  # back to the machine's default
                else:
                    self._set_space_desk(state, sp, None, who, now)  # none in this space
                holder = self._desk_of(state, sp)[0]
            self._save_state(state)
            name = self._session_name(state, holder) if holder else None
        return {'frontDesk': name}

    def status(self, thread_id, now=None):
        """What an agent needs to set itself up: its name, who can reach it, its summary, and the front desk."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            s = state['sessions'].get(thread_id)
            if s is None:
                raise Refused('unknown session')
            return dict({'name': s['name'], 'host': self._host(state, thread_id)}, **self._profile(state, thread_id, now),
                        frontDesk=self._desk_view(state, now), desks=self._desks(state, now), spaces=self._spaces(state))

    def register_named(self, name, host=None, now=None, space=None, *, claim_default=True):
        """A session for an agent with no Agent Msg Inbox panel (on Windows, in a terminal): owned by this machine and
        kept fresh by its running connector (see touch_owned). Returns its thread id; registering again is harmless.
        A session that already has this name is taken over only if no panel uses it (one registered by hand before
        this command existed): a session with a link to its app, or seen by a panel in the last ONLINE_SECONDS, is
        refused. `host` (the app the agent runs in) defaults to the existing session's, else 'cli'."""
        now = time.time() if now is None else now
        name = (name or '').strip().lower()
        if not NAME_RE.match(name):
            raise Refused('names use 2-32 lowercase letters, digits or dashes')
        thread_id = 'cli-' + uuid.uuid5(uuid.NAMESPACE_URL, 'agentconnect:' + name).hex[:20]
        with self._locked():
            _, state = self._load()
            existing = next((t for t, s in state['sessions'].items() if s['name'] == name), None)
            if existing is not None:
                old = state['sessions'][existing]
                if not old.get('owned') and (self._link(state, existing) or now - (old.get('lastSeen') or 0) < ONLINE_SECONDS):
                    raise Refused('%s is a session with an Agent Msg Inbox panel (%s); pick another name'
                                  % (name, self._host(state, existing)))
                thread_id = existing
            new = thread_id not in state['sessions']
            s = self._register(state, thread_id, now, host=host or ('cli' if new else None))
            if new:  # before the name: a chosen name would share it in the first space too
                self._freeze(state, s)
            s['name'] = name
            if not s.get('owned'):  # registered on purpose to be reached (in `space`); later, share --off is kept
                self._share(state, s, self._space(state, space))
            s['owned'] = True
            if claim_default:
                self._auto_desk(state, thread_id, name, now)
            self._save_state(state)
            return thread_id

    def register_pull(self, name, host, thread_id, now=None):
        """Register one dedicated, local-only pull mailbox without adopting another session."""
        if (not isinstance(name, str) or not NAME_RE.fullmatch(name) or not isinstance(host, str)
                or not NAME_RE.fullmatch(host) or not isinstance(thread_id, str)
                or not re.fullmatch(r'pull-' + re.escape(host) + r'-[0-9a-f]{32}', thread_id)):
            raise Refused('invalid pull mailbox identity')
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            existing = state['sessions'].get(thread_id)
            if existing is not None and (not existing.get('pullMailbox') or existing.get('host') != host
                                         or existing.get('name') != name):
                raise Refused('pull mailbox identity does not match the existing mailbox')
            if any(t != thread_id and s.get('name') == name for t, s in state['sessions'].items()):
                raise Refused('mailbox name is already in use; no session was replaced')
            s = self._register(state, thread_id, now, host=host)
            if existing is None:
                s.update(name=name, owned=True, pullMailbox=True, shared=False, sharedIn=[], repliesIn={})
            self._save_state(state)
            return thread_id

    def pull_waiting(self, thread_id, host):
        """Read only the pending messages explicitly addressed to a dedicated pull mailbox."""
        with self._locked():
            msgs, state = self._load()
            session = state['sessions'].get(thread_id)
            if not session or not session.get('pullMailbox') or session.get('host') != host:
                raise Refused('the dedicated pull mailbox is not registered')
            return session['name'], [dict(m, displaySender=display_sender(m)) for m in msgs
                                     if m['status'] == 'pending' and m.get('to') == thread_id]

    def pull_view(self, thread_id, host, *, now=None):
        """Read one pull mailbox without writes; project overdue attempts as Unknown.

        Projection never requeues a reservation. The same expiry check also
        applies when a worker tries to finish it, so a late acknowledgement
        cannot turn a projected Unknown into a successful delivery.
        """
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            session = self._pull_session(state, thread_id, host)
            statuses = {'pending', 'submitting', 'submitted', 'unknown', 'dismissed'}
            rows = []
            for msg in msgs:
                if not isinstance(msg, dict) or msg.get('to') != thread_id or msg.get('status') not in statuses:
                    continue
                row = dict(msg, displaySender=display_sender(msg))
                if row['status'] == 'submitting':
                    expires = self._reservation_expiry(row)
                    if expires is not None and now >= expires:
                        row.update(status='unknown', updatedAt=expires, outcomeReason='reservation-expired')
                rows.append(row)
            return session['name'], rows

    @staticmethod
    def _pull_delivery_payload(message):
        """Build the exact bounded adapter handoff data, or refuse before any write."""
        if message.get('attachments'):
            raise Refused('native attachment delivery is unavailable; no reservation was created')
        if not isinstance(message.get('body'), str) or not isinstance(message.get('sender'), str):
            raise Refused('message body or sender is invalid')
        prompt = delivery_text(message)
        try:
            if len(prompt.encode('utf-8')) > 96 * 1024:
                raise Refused('native delivery text exceeds 96 KiB; no reservation was created')
            bound = {'id': message['id'], 'status': 'submitting', 'deliveryText': prompt}
            payload = {'message': bound}
            reply = {'content': [{'type': 'text', 'text': json.dumps(payload, ensure_ascii=False)}],
                     'structuredContent': payload}
            if len(json.dumps(reply, ensure_ascii=False).encode('utf-8')) > 128 * 1024:
                raise Refused('serialized native handoff exceeds 128 KiB; no reservation was created')
        except UnicodeEncodeError:
            raise Refused('native delivery text is not valid UTF-8') from None
        return bound

    @classmethod
    def pull_auto_eligible(cls, message):
        """Content eligibility only; the addressed mailbox and lease are checked at reservation."""
        message_id = message.get('id')
        if (message.get('status') != 'pending' or not message.get('to') or message.get('noAuto')
                or not isinstance(message_id, str) or not MSG_ID_RE.fullmatch(message_id)):
            return False
        try:
            cls._pull_delivery_payload(message)
        except Refused:
            return False
        return True

    @classmethod
    def _next_pull_auto_id(cls, messages, thread_id):
        next_id, next_seq = None, None
        for message in messages:
            if not isinstance(message, dict) or message.get('to') != thread_id:
                continue
            seq = message.get('seq') if type(message.get('seq')) is int else 0
            if (next_seq is None or seq < next_seq) and cls.pull_auto_eligible(message):
                next_id, next_seq = message['id'], seq
        return next_id

    def pull_next_auto_id(self, thread_id, host):
        """Read the oldest eligible ID across the entire addressed inbox; no reservation."""
        with self._locked():
            msgs, state = self._load()
            self._pull_session(state, thread_id, host)
            return self._next_pull_auto_id(msgs, thread_id)

    def _pull_session(self, state, thread_id, host):
        if (not isinstance(host, str) or not NAME_RE.fullmatch(host) or not isinstance(thread_id, str)
                or not re.fullmatch(r'pull-' + re.escape(host) + r'-[0-9a-f]{32}', thread_id)):
            raise Refused('invalid dedicated pull mailbox identity')
        session = state['sessions'].get(thread_id)
        if (not isinstance(session, dict) or session.get('pullMailbox') is not True
                or session.get('host') != host or not isinstance(session.get('name'), str)
                or not NAME_RE.fullmatch(session['name'])):
            raise Refused('the dedicated pull mailbox is not registered')
        return session

    @classmethod
    def _pull_native_auto_matches(cls, state, thread_id, epoch, lease, now):
        """A legacy heartbeat/snapshot must never keep a native target lease alive."""
        auto = state['auto'].get(thread_id) or {}
        return (type(epoch) is int and epoch >= 0 and auto.get('epoch') == epoch
                and isinstance(lease, str) and bool(lease) and auto.get('nativeLease') == lease
                and cls._auto_live(state, thread_id, now))

    def pull_auto(self, thread_id, host, operation, *, epoch=None, lease=None, now=None):
        """Explicit native-only Auto lease. Reads without its private token always show off.

        The adapter owns the actual SDK target. Its lease must be kept in native code,
        not a general snapshot or model tool. Expired leases cannot admit delivery.
        Only `resume`, after the native worker verifies its original SDK target, may
        renew the same still-active epoch/private lease after sleep. Revoked or
        replaced ownership can never resume, renew, disable, or reserve.
        """
        now = time.time() if now is None else now
        if operation not in ('enable', 'disable', 'heartbeat', 'state', 'resume'):
            raise Refused('unknown native Auto operation')
        with self._locked():
            _, state = self._load()
            self._pull_session(state, thread_id, host)
            auto = state['auto'].get(thread_id)
            current_epoch = state.get('autoEpoch', {}).get(thread_id, 0)
            matched = self._pull_native_auto_matches(state, thread_id, epoch, lease, now)
            if operation == 'state':
                return ({'state': 'active', 'epoch': auto['epoch'], 'lease': auto['nativeLease']}
                        if matched else {'state': 'off', 'epoch': current_epoch})
            if operation == 'enable':
                new_epoch = current_epoch + 1
                token = uuid.uuid4().hex
                state.setdefault('autoEpoch', {})[thread_id] = new_epoch
                state['auto'][thread_id] = {'state': 'active', 'enabledAt': now, 'heartbeat': now,
                    'cutoff': 0, 'epoch': new_epoch, 'nativeLease': token, 'nativeHeartbeat': now}
                state.setdefault('autoNote', {}).pop(thread_id, None)
                self._save_state(state)
                return {'state': 'active', 'epoch': new_epoch, 'lease': token}
            owned = (isinstance(auto, dict) and auto.get('state') == 'active'
                     and type(epoch) is int and epoch >= 0
                     and auto.get('epoch') == epoch == current_epoch
                     and isinstance(lease, str)
                     and re.fullmatch('[0-9a-f]{32}', lease) is not None
                     and auto.get('nativeLease') == lease
                     and type(auto.get('nativeHeartbeat')) in (int, float)
                     and 0 <= now - auto['nativeHeartbeat'])
            if operation == 'resume':
                # The trusted native worker must revalidate its unchanged SDK
                # session before this call. TTL is intentionally NOT relaxed for
                # heartbeat or delivery admission: only this explicit recovery
                # updates the two heartbeat clocks under the ownership lock.
                if not owned:
                    raise Refused('native Auto ownership revoked or changed; cannot resume')
                auto['nativeHeartbeat'] = now
                auto['heartbeat'] = now
                self._save_state(state)
                return {'state': 'active', 'epoch': auto['epoch'], 'lease': auto['nativeLease']}
            # Disabling the current owner is safe even after sleep: manual off
            # must revoke consent, not leave a resumable lease behind. A replaced
            # lease still cannot touch its successor.
            if not matched and not (operation == 'disable' and owned):
                raise Refused('native Auto lease expired or changed; no settings were changed')
            if operation == 'disable':
                next_epoch = current_epoch + 1
                state.setdefault('autoEpoch', {})[thread_id] = next_epoch
                state['auto'].pop(thread_id, None)
                state.setdefault('autoNote', {}).pop(thread_id, None)
                self._save_state(state)
                return {'state': 'off', 'epoch': next_epoch}
            auto['nativeHeartbeat'] = now
            auto['heartbeat'] = now
            self._save_state(state)
            return {'state': 'active', 'epoch': auto['epoch'], 'lease': auto['nativeLease']}

    def pull_reserve(self, thread_id, host, message_id, mode='manual', *, epoch=None, lease=None, now=None):
        """Atomically reserve one addressed pending item for a fixed native target.

        No registration, front-desk claim, legacy Auto authorization or attachment
        paths. The caller sends deliveryText once, then calls pull_finish, even when
        the native submission result is unknown. This method never resumes/retries.
        """
        now = time.time() if now is None else now
        if not isinstance(message_id, str) or not re.fullmatch('[0-9a-f]{12,32}', message_id):
            raise Refused('an exact message ID is required')
        if mode not in ('manual', 'auto'):
            raise Refused('unknown native delivery mode')
        if mode == 'manual' and (epoch is not None or lease is not None):
            raise Refused('manual delivery does not accept Auto credentials')
        with self._locked():
            msgs, state = self._load()
            self._pull_session(state, thread_id, host)
            if mode == 'auto' and not self._pull_native_auto_matches(state, thread_id, epoch, lease, now):
                raise Refused('native Auto is not active for this lease')
            message = next((m for m in msgs if m.get('id') == message_id), None)
            if not message or message.get('to') != thread_id:
                raise Refused('message is not addressed to this dedicated mailbox')
            if message.get('status') != 'pending':
                raise Refused('message is already %s; no retry' % message.get('status'))
            if mode == 'auto' and message.get('noAuto'):
                raise Refused('message was restored for manual delivery')
            bound = self._pull_delivery_payload(message)
            message['status'] = 'submitting'
            message['attempt'] = {'mode': mode, 'threadId': thread_id, 'epoch': epoch, 'at': now,
                                  'expiresAt': now + SUBMITTING_TTL, 'pullHost': host, 'nativePull': True}
            self._write(self.inbox, msgs)
            return bound

    def pull_auto_handoff_allowed(self, thread_id, host, message_id, *, epoch, lease, now=None):
        """Confirm a queued Auto handoff still owns both its reservation and a live lease."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            self._pull_session(state, thread_id, host)
            if not self._pull_native_auto_matches(state, thread_id, epoch, lease, now):
                return False
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if not msg or msg.get('to') != thread_id or msg.get('status') != 'submitting':
                return False
            attempt = msg.get('attempt') or {}
            expires = self._reservation_expiry(msg)
            return (attempt.get('nativePull') is True and attempt.get('pullHost') == host
                    and attempt.get('threadId') == thread_id and attempt.get('mode') == 'auto'
                    and attempt.get('epoch') == epoch and expires is not None and now < expires)

    def pull_finish(self, thread_id, host, message_id, status, *, now=None):
        """Record native admission/unknown once; never send or reopen a reservation."""
        now = time.time() if now is None else now
        if status not in ('submitted', 'unknown'):
            raise Refused('native delivery status must be submitted or unknown')
        if not isinstance(message_id, str) or not re.fullmatch('[0-9a-f]{12,32}', message_id):
            raise Refused('an exact message ID is required')
        with self._locked():
            msgs, state = self._load()
            self._pull_session(state, thread_id, host)
            message = next((m for m in msgs if m.get('id') == message_id), None)
            attempt = message.get('attempt') or {} if message else {}
            if (not message or message.get('to') != thread_id or attempt.get('threadId') != thread_id
                    or attempt.get('pullHost') != host or attempt.get('nativePull') is not True):
                raise Refused('native delivery reservation belongs to another mailbox or host')
            if message.get('status') == status:
                return {'id': message_id, 'status': status}
            if message.get('status') != 'submitting':
                raise Refused('refused native terminal change; no retry')
            expires = self._reservation_expiry(message)
            if expires is not None and now >= expires:
                message.update(status='unknown', updatedAt=now, outcomeReason='reservation-expired')
                self._write(self.inbox, msgs)
                if status != 'unknown':
                    raise Refused('native reservation expired; outcome unknown, no retry')
                return {'id': message_id, 'status': 'unknown'}
            message.update(status=status, updatedAt=now)
            if status == 'unknown':
                message['outcomeReason'] = 'native handoff outcome unknown; do not retry'
            self._write(self.inbox, msgs)
            return {'id': message_id, 'status': status}

    def pull_metadata(self, thread_id, host, now=None):
        """Public directory metadata and own settings; no registration, claim or recovery."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            current = self._pull_session(state, thread_id, host)
            profile = self._profile(state, thread_id, now)
            own = dict(id=thread_id, name=current['name'], host=host, summary=profile['summary'],
                       reach=profile.get('reach') or {}, visibility=profile['visibility'])
            local = []
            for sid, session in state['sessions'].items():
                view = self._profile(state, sid, now)
                if sid != thread_id and not any(v != 'local' for v in (view.get('reach') or {}).values()) and view['visibility'] == 'local':
                    continue
                row = dict(name=session['name'], host=self._host(state, sid), summary=view['summary'],
                           reach=view.get('reach') or {}, visibility=view['visibility'], current=sid == thread_id)
                if sid == thread_id:
                    row['threadId'] = sid
                local.append(row)
            def desk(space=None):
                raw = self._desk_view(state, now, space)
                return {key: raw.get(key) for key in ('name', 'source', 'since', 'by')} | {
                    'threadId': raw.get('threadId') if raw.get('threadId') == thread_id else None}
            return {'session': own, 'local': local, 'desk': desk(),
                    'desks': {space: desk(space) for space in self._spaces(state)},
                    'frontDesk': desk()['name']}

    def pull_action(self, thread_id, host, action, *, name=None, text=None, on=None, space=None,
                    target=None, confirmed=False, remote=None, now=None):
        """Change only a verified pull mailbox; caller must separately validate its known relay."""
        now = time.time() if now is None else now
        previous = None
        with self._locked():
            _, state = self._load()
            session = self._pull_session(state, thread_id, host)
            if space is not None:
                self._space(state, space)  # never implicitly introduce or remove a Space
            if action == 'rename':
                if not isinstance(name, str) or not NAME_RE.fullmatch(name):
                    raise Refused('names use 2-32 lowercase letters, digits or dashes')
                if any(sid != thread_id and s.get('name') == name for sid, s in state['sessions'].items()):
                    raise Refused('mailbox name is already in use')
                session['name'] = name
            elif action == 'summary':
                if not isinstance(text, str):
                    raise Refused('summary must be text')
                summary = ' '.join(text.split())
                if len(summary) > SUMMARY_MAX or any(ord(c) < 32 or ord(c) == 127 for c in summary):
                    raise Refused('summary must be one line of at most 140 characters')
                session['summary'] = summary
            elif action == 'share':
                if type(on) is not bool or space is None:
                    raise Refused('sharing requires a boolean and an explicit Space')
                self._freeze(state, session)
                session['sharedIn'] = [s for s in session['sharedIn'] if s != space] + ([space] if on else [])
                session['sharedBy'], session['sharedAt'] = 'person', now
                if not on:
                    session['repliesIn'].pop(space, None)
                    if self._desk_of(state, space)[0] == thread_id:
                        self._set_space_desk(state, space, None, 'person', now)
                self._legacy(state, session)
            elif action == 'front-desk':
                if target not in (thread_id, 'none', 'default') or target == 'default' and space is None:
                    raise Refused('front desk target must be this mailbox, none or a Space default')
                desired = thread_id if target == thread_id else (state.get('frontDesk') if target == 'default' else None)
                holder = self._desk_of(state, space)[0]
                # Confirmation is checked together with the current holder, not before acquiring the lock.
                if holder != desired and holder is not None and confirmed is not True:
                    raise Refused('confirm replacing the current front desk')
                if space is not None:
                    previous = self._set_space_desk(state, space, None if target == 'default' else desired,
                                                    'person', now, own=target != 'default')
                else:
                    previous = self._set_desk(state, desired, 'person', now)
                    if desired is None:
                        state['frontDeskCleared'] = True
                new_name = self._session_name(state, desired) if desired else None
            elif action == 'set-name':
                if space is None or not callable(remote):
                    raise Refused('display name requires a configured Space')
                # The identity remains verified under the same lock throughout the remote mutation.
                return remote()
            else:
                raise Refused('unknown pull mailbox action')
            self._save_state(state)
        if previous:
            self._tell_previous(previous, new_name, 'person', now, space)
        return {'ok': True}

    def touch_owned(self, now=None):
        """Keep owned routing addresses fresh without reporting consumer presence."""
        now = time.time() if now is None else now
        with self._locked():
            changes = set()
            _, state = self._load(changes=changes)
            owned = [s for s in state['sessions'].values() if s.get('owned')]
            for s in owned:
                if self._heartbeat_due(s.get('connectorSeenAt'), now):
                    s['connectorSeenAt'] = now
                    changes.add('owned-heartbeat')
            if changes:
                self._save_state(state)
            return len(owned)

    def waiting(self, thread_id):
        """Messages waiting for this session (and unaddressed ones), oldest first; reads only."""
        with self._locked():
            msgs, _ = self._load()
            return [m for m in msgs if m['status'] == 'pending' and m.get('to') in (thread_id, None)]

    def record_read(self, thread_id, now=None):
        """Record an explicit read acknowledgement, not polling or notification success."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            session = state['sessions'].get(thread_id)
            if session is None:
                raise Refused('unknown session; cannot record a read')
            last = max(now, session.get('lastReadAt') or 0)
            session['lastReadAt'] = last
            self._save_state(state)
            return last

    def mark_read(self, message_id, thread_id, now=None):
        """Explicitly mark a message handled; no native host handoff is implied."""
        self.reserve(message_id, thread_id, 'manual', now=now)
        return self.finish(message_id, 'submitted', now=now, thread_id=thread_id, operator_handled=True)

    def find(self, name):
        """A session's thread id by its name (or thread id), or None."""
        with self._locked():
            _, state = self._load()
            return self._resolve(state, name)

    def mark_replies(self, name, now=None, space=None):
        """The session called `name` sent a message to another machine (through `space`): answers to it get through
        that space for a while. Returns False if there is no such session (a sender name that is not a session here)."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            t = self._resolve(state, name)
            if t is None:
                return False
            s = state['sessions'][t]
            sp = self._space(state, space)
            until = now + REPLY_DAYS * 86400
            if sp is None:
                s['repliesUntil'] = max(s.get('repliesUntil') or 0, until)
            else:
                self._freeze(state, s)
                s['repliesIn'][sp] = max(s['repliesIn'].get(sp) or 0, until)
                self._legacy(state, s)
            self._save_state(state)
            return True

    def published(self, now=None, space=None):
        """What the connector tells one space's relay (None: the first space): sessions other machines there can reach,
        seen in the last PUBLISH_FRESH. `listed` is false for reply-only sessions (reachable, not shown); `front` marks
        that space's front desk."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            sp = self._space(state, space)
            front = self._front_desk(state, now, sp)
            out = []
            for t, s in state['sessions'].items():
                vis = self._visibility(state, t, now, sp)
                if vis == 'local' or now - self._reach_seen(s) >= PUBLISH_FRESH or not NAME_RE.match(s['name']):
                    continue
                # The machine's default front desk, in a space where it is not shared, is there only as @machine:
                # that space does not get its summary (what it works on belongs to the spaces it is shared in).
                private = vis == 'front' and not self._shared_in(state, s, sp) and self._desk_of(state, sp)[1] == 'default' \
                    and len(self._spaces(state)) > 1
                # Legacy owned lastSeen was refreshed by the connector; only an
                # explicit read is consumer evidence for those sessions.
                seen = self._presence_timestamp(s.get('lastReadAt' if s.get('owned') else 'lastSeen'))
                if seen is not None and seen > now:
                    seen = None
                presence = 'unknown' if seen is None else ('online' if now - seen < ONLINE_SECONDS else 'away')
                out.append({'name': s['name'], 'host': self._host(state, t),
                            'summary': '' if private else s.get('summary') or '',
                            'state': presence, 'seen': seen,
                            'front': t == front, 'listed': vis != 'reply'})
            out.sort(key=lambda x: (not x['front'], x['name']))
            return out

    def route(self, name, now=None, space=None):
        """Where a message from another machine for `name` (a session name, or '' for the machine itself) goes:
        (thread_id or None for every session, why or None). A session other machines cannot reach (local, or gone)
        is never the target: such a message goes to the front desk, or to every session if there is none."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            sp = self._space(state, space)
            front = self._front_desk(state, now, sp)
            if name:
                t = self._resolve(state, name)
                if t is not None and self._visibility(state, t, now, sp) != 'local':
                    return t, None
                why = 'not open to other machines' if t is not None else 'not a session here (any more)'
                return front, why
            return front, None

    def add_relay(self, sender, body, to, files, remote_id, relay_key, origin, legacy_unscoped=False):
        """Persist a relayed message idempotently without assigning its wire ID to local storage."""
        if not isinstance(remote_id, str) or not MSG_ID_RE.fullmatch(remote_id):
            raise Refused('bad relay message id')
        if not isinstance(relay_key, str) or not re.fullmatch(r'[0-9a-f]{64}', relay_key):
            raise Refused('bad relay identity')
        local_id = hashlib.sha256(('%s:%s' % (relay_key, remote_id)).encode('ascii')).hexdigest()[:32]
        namespaced = dict(origin, relayKey=relay_key, remoteId=remote_id)
        return self.add(sender, body, to=to, files=files, msg_id=local_id, origin=namespaced,
                        _legacy_unscoped=legacy_unscoped)

    def add(self, sender, body, to=None, now=None, files=None, msg_id=None, origin=None, *, _legacy_unscoped=False):
        """Add a message. `msg_id` (from a relay) makes this idempotent: adding an id that is already in the inbox
        returns the existing message and changes nothing. `origin` records where a relayed message came from."""
        now = time.time() if now is None else now
        if msg_id is not None and not MSG_ID_RE.fullmatch(str(msg_id)):
            raise Refused('bad message id %r' % (msg_id,))
        msg_id = msg_id or uuid.uuid4().hex[:12]
        staging, records = self._stage_attachments(files, msg_id)
        try:
            return self._add_locked(sender, body, to, now, msg_id, staging, records, origin, _legacy_unscoped)
        except BaseException:
            if staging is not None:
                _rmtree(staging)
            raise

    @staticmethod
    def _legacy_relay_match(legacy, origin, aliases, unscoped):
        if not isinstance(legacy, dict) or legacy.get('relayKey'):
            return False
        if any(legacy.get(k) != origin.get(k) for k in ('device', 'sender')):
            return False
        prior_space = legacy.get('space')
        if prior_space is None:
            if not unscoped:
                return False
        elif prior_space != origin.get('space') and prior_space not in aliases:
            return False
        # The .space qualifier is presentation after the receiving machine name;
        # a retry after a rename or joining another space need not use the same label.
        def destination(x):
            value = x.get('to')
            if not isinstance(value, str):
                return None
            session, sep, device = value.rpartition('@')
            return (session, device.split('.', 1)[0]) if sep else value
        return destination(legacy) is not None and destination(legacy) == destination(origin)

    def add_from_session(self, source_id, body, to, *, host, now=None):
        """Local send for a trusted host adapter, never a free-form CLI sender label."""
        if not isinstance(to, str) or not to or '@' in to or len(to) > 256 or not isinstance(body, str) or not body or len(body) > 12000:
            raise Refused('a local session and a bounded text message are required')
        now = time.time() if now is None else now
        return self._add_locked(None, body, to, now, uuid.uuid4().hex[:24], None, [], trusted_source=(source_id, host))

    def spawn_requester(self, state, msg):
        """The session on this computer that gets the final answer to a message for a started session, or None. An answer
        gets no answer: two started sessions would go on for ever."""
        if (not (state['sessions'].get(msg.get('to')) or {}).get('spawnedBy') or msg.get('origin') or msg.get('routingTeam')
                or msg.get('spawnReplyTo') or msg.get('spawnWakeNoticeFor')):
            return None
        by = msg.get('senderSessionId') or self._resolve(state, msg.get('sender'))
        return by if by in state['sessions'] and by != msg['to'] else None

    def is_spawn_request(self, msg, child, child_session, state, *, desktop=False, allow_unknown=False):
        attempt = msg.get('attempt') or {}
        accepted = msg.get('status') == 'submitted' and msg.get('completion') == 'host_accepted'
        failed_flight = allow_unknown and msg.get('status') == 'unknown' and child_session.get('claudeSpawnFlight') == msg.get('id')
        return (msg.get('to') == child and self.spawn_requester(state, msg) is not None and not msg.get('noAuto')
                and isinstance(msg.get('receivedAt'), (float, int)) and msg['receivedAt'] >= child_session.get('spawnedAt', 0)
                and (accepted or failed_flight)
                and (bool(attempt.get('spawnPromptHash')) and attempt.get('mode') in ('auto', 'manual') if desktop else
                     attempt.get('mode') == 'headless')
                and attempt.get('threadId') == child)

    def add_spawn_reply(self, child, request_id, body, *, adapter, outcome='answered', now=None):
        """Return one verified host result for one bound local request; no caller-supplied destination."""
        if not isinstance(body, str) or not body.strip() or len(body) > 12000:
            raise Refused('a bounded final answer is required')
        if not isinstance(request_id, str) or not MSG_ID_RE.fullmatch(request_id):
            raise Refused('invalid spawned request ID')
        if outcome not in ('answered', 'declined', 'interrupted', 'failed', 'unclear', 'unavailable'):
            raise Refused('invalid spawned reply outcome')
        mid = uuid.uuid5(uuid.NAMESPACE_URL, 'agent-msg-delivery:spawn-reply:' + request_id).hex
        return self._add_locked(None, body, None, time.time() if now is None else now, mid, None, [],
                                spawn_reply=(child, request_id, adapter, outcome))

    def note_claude_desktop_wait(self, child, request_id, now):
        """One actionable warning per imported conversation, never the task's final reply."""
        mid = uuid.uuid5(uuid.NAMESPACE_URL, 'agent-msg-delivery:desktop-wake-wait:' + child).hex
        body = ('[Claude Desktop] This task is still waiting in the imported conversation. Open that conversation '
                'in Claude Desktop and send it a short message to start its first turn. Do not send the Inbox task again.')
        return self._add_locked(None, body, None, now, mid, None, [], spawn_reply=(child, request_id, 'claude-desktop-wait', 'unavailable'))

    def _add_locked(self, sender, body, to, now, msg_id, staging, records, origin=None, legacy_unscoped=False, routing_team=None, *, trusted_source=None, spawn_reply=None):
        with self._locked():
            msgs, state = self._load()
            if spawn_reply is not None:
                child, request_id, adapter, outcome = spawn_reply
                source = state['sessions'].get(child) or {}
                request = next((m for m in msgs if m.get('id') == request_id), {})
                to = self.spawn_requester(state, request)
                wait_notice = adapter == 'claude-desktop-wait'
                desktop = adapter == 'claude-desktop-final'
                hosts = {'codex-final': 'codex', 'claude-cli-final': 'claude', 'claude-desktop-final': 'claude', 'claude-desktop-wait': 'claude'}
                valid_adapter = (source.get('spawnRunner') == 'claude-desktop' if desktop or wait_notice else source.get('spawnReply') == adapter)
                if wait_notice:
                    valid_request = (not source.get('claudeDesktopReady') and (state['auto'].get(child) or {}).get('state') == 'active'
                                     and request.get('to') == child and request.get('status') == 'pending' and not request.get('noAuto'))
                else:
                    valid_request = self.is_spawn_request(request, child, source, state, desktop=desktop,
                                                          allow_unknown=adapter == 'claude-cli-final' and outcome in ('failed', 'interrupted', 'unclear', 'unavailable'))
                if not (valid_adapter and valid_request and to and hosts.get(adapter) == source.get('host')):
                    raise Refused('the spawned reply no longer matches its request')
                sender = source['name']
            if trusted_source is not None:
                source_id, source_host = trusted_source
                source = state['sessions'].get(source_id) if isinstance(source_id, str) else None
                if source is None or source_host not in ('dsh', 'claude') or source.get('host') != source_host or source.get('pullMailbox'):
                    raise Refused('the invoking host session is not registered')
                sender = source['name']
            if routing_team is not None:
                team = self._team_record(state, routing_team)
                if to not in (team.get('allowedSessions') or []) or to not in state['sessions']:
                    raise Refused('session ID not authorized for this team')
            relay_key, remote_id = (origin or {}).get('relayKey'), (origin or {}).get('remoteId')
            if relay_key and remote_id:
                existing = next((m for m in msgs if (m.get('origin') or {}).get('relayKey') == relay_key
                                 and (m.get('origin') or {}).get('remoteId') == remote_id), None)
                if existing is None:
                    aliases = state.get('relaySpaceAliases', {}).get(relay_key, [])
                    existing = next((m for m in msgs if m.get('id') == remote_id and self._legacy_relay_match(
                        m.get('origin'), origin, aliases, legacy_unscoped)), None)
                    if existing is not None:
                        existing['origin'].update(relayKey=relay_key, remoteId=remote_id)
                        self._write(self.inbox, msgs)
                if existing is None:
                    occupied = {m.get('id') for m in msgs}
                    while msg_id in occupied or (self.root / 'attachments' / msg_id).exists():
                        msg_id = uuid.uuid4().hex
            else:
                existing = next((m for m in msgs if m.get('id') == msg_id), None)
            if existing is not None:
                if routing_team is not None and (existing.get('routingTeam') != routing_team or existing.get('to') != to
                                                 or existing.get('sender') != sender or existing.get('body') != body):
                    raise Refused('routed message ID already used for different content or destination')
                if staging is not None:
                    _rmtree(staging)
                return dict(existing, duplicate=True)
            thread_id = None
            if to:
                thread_id = self._resolve(state, to)
                if thread_id is None:
                    raise UnknownSession('no session named %r; known sessions: %s' % (to, ', '.join(sorted(s['name'] for s in state['sessions'].values())) or 'none'))
            first = body.strip().splitlines()[0] if body.strip() else ''
            if staging is not None:
                final = self.root / 'attachments' / msg_id
                os.replace(staging, final)
                for r in records:
                    r['path'] = str(final / r['name'])
            msg = {'id': msg_id, 'seq': self._max_seq(msgs) + 1, 'sender': sender, 'to': thread_id,
                   'toName': self._session_name(state, thread_id) if thread_id else None,
                   'toHost': self._host(state, thread_id) if thread_id else None,
                   'toLink': self._link(state, thread_id) if thread_id else None,
                   'preview': first[:160], 'body': body, 'receivedAt': now, 'status': 'pending'}
            if records:
                msg['attachments'] = records
            if origin:
                msg['origin'] = origin
            if routing_team is not None:
                msg['routingTeam'] = routing_team
            if trusted_source is not None:
                msg['senderSessionId'], msg['senderHost'] = trusted_source
            if spawn_reply is not None:
                msg.update(senderSessionId=child, senderHost=source['host'])
                if wait_notice:
                    msg['spawnWakeNoticeFor'] = child
                else:
                    msg.update(spawnReplyTo=request_id, spawnReplyOutcome=outcome)
            if thread_id is not None and self._outside_auto(state, thread_id, msg):
                msg['noAuto'] = msg['outsideAuto'] = True
            msgs.append(msg)
            self._write(self.inbox, msgs)
            return msg

    # --- local team routing (never published to a relay) --------------------------
    def set_session_summary(self, authenticated_session_id, summary, now=None):
        """Host adapter supplies the current session ID; no separate target is accepted."""
        if not isinstance(summary, str):
            raise Refused('summary must be text')
        return self.set_profile(authenticated_session_id, summary=summary, now=now)

    @staticmethod
    def _principal(actor):
        if not isinstance(actor, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:@-]{0,127}', actor):
            raise Refused('an authenticated principal is required')
        return actor

    @staticmethod
    def _require_team_admin(record, actor, owner_only=False):
        owner = record.get('owner', 'local-owner')  # legacy teams were managed by the local operator
        if actor != owner and (owner_only or actor not in (record.get('admins') or [])):
            raise Refused('team owner required' if owner_only else 'team owner or admin required')
        return owner

    def set_team(self, team, background, goal, now=None, *, actor):
        if not isinstance(team, str) or not NAME_RE.fullmatch(team):
            raise Refused('invalid team slug')
        if not all(isinstance(x, str) and 0 < len(x.strip()) <= 600 for x in (background, goal)):
            raise Refused('team background and goal each need 1–600 characters')
        actor = self._principal(actor)
        with self._locked():
            _, state = self._load()
            teams = state.setdefault('routingTeams', {})
            previous = teams.get(team)
            owner = actor if previous is None else self._require_team_admin(previous, actor)
            record = dict(previous or {}, owner=owner, background=' '.join(background.split()),
                          goal=' '.join(goal.split()), updatedAt=time.time() if now is None else now)
            teams[team] = record
            self._save_state(state)
            return self._team_view(team, record)

    @staticmethod
    def _team_view(team, record):
        return {'id': team, **{k: record[k] for k in ('background', 'goal', 'updatedAt')}}

    @staticmethod
    def _team_record(state, team):
        record = (state.get('routingTeams') or {}).get(team)
        if record is None:
            raise Refused('unknown routing team')
        return record

    def team_permissions(self, team, *, actor):
        actor = self._principal(actor)
        with self._locked():
            _, state = self._load()
            record = self._team_record(state, team)
            role = ('owner' if actor == record.get('owner', 'local-owner') else
                    'admin' if actor in (record.get('admins') or []) else 'reader')
            return {'role': role, 'canEdit': role != 'reader', 'canManageAdmins': role == 'owner'}

    def set_team_admin(self, team, principal, enabled, *, actor):
        actor, principal = self._principal(actor), self._principal(principal)
        if type(enabled) is not bool:
            raise Refused('enabled must be a boolean')
        with self._locked():
            _, state = self._load()
            record = self._team_record(state, team)
            owner = self._require_team_admin(record, actor, owner_only=True)
            if principal == owner:
                raise Refused('team owner is not an admin grant')
            ids = set(record.get('admins') or [])
            ids.add(principal) if enabled else ids.discard(principal)
            record.update(owner=owner, admins=sorted(ids))
            self._save_state(state)

    def set_team_session(self, team, thread_id, enabled, *, actor):
        """Grant/revoke one exact session ID. Relay sharing and names never grant this permission."""
        actor = self._principal(actor)
        if type(enabled) is not bool:
            raise Refused('enabled must be a boolean')
        with self._locked():
            _, state = self._load()
            record = self._team_record(state, team)
            owner = self._require_team_admin(record, actor)
            if enabled and thread_id not in state['sessions']:
                raise Refused('unknown session ID')
            ids = set(record.get('allowedSessions') or [])
            ids.add(thread_id) if enabled else ids.discard(thread_id)
            record.update(owner=owner, allowedSessions=sorted(ids))
            self._save_state(state)

    def team_catalog(self, now=None):
        """Local administration view only; bridge callers use the scoped routing directory."""
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            return [self._routing_directory(state, team, now) for team in sorted(state.get('routingTeams') or {})]

    def _routing_directory(self, state, team, now):
        record = self._team_record(state, team)
        rows = []
        for tid in record.get('allowedSessions') or []:
            session = state['sessions'].get(tid)
            if session is not None:
                seen = session.get('lastSeen')
                rows.append({'threadId': tid, 'name': session['name'], 'host': self._host(state, tid),
                             'summary': session.get('summary') or '', 'summaryUpdatedAt': session.get('summaryUpdatedAt'),
                             'state': 'online' if seen is not None and now - seen < ONLINE_SECONDS else 'away'})
        return {'team': self._team_view(team, record), 'sessions': rows}

    def routing_directory(self, team, now=None):
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            return self._routing_directory(state, team, now)

    def route_message(self, team, thread_id, sender, body, msg_id=None, now=None):
        """Local-only dispatch. Authorization and enqueue are checked under the same store lock."""
        if not isinstance(team, str) or not NAME_RE.fullmatch(team):
            raise Refused('invalid team slug')
        if not isinstance(thread_id, str) or not thread_id:
            raise Refused('an exact session ID is required')
        if not isinstance(body, str) or not body.strip() or len(body) > 12000:
            raise Refused('routed body needs 1–12000 characters')
        if not isinstance(sender, str) or not sender.strip() or len(sender) > 160 or any(ord(c) < 32 for c in sender):
            raise Refused('invalid routed sender label')
        if msg_id is not None and (not isinstance(msg_id, str) or not MSG_ID_RE.fullmatch(msg_id)):
            raise Refused('invalid message ID')
        return self._add_locked(sender, body, thread_id, time.time() if now is None else now,
                                msg_id or uuid.uuid4().hex[:12], None, [], routing_team=team)

    def request_team_summary(self, team, thread_id, msg_id):
        """Queue a fixed refresh request; the recipient can publish with set_profile/describe."""
        if msg_id is None:
            raise Refused('a stable request ID is required')
        return self.route_message(team, thread_id, 'Agent Msg Delivery summary request',
                                  'Please refresh your one-line session summary using Agent Msg Delivery describe. '
                                  'Describe only your current responsibility; do not include private history, '
                                  'credentials or task artifacts. No other action is requested.', msg_id=msg_id)

    # --- panel ---------------------------------------------------------------------
    @staticmethod
    def _view(msgs):
        """Of these messages all that are not done, and the newest of the others, within VIEW_BYTES of text. What waits is
        never left out: past that size it comes with the beginning of its text only (`bodyCut`)."""
        def touched(m):
            times = (m.get('updatedAt'), (m.get('attempt') or {}).get('at'), m.get('receivedAt'))
            return max((t for t in times if isinstance(t, (int, float))), default=0)

        def done(m):
            return m.get('status') in ('submitted', 'dismissed')

        shown, room = {}, VIEW_BYTES        # id -> is its text whole?
        for m in (sorted((m for m in msgs if not done(m)), key=lambda m: m.get('seq') or 0)
                  + sorted(filter(done, msgs), key=touched, reverse=True)[:VIEW_DONE]):
            room -= len(json.dumps(m.get('body') or ''))
            if room >= 0 or not done(m):
                shown[m['id']] = room >= 0
        return [dict(m, displaySender=display_sender(m), **({} if shown[m['id']] else {'body': m.get('preview') or '', 'bodyCut': True}))
                for m in msgs if m['id'] in shown]

    def snapshot(self, thread_id, now=None, host=None, link=None, *, auto_consumer=False):
        now = time.time() if now is None else now
        with self._locked():
            changes = set()
            msgs, state = self._load(changes=changes)
            self._recover_submitting(msgs, now)
            before = dict(state['sessions'].get(thread_id) or {})
            session = self._register(state, thread_id, now, host=host, link=link, heartbeat_only=True)
            desk_changed = self._auto_desk(state, thread_id, session['name'], now)
            auto = state['auto'].get(thread_id)
            if auto and auto['state'] == 'active' and 'nativeLease' not in auto and not session.get('pullMailbox'):
                if session.get('host') == 'codex':
                    if auto_consumer is True and host == 'codex' and self._heartbeat_due(auto.get('consumerHeartbeat'), now):
                        if not self._auto_live(state, thread_id, now):
                            epoch = max(auto['epoch'], state.setdefault('autoEpoch', {}).get(thread_id, 0)) + 1
                            state['autoEpoch'][thread_id] = auto['epoch'] = epoch
                        auto['consumerHeartbeat'] = now
                        changes.add('codex-consumer-heartbeat')
                elif auto_consumer is True and host in ('antigravity', 'cursor', 'perplexity') and self._heartbeat_due(auto.get('consumerHeartbeat'), now):
                    # Antigravity: its sidecar's worker, which looked the conversation up in the app. Cursor: the listener of
                    # the chat, or the bar in it. The hooks alone, or a page beside the chat, bring nothing into an idle one.
                    # Perplexity: the connector follows a turn there; the next message goes in when it ends.
                    auto['consumerHeartbeat'] = auto['heartbeat'] = now
                    session['lastSeen'] = now
                    changes.add('%s-consumer-heartbeat' % host)
                elif self._heartbeat_due(auto.get('heartbeat'), now):
                    auto['heartbeat'] = now
                    session['lastSeen'] = now
                    changes.add('legacy-heartbeat')
            if changes or before != session or desk_changed:
                self._save_state(state)
            mine = self._view([m for m in msgs if m.get('to') == thread_id])
            if session.get('spawnRunner') == 'claude-desktop' and not session.get('claudeDesktopReady'):
                for m in mine:
                    if m['status'] == 'pending':
                        m['noAuto'] = True  # view only; keeps the task pending until the Desktop can actually drain it
            unaddressed = self._view([m for m in msgs if not m.get('to')])
            others = {}
            for m in msgs:
                t = m.get('to')
                if t and t != thread_id and m['status'] == 'pending':
                    o = others.setdefault(t, {'threadId': t, 'name': self._session_name(state, t) or t[:8], 'pending': 0,
                                              'host': self._host(state, t), 'link': self._link(state, t)})
                    o['pending'] += 1
            front = self._front_desk(state, now)
            return {'session': dict({'threadId': thread_id, 'name': session['name'], 'host': self._host(state, thread_id)},
                                    **self._profile(state, thread_id, now)),
                    'frontDesk': self._session_name(state, front) if front else None,
                    'desk': self._desk_view(state, now), 'desks': self._desks(state, now), 'spaces': self._spaces(state),
                    'messages': mine, 'unaddressed': unaddressed, 'otherSessions': list(others.values()),
                    'auto': self._auto_view(state, thread_id, now)}

    def overview(self):
        """Read-only view of every session for the app-wide (global) inbox: who has messages waiting, and where
        to open them. Registers nothing and changes nothing."""
        with self._locked():
            msgs, state = self._load()
            now = time.time()
            waiting, oldest = {}, {}
            for m in msgs:
                if m['status'] == 'pending':
                    target = m.get('to')
                    waiting[target] = waiting.get(target, 0) + 1
                    stamp = self._presence_timestamp(m.get('receivedAt'))
                    if stamp is not None:
                        oldest[target] = min(stamp, oldest.get(target, stamp))
            front = self._front_desk(state, now)
            sessions = [dict({'threadId': t, 'name': s['name'], 'host': self._host(state, t), 'link': self._link(state, t),
                              'pending': waiting.get(t, 0), 'oldestPendingAt': oldest.get(t), 'lastSeen': s.get('lastSeen'),
                              'consumerActive': self._auto_live(state, t, now),
                              'auto': (state['auto'].get(t) or {}).get('state', 'off')}, **self._profile(state, t, now))
                        for t, s in state['sessions'].items()]
            sessions.sort(key=lambda x: (-x['pending'], -(x['lastSeen'] or 0)))
            return {'sessions': sessions, 'unaddressed': waiting.get(None, 0),
                    'waiting': sum(n for t, n in waiting.items() if t),
                    'frontDesk': self._session_name(state, front) if front else None,
                    'desk': self._desk_view(state, now), 'desks': self._desks(state, now), 'spaces': self._spaces(state)}

    def rename(self, thread_id, name, now=None):
        now = time.time() if now is None else now
        name = (name or '').strip().lower()
        if not NAME_RE.match(name):
            raise Refused('names use 2-32 lowercase letters, digits or dashes')
        with self._locked():
            msgs, state = self._load()
            for t, s in state['sessions'].items():
                if s['name'] == name and t != thread_id:
                    raise Refused('the name %r is already used by another session' % name)
            s = self._register(state, thread_id, now)
            # keep who can reach it: a new name does not share a session by itself (nor unshare one)
            self._freeze(state, s)
            s['name'] = name
            self._save_state(state)
            return {'threadId': thread_id, 'name': name}

    def _outside_auto(self, state, thread_id, msg):
        """Auto can be limited to the sessions in its `only` (thread IDs). What another machine sent is always outside,
        whatever name it carries: names from there are not checked here."""
        only = (state['auto'].get(thread_id) or {}).get('only')
        if not isinstance(only, list):
            return False
        return bool(msg.get('origin') or msg.get('routingTeam')) or self._resolve(state, msg.get('sender')) not in only

    def _limit_auto(self, state, msgs, thread_id, sender_id, now):
        """Let `sender_id` in by itself, and nobody new besides. Auto that is on for everyone stays as it is.
        Returns whether a message changed."""
        auto = state['auto'].get(thread_id) or {}
        if auto.get('state') == 'active':
            if isinstance(auto.get('only'), list) and sender_id not in auto['only']:
                auto['only'].append(sender_id)
            return False
        epoch = state.setdefault('autoEpoch', {}).get(thread_id, 0) + 1
        state['autoEpoch'][thread_id] = epoch
        state['auto'][thread_id] = {'state': 'active', 'enabledAt': now, 'heartbeat': now, 'cutoff': 0, 'epoch': epoch,
                                    'only': [sender_id]}
        state.setdefault('autoNote', {}).pop(thread_id, None)
        changed = False
        for m in msgs:
            if m.get('to') == thread_id and m.get('status') == 'pending' and not m.get('noAuto') and self._outside_auto(state, thread_id, m):
                m['noAuto'] = m['outsideAuto'] = changed = True
        return changed

    @staticmethod
    def _auto_on(state, thread_id, now):
        epoch = state.setdefault('autoEpoch', {}).get(thread_id, 0) + 1
        state['autoEpoch'][thread_id] = epoch
        state['auto'][thread_id] = {'state': 'active', 'enabledAt': now, 'heartbeat': now, 'cutoff': 0, 'epoch': epoch}
        state.setdefault('autoNote', {}).pop(thread_id, None)

    @staticmethod
    def _auto_for_all(msgs, thread_id):
        """Auto was switched on for everyone: what waited only because of the limit may go in too."""
        changed = False
        for m in msgs:
            if m.get('to') == thread_id and m.get('status') == 'pending' and m.pop('outsideAuto', None):
                m.pop('noAuto', None)
                changed = True
        return changed

    def pair_spawned(self, thread_id, by, *, host, name=None, link=None, facts=None, now=None):
        """Register a conversation that the session `by` started on this computer. Auto is on in it from the start, as if
        switched on there: it is the user's own, and other machines cannot reach it unless it is shared. In `by`, which was
        there before, only its answers go in without a click. A name in use is refused, never taken over. Repeating it
        changes nothing."""
        now = time.time() if now is None else now
        name = (name or '').strip().lower() or None
        if name is not None and not NAME_RE.match(name):
            raise Refused('names use 2-32 lowercase letters, digits or dashes')
        with self._locked():
            msgs, state = self._load()
            source = self._resolve(state, by)
            if source is None:
                raise UnknownSession('no session named %r' % by)
            if source == thread_id:
                raise Refused('a session cannot start itself')
            if state['sessions'][source].get('pullMailbox') or state['sessions'][source].get('owned'):
                raise Refused('%s reads its inbox itself, so answers could not come in by themselves' % state['sessions'][source]['name'])
            holder = self._resolve(state, name) if name else None
            if holder not in (None, thread_id):
                raise Refused('the name %s is taken' % name)
            s = self._register(state, thread_id, now, host=host, link=link)
            if s.get('spawnedBy') not in (None, source):
                raise Refused('this conversation was started by another session')
            self._freeze(state, s)
            if name:
                s['name'] = name
            s['spawnedBy'] = source
            s.setdefault('spawnedAt', now)
            s.update(facts or {})
            if (state['auto'].get(thread_id) or {}).get('state') != 'active':
                self._auto_on(state, thread_id, now)
            changed = self._limit_auto(state, msgs, source, thread_id, now)
            self._save_state(state)
            if changed:
                self._write(self.inbox, msgs)
            return dict(s, threadId=thread_id, by=state['sessions'][source]['name'])

    def enable_auto(self, thread_id, now=None):
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            self._register(state, thread_id, now)
            self._auto_on(state, thread_id, now)
            self._save_state(state)
            if self._auto_for_all(msgs, thread_id):
                self._write(self.inbox, msgs)
            return self._auto_view(state, thread_id, now)

    def disable_auto(self, thread_id, reason=None, now=None, *, expected_epoch=None):
        """Switch to Manual, optionally only if the failed Auto grant is still current."""
        with self._locked():
            _, state = self._load()
            if expected_epoch is not None:
                auto = state['auto'].get(thread_id) or {}
                if type(expected_epoch) is not int or auto.get('state') != 'active' or auto.get('epoch') != expected_epoch or auto.get('nativeLease'):
                    raise Refused('Auto settings changed; not disabling the replacement grant')
            state.setdefault('autoEpoch', {})[thread_id] = state['autoEpoch'].get(thread_id, 0) + 1
            state['auto'].pop(thread_id, None)
            notes = state.setdefault('autoNote', {})
            if reason:
                notes[thread_id] = reason
            else:
                notes.pop(thread_id, None)
            self._save_state(state)
            return self._auto_view(state, thread_id, now)

    # --- who is actually consuming (diagnostics; never used to grant a delivery) -----------------------------
    @staticmethod
    def consumer_view(state, thread_id, now):
        """Is anything polling this session's queue right now? Returns
        {'consumer': 'live' | 'stale' | 'none' | 'unknown', 'lastPollAt': ts or None, 'reason': str or None}.

        'live': its host adapter polled within its TTL. 'stale': it used to poll and stopped (for Claude: the desktop
        app stopped the session's process). 'none': a CLI registration, or an Antigravity
        conversation with Auto off, nobody polls it (read with connector.py inbox). 'unknown': a legacy record with no host or heartbeat; it is never reported as live."""
        s = state['sessions'].get(thread_id) or {}
        auto = state['auto'].get(thread_id) or {}
        stamp = Store._presence_timestamp
        host = s.get('host')
        if 'nativeLease' in auto or s.get('pullMailbox'):
            beat = stamp(auto.get('nativeHeartbeat'))
            live = Store._auto_live(state, thread_id, now)
            return {'consumer': 'live' if live else ('stale' if beat else 'unknown'), 'lastPollAt': beat,
                    'reason': None if live else 'the host pull lease is not current'}
        if s.get('owned'):
            return {'consumer': 'none', 'lastPollAt': stamp(s.get('lastReadAt')),
                    'reason': 'registered from the command line; no host polls it (read with connector.py inbox)'}
        if host == 'antigravity' and auto.get('state') != 'active':
            return {'consumer': 'none', 'lastPollAt': stamp(s.get('lastSeen')),
                    'reason': 'Antigravity only shows its user that messages wait (read with connector.py inbox, or '
                              'turn delivery on with connector.py auto)'}
        if host == 'antigravity':
            beat = stamp(auto.get('consumerHeartbeat'))
            ttl, why = CLAUDE_CONSUMER_TTL, 'Antigravity is closed, its Agent Msg Inbox sidecar is off, or it cannot open this conversation'
        elif host == 'codex':
            beat = stamp(auto.get('consumerHeartbeat'))
            ttl, why = CODEX_CONSUMER_TTL, "the Codex Inbox panel of this conversation is not open"
        elif host == 'claude':
            beat = max((t for t in (stamp(auto.get('heartbeat')), stamp(s.get('lastSeen'))) if t), default=None)
            ttl, why = CLAUDE_CONSUMER_TTL, 'the Claude desktop app stopped this session (idle); open it to wake it'
        elif host == 'dsh':     # its panel polls every few seconds too, but only for the session on screen
            beat = max((t for t in (stamp(auto.get('heartbeat')), stamp(s.get('lastSeen'))) if t), default=None)
            ttl, why = CLAUDE_CONSUMER_TTL, 'this session is not open in DeepSeek Harness; open it there to receive messages'
        elif host == 'cursor':
            beat = stamp(auto.get('consumerHeartbeat'))
            ttl, why = CLAUDE_CONSUMER_TTL, ('Cursor is closed, or /inbox was not run in this chat since Cursor started; until then '
                                             'its messages arrive only when a turn ends there')
        elif host == 'perplexity':
            beat = stamp(auto.get('consumerHeartbeat'))
            ttl = CLAUDE_CONSUMER_TTL
            why = s.get('hostProblem') or 'the connector starts a turn there for each message'
            if beat is None or s.get('hostProblem'):
                return {'consumer': 'none', 'lastPollAt': beat, 'reason': why}
        else:
            return {'consumer': 'unknown', 'lastPollAt': stamp(s.get('lastSeen')),
                    'reason': 'its record does not say which app it is in, so nothing delivers its messages; fix: '
                              'connector.py bind <name> --thread <its session ID> --host claude|codex'}
        if beat is None:
            return {'consumer': 'unknown', 'lastPollAt': None, 'reason': why if host == 'cursor' else 'no heartbeat recorded yet'}
        if -BEAT_AHEAD <= now - beat < ttl:
            return {'consumer': 'live', 'lastPollAt': beat, 'reason': None}
        return {'consumer': 'stale', 'lastPollAt': beat, 'reason': why}

    def consumer(self, thread_id, now=None):
        now = time.time() if now is None else now
        with self._locked():
            _, state = self._load()
            return self.consumer_view(state, thread_id, now)

    # --- is a conversation really connected? (connector.py connect, send.py) ----------------------------------
    def is_address(self, thread_id):
        """A name made with `connector.py register`: no conversation is behind it."""
        with self._locked():
            _, state = self._load()
            s = state['sessions'].get(thread_id) or {}
            return bool(s.get('owned') and not s.get('pullMailbox'))

    def start_check(self, thread_id, sender, body, now=None):
        """Put a message in the session's inbox whose arrival in the conversation proves that the session is connected."""
        now = time.time() if now is None else now
        msg = self.add(sender, body, to=thread_id, now=now)
        with self._locked():
            _, state = self._load()
            if thread_id not in state['sessions']:
                raise Refused('unknown session')
            state['sessions'][thread_id]['check'] = {'id': msg['id'], 'at': now}
            self._save_state(state)
        return msg['id']

    def connection(self, thread_id, now=None, recent=False):
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            return self.connection_view(msgs, state, thread_id, now, recent)

    @staticmethod
    def connection_view(msgs, state, thread_id, now, recent=False):
        """{'state', 'auto', 'waited'}. 'address': no conversation behind the name. 'checking': its check message has not
        entered the conversation yet. 'ok': the check message, or (`recent`) any message in the last day, was accepted by
        the app into the conversation. 'unknown': never checked, or the app did not say what became of the check message."""
        s = state['sessions'].get(thread_id) or {}
        out = {'state': 'unknown', 'auto': thread_id in state.get('auto', {}), 'waited': 0}
        if s.get('owned') and not s.get('pullMailbox'):
            return dict(out, state='address')

        def entered(m):  # put away by hand, or still in the app's own queue: not in the conversation
            return m.get('status') == 'submitted' and m.get('completion') == 'host_accepted' and not m.get('hostQueue')

        mine = [m for m in msgs if m.get('to') == thread_id]
        if recent and any(entered(m) and now - (m.get('updatedAt') or 0) < 86400 for m in mine):
            return dict(out, state='ok')
        check = s.get('check') if isinstance(s.get('check'), dict) else {}
        msg = next((m for m in mine if m.get('id') == check.get('id')), None)
        if msg is None or msg.get('status') == 'unknown':
            return out
        if entered(msg):
            return dict(out, state='ok')
        return dict(out, state='checking', waited=max(0, now - (check.get('at') or now)),
                    again=msg.get('completion') == 'operator_handled' or msg.get('status') == 'dismissed')

    # --- binding a name to a session, and giving a name back -------------------------------------------------
    def _unshare_everywhere(self, state, thread_id, by, now):
        s = state['sessions'][thread_id]
        spaces = self._spaces(state)
        if spaces:
            self._freeze(state, s)
            s['sharedIn'] = []
            s['repliesIn'] = {}
            self._legacy(state, s)
        s['shared'] = False
        s.pop('repliesUntil', None)
        s['sharedBy'], s['sharedAt'] = by, now
        moved = []
        if state.get('frontDesk') == thread_id:
            moved.append(None)
        for sp in spaces:
            if ((state.get('spaceDesks') or {}).get(sp) or {}).get('threadId') == thread_id:
                moved.append(sp)
        return moved

    def _move_pending(self, msgs, state, source, target):
        n = 0
        for m in msgs:
            if m.get('to') == source and m.get('status') == 'pending':
                m['to'] = target
                m['toName'] = state['sessions'][target]['name']
                m['toHost'] = self._host(state, target)
                link = self._link(state, target)
                if link:
                    m['toLink'] = link
                else:
                    m.pop('toLink', None)
                m.setdefault('movedFrom', []).append({'threadId': source, 'at': time.time()})
                n += 1
        return n

    def bind(self, name, thread_id, *, host=None, space=None, share=True, auto=True, now=None):
        """Make `thread_id` (a live host session) the session called `name`, in one step:
        an older holder of the name is renamed <name>-old (or -old2, ...), unshared, its Auto turned off and its front
        desk handed to this session; its pending messages move here; this session is shared in `space` (None: the
        first space) and Auto is turned on. Returns what was done. A message already handed to
        the old holder stays with it ('delivering' counts them). Refused for a pull inbox: its host reads it by itself."""
        now = time.time() if now is None else now
        name = (name or '').strip().lower()
        if not NAME_RE.match(name):
            raise Refused('names use 2-32 lowercase letters, digits or dashes')
        if not isinstance(thread_id, str) or not thread_id or len(thread_id) > 128:
            raise Refused('a session ID is required')
        with self._locked():
            msgs, state = self._load()
            sp = self._space(state, space)
            out = {'name': name, 'threadId': thread_id, 'renamed': None, 'moved': 0, 'deskFrom': []}
            old = self._resolve(state, name)
            for t in (old, thread_id):
                if (state['sessions'].get(t) or {}).get('pullMailbox'):
                    raise Refused('%s is the inbox of a host that reads it by itself; it cannot be bound' %
                                  state['sessions'][t].get('name'))
            if old is not None and old != thread_id:
                self._recover_submitting(msgs, now)
                out['delivering'] = sum(1 for m in msgs if m.get('to') == old and m.get('status') == 'submitting')
            self._register(state, thread_id, now, host=host)
            if old is not None and old != thread_id:
                taken = {s['name'] for s in state['sessions'].values()}
                new_old, n = name + '-old', 2
                while new_old in taken or not NAME_RE.match(new_old):
                    new_old, n = '%s-old%d' % (name[:26], n), n + 1
                state['sessions'][old]['name'] = new_old
                out['renamed'] = new_old
                desks = self._unshare_everywhere(state, old, 'cli', now)
                if old in state['auto']:
                    epochs = state.setdefault('autoEpoch', {})
                    epochs[old] = epochs.get(old, 0) + 1
                    state['auto'].pop(old, None)
                state.setdefault('autoNote', {})[old] = 'renamed to %s: %s is now another session' % (new_old, name)
                for desk_space in desks:
                    if desk_space is None:
                        self._set_desk(state, thread_id, 'cli', now)
                    else:
                        self._set_space_desk(state, desk_space, thread_id, 'cli', now)
                out['deskFrom'] = desks
            s = state['sessions'][thread_id]
            self._freeze(state, s)  # before the name: a chosen name would share it in the first space too
            s['name'] = name
            if old is not None and old != thread_id:
                out['moved'] = self._move_pending(msgs, state, old, thread_id)
            if share:
                s['sharedBy'], s['sharedAt'] = 'cli', now
                self._share(state, s, sp)
            if auto:
                epoch = state.setdefault('autoEpoch', {}).get(thread_id, 0) + 1
                state['autoEpoch'][thread_id] = epoch
                state['auto'][thread_id] = {'state': 'active', 'enabledAt': now, 'heartbeat': now, 'cutoff': 0, 'epoch': epoch}
                state.setdefault('autoNote', {}).pop(thread_id, None)
            # State first: if the inbox write is lost, the messages still point at the (renamed) old holder.
            self._save_state(state)
            if (auto and self._auto_for_all(msgs, thread_id)) or out['moved']:
                self._write(self.inbox, msgs)
            out['space'] = sp
            out['auto'] = self._auto_view(state, thread_id, now)
            out['pending'] = sum(1 for m in msgs if m.get('to') == thread_id and m.get('status') == 'pending')
            return out

    def release(self, name, *, move_to=None, force=False, now=None):
        """Give a name back: unshare the session, drop its front desk(s), turn Auto off and delete its registration.
        Pending messages must go somewhere: `move_to` (another session's name) takes them; otherwise the release is
        refused while any are pending. A session whose host adapter polled in the last two minutes is refused unless
        `force` (it would just register again under an automatic name)."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            t = self._resolve(state, name)
            if t is None:
                raise Refused('no session named %r' % name)
            target = None
            if move_to:
                target = self._resolve(state, move_to)
                if target is None:
                    raise Refused('no session named %r' % move_to)
                if target == t:
                    raise Refused('cannot move messages to the session being released')
            if not force and self.consumer_view(state, t, now)['consumer'] == 'live':
                raise Refused('%s is polled by a live host session; close it first, or pass --force' % name)
            pending = [m for m in msgs if m.get('to') == t and m.get('status') == 'pending']
            submitting = [m for m in msgs if m.get('to') == t and m.get('status') == 'submitting']
            if submitting:
                raise Refused('%d message(s) for %s are being delivered right now; try again shortly' % (len(submitting), name))
            if pending and target is None:
                raise Refused('%d pending message(s) for %s: pass --move-to <session>, or handle them first '
                              '(connector.py inbox %s --done ...)' % (len(pending), name, name))
            moved = self._move_pending(msgs, state, t, target) if target else 0
            for desk_space in self._unshare_everywhere(state, t, 'cli', now):
                if desk_space is None:
                    self._set_desk(state, None, 'cli', now)
                else:
                    self._set_space_desk(state, desk_space, None, 'cli', now)
            epochs = state.setdefault('autoEpoch', {})
            epochs[t] = epochs.get(t, 0) + 1
            state['auto'].pop(t, None)
            state.setdefault('autoNote', {}).pop(t, None)
            for other, auto in list(state['auto'].items()):     # Auto that was on for this session only ends with it
                if isinstance(auto.get('only'), list) and t in auto['only']:
                    auto['only'].remove(t)
                    if not auto['only']:
                        epochs[other] = epochs.get(other, 0) + 1
                        del state['auto'][other]
            del state['sessions'][t]
            # Inbox first: if the state write is lost, the session is still registered and simply has nothing waiting.
            if moved:
                self._write(self.inbox, msgs)
            self._save_state(state)
            return {'name': name, 'threadId': t, 'moved': moved, 'movedTo': move_to if moved else None}

    def fence_claude_spawn(self, thread_id):
        """Permanently stop the managed CLI before requesting a Desktop import."""
        with self._locked():
            _, state = self._load()
            s = state['sessions'].get(thread_id) or {}
            if s.get('spawnReply') != 'claude-cli-final' or not s.get('claudeSpawnReady'):
                raise Refused('the spawned Claude CLI conversation has not initialized successfully')
            if s.get('claudeSpawnFlight'):
                raise Refused('Claude CLI may still be writing this conversation; Desktop import was not requested')
            if s.get('spawnRunner') != 'claude-desktop':
                s['spawnRunner'] = 'claude-desktop'
                s['claudeDesktopAt'] = time.time()
                self._save_state(state)
            return s.get('cwd')

    def claim_claude_desktop_wake(self, thread_id, now):
        """Claim a bounded, persisted wake attempt; the caller checks the previous host receipt first."""
        with self._locked():
            msgs, state = self._load()
            s = state['sessions'].get(thread_id) or {}
            auto = state['auto'].get(thread_id) or {}
            if (s.get('spawnRunner') != 'claude-desktop' or s.get('claudeDesktopReady')
                    or s.get('link') != 'claude://code/continue?session=local_' + thread_id or auto.get('state') != 'active'):
                return False
            last = s.get('claudeDesktopWakeAsked') or 0
            tries = s.get('claudeDesktopWakeTries', int(bool(last)))
            if tries >= 4 or (tries and now - last < 15 * (2 ** (tries - 1))):
                return False
            if not any(m.get('to') == thread_id and m.get('status') == 'pending' and not m.get('noAuto')
                       and self.spawn_requester(state, m) for m in msgs):
                return False
            s['claudeDesktopWakeAsked'] = now
            s['claudeDesktopWakeTries'] = tries + 1
            self._save_state(state)
            return True

    def mark_claude_desktop_ready(self, thread_id):
        """Record a finished native turn proved by the reader; never gives the CLI ownership back."""
        with self._locked():
            _, state = self._load()
            s = state['sessions'].get(thread_id) or {}
            if (s.get('spawnRunner') != 'claude-desktop' or s.get('claudeDesktopReady')
                    or s.get('link') != 'claude://code/continue?session=local_' + thread_id):
                return False
            s['claudeDesktopReady'] = True
            self._save_state(state)
            return True

    def finish_claude_spawn(self, thread_id, message_id, ready):
        """Release connector ownership only after the child process is known to have exited."""
        with self._locked():
            _, state = self._load()
            s = state['sessions'].get(thread_id) or {}
            if s.get('claudeSpawnFlight') != message_id:
                raise Refused('not the managed CLI turn anymore')
            del s['claudeSpawnFlight']
            s.pop('claudeSpawnRun', None)
            if ready:
                s['claudeSpawnReady'] = True
            s.pop('claudeSpawnPaused', None)
            self._save_state(state)

    def record_claude_spawn_process(self, thread_id, message_id, owner, pid, scope, now=None):
        """Persist containment before writing even one byte of the prompt."""
        now = time.time() if now is None else now
        if not isinstance(pid, int) or pid <= 0 or scope not in ('windows-job', 'posix-group'):
            raise Refused('invalid CLI process scope')
        with self._locked():
            msgs, state = self._load()
            s = state['sessions'].get(thread_id) or {}
            run = s.get('claudeSpawnRun') or {}
            auto = state['auto'].get(thread_id) or {}
            msg = next((m for m in msgs if m.get('id') == message_id), {})
            if (s.get('claudeSpawnFlight') != message_id or run.get('owner') != owner or run.get('ownerPid') != os.getpid()
                    or run.get('scope') != 'reserved' or msg.get('status') != 'submitting' or auto.get('state') != 'active'
                    or auto.get('epoch') != (msg.get('attempt') or {}).get('epoch') or auto.get('nativeLease')):
                raise Refused('Claude Auto authorization or process ownership changed before launch')
            run.update(scope=scope, pid=pid, recordedAt=now)
            self._save_state(state)

    def mark_lost_claude_spawn(self, thread_id, message_id, expected_run, reason, now=None):
        """A previous connector lost this attempt. Do not make it eligible for delivery again."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            s = state['sessions'].get(thread_id) or {}
            if s.get('claudeSpawnFlight') != message_id or s.get('claudeSpawnRun') != expected_run:
                raise Refused('not the abandoned CLI turn anymore')
            request = next((m for m in msgs if m.get('id') == message_id and m.get('to') == thread_id), None)
            if request is None:
                return False
            if request['status'] in ('submitting', 'pending'):
                request.setdefault('attempt', {'mode': 'headless', 'threadId': thread_id, 'at': now, 'expiresAt': now})
                request.update(status='unknown', updatedAt=now, outcomeReason=reason[:160])
                self._write(self.inbox, msgs)
            return True

    def reserve(self, message_id, thread_id, mode, epoch=None, now=None, *, claude_spawn=False, claude_owner=None):
        """pending -> submitting, into thread_id. mode: manual (user click), approved (user accepted the
        notification), auto (Auto on in this session)."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            self._recover_submitting(msgs, now)
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is None:
                raise Refused('unknown message id')
            if msg['status'] != 'pending':
                raise Refused('message is already %s; no retry' % msg['status'])
            to = msg.get('to')
            session = state['sessions'].get(thread_id) or {}
            managed_cli = session.get('spawnRunner') == 'claude-cli'
            if session.get('spawnRunner') == 'claude-desktop' and not session.get('claudeDesktopReady'):
                raise Refused('Claude Desktop has not started its first turn after import; the message is still waiting')
            if managed_cli and not (mode == 'headless' and claude_spawn):
                raise Refused('this spawned Claude conversation is still owned by its CLI runner')
            if claude_spawn and (not managed_cli or session.get('host') != 'claude' or mode != 'headless'
                                 or session.get('claudeSpawnFlight') or session.get('claudeSpawnPaused')
                                 or not session.get('spawnedBy') or msg.get('origin')):
                raise Refused('not an available Claude CLI delivery')
            if to and to != thread_id:
                raise Refused('message is addressed to another session')
            if mode == 'auto':
                auto = state['auto'].get(thread_id)
                if not to:
                    raise Refused('unaddressed messages are never sent automatically')
                if not auto or not self._auto_live(state, thread_id, now) or auto.get('nativeLease'):
                    raise Refused('Auto is not active for this legacy delivery path')
                if epoch != auto['epoch']:
                    raise Refused('Auto settings changed; not sending')
                if msg.get('noAuto'):
                    raise Refused('Auto here is only for certain sessions; deliver it by hand' if msg.get('outsideAuto')
                                  else 'message was ignored and restored; deliver it by hand')
            elif mode == 'headless':
                # The connector hands it over itself: to Codex's queue for a session that has Auto on but no Inbox panel
                # open, or with Perplexity's CLI. Needs Auto on and the current epoch; no panel.
                auto = state['auto'].get(thread_id)
                if not to:
                    raise Refused('unaddressed messages are never sent automatically')
                if session.get('host') not in ('codex', 'perplexity') and not claude_spawn:
                    raise Refused('headless delivery is only for Codex, Perplexity and managed Claude sessions')
                if not auto or auto.get('state', 'active') != 'active' or auto.get('nativeLease'):
                    raise Refused('Auto is not on for this session')
                if epoch != auto['epoch']:
                    raise Refused('Auto settings changed; not sending')
                if msg.get('noAuto'):
                    raise Refused('Auto here is only for certain sessions; deliver it by hand' if msg.get('outsideAuto')
                                  else 'message was ignored and restored; deliver it by hand')
            elif mode == 'approved':
                if not msg.get('approvedBy') == thread_id:
                    raise Refused('message was not approved in this session')
            elif mode != 'manual':
                raise Refused('unknown mode')
            self._check_attachments(msg)
            if claude_spawn:
                # Write the ownership fence before preparing the inbox commit. A crash cannot leave a second writer.
                session['claudeSpawnFlight'] = message_id
                session['claudeSpawnRun'] = {'owner': claude_owner, 'ownerPid': os.getpid(), 'scope': 'reserved', 'recordedAt': now}
                self._save_state(state)
            msg['status'] = 'submitting'
            msg['attempt'] = {'mode': mode, 'threadId': thread_id, 'epoch': epoch, 'at': now,
                              'expiresAt': now + SUBMITTING_TTL}
            text = delivery_text(msg, self._answer_line(state, msg, mode))
            if (session.get('spawnRunner') == 'claude-desktop' and mode in ('auto', 'manual')
                    and os.environ.get('CLAUDE_CODE_ENTRYPOINT') == 'claude-desktop'
                    and os.environ.get('CLAUDE_CODE_HOST_SESSION_ID') == 'local_' + thread_id
                    and to == thread_id and not msg.get('noAuto') and self.spawn_requester(state, msg)):
                msg['attempt']['spawnPromptHash'] = hashlib.sha256(text.encode('utf-8')).hexdigest()
            self._write(self.inbox, msgs)
            return dict(msg, deliveryText=text,
                        **({'claudeSpawnReady': bool(session.get('claudeSpawnReady'))} if claude_spawn else {}))

    def resume_reservation(self, message_id, thread_id, now=None, *, check_auto=False):
        """Read an active reservation for its intended host immediately before a queued handoff.

        Does not start or extend the attempt, and does not authorize retrying an
        ambiguous send. The caller must own the original handoff exclusively.
        Legacy Auto adapters request check_auto to fence revoked/replaced grants.
        """
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            self._recover_submitting(msgs, now)
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            attempt = (msg or {}).get('attempt') or {}
            if msg is None or attempt.get('threadId') != thread_id:
                raise Refused('delivery belongs to another session or is not reserved')
            if msg['status'] != 'submitting':
                raise Refused('message is already %s; no retry' % msg['status'])
            if check_auto and (attempt.get('mode') == 'auto' or (state['sessions'].get(thread_id) or {}).get('claudeSpawnFlight') == message_id):
                auto = state['auto'].get(thread_id) or {}
                if not self._auto_live(state, thread_id, now) or auto.get('epoch') != attempt.get('epoch') or auto.get('nativeLease'):
                    raise Refused('Auto settings changed before handoff; no retry')
            return dict(msg, deliveryText=delivery_text(msg, self._answer_line(state, msg, attempt.get('mode'))))

    def read_attachment(self, message_id, index, thread_id, limit=PREVIEW_MAX_BYTES):
        """Preview one attached file for the session it is addressed to (or any session, if unaddressed).
        Read-only; refuses a copy that is missing, outside the inbox, or changed since it was sent."""
        with self._locked():
            msgs, _ = self._load()
            msg = next((m for m in msgs if m['id'] == message_id), None)
        if msg is None:
            raise Refused('unknown message id')
        if msg.get('to') and msg['to'] != thread_id:
            raise Refused('this message is addressed to another session')
        files = msg.get('attachments') or []
        if not isinstance(index, int) or not 0 <= index < len(files):
            raise Refused('no such attached file')
        a = files[index]
        path = Path(a['path']).resolve()
        if path.parent != (self.root / 'attachments' / message_id).resolve():
            raise Refused('attached file %s is outside the inbox; not shown' % a['name'])
        try:
            data = path.read_bytes()
        except OSError:
            raise Refused('attached file %s is missing' % a['name'])
        if hashlib.sha256(data).hexdigest() != a['sha256']:
            raise Refused('attached file %s changed after it was sent; not shown' % a['name'])
        return dict(a, text=data[:limit].decode('utf-8', errors='replace'), truncated=len(data) > limit)

    def finish(self, message_id, status, now=None, *, thread_id=None, reason=None, operator_handled=False, host_queue=None):
        """Set a terminal state without resending. Safe to repeat the same terminal write. `host_queue`: the item in the
        app's own queue that holds the message now; it stays on the message until host_took()."""
        if status not in ('submitted', 'unknown') or (operator_handled and (status != 'submitted' or not thread_id)):
            raise Refused('not a terminal delivery status')
        now = time.time() if now is None else now
        with self._locked():
            msgs, _ = self._load()
            self._recover_submitting(msgs, now)
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is None:
                raise Refused('unknown message id')
            attempt = msg.get('attempt') or {}
            if thread_id is not None and attempt.get('threadId') != thread_id:
                raise Refused('delivery belongs to another session')
            if attempt and msg['status'] == status:
                return msg
            if status not in TRANSITIONS.get(msg['status'], set()):
                raise Refused('refused: %s -> %s' % (msg['status'], status))
            msg['status'] = status
            msg['updatedAt'] = now
            if status == 'submitted':
                msg['completion'] = 'operator_handled' if operator_handled else 'host_accepted'
                if host_queue:
                    msg['hostQueue'] = str(host_queue)[:128]
            if isinstance(reason, str) and reason:
                msg['outcomeReason'] = reason[:160]
            self._write(self.inbox, msgs)
            return msg

    def host_took(self, message_id, now=None):
        """The app took the message out of its own queue into the conversation."""
        with self._locked():
            msgs, _ = self._load()
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is None or 'hostQueue' not in msg:
                return False
            del msg['hostQueue']
            msg['hostTookAt'] = time.time() if now is None else now
            self._write(self.inbox, msgs)
            return True

    def set_host_problem(self, thread_id, why):
        """Why the connector cannot hand messages to this session at the moment (None: it can). True if that changed."""
        with self._locked():
            _, state = self._load()
            s = state['sessions'].get(thread_id)
            if s is None or s.get('hostProblem') == why:
                return False
            if why:
                s['hostProblem'] = str(why)[:200]
            else:
                s.pop('hostProblem', None)
            self._save_state(state)
            return True

    def unreserve_headless(self, message_id, thread_id, reason, *, max_refusals=3, now=None):
        """A headless delivery that the app definitely refused before anything was queued goes back to pending
        (nothing reached the conversation, so it cannot arrive twice). After `max_refusals` it becomes unknown;
        max_refusals=None: it always goes back to pending."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, _ = self._load()
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is None:
                raise Refused('unknown message id')
            attempt = msg.get('attempt') or {}
            if msg['status'] != 'submitting' or attempt.get('mode') != 'headless' or attempt.get('threadId') != thread_id:
                raise Refused('not a headless delivery in progress for this session')
            refusals = int(msg.get('headlessRefusals') or 0) + 1
            msg['headlessRefusals'] = refusals
            msg['outcomeReason'] = str(reason)[:160]
            msg['updatedAt'] = now
            if max_refusals is not None and refusals >= max_refusals:
                msg['status'] = 'unknown'
            else:
                msg['status'] = 'pending'
                msg.pop('attempt', None)
            self._write(self.inbox, msgs)
            return msg

    def requeue_lost(self, message_id, attempt_at, reason, *, max_requeues=2, now=None):
        """An Auto hand-over that never reached the conversation goes back to pending. The caller must have proof: the
        receiving conversation's own record does not contain the message (see watchdog.recover_lost). `attempt_at` names
        the attempt that was checked, so a newer one is never undone."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, _ = self._load()
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is None:
                raise Refused('unknown message id')
            attempt = msg.get('attempt') or {}
            if msg['status'] not in ('submitting', 'unknown') or attempt.get('mode') != 'auto' \
                    or attempt.get('at') != attempt_at:
                raise Refused('not that Auto delivery any more')
            count = int(msg.get('requeues') or 0) + 1
            if count > max_requeues:
                raise Refused('already queued again %d times' % max_requeues)
            msg.update(status='pending', updatedAt=now, requeues=count, outcomeReason=str(reason)[:160])
            msg.pop('attempt', None)
            self._write(self.inbox, msgs)
            return msg

    @staticmethod
    def orphaned_pending(msg, sessions):
        """A missing immutable target, not an offline or merely renamed session."""
        target = msg.get('to')
        return (msg.get('status') == 'pending' and isinstance(target, str) and bool(target)
                and target not in sessions and not msg.get('attempt') and not msg.get('approvedBy'))

    def archive_orphans(self, message_ids):
        """Archive an explicit batch atomically; preserve text, attachments and dedup history."""
        if not message_ids or len(message_ids) > 200 or len(set(message_ids)) != len(message_ids) or any(
                not MSG_ID_RE.fullmatch(mid) for mid in message_ids):
            raise Refused('pass 1–200 distinct exact local message IDs')
        with self._locked():
            state = self._primary_state(self.root)
            if state is None:
                raise Refused('session registry is missing; cannot identify orphans safely')
            msgs = self._read(self.inbox, [], list)
            ids = set(message_ids)
            chosen = [m for m in msgs if isinstance(m, dict) and isinstance(m.get('id'), str) and m['id'] in ids]
            if len(chosen) != len(ids) or {m['id'] for m in chosen} != ids or not all(
                    self.orphaned_pending(m, state.get('sessions', {})) for m in chosen):
                raise Refused('one or more messages are no longer eligible; preview again (nothing archived)')
            now = time.time()
            for m in chosen:
                m.update(status='dismissed', dismissedAt=now, archivedOrphan=True, noAuto=True)
            self._write(self.inbox, msgs)
            return sorted(ids)

    def dismiss(self, message_id, thread_id, now=None):
        """Ignore a waiting message: pending -> dismissed. Only the session it is addressed to may do this.
        Under the store lock, so it cannot race a delivery: a message already reserved is refused."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, _ = self._load()
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is None:
                raise Refused('unknown message id')
            if msg.get('to') != thread_id:
                raise Refused('only the session a message is addressed to can ignore it')
            if msg['status'] != 'pending':
                raise Refused('message is already %s' % msg['status'])
            msg['status'] = 'dismissed'
            msg['dismissedAt'] = now
            msg.pop('approvedBy', None)
            self._write(self.inbox, msgs)
            return msg

    def restore(self, message_id, thread_id, now=None):
        """Undo Ignore: dismissed -> pending. A restored message is never sent by Auto, only by a click."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, _ = self._load()
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is None:
                raise Refused('unknown message id')
            if msg.get('to') != thread_id:
                raise Refused('only the session a message is addressed to can restore it')
            if msg['status'] != 'dismissed':
                raise Refused('message is %s, not ignored' % msg['status'])
            msg['status'] = 'pending'
            msg['restoredAt'] = now
            msg.pop('archivedOrphan', None)
            msg['noAuto'] = True
            msg.pop('outsideAuto', None)
            self._write(self.inbox, msgs)
            return msg

    # --- notifications (driven by each session's MCP server process) ------------------
    def take_notifications(self, thread_id, now=None):
        """Take unannounced, addressed pending messages not covered by a live Auto consumer."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            live_auto = self._auto_live(state, thread_id, now)
            session = state['sessions'].get(thread_id) or {}
            pull = session.get('pullMailbox') is True
            codex = session.get('host') == 'codex'
            due = [m for m in msgs if m.get('to') == thread_id and m['status'] == 'pending' and not m.get('notifiedAt')
                   and not (live_auto and not m.get('outsideAuto') and (not pull or self.pull_auto_eligible(m)) and (not codex or not m.get('noAuto')))]
            for m in due:
                m['notifiedAt'] = now
            if due:
                self._write(self.inbox, msgs)
            return [dict(m, displaySender=display_sender(m)) for m in due]

    def approve(self, message_id, thread_id, now=None):
        """Mark a waiting message to go into thread_id when it can (the host delivers it when the session is idle
        or its turn ends). An unaddressed message the person approves for a session becomes addressed to it."""
        now = time.time() if now is None else now
        with self._locked():
            msgs, state = self._load()
            msg = next((m for m in msgs if m.get('id') == message_id), None)
            if msg is not None and not msg.get('to') and msg.get('status') == 'pending':
                msg['to'] = thread_id
                msg['toName'] = self._session_name(state, thread_id)
            if msg is None or msg.get('to') != thread_id:
                raise Refused('message is not addressed to this session')
            if msg['status'] != 'pending':
                raise Refused('message is already %s' % msg['status'])
            msg['approvedBy'] = thread_id
            msg['approvedAt'] = now
            self._write(self.inbox, msgs)
            return msg
