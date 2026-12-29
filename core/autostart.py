"""Keep the connector running: start it at login, restart it after a crash, and run only one at a time.

    connector.py autostart install     start at login (and now): macOS LaunchAgent, Windows Startup folder, Linux
                                       systemd user unit. No administrator rights needed.
    connector.py autostart remove      stop starting at login (and stop the running connector)
    connector.py autostart status
    connector.py stop                  ask the running connector to stop (it exits within one long-poll)

The started command is `connector.py run --service`: it writes its log to ~/.agent-msg-delivery/connector.log, keeps
going after unexpected errors, exits quietly when this machine has left the relay, and refuses to start while another
connector runs (a lock on ~/.agent-msg-delivery/connector.lock). Variables that choose the inbox and the relay settings
(AGENT_MSG_DELIVERY_HOME, AGENT_INBOX_RUNTIME, AGENT_MSG_DELIVERY_RELAY_CONFIG) are copied into the login item as they are set
when you install it.
"""
import json
import os
import plistlib
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

LABEL = 'com.agent-msg-delivery.connector'
UNIT = 'agent-msg-connector.service'
STARTUP_NAME = 'Agent Msg Delivery connector.vbs'
STARTUP_GENERATION = 'AGENT_MSG_DELIVERY_WINDOWS_LAUNCHER_GENERATION'
STARTUP_HEADER = "' Agent Msg Delivery launcher "
CARRIED_ENV = ('AGENT_MSG_DELIVERY_HOME', 'AGENT_INBOX_RUNTIME', 'POC_RUNTIME_DIR', 'AGENT_MSG_DELIVERY_RELAY_CONFIG',
               'AGENT_MSG_DELIVERY_NO_NOTIFY')
LOG_MAX = 2 * 1024 * 1024
GONE_AFTER = 150          # no sign of life for this long; its supervisor would have started it again after 30 s
REVIVE_EVERY = 300        # between tries
REVIVED = 'connector.revived'
# Windows locks are mandatory: a locked byte cannot be read by other processes. The lock is on a byte far past the
# pid (which is written at the start of the file), so `running` can still read who holds it.
LOCK_AT = 4096

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt


# --- one connector at a time ------------------------------------------------------------------------------------
_held = {}
_UNKNOWN_OWNER = object()
_FILETIME_UNIX_EPOCH = 116444736000000000


def lock_path(home):
    return Path(home) / 'connector.lock'


def acquire(home):
    """Take the connector lock for this process. False if another connector holds it."""
    path = lock_path(home).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open('a+b')
    try:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            handle.seek(LOCK_AT)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return False
    try:
        # Older Windows releases may hold the PID byte, not LOCK_AT. Do
        # not overwrite their record or start beside an already held lock.
        if not fcntl and _windows_lock_held(handle, 0):
            handle.close()
            return False
        pid = os.getpid()
        started = 0 if fcntl else _windows_process_started(pid)
        if started is None:
            raise OSError('could not verify the connector process identity')
        generation = uuid.uuid4().hex
        handle.seek(0)
        handle.truncate()
        handle.write(('v1 %d %s %d\n' % (pid, generation, started)).encode('ascii'))
        handle.flush()
    except BaseException:
        handle.close()
        raise
    _held[path] = (handle, pid, generation)  # held until the process ends
    return True


def _windows_open_probe(path):
    """Open read-only without denying access to the running writer."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # GENERIC_READ, share READ|WRITE|DELETE, OPEN_EXISTING.
    raw = kernel.CreateFileW(str(path), 0x80000000, 0x7, None, 3, 0x80, None)
    if raw == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(raw, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(raw)
        raise
    try:
        return os.fdopen(fd, 'rb', buffering=0)
    except BaseException:
        os.close(fd)
        raise


def _windows_process_started(pid):
    """Creation FILETIME of a live process; never open the process to control it."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    raw = kernel.OpenProcess(0x101000, False, pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
    if not raw:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(raw, *(ctypes.byref(value) for value in times)):
            return None
        if kernel.WaitForSingleObject(raw, 0) != 258:  # WAIT_TIMEOUT, still live
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(raw)


def _windows_lock_held(handle, offset=LOCK_AT):
    """Test whether the writer's exclusive lock is held from a read-only handle."""
    import ctypes
    from ctypes import wintypes

    class Overlapped(ctypes.Structure):
        _fields_ = [('Internal', ctypes.c_size_t), ('InternalHigh', ctypes.c_size_t),
                    ('Offset', wintypes.DWORD), ('OffsetHigh', wintypes.DWORD), ('hEvent', wintypes.HANDLE)]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.DWORD, ctypes.POINTER(Overlapped)]
    kernel.LockFileEx.restype = wintypes.BOOL
    kernel.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.POINTER(Overlapped)]
    kernel.UnlockFileEx.restype = wintypes.BOOL
    section = Overlapped()
    section.Offset = offset
    raw = msvcrt.get_osfhandle(handle.fileno())
    if not kernel.LockFileEx(raw, 0x1, 0, 1, 0, ctypes.byref(section)):  # shared, fail immediately
        error = ctypes.get_last_error()
        if error == 33:  # ERROR_LOCK_VIOLATION
            return True
        raise ctypes.WinError(error)
    if not kernel.UnlockFileEx(raw, 0, 1, 0, ctypes.byref(section)):
        raise ctypes.WinError(ctypes.get_last_error())
    return False


def _lock_held(handle):
    if not fcntl:
        return _windows_lock_held(handle)
    try:
        fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    fcntl.flock(handle, fcntl.LOCK_UN)
    return False


def _owner_record(raw):
    fields = raw.split()
    if len(fields) == 1:  # previous releases wrote a bare PID
        pid, generation, started = fields[0], None, None
    elif len(fields) == 4 and fields[0] == b'v1':
        _, pid, generation, started = fields
        if (len(generation) != 32 or any(c not in b'0123456789abcdef' for c in generation) or
                not started.isdigit() or len(started) > 20 or not raw.endswith(b'\n')):
            return _UNKNOWN_OWNER
        generation = generation.decode('ascii')
        started = int(started)
    else:
        return _UNKNOWN_OWNER
    if not pid.isdigit() or len(pid) > 10 or not 0 < int(pid) <= 0xffffffff:
        return _UNKNOWN_OWNER
    return int(pid), generation, started


def _running_owner(home):
    path = lock_path(home)
    try:
        handle = path.open('rb', buffering=0) if fcntl else _windows_open_probe(path)
    except FileNotFoundError:
        return None
    except OSError:
        return _UNKNOWN_OWNER
    with handle:
        try:
            if not _lock_held(handle):
                if not fcntl and _windows_lock_held(handle, 0):  # older layout locks the PID byte
                    return _UNKNOWN_OWNER
                return None
            raw = handle.read(256)
            owner = _owner_record(raw)
            if owner is _UNKNOWN_OWNER:
                return owner
            pid, _, started = owner
            opened = os.fstat(handle.fileno())
            if not fcntl:
                actual = _windows_process_started(pid)
                if actual is None or (started is not None and actual != started):
                    return _UNKNOWN_OWNER
                # A reused PID cannot have started after its legacy record was written.
                if started is None and actual > _FILETIME_UNIX_EPOCH + opened.st_mtime_ns // 100:
                    return _UNKNOWN_OWNER
            handle.seek(0)
            if handle.read(256) != raw or not _lock_held(handle):
                return _UNKNOWN_OWNER  # owner changed during the sample; do not guess
            current = path.stat()
            if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                return _UNKNOWN_OWNER
            return owner
        except OSError:
            return _UNKNOWN_OWNER


def running(home):
    """A read-only lock probe: running PID, None if stopped, or -1 if unknown."""
    owner = _running_owner(home)
    return -1 if owner is _UNKNOWN_OWNER else None if owner is None else owner[0]


def stop_path(home, generation=None):
    return Path(home) / ('connector.stop' + ('.' + generation if generation is not None else ''))


def request_stop(home):
    """Ask exactly the verified, current lock acquisition to stop (no signal or PID-only marker)."""
    owner = _running_owner(home)
    if owner is None or owner is _UNKNOWN_OWNER or owner[1] is None:
        return False
    path = stop_path(home, owner[1])
    fd, temp = tempfile.mkstemp(prefix='.connector-stop-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(b'stop\n')
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
    return True


def stop_requested(home):
    held = _held.get(lock_path(home).resolve())
    if held is None or held[1] != os.getpid():
        return False
    path = stop_path(home, held[2])
    try:
        with path.open('rb') as marker:
            mine = marker.read(6) == b'stop\n'
    except OSError:
        return False
    if mine:
        try:
            path.unlink()
        except OSError:
            pass
    return mine


def open_log(home):
    """Send this process's output to the connector log (one older copy is kept)."""
    path = Path(home) / 'connector.log'
    path.parent.mkdir(parents=True, exist_ok=True)  # the first start on a machine
    try:
        if path.exists() and path.stat().st_size > LOG_MAX:
            os.replace(str(path), str(path) + '.1')
    except OSError:
        pass
    out = open(str(path), 'a', encoding='utf-8', buffering=1)
    sys.stdout = sys.stderr = out
    return path


# --- what gets started ------------------------------------------------------------------------------------------
def command(connector, python=None):
    python = python or sys.executable
    if os.name == 'nt':
        windowless = Path(python).with_name('pythonw.exe')  # no console window at login
        if windowless.exists():
            python = str(windowless)
    return [str(python), str(Path(connector).resolve()), 'run', '--service']


def carried_env(environ=None):
    environ = os.environ if environ is None else environ
    return {k: environ[k] for k in CARRIED_ENV if environ.get(k)}


def launchd_plist(argv, env, home):
    data = {'Label': LABEL, 'ProgramArguments': argv, 'RunAtLoad': True,
            'KeepAlive': {'SuccessfulExit': False},  # restart after a crash, not after a clean stop or a leave
            'ThrottleInterval': 30, 'ProcessType': 'Background',
            'StandardOutPath': str(Path(home) / 'connector.launchd.log'),
            'StandardErrorPath': str(Path(home) / 'connector.launchd.log')}
    if env:
        data['EnvironmentVariables'] = dict(env)
    return plistlib.dumps(data)


def _vbs(text):
    return '"%s"' % text.replace('"', '""')


def startup_vbs(argv, env):
    """Hidden restart-on-failure supervisor. Clean stop or a removed/replaced script disarms it."""
    generation = STARTUP_HEADER + uuid.uuid4().hex
    lines = [generation, 'Set sh = CreateObject("WScript.Shell")', 'Set env = sh.Environment("Process")',
             'Set fs = CreateObject("Scripting.FileSystemObject")', 'Function LauncherStillInstalled()',
             '  On Error Resume Next', '  LauncherStillInstalled = False',
             '  Set stamp = fs.OpenTextFile(WScript.ScriptFullName, 1, False, -1)',
             '  If Err.Number = 0 Then', '    LauncherStillInstalled = (stamp.ReadLine = %s)' % _vbs(generation),
             '    stamp.Close', '  End If', 'End Function']
    lines.append('env(%s) = %s' % (_vbs(STARTUP_GENERATION), _vbs(generation[len(STARTUP_HEADER):])))
    for k, v in sorted(env.items()):
        lines.append('env(%s) = %s' % (_vbs(k), _vbs(v)))
    cmdline = ' '.join('"%s"' % a for a in argv)
    lines.extend(['Do While LauncherStillInstalled()', '  code = sh.Run(%s, 0, True)' % _vbs(cmdline),
                  '  If code = 0 Then Exit Do', '  WScript.Sleep 30000', 'Loop'])
    return '\r\n'.join(lines) + '\r\n'


def systemd_unit(argv, env):
    def quote(a):
        return '"%s"' % a.replace('\\', '\\\\').replace('"', '\\"')
    lines = ['[Unit]', 'Description=Agent Msg Delivery connector', 'After=network-online.target', '',
             '[Service]', 'ExecStart=%s' % ' '.join(quote(a) for a in argv), 'Restart=on-failure', 'RestartSec=30']
    for k, v in sorted(env.items()):
        lines.append('Environment=%s' % quote('%s=%s' % (k, v)))
    lines += ['', '[Install]', 'WantedBy=default.target', '']
    return '\n'.join(lines)


# --- install / remove / status ----------------------------------------------------------------------------------
def _platform():
    if sys.platform == 'darwin':
        return 'macos'
    if os.name == 'nt':
        return 'windows'
    return 'linux'


def target_path(platform=None):
    platform = platform or _platform()
    if platform == 'macos':
        return Path.home() / 'Library' / 'LaunchAgents' / (LABEL + '.plist')
    if platform == 'windows':
        appdata = os.environ.get('APPDATA') or str(Path.home() / 'AppData' / 'Roaming')
        return Path(appdata) / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs' / 'Startup' / STARTUP_NAME
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'systemd' / 'user' / UNIT


def launcher_current(generation):
    """A tagged Windows Startup child may start only for its installed generation."""
    if len(generation) != 32 or any(c not in '0123456789abcdef' for c in generation):
        return False
    try:
        with target_path('windows').open(encoding='utf-16') as source:
            return source.readline(128).rstrip('\r\n') == STARTUP_HEADER + generation
    except (OSError, UnicodeError):
        return False


def _replace_launcher(path, payload):
    fd, scratch = tempfile.mkstemp(prefix='.connector-startup-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(payload)
            output.flush()
            os.fsync(output.fileno())
        os.replace(scratch, path)
    finally:
        try:
            os.unlink(scratch)
        except FileNotFoundError:
            pass


def _run(argv):
    return subprocess.run(argv, capture_output=True, text=True)


def install(connector, home, platform=None):
    """Write the login item and start it now. Returns lines to print."""
    platform = platform or _platform()
    argv, env, path = command(connector), carried_env(), target_path(platform)
    path.parent.mkdir(parents=True, exist_ok=True)
    out = []
    if platform != 'windows' and request_stop(home):  # managed POSIX service has its own restart operation
        out.append('asked the running connector to stop; the new one takes over')
    if platform == 'macos':
        path.write_bytes(launchd_plist(argv, env, home))
        domain = 'gui/%d' % os.getuid()
        _run(['launchctl', 'bootout', '%s/%s' % (domain, LABEL)])
        r = _run(['launchctl', 'bootstrap', domain, str(path)])
        if r.returncode != 0:
            raise RuntimeError('launchctl bootstrap failed: %s' % (r.stderr.strip() or r.stdout.strip()))
        out.append('installed %s (starts at login, restarts after a crash)' % path)
    elif platform == 'windows':
        _replace_launcher(path, startup_vbs(argv, env).encode('utf-16'))
        out.append('installed %s (runs at Windows sign-in; existing Connector was not stopped)' % path)
        try:
            subprocess.Popen(['wscript.exe', str(path)], close_fds=True)
        except OSError:
            out.append('could not start Windows Script Host now; the current Connector was left alone')
        else:
            out.append('Windows Script Host launch requested; check health later to confirm Connector readiness')
    else:
        path.write_text(systemd_unit(argv, env), encoding='utf-8')
        # restart, not enable --now: on a running unit that does nothing, and the stop request above ends it cleanly
        # (exit 0, which Restart=on-failure does not restart)
        for step in (['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable', UNIT],
                     ['systemctl', '--user', 'restart', UNIT]):
            r = _run(step)
            if r.returncode != 0:
                raise RuntimeError('%s failed: %s' % (' '.join(step), r.stderr.strip()))
        out.append('installed %s (starts at login; for boot without login: loginctl enable-linger)' % path)
    out.append('log: %s' % (Path(home) / 'connector.log'))
    if env:
        out.append('with %s' % ', '.join('%s=%s' % kv for kv in sorted(env.items())))
    return out


def _uptime():
    import ctypes
    kernel = ctypes.WinDLL('kernel32')
    kernel.GetTickCount64.restype = ctypes.c_ulonglong
    return kernel.GetTickCount64() / 1000


def revive(home, now=None, platform=None):
    """Windows: start the connector again when it was ended together with its supervisor, which nothing else notices before
    the next sign-in (2026-12-29: gone for six hours). macOS and Linux do this themselves. Called from a panel's poll, so
    it is cheap and never raises. A connector that was asked to stop has said so ("running": false) and stays stopped."""
    if (platform or _platform()) != 'windows':
        return False
    now = time.time() if now is None else now
    try:
        data = json.loads((Path(home) / 'connector-health.json').read_text(encoding='utf-8'))
        if data['running'] is not True or not GONE_AFTER < now - data['updatedAt']:
            return False
        path, tried = target_path('windows'), Path(home) / REVIVED
        with path.open(encoding='utf-16') as source:     # the login item may belong to another data folder
            ours = str(Path(home) / 'core' / 'connector.py').lower() in source.read(65536).lower()
        # Just after a restart of the computer, the login item is about to start it.
        if not ours or _uptime() < 600 or running(home) is not None:
            return False
        try:
            if abs(now - tried.stat().st_mtime) < REVIVE_EVERY:
                return False
            tried.unlink()
        except FileNotFoundError:
            pass
        os.close(os.open(str(tried), os.O_CREAT | os.O_EXCL | os.O_WRONLY))      # one of several panels does it
        subprocess.Popen(['wscript.exe', str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def remove(home, platform=None):
    platform = platform or _platform()
    path = target_path(platform)
    out = []
    if platform == 'macos':
        _run(['launchctl', 'bootout', 'gui/%d/%s' % (os.getuid(), LABEL)])
    elif platform == 'linux':
        _run(['systemctl', '--user', 'disable', '--now', UNIT])
    if path.exists():
        path.unlink()
        out.append('removed %s' % path)
    else:
        out.append('no login item was installed')
    if request_stop(home):
        out.append('asked the running connector to stop')
    return out


def status(home, platform=None):
    path = target_path(platform)
    pid = running(home)
    return ['connector: %s' % ('running (pid %s)' % pid if pid and pid > 0 else 'ownership unknown' if pid else
                               'not running; start it: connector.py autostart install'),
            'autostart: %s' % ('installed (%s)' % path if path.exists() else
                               'not installed; it will not start after a restart: connector.py autostart install')]
