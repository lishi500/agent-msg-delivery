"""Deliver Auto messages to Perplexity Computer sessions, through Perplexity's own CLI.

Perplexity has no hook that lets a plugin put a message into a session, but its CLI can send a follow-up into one:

    perplexity computer exec --json --resume <session> -      (the message on stdin)

That starts a turn, or, while one runs, joins Computer's own queue. For each session with host=perplexity and Auto on:

1. `perplexity computer session pending` says whether the session waits for a person (an approval, a sign-in, a question).
   Then nothing is sent: a follow-up could count as the answer. An answer that is not understood counts as waiting;
2. the message is reserved (mode "headless") and handed to `exec`, once. What exec reports goes to a file, so a restart of
   the connector neither stops the turn nor loses track of it;
3. `turn.started` -> submitted. A refusal that Perplexity documents as "nothing was sent" (not signed in, out of credits,
   not reachable), before `session.started` -> back to pending, and the session is left alone for a while. Everything else
   -> unknown, never sent again: Perplexity says not to repeat a prompt whose session has started;
4. one message at a time: the next one goes in when that turn has ended. exec is never given a time limit (it would stop
   the agent's work) and never answers an approval.

Every message starts a turn, which costs the account's credits.
Set AGENT_MSG_DELIVERY_NO_PERPLEXITY=1 to turn it off, AGENT_MSG_DELIVERY_PERPLEXITY to name the CLI.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from inbox_store import Refused, StoreError

AFTER = 2            # seconds a message waits first, so that several commands of its sender are done
LOOK = 1             # between looks at what exec has reported
BEAT = 60            # while a turn runs: how often the session is marked as being served
QUEUED_AFTER = 120   # accepted by Perplexity but no turn yet: it stands behind a running one
WAITING = 60         # between questions whether the person has answered
CHECK_WAIT = 60      # seconds `session pending` may take
SILENT = 6 * 3600    # taken up after a restart: a report without any news for this long is given up
FINISH_TRIES, FINISH_RETRY = 4, 3
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SESSION = re.compile(r'[0-9A-Za-z][0-9A-Za-z_-]{5,127}')
ENDS = ('turn.completed', 'turn.failed', 'turn.cancelled', 'error')
# code -> (seconds the session is left alone, what to do). Documented as refused before anything is sent.
REFUSALS = {
    'credits_exhausted': (1800, 'Perplexity is out of credits or over a spending limit; the user looks at the billing page'),
    'sign_in_required': (600, 'the Perplexity CLI is signed out; the user runs: perplexity login'),
    'credentials_rejected': (600, 'the Perplexity CLI is signed out; the user runs: perplexity login'),
    'not_enabled': (3600, 'this Perplexity account may not use the CLI (it needs a paid plan)'),
    'update_required': (1800, 'the Perplexity CLI is too old; run: perplexity update'),
    'auth_unavailable': (120, 'Perplexity is not reachable at the moment'),
    'rate_limited': (300, 'Perplexity asks to slow down'),
    'service_unavailable': (120, 'Perplexity is not reachable at the moment'),
    'privacy_unread': (120, 'Perplexity is not reachable at the moment'),
    'invalid_arguments': (3600, 'the Perplexity CLI does not know this session (deleted, or of another account?) or refused the command'),
    'invalid_request': (3600, 'Perplexity does not know this session (deleted, or of another account?)'),
}


def cli():
    """The start of a Perplexity CLI command, or None. A login item has a short PATH, so its usual places are looked at too."""
    explicit = os.environ.get('AGENT_MSG_DELIVERY_PERPLEXITY')
    if explicit:
        return [explicit]
    found = shutil.which('perplexity')
    if found:
        return [found]
    places = [Path(os.environ.get('LOCALAPPDATA') or '.') / 'perplexity' / 'cli' / 'current' / 'perplexity.exe'] if os.name == 'nt' \
        else [Path.home() / '.local/bin/perplexity', Path('/opt/homebrew/bin/perplexity'), Path('/usr/local/bin/perplexity')]
    return next(([str(p)] for p in places if p.is_file()), None)


def environment():
    """Without the marks of the session this may have been started from: the CLI would take itself for a part of it."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith('PERPLEXITY_TASK_')}


def alive(pid):
    """Is there a process with this number? (After a restart of the connector exec is not its child any more.)"""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            pass
        return True
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) == 0x102  # still running
    finally:
        kernel.CloseHandle(handle)


def nothing_waits(text):
    """Does the answer of `session pending --json` say that the session waits for nobody? Unclear answers say no.
    {"id", "status", "pending", "web_url"}; a session that waits can have "pending": null and only say "blocked"."""
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return (isinstance(data, dict) and isinstance(data.get('status'), str) and data['status'] != 'blocked'
            and 'pending' in data and not data['pending'])


def read_events(path):
    """The events in a report so far. A last line that is still being written is left out."""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return []
    out = []
    for line in raw.split(b'\n')[:-1]:
        try:
            event = json.loads(line.decode('utf-8'))
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get('type'), str):
            out.append(event)
    return out


class Perplexity:
    """One thread per session that has work, so the connector loop never waits for a turn."""

    def __init__(self, folder, log=print, launch=None, pending=None):
        self.folder, self.log = Path(folder), log
        self.launch, self.pending = launch or self._launch, pending or self._pending
        self._lock = threading.Lock()
        self.busy, self.paused = set(), {}
        self.missing, self.resumed = 0.0, False

    # -- the CLI ---------------------------------------------------------------------------------------------
    def _pending(self, exe, session):
        done = subprocess.run([*exe, 'computer', 'session', 'pending', session, '--json'], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=CHECK_WAIT, cwd=str(self.folder),
                              env=environment(), creationflags=NO_WINDOW)
        return done.returncode, done.stdout.decode('utf-8', 'replace')

    def _launch(self, exe, session, text, report):
        """exec reads and writes files, not pipes: it goes on when the connector stops."""
        prompt = report.with_suffix('.txt')
        prompt.write_bytes(text.encode('utf-8'))
        try:
            with open(prompt, 'rb') as given, open(report, 'wb') as out:
                return subprocess.Popen([*exe, 'computer', 'exec', '--json', '--on-interaction', 'fail', '--no-mark-viewed',
                                         '--resume', session, '-'], stdin=given, stdout=out, stderr=subprocess.DEVNULL,
                                        cwd=str(self.folder), env=environment(), creationflags=NO_WINDOW,
                                        start_new_session=os.name != 'nt')
        except OSError:
            self._forget(report)
            raise

    # -- picking work ----------------------------------------------------------------------------------------
    def candidates(self, store, now):
        with store._locked():
            msgs, state = store._load()
        out = []
        for thread, s in state['sessions'].items():
            auto = state['auto'].get(thread) or {}
            if (s.get('host') != 'perplexity' or thread in self.busy or self.paused.get(thread, 0) > now
                    or auto.get('state') != 'active' or auto.get('nativeLease')):
                continue
            read_at = s.get('lastReadAt') if isinstance(s.get('lastReadAt'), (int, float)) else 0
            waiting = [m for m in msgs if m.get('to') == thread and m.get('status') == 'pending' and not m.get('noAuto')
                       and isinstance(m.get('receivedAt'), (int, float)) and m['receivedAt'] > read_at
                       and now - m['receivedAt'] >= AFTER]
            if waiting:
                first = min(waiting, key=lambda m: m.get('seq') or 0)
                out.append((thread, s.get('name'), auto.get('epoch'), first['id']))
        return out

    def tick(self, store, now=None):
        if os.environ.get('AGENT_MSG_DELIVERY_NO_PERPLEXITY'):
            return
        now = time.time() if now is None else now
        if not self.resumed:
            self.resumed = True
            self._take_up(store)
        for thread, name, epoch, mid in self.candidates(store, now):
            self._start(thread, self._deliver, store, thread, name, epoch, mid)

    def _start(self, session, work, *args):
        with self._lock:
            if session in self.busy:
                return
            self.busy.add(session)

        def run():
            try:
                work(*args)
            except Exception as error:  # noqa: BLE001 - never stop the connector
                self.log('perplexity: error %s (%s)' % (type(error).__name__, str(error)[:160]))
                self.paused[session] = time.time() + 60
            finally:
                with self._lock:
                    self.busy.discard(session)

        threading.Thread(target=run, daemon=True).start()

    def _take_up(self, store):
        """After a restart of the connector: follow the turns that were running."""
        for note in sorted(self.folder.glob('*.job')):
            try:
                job = json.loads(note.read_text(encoding='utf-8'))
                session, name, mid, pid = job['session'], job['name'], job['message'], job.get('pid')
            except (OSError, ValueError, KeyError, TypeError):
                continue
            self._start(session, self._follow, store, session, name, mid, note.with_suffix('.ndjson'), None, pid)

    # -- delivering ------------------------------------------------------------------------------------------
    def _pause(self, store, session, name, seconds, why):
        self.paused[session] = time.time() + seconds
        if self._noted(store.set_host_problem, session, why):
            self.log('perplexity: messages for %s wait: %s' % (name, why))

    def _deliver(self, store, session, name, epoch, mid):
        exe = cli()
        if not exe:
            self._pause(store, session, name, 300, 'the Perplexity CLI is not installed here (or set AGENT_MSG_DELIVERY_PERPLEXITY)')
            return
        if not SESSION.fullmatch(session):
            self._pause(store, session, name, 3600, 'its ID is not that of a Perplexity session')
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            code, answer = self.pending(exe, session)
        except (OSError, subprocess.SubprocessError) as error:
            self._pause(store, session, name, 120, 'the Perplexity CLI does not answer (%s)' % type(error).__name__)
            return
        if code:
            try:
                failure = json.loads(answer)
            except ValueError:
                failure = {}
            seconds, why = REFUSALS.get(failure.get('code') if isinstance(failure, dict) else None,
                                        (300, 'the Perplexity CLI failed (exit %d)' % code))
            self._pause(store, session, name, seconds, why)
            return
        if not nothing_waits(answer):
            self._pause(store, session, name, WAITING, 'the session waits for an answer or approval of the user in Perplexity')
            return
        self._noted(store.set_host_problem, session, None)
        report = self.folder / (mid + '.ndjson')
        try:
            held = store.reserve(mid, session, 'headless', epoch=epoch)
        except (Refused, StoreError) as error:
            self.log('perplexity: %s not reserved for %s: %s' % (mid, name, error))
            self.paused[session] = time.time() + 30
            return
        # Written first: after a crash in between, the message is "unknown" in the end, never sent twice.
        job = {'session': session, 'name': name, 'message': mid}
        report.with_suffix('.job').write_text(json.dumps(job), encoding='utf-8')
        try:
            proc = self.launch(exe, session, held['deliveryText'], report)
        except OSError as error:
            self._refused(store, session, name, mid, 300, 'the Perplexity CLI could not be started (%s)' % type(error).__name__)
            self._forget(report)
            return
        report.with_suffix('.job').write_text(json.dumps(dict(job, pid=proc.pid)), encoding='utf-8')
        self._follow(store, session, name, mid, report, proc)

    def _follow(self, store, session, name, mid, report, proc, pid=None):
        """Until exec has ended: record what became of the message, and that the session is being served."""
        begun, beat, state, asked = time.time(), 0.0, 'sent', None
        while True:
            over = proc.poll() is not None if proc else not alive(pid)     # before reading, so that nothing is missed
            events = read_events(report)
            kinds = {e['type'] for e in events}
            now = time.time()
            if 'turn.started' in kinds and state != 'in':
                if state == 'sent':
                    self._finish(store, mid, name, 'submitted')
                else:
                    self._noted(store.host_took, mid)
                state = 'in'
                self.log('perplexity: %s is in %s' % (mid, name))
            elif 'session.started' in kinds and state == 'sent' and now - begun > QUEUED_AFTER:
                self._finish(store, mid, name, 'submitted', 'waits in Perplexity behind a running turn', 'perplexity')
                state = 'queued'
            asked = next((e for e in reversed(events) if e['type'].startswith('interaction.')), None)
            if over or (proc is None and (kinds & set(ENDS) or self._quiet(report, now))):
                break
            if now - beat >= BEAT:
                beat = now
                self._noted(store.snapshot, session, host='perplexity', auto_consumer=True)
            time.sleep(LOOK)
        end = next((e for e in reversed(events) if e['type'] in ENDS), {})
        code = end.get('code') or (end['error'].get('code') if isinstance(end.get('error'), dict) else None)
        if state == 'sent':
            if 'session.started' not in kinds and code in REFUSALS:
                self._refused(store, session, name, mid, *REFUSALS[code])
                self._forget(report)
                return
            else:
                self._finish(store, mid, name, 'unknown', 'Perplexity did not say whether it took the message (%s)' % (code or 'no report'))
                self.paused[session] = time.time() + 60
        elif state == 'queued':
            self.log('perplexity: %s was accepted for %s, but no turn was reported (%s)' % (mid, name, code or 'no report'))
        if code in REFUSALS:
            self._pause(store, session, name, *REFUSALS[code])
        elif asked and asked['type'] == 'interaction.requested':
            self._pause(store, session, name, WAITING, 'the session waits for an answer or approval of the user in Perplexity')
        elif end.get('type') == 'turn.failed':
            self.log('perplexity: the turn for %s in %s failed (%s)' % (mid, name, code or end.get('status')))
        self._forget(report)

    def _noted(self, record, *args, **more):
        """Record something in the inbox. When it is busy too long, that is no reason to stop following a turn."""
        for attempt in range(FINISH_TRIES):
            try:
                return record(*args, **more)
            except Refused as error:
                self.log('perplexity: not recorded: %s' % error)
                return None
            except (StoreError, OSError) as error:
                if attempt + 1 == FINISH_TRIES:
                    self.log('perplexity: not recorded: %s' % error)
                    return None
                time.sleep(FINISH_RETRY)

    @staticmethod
    def _quiet(report, now):
        try:
            return now - report.stat().st_mtime > SILENT
        except OSError:
            return True

    def _refused(self, store, session, name, mid, seconds, why):
        try:
            store.unreserve_headless(mid, session, why, max_refusals=None)
        except (Refused, StoreError) as error:
            self.log('perplexity: %s not sent to %s; %s' % (mid, name, error))
        self._pause(store, session, name, seconds, why)

    @staticmethod
    def _forget(report):
        """The report holds the whole turn; what matters is in the inbox and in Perplexity."""
        for path in (report, report.with_suffix('.txt'), report.with_suffix('.job')):
            try:
                path.unlink()
            except OSError:
                pass

    def _finish(self, store, mid, name, status, why=None, queue=None):
        for attempt in range(FINISH_TRIES):
            try:
                store.finish(mid, status, reason=why, host_queue=queue)
                break
            except Refused as error:
                self.log('perplexity: %s: result not recorded: %s' % (mid, error))
                return
            except (StoreError, OSError) as error:
                if attempt + 1 == FINISH_TRIES:
                    self.log('perplexity: %s: result not recorded: %s' % (mid, error))
                else:
                    time.sleep(FINISH_RETRY)
        if status != 'submitted':
            self.log('perplexity: %s -> %s %s (%s)' % (mid, name, status, why))
