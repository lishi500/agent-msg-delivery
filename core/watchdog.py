#!/usr/bin/env python3
"""Find Auto sessions whose messages are not being delivered, and wake them or raise an alarm.

    watchdog.py                       one check, print what is stuck (no changes)
    watchdog.py --wake                also wake stuck Claude desktop sessions, by link, when nobody is at the computer
    watchdog.py --alarm-to <name>     also tell that session about stuck messages (once per message)
    watchdog.py --loop 60 [...]       repeat every 60 s in the foreground; run it as a visible or background task,
                                      never as a hidden service

A message is stuck when it has waited longer than --after (default 180 s) for a session with Auto on, and nothing
polls that session (see Store.consumer_view): for Claude the desktop app stopped the session's process (idle for
about an hour, or the app keeps only about five Claude Code processes and stopped the least recently used one).

A stopped session is started from inside the app, which changes nothing on screen: the Agent Msg Inbox plugin of any other
running Claude session takes up the request (see ask) and sends it a short message through the app. When none does, the
front desk session is asked to. The stopped session's plugin starts with its process and delivers what is waiting within
seconds. Opening its link instead shows that session's page, so that is only a last resort: nobody has been at the
computer for a while, and the page that was open can be put back afterwards (see hold_wake and park). A wake can also
make the app stop another idle session, so
each session is woken at most once per --cooldown (default 600 s) and at most --max-wakes (default 1) per check.
Codex and legacy sessions cannot be woken from here; they get an alarm only. Nothing is ever redirected to another
session and no message is sent twice: waking only lets the session's own adapter deliver its own queue.

Exit code: 0 nothing stuck, 2 something stuck (after any wake or alarm), 1 error.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_store  # noqa: E402
from inbox_store import Refused, Store, StoreError  # noqa: E402
from cli_encoding import utf8_stdio  # noqa: E402

STATE_NAME = 'watchdog-state.json'
# The desktop app's blank "new session" page. Opening it creates no session. The app is never left there.
PARK_LINK = 'claude://code/new'
PARK_WITHIN = 600   # a wake older than this is not followed by putting the page back
PARK_SETTLE = 3     # seconds on the blank page before a retried wake link
APP_LOG_TAIL = 1 << 20     # bytes; only the last few minutes matter, an older stop shows as a lapsed heartbeat
AWAY = 600          # seconds without a key press or mouse move: nobody is at the computer
LINK_AFTER = 180    # seconds a session must have been stuck before its link is opened: others can start it unseen
ASK_AFTER = 4       # seconds a session must have been stuck before others are asked to start it: a plugin may just be late
ASK_AGAIN = (120, 900, 3600)    # seconds until the next request, while it does not start: each is a message in that session
ASK_FRESH = 60      # a request the connector has not renewed for this long is no longer wanted
UNTAKEN = 15        # seconds a request may wait for a running session before the front desk is told
UNHELPED = 60       # ... and a session may take to start after it
STOP_SETTLE = 5     # the app sometimes stops a session and starts it again within a second
_APP_STOP = re.compile(r'(?:Stopping|Pausing) session (local_[0-9a-f-]+)')
_APP_START = re.compile(r'(?:Warming session|Starting local session|Resuming session|Sending message to session)\b.*?'
                        r'(local_[0-9a-f-]+)')
_APP_FOCUS = re.compile(r'setFocusedSession: sessionId=(null|(?:local|session)_[0-9A-Za-z-]{1,64})')
_APP_LAUNCH = re.compile(r'\] Starting app\b')
SESSION_LINK = re.compile(r'claude://code/continue\?session=local_[0-9A-Za-z-]{1,64}')
LOST_WITHIN = 2 * 3600     # an older lost message may be out of date by now: it stays "result unknown"
LOST_SETTLE = 60           # seconds after a hand-over before it can be called lost (up to 20 s seen, 531 messages)
LOST_AFTER_STOP = 5        # a hand-over this soon after the stop still came from the process that was going away
TRANSCRIPT_TAIL = 64 << 20
_APP_ASK = re.compile(r'Emitted tool permission request (\S+) for (\S+) in session (local_[0-9a-f-]+)')
_APP_ASK_END = re.compile(r'Permission request (\S+) for ')
_APP_TURN = re.compile(r'(?:Mapping internal session|Query completed for session) (local_[0-9a-f-]+)')


def _age(seconds):
    if seconds is None:
        return 'n/a'
    if seconds < 120:
        return '%ds' % seconds
    if seconds < 7200:
        return '%dm' % (seconds // 60)
    return '%.1fh' % (seconds / 3600)


def app_log():
    """The Claude desktop app's own log, or None where its place is not known."""
    if sys.platform == 'win32' and os.environ.get('LOCALAPPDATA'):
        return Path(os.environ['LOCALAPPDATA']) / 'Claude' / 'logs' / 'main.log'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Logs' / 'Claude' / 'main.log'
    return None


def app_stops(path):
    """(stops, started, asks, ends). stops: {local session id: when the desktop app stopped it} for the sessions it has not
    started again since; '*' is the app's own last launch, which every session not in `started` did not survive.
    asks: {local session id: (when, tool)} for the permission prompts nobody has answered yet.
    ends: {local session id or '*': its last stop}, also when it was started again since. A stopped
    session's heartbeat only lapses after CLAUDE_CONSUMER_TTL (180 s); the app's log says it at once. Anything
    unreadable gives nothing, and the heartbeat decides as before."""
    stops, started, asks, ends = {}, set(), {}, {}
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - APP_LOG_TAIL))
            text = f.read().decode('utf-8', 'replace')
    except (OSError, TypeError):
        return stops, started, asks, ends
    for line in text.splitlines():
        stop, start, launch = _APP_STOP.search(line), _APP_START.search(line), _APP_LAUNCH.search(line)
        ask, end, turn = _APP_ASK.search(line), _APP_ASK_END.search(line), _APP_TURN.search(line)
        if end:
            asks = {k: v for k, v in asks.items() if v[2] != end.group(1)}
        elif turn:
            asks.pop(turn.group(1), None)     # it went on, so the prompt was answered
        if not (stop or start or launch or ask):
            continue
        try:
            at = time.mktime(time.strptime(line[:19], '%Y-%m-%d %H:%M:%S'))
        except (ValueError, OverflowError):
            continue
        if launch:
            stops, started, asks = {'*': at}, set(), {}
            ends['*'] = at
        elif ask:
            asks[ask.group(3)] = (at, ask.group(2), ask.group(1))
        elif stop:
            stops[stop.group(1)] = ends[stop.group(1)] = at
            asks.pop(stop.group(1), None)
        else:
            stops.pop(start.group(1), None)
            started.add(start.group(1))
            asks.pop(start.group(1), None)
    return stops, started, asks, ends


def _stopped_at(link, last_poll, now, log):
    """When the app stopped the session behind this link, if it did so after its last poll; else None."""
    if not isinstance(link, str) or 'session=' not in link:
        return None
    sid = link.split('session=', 1)[1]
    stops, started = log[:2]
    at = stops.get(sid)
    if at is None and sid not in started:
        at = stops.get('*')
    # The log has whole seconds, so allow 2 s; a session that polled later than that is running.
    return at if at is not None and now - at >= STOP_SETTLE and (last_poll or 0) < at + 2 else None


def _asking(link, log):
    """(when, tool) of the permission prompt this session is waiting on, else None. It still polls, but it takes no
    message until a person answers: 13 messages waited 3.3 h that way, unreported, on 2026-12-23."""
    ask = log[2].get(link.split('session=', 1)[1]) if isinstance(link, str) and 'session=' in link else None
    return ask[:2] if ask else None


FIRST_BEAT = 90          # switching Auto on starts a new record; whoever serves the session reports in within this time
CODEX_TURN = 2 * 3600    # messages may wait this long behind one that Codex itself has queued (a long turn runs)


def find_stuck(store, now, after):
    """Sessions with Auto on, messages older than `after`, and no live consumer (its heartbeat lapsed, or the desktop
    app's log says it stopped the session), or one that waits on a permission prompt (consumer 'asking')."""
    log = None
    with store._locked():
        msgs, state = store._load()
    out = []
    for thread, s in state['sessions'].items():
        auto = state['auto'].get(thread) or {}
        if (auto.get('state') != 'active' or s.get('spawnRunner') == 'claude-cli'
                or (s.get('spawnRunner') == 'claude-desktop' and not s.get('claudeDesktopReady'))):
            continue  # the spawn runner owns the first Desktop wake; never wake an active CLI through the app
        read_at = s.get('lastReadAt') if isinstance(s.get('lastReadAt'), (int, float)) else 0
        # a message that arrived before the agent's last explicit read (inbox --ack-read) was read, not lost
        waiting = [m for m in msgs if m.get('to') == thread and m.get('status') == 'pending' and not m.get('noAuto')
                   and isinstance(m.get('receivedAt'), (int, float)) and m['receivedAt'] > read_at]
        if not waiting:
            continue
        oldest = min(m['receivedAt'] for m in waiting)
        if now - oldest < after:
            continue
        if any(m.get('to') == thread and m.get('hostQueue') and now - max(
                m['updatedAt'] if isinstance(m.get('updatedAt'), (int, float)) else 0, oldest) < CODEX_TURN for m in msgs):
            continue  # one at a time (codex_headless): the next goes in when Codex has taken the one before
        view = Store.consumer_view(state, thread, now)
        on = auto.get('enabledAt')
        if view['lastPollAt'] is None and isinstance(on, (int, float)) and 0 <= now - on < FIRST_BEAT:
            continue
        link = s.get('link') if isinstance(s.get('link'), str) else None
        if view['consumer'] == 'live':
            if s.get('host') != 'claude':
                continue
            log = log or app_stops(app_log())
            at = _stopped_at(link, view['lastPollAt'], now, log)
            ask = None if at is not None else _asking(link, log)
            if at is None and ask is None:
                continue  # it is polling; a busy session delivers when its turn ends
            when = time.strftime('%H:%M:%S', time.localtime(at if ask is None else ask[0]))
            if ask is None:
                view = dict(view, consumer='stopped', reason='the Claude desktop app stopped this session at %s; open '
                            'it to wake it' % when)
            else:
                view = dict(view, consumer='asking', askedAt=ask[0], reason='it has waited since %s for a person to '
                            'answer a permission prompt (%s)' % (when, ask[1]))
        out.append({'threadId': thread, 'name': s.get('name'), 'host': s.get('host') or 'unknown',
                    'consumer': view['consumer'], 'reason': view['reason'], 'lastPollAt': view['lastPollAt'],
                    'askedAt': view.get('askedAt'),
                    'tookAt': max([m['hostTookAt'] for m in msgs if m.get('to') == thread
                                   and isinstance(m.get('hostTookAt'), (int, float))], default=0),
                    'link': link, 'pending': len(waiting), 'oldestAt': oldest,
                    'messageIds': [m['id'] for m in sorted(waiting, key=lambda m: m.get('seq') or 0)]})
    out.sort(key=lambda r: r['oldestAt'])
    return out


def _in_transcript(thread, message_id):
    """Whether this Claude conversation's own record mentions the message; None when the record cannot be read."""
    root = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'
    try:
        paths = list(root.glob('*/%s.jsonl' % thread)) if re.fullmatch(r'[0-9A-Za-z-]+', thread) else []
        for path in paths:
            with open(path, 'rb') as f:
                f.seek(max(0, f.seek(0, os.SEEK_END) - TRANSCRIPT_TAIL))
                wanted, tail = message_id.encode(), b''
                while True:
                    chunk = f.read(1 << 20)     # in pieces: this runs when the computer is short of memory
                    if not chunk:
                        break
                    if wanted in tail + chunk:
                        return True
                    tail = chunk[-len(wanted):]
    except OSError:
        return None
    return False if paths else None


def recover_lost(store, state, now, out=print):
    """Queue again the Auto messages a Claude session never got. When the desktop app stops a session, its plugin can
    hand over one more message in the last second, and that message dies with the process (2026-12-22 22:33, 12-23 04:29).
    Proof is needed, as a message must not arrive twice: the app stopped the session around or after the hand-over, and
    the conversation's own record, which holds every message it took, does not mention it. Without a stop nothing is
    proved, whatever the result says: a Claude plugin before 0.9.5 hands over while the session is busy, and the message
    then waits in the app, unrecorded, for up to 2 h; and a hand-over the plugin reported as unknown has arrived all the
    same (36128c50d1c7, 2026-12-20)."""
    checked = state.setdefault('lostChecked', {})
    with store._locked():
        msgs, st = store._load()
    log, back = None, []
    for m in msgs:
        attempt = m.get('attempt') or {}
        at = attempt.get('at')
        if m.get('status') not in ('submitting', 'unknown') or attempt.get('mode') != 'auto' or m.get('toHost') != 'claude' \
                or not isinstance(at, (int, float)) or not LOST_SETTLE <= now - at < LOST_WITHIN:
            continue
        key = '%s:%d' % (m['id'], at)
        if key in checked:
            continue
        log = log or app_stops(app_log())
        link = (st['sessions'].get(m['to']) or {}).get('link') or m.get('toLink') or ''
        sid = link.split('session=', 1)[1] if 'session=' in link else None
        if max(log[3].get(sid, 0), log[3].get('*', 0)) < at - LOST_AFTER_STOP:
            continue    # its process may still have it
        found = _in_transcript(m['to'], m['id'])
        checked[key] = now
        if found is not False:
            continue
        try:
            store.requeue_lost(m['id'], at, 'the session was stopped before it took this message', now=now)
        except (Refused, StoreError) as error:
            out('  -> lost message %s not queued again: %s' % (m['id'], error))
            continue
        back.append(m['id'])
        out('  -> lost message %s to %s queued again' % (m['id'], m.get('toName')))
    return back


def load_state(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(path, data):
    """The connector and every send.py write this file: each through a temp file of its own, and keeping wakes the other
    recorded meanwhile, so that one session is not woken twice within its cooldown."""
    wakes = data.get('wakes') if isinstance(data.get('wakes'), dict) else {}
    others, oldest = load_state(path).get('wakes'), time.time() - 86400
    for thread, at in (others.items() if isinstance(others, dict) else ()):
        if isinstance(at, (int, float)) and at > max(wakes.get(thread, 0), oldest):
            wakes = data.setdefault('wakes', wakes)
            wakes[thread] = at
    fd, tmp = tempfile.mkstemp(prefix='.%s-' % path.stem, dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:     # Windows: another process has it open at this moment
                if attempt == 4:
                    raise
                time.sleep(0.05)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def open_link(link):
    """Open a claude:// link without a shell. Returns True if the OS accepted it."""
    if link != PARK_LINK and not (isinstance(link, str) and SESSION_LINK.fullmatch(link)):
        return False
    if sys.platform == 'win32':
        argv = ['rundll32.exe', 'url.dll,FileProtocolHandler', link]
    elif sys.platform == 'darwin':
        argv = ['/usr/bin/open', link]
    else:
        argv = ['xdg-open', link]
    try:
        return subprocess.run(argv, timeout=15, capture_output=True).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def idle_seconds():
    """Seconds since the last key press or mouse move on this computer, or None where that is not known."""
    try:
        if sys.platform == 'win32':
            import ctypes

            class LastInput(ctypes.Structure):
                _fields_ = [('size', ctypes.c_uint32), ('tick', ctypes.c_uint32)]
            info = LastInput(ctypes.sizeof(LastInput))
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return None
            return ((ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000.0
        if sys.platform == 'darwin':
            text = subprocess.run(['/usr/sbin/ioreg', '-c', 'IOHIDSystem', '-d', '4'], timeout=5,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode('utf-8', 'replace')
            found = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', text)
            return int(found.group(1)) / 1e9 if found else None
    except (OSError, AttributeError, ValueError, subprocess.SubprocessError):
        pass
    return None


def full_screen():
    """Whether a film, a game or a presentation fills the screen (Windows says so; elsewhere False)."""
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        state = ctypes.c_int()
        return ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0 and state.value in (2, 3, 4)
    except (OSError, AttributeError):
        return False


def screen_off():
    """Whether the display is switched off (Windows says so; elsewhere False). The Claude app then changes to the page of
    a wake link but does not start its session (12 of 12 links, 2026-12-21 to 24)."""
    if sys.platform != 'win32':
        return False
    try:
        import ctypes
        import threading

        class Guid(ctypes.Structure):
            _fields_ = [('a', ctypes.c_uint32), ('b', ctypes.c_uint16), ('c', ctypes.c_uint16), ('d', ctypes.c_ubyte * 8)]

        class Setting(ctypes.Structure):
            _fields_ = [('guid', Guid), ('size', ctypes.c_uint32), ('data', ctypes.c_uint32)]
        callback = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Setting))

        class Subscribe(ctypes.Structure):
            _fields_ = [('callback', callback), ('context', ctypes.c_void_p)]
        states, told = [], threading.Event()

        def tell(_context, _type, setting):
            states.append(setting[0].data)
            told.set()
            return 0
        # GUID_CONSOLE_DISPLAY_STATE: Windows tells every new subscriber the current state at once (0 off, 1 on, 2 dimmed)
        guid = Guid(0x6fe69556, 0x704a, 0x47a0, (ctypes.c_ubyte * 8)(0x8f, 0x24, 0xc2, 0x8d, 0x93, 0x6f, 0xda, 0x47))
        subscribe, handle = Subscribe(callback(tell), None), ctypes.c_void_p()
        power = ctypes.WinDLL('powrprof')
        power.PowerSettingRegisterNotification.argtypes = [ctypes.POINTER(Guid), ctypes.c_uint32,
                                                           ctypes.POINTER(Subscribe), ctypes.POINTER(ctypes.c_void_p)]
        power.PowerSettingUnregisterNotification.argtypes = [ctypes.c_void_p]
        if power.PowerSettingRegisterNotification(ctypes.byref(guid), 2, ctypes.byref(subscribe), ctypes.byref(handle)):
            return False
        told.wait(1)
        power.PowerSettingUnregisterNotification(handle)     # returns after a callback that is still running
        return bool(states) and states[-1] == 0
    except (OSError, AttributeError, ValueError):
        return False


# --- starting a session from inside the app ---------------------------------------------------------------------------
# One small file per stopped session in <inbox>/wake: <session>.ask (wanted), .taken (a plugin is at it), .done (its result).
# Renaming a file succeeds for one process only, so one plugin takes it and one message is sent.
ASK_ID = re.compile(r'local_[0-9A-Za-z-]{1,64}')


def _ask_file(root, sid, kind):
    if not (isinstance(sid, str) and ASK_ID.fullmatch(sid)):
        raise ValueError('not a desktop session id')
    return Path(root) / 'wake' / ('%s.%s' % (sid, kind))


def ask(root, sid, name, now):
    """Ask the running Claude sessions to start this one; replaces an earlier request and its result."""
    drop_ask(root, sid)
    path = _ask_file(root, sid, 'ask')
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps({'session': sid, 'name': name, 'at': now, 'tries': 0}), encoding='utf-8')
    os.utime(tmp, (now, now))
    os.replace(tmp, path)


def drop_ask(root, sid):
    for kind in ('ask', 'taken', 'done'):
        try:
            _ask_file(root, sid, kind).unlink()
        except OSError:
            pass


def ask_view(root, sid):
    """(state, result): 'waiting', 'taken', 'started' or 'failed'; (None, None) without a request."""
    try:
        done = json.loads(_ask_file(root, sid, 'done').read_text(encoding='utf-8'))
        return ('started' if done.get('ok') else 'failed'), done
    except (OSError, ValueError):
        pass
    for kind, name in (('taken', 'taken'), ('ask', 'waiting')):
        if _ask_file(root, sid, kind).exists():
            return name, None
    return None, None


def desktop_wake_can_retry(root, sid, now):
    """Do not replace a fresh request, an in-flight claim, or a confirmed native handoff."""
    state, _ = ask_view(root, sid)
    if state in (None, 'failed'):
        return True
    if state == 'started':
        return False
    try:
        kind = 'ask' if state == 'waiting' else 'taken'
        age = now - _ask_file(root, sid, kind).stat().st_mtime
    except OSError:
        return False  # another helper may have just claimed or completed it
    return age > (ASK_FRESH if state == 'waiting' else 2 * ASK_FRESH)


def claim_ask(root, own, now=None):
    """For a running session's plugin: take one request to start another session, or None."""
    now = time.time() if now is None else now
    try:
        paths = sorted((Path(root) / 'wake').glob('local_*.ask'))
    except OSError:
        return None
    for path in paths:
        if path.stem == own or not ASK_ID.fullmatch(path.stem):
            continue
        taken = path.with_suffix('.taken')
        try:
            if abs(now - path.stat().st_mtime) > ASK_FRESH:
                continue
            os.rename(path, taken)
            row = json.loads(taken.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue        # another session took it
        return {'session': path.stem, 'name': row.get('name')}
    return None


def answer_ask(root, sid, ok, detail='', by=None, now=None):
    """The plugin's result. One that could not send leaves the request to another session, up to three times."""
    now = time.time() if now is None else now
    taken = _ask_file(root, sid, 'taken')
    try:
        row = json.loads(taken.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False        # no longer wanted
    row.update(ok=bool(ok), detail=str(detail)[:200], by=by, answeredAt=now, tries=int(row.get('tries') or 0) + 1)
    taken.write_text(json.dumps(row), encoding='utf-8')
    os.utime(taken, (now, now))
    os.replace(taken, taken.with_suffix('.done' if ok or row['tries'] >= 3 else '.ask'))
    return True


def _tell_ask(book, name, done, out):
    if done and not book.get('told'):
        book['told'] = True
        out('  -> %s: %s by %s without opening it (%s)' % (name, 'started' if done.get('ok') else 'could not be started',
                                                         done.get('by') or 'another session', done.get('detail') or 'no detail'))


def _ask_for(store, state, r, since, now, may_ask, out):
    """Keep the request for a stuck session going. Returns its state, and whether the front desk has to step in."""
    root, sid = store.root, r['link'].split('session=', 1)[1]
    book = state.setdefault('asks', {}).setdefault(r['threadId'], {'count': 0, 'at': 0, 'session': sid, 'name': r['name']})
    view, done = ask_view(root, sid)
    if now - since >= ASK_AFTER and may_ask and view != 'waiting' and (
            not book['count'] or now - book['at'] >= ASK_AGAIN[min(book['count'], len(ASK_AGAIN)) - 1]):
        ask(root, sid, r['name'], now)
        book.update(count=book['count'] + 1, at=now, told=False)
        return 'waiting', False, True
    if view == 'waiting':
        try:
            os.utime(_ask_file(root, sid, 'ask'), (now, now))
        except OSError:
            pass            # taken this moment
    _tell_ask(book, r['name'], done, out)
    waited = now - book['at'] if book['count'] else 0
    return view, view == 'failed' or waited >= (UNTAKEN if view == 'waiting' else UNHELPED), False


ASK_TEXT = {None: 'nothing has started it yet', 'waiting': 'no running Claude session here has taken up starting it',
            'taken': 'another session is starting it', 'started': 'another session sent it a message, and it still does not poll',
            'failed': 'another session could not start it'}


SCREEN_OFF = 'the screen is off, and the Claude app starts no session from a link then'


def hold_wake(stuck_for):
    """Why the session's link must not be opened, or None. The link changes the page the app shows. Until 2026-12-25 a
    pause of 20 to 60 s was enough, and the app was often left on its "new session" page: people who only read or thought
    for a minute were thrown off their conversation about 50 times in five days. So: never while someone may be there, and
    only when the page that is open can be put back."""
    if screen_off():
        return SCREEN_OFF
    idle = idle_seconds()
    if idle is None or idle < AWAY:
        return 'someone may be using this computer'
    if full_screen():
        return 'a full-screen app is in use'
    if not (on_screen(app_log()) or '').startswith('local_'):
        return 'the page the Claude app shows could not be put back afterwards'
    return 'it can still be started without changing the page' if stuck_for < LINK_AFTER else None


def on_screen(path):
    """The id of the session the desktop app shows (local_..., or session_... for a cloud session); None for a page without a session; '' when not known."""
    try:
        with open(path, 'rb') as f:
            f.seek(max(0, f.seek(0, os.SEEK_END) - APP_LOG_TAIL))
            found = _APP_FOCUS.findall(f.read().decode('utf-8', 'replace'))
    except (OSError, TypeError):
        return ''
    return '' if not found else None if found[-1] == 'null' else found[-1]


def wake(state, thread, link, now, retry=False):
    """Open the session's page, and note which page was open before (state['home']) so that park can bring it back."""
    before = on_screen(app_log())
    pending = [t for t, at in state.get('wakes', {}).items() if isinstance(at, (int, float))
               and 0 <= now - at < PARK_WITHIN and state.get('parked', {}).get(t) != at]
    # A link to the page that is already open starts nothing, so go by the blank page then too.
    if not _retry_wake(link, retry or before == link.split('session=', 1)[1]):
        return False
    home = state.get('home')
    if not (pending and isinstance(home, dict) and before in home.get('woken', [])):
        home = state['home'] = {'session': before, 'woken': []}      # else: still on the page of an earlier wake
    home['woken'] = home['woken'] + [link.split('session=', 1)[1]]
    state.setdefault('wakes', {})[thread] = now
    return True


def _how_to_start(link):
    """What the front desk can do. Never the link: it would take the page from whoever is at the computer."""
    if not (link and link.startswith('claude://') and 'session=' in link):
        return ''
    return (' Start it now: send that session a short message from the Claude desktop app (session id %s); its waiting '
            'messages follow. Do not open its link: that changes the page the user is on.' % link.split('session=', 1)[1])


def park(store, state, now, out=print, more=False):
    """After a wake by link worked, or as soon as someone is back at the computer, bring back the page that was open
    before. Once per wake; while `more` sessions wait to be woken, only when someone is back. Someone who has moved to
    another page since is left alone."""
    parked = state.setdefault('parked', {})
    due = {t: at for t, at in state.get('wakes', {}).items()
           if isinstance(at, (int, float)) and 0 <= now - at < PARK_WITHIN and parked.get(t) != at}
    if not due:
        return False
    with store._locked():
        _, st = store._load()
    polled = {t: Store.consumer_view(st, t, now)['lastPollAt'] for t in due}
    idle = idle_seconds()
    back = [t for t, at in due.items() if (not more and (polled[t] or 0) > at)
            or (idle is not None and now - at > idle + 1)]
    if not back:
        return False
    home = state.get('home') if isinstance(state.get('home'), dict) else {}
    woken, before, shown = home.get('woken') or [], home.get('session'), on_screen(app_log())
    link = None
    if before and before.startswith('local_') and shown != before and (shown == '' or shown in woken):
        link = 'claude://code/continue?session=%s' % before
    if link and not open_link(link):
        return False
    for t in back:
        parked[t] = due[t]
    if link:
        out('  -> put the desktop app back on the page it was on')
    return bool(link)


def _retry_wake(link, retry):
    """Open a wake link. On a retry (an earlier link in this stretch did not start it), first move the app to its blank
    page: the app may already show that session's page while it is stopped, and then its link starts nothing (12-22
    09:12, after the app restarted on that page). Opening a session from another page does start it."""
    if retry and open_link(PARK_LINK):
        time.sleep(PARK_SETTLE)
    return open_link(link)


def check(store, args, state, now, out=print):
    if args.wake:
        try:
            recover_lost(store, state, now, out)
        except Exception as error:  # noqa: BLE001 - an extra; it must not keep a session from being woken
            out('  -> lost message check failed: %s' % type(error).__name__)
    stuck = find_stuck(store, now, args.after)
    wakes = state.setdefault('wakes', {})
    alarmed = state.setdefault('alarmed', {})
    since = state.setdefault('stuckSince', {})   # thread -> when this stretch of being stuck began
    for k in [k for k in since if k not in {r['threadId'] for r in stuck}]:
        del since[k]
    if args.wake:
        asks = state.setdefault('asks', {})
        for k in [k for k in asks if k not in since]:
            book = asks.pop(k)
            _tell_ask(book, book.get('name') or k[:12], ask_view(store.root, book['session'])[1], out)
            drop_ask(store.root, book['session'])            # it runs again
    woke, asked = 0, False
    for r in stuck:
        since.setdefault(r['threadId'], now)
        poll = r['lastPollAt']
        out('STUCK %s (%s): %d waiting, oldest %s; consumer=%s, last poll %s ago; %s' % (
            r['name'], r['host'], r['pending'], _age(int(now - r['oldestAt'])), r['consumer'],
            _age(int(now - poll)) if poll else 'n/a', r['reason'] or ''))
        r['action'] = 'reported'
        asking = r['consumer'] == 'asking'
        if asking:
            r['action'] = 'none; only a person can answer it'     # never answered, and never brought to the front, here
        elif args.wake and r['host'] == 'claude' and SESSION_LINK.fullmatch(r['link'] or ''):
            view, desk, new = _ask_for(store, state, r, since[r['threadId']], now, not asked, out)
            asked = asked or new
            last = wakes.get(r['threadId'], 0)
            # A link can get lost while the app's main process is stalled (2026-12-21 18:23, under memory pressure), so
            # try again sooner at first; after that, keep to the cooldown, as each wake brings the app to the front.
            early = getattr(args, 'first_retry', None)
            cooldown = min(early, args.cooldown) if early and now - since[r['threadId']] < args.cooldown else args.cooldown
            held = hold_wake(now - since[r['threadId']])
            if held and held != SCREEN_OFF and now - last < cooldown:
                held = None                         # woken just now: say that
            if woke >= args.max_wakes:
                r['action'] = 'wake deferred (one wake per check)'
            elif held:
                r['held'], r['desk'] = held, desk
                r['action'] = '%s; its link is not opened: %s' % (ASK_TEXT[view], held)
            elif now - last < cooldown:
                r['action'] = 'woken %s ago; waiting' % _age(int(now - last))
            elif wake(state, r['threadId'], r['link'], now, last >= since[r['threadId']]):
                woke += 1
                r['action'] = 'woken (opened %s%s)' % (
                    r['link'], ' after the blank page' if last >= since[r['threadId']] else '')
            else:
                r['action'] = 'wake failed (could not open the link)'
        elif args.wake and r['host'] == 'perplexity':
            r['action'] = 'the connector hands it over with the Perplexity CLI: %s' % r['reason']
        elif args.wake and r['host'] == 'codex':
            r['action'] = 'the connector queues it in Codex and wakes the Codex app (no panel needed)'
        elif args.wake:
            r['action'] = 'cannot wake a %s session from here' % r['host']
        out('  -> %s' % r['action'])
        alarm_after = getattr(args, 'alarm_after', None) or 0
        dark = bool(r.get('desk'))      # no other session did it, so the front desk is told without waiting longer
        # Codex takes one message per turn, so the others wait as long as that turn runs. When it has just taken one,
        # delivery works: count from then (2026-12-26: a false alarm in the seconds before the next one was queued).
        due = dark or now - max(r['oldestAt'], r.get('tookAt') or 0) >= alarm_after
        if due and args.wake and r['host'] == 'claude' and r['link']:
            # A wake usually brings it back within seconds (2026-12-20: two sessions, both working, their
            # heartbeat had lapsed). Alarm only when it has stayed stuck, through the wakes, for alarm_after.
            due = dark or now - since[r['threadId']] >= alarm_after
        if args.alarm_to and args.alarm_to != r['name'] and due:
            # one alarm per prompt, kept apart from the messages': if the session is stopped later, that alarms too
            ids = ['ask:%s:%d' % (r['threadId'], r['askedAt'])] if asking else r['messageIds']
            fresh = [i for i in ids if i not in alarmed]
            if fresh:
                text = ('[Agent Msg Delivery watchdog] %s (%s) has Auto on but %s: %d message(s) waiting, '
                        'oldest %s. Reason: %s. Action: %s.%s' % (
                            r['name'], r['host'], 'takes no messages' if asking else 'nothing is polling it',
                            r['pending'], _age(int(now - r['oldestAt'])), r['reason'], r['action'],
                            ' Tell the user: they can answer it on that session\'s page, on this computer or their phone. '
                            'Do not answer it for them.' if asking else _how_to_start(r['link'])))
                try:
                    store.add('watchdog', text, to=args.alarm_to, now=now)
                    for i in fresh:
                        alarmed[i] = now
                    out('  -> alarm sent to %s' % args.alarm_to)
                except (Refused, StoreError) as error:
                    out('  -> alarm to %s not sent: %s' % (args.alarm_to, error))
    # forget old bookkeeping
    for book in (wakes, alarmed, state.get('parked', {}), state.get('lostChecked', {})):
        for k in [k for k, t in book.items() if not isinstance(t, (int, float)) or now - t > 7 * 86400]:
            del book[k]
    # A Codex session, or one that waits for a person, gets no wake link, so it does not hold this up;
    # neither does one whose link must not be opened.
    to_wake = [r for r in stuck if r['host'] == 'claude' and r['consumer'] != 'asking' and not r.get('held')]
    if args.wake and getattr(args, 'park', False):
        park(store, state, now, out, more=bool(to_wake))
    if not stuck:
        out('ok: no Auto session has messages waiting over %s without a live consumer' % _age(args.after))
    return stuck


def main(argv=None):
    utf8_stdio()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--after', type=float, default=180, help='seconds a message may wait before it counts (default 180)')
    p.add_argument('--wake', action='store_true', help='open stuck Claude desktop sessions to wake them')
    p.add_argument('--cooldown', type=float, default=600, help='seconds between wakes of one session (default 600)')
    p.add_argument('--max-wakes', type=int, default=1, help='wakes per check (default 1)')
    p.add_argument('--alarm-to', help='session to tell about stuck messages (once per message)')
    p.add_argument('--loop', type=float, help='repeat every N seconds (>= 15) in the foreground')
    p.add_argument('--json', action='store_true')
    args = p.parse_args(argv)
    if args.loop is not None and args.loop < 15:
        p.error('--loop must be at least 15 seconds')
    runtime = inbox_store.default_runtime()
    store = Store(runtime)
    path = Path(runtime) / STATE_NAME
    while True:
        now = time.time()
        state = load_state(path)
        try:
            lines = []
            stuck = check(store, args, state, now, out=(lines.append if args.json else print))
            save_state(path, state)
        except (StoreError, OSError) as error:
            print('watchdog error: %s' % error, file=sys.stderr)
            if args.loop is None:
                return 1
            stuck = None
        if args.json and stuck is not None:
            print(json.dumps({'at': now, 'stuck': stuck}, ensure_ascii=False))
        if args.loop is None:
            return 2 if stuck else 0
        sys.stdout.flush()
        time.sleep(args.loop)


if __name__ == '__main__':
    sys.exit(main())
