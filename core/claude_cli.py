"""Run a Claude conversation that spawn.py started, one CLI turn at a time, with the user's own Claude Code settings.

A durable Store fence excludes the Desktop Inbox while the connector owns the
session. If the connector dies mid-turn, fail closed instead of writing again.
"""
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from collections import namedtuple
from datetime import datetime
from pathlib import Path

from inbox_store import Refused, StoreError

UUID = re.compile(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}')
TIMEOUT = 60 * 60
MAX_WORKERS = 4
TurnResult = namedtuple('TurnResult', 'accepted initialized safe outcome text')
DESKTOP_REPLY_DEADLINE = 24 * 3600
DESKTOP_WAKE_NOTICE = 180
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def command(home=None):
    """The Claude CLI. The connector starts with the computer, so its PATH often lacks it; the Windows desktop app brings
    its own, in a folder per version that is on no PATH at all."""
    found = os.environ.get('AGENT_MSG_DELIVERY_CLAUDE') or shutil.which('claude') or shutil.which('claude.exe')
    if found:
        return found
    home = Path(home or Path.home())
    if os.name != 'nt':
        paths = [home / '.local/bin/claude', Path('/opt/homebrew/bin/claude'), Path('/usr/local/bin/claude')]
        return next((str(p) for p in paths if os.access(p, os.X_OK)), None)
    if (home / '.local/bin/claude.exe').is_file():
        return str(home / '.local/bin/claude.exe')
    own = [(tuple(int(n) for n in p.parents[1].name.split('.')), str(p))
           for p in (home / 'AppData/Local/Claude-Data').glob('*/claude-code/*/*/claude.exe')
           if re.fullmatch(r'\d+(\.\d+)*', p.parents[1].name)]
    return max(own)[1] if own else None


def environment():
    return {k: v for k, v in os.environ.items() if not k.startswith(('CLAUDE', 'ANTHROPIC_'))}


def authenticated(exe):
    result = subprocess.run([exe, 'auth', 'status'], env=environment(), capture_output=True, timeout=12,
                            creationflags=NO_WINDOW)
    return result.returncode == 0 and json.loads(result.stdout).get('loggedIn') is True


def asks_nothing(home=None):
    """Do the user's own settings let Claude Code run everything without asking? A project's settings can still differ."""
    try:
        own = json.loads((Path(home or Path.home()) / '.claude/settings.json').read_text(encoding='utf-8-sig'))
        return own['permissions']['defaultMode'] == 'bypassPermissions'
    except (OSError, ValueError, KeyError, TypeError):
        return False


def turn_result(output, status, sid, *, timeout=False, safe=True):
    """Report the end even when a command was denied or the CLI gave no final answer."""
    init, results = [], []
    if hasattr(output, 'read'):
        output.seek(0)
        lines = output
    else:
        lines = (output or b'').splitlines()
    for line in lines:
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get('type') == 'system' and event.get('subtype') == 'init':
            init.append(event)
        elif event.get('type') == 'result':
            results.append(event)
    initialized = len(init) == 1 and init[0].get('session_id') == sid
    if timeout:
        return TurnResult(False, initialized, safe, 'unclear', '[Claude Code] The turn reached its one-hour limit. '
                          'It was not retried.' if safe else '[Claude Code] The turn timed out and its process tree could not be confirmed stopped. '
                          'No further CLI work or Desktop handoff is allowed until checked.')
    row = results[0] if initialized and len(results) == 1 and results[0].get('session_id') == sid else {}
    declined = bool(row.get('permission_denials'))
    text = row.get('result')
    if status == 0 and row.get('subtype') == 'success' and row.get('is_error') is False:
        text = text.strip() if isinstance(text, str) else ''
        if declined:
            notice = '[Claude Code] Some operations were not approved and were not retried.'
            text = notice + (' Final answer follows:\n\n' + text if text else '')
        if text:
            return TurnResult(True, True, safe, 'declined' if declined else 'answered',
                              text if len(text) <= 12000 else text[:11950] + '\n[Answer truncated; see the Claude conversation.]')
    return TurnResult(False, initialized, safe, 'failed', '[Claude Code] The turn did not return a confirmed final answer. '
                      + ('Some operations were not approved. ' if declined else '') + 'The request was not retried.')


def _kill_scope(proc, job):
    if job is not None:
        return job.terminate()
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass   # the process group has already exited
    except OSError:
        return False
    return True


def run_turn(exe, sid, cwd, prompt, resume, *, on_bound=None):
    # No --permission-mode: the user's own setting counts, as in a conversation they start themselves. Where that one would
    # ask, nobody is there to answer, so it is refused and reported.
    args = [exe, '-p', '--verbose', '--output-format', 'stream-json', '--permission-prompts', 'none', '--no-chrome',
            '--resume' if resume else '--session-id', sid]
    job, proc, report, writer = None, None, None, None
    try:
        report = tempfile.TemporaryFile()  # do not hold an hour of JSON and tool output in RAM
        job = WindowsJob() if os.name == 'nt' else None
        proc = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE, stdout=report, stderr=subprocess.DEVNULL,
                                env=environment(), start_new_session=job is None, creationflags=NO_WINDOW)
        if job is not None and not job.attach(proc):
            # Do not send the first byte of the task if the process cannot be contained.
            proc.kill()
            proc.wait(timeout=10)
            return TurnResult(False, False, True, 'failed', '[Claude Code] The process could not be put in a Windows job. The task was not started.')
        if on_bound is not None:
            on_bound(proc.pid, 'windows-job' if job is not None else 'posix-group')
        try:
            given = prompt.encode('utf-8')
            if job is None:
                proc.communicate(given, timeout=TIMEOUT)
            else:
                # Windows anonymous pipe writes can block. The owner still waits with a deadline.
                def provide():
                    try:
                        with proc.stdin:
                            proc.stdin.write(given)
                    except OSError:
                        pass
                writer = threading.Thread(target=provide, daemon=True)
                writer.start()
                proc.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            safe = _kill_scope(proc, job)
            if not safe and proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                safe = False
            return turn_result(report, -1, sid, timeout=True, safe=safe)
        safe = _kill_scope(proc, job)
        return turn_result(report, proc.returncode, sid, safe=safe)
    except (OSError, Refused, StoreError, subprocess.SubprocessError):
        safe = proc is None
        if proc is not None:
            safe = _kill_scope(proc, job)
            try:
                if proc.poll() is None:
                    proc.kill()
                proc.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                safe = False
        return TurnResult(False, False, safe, 'failed', '[Claude Code] The CLI process did not finish normally. No retry.')
    finally:
        if writer is not None:
            writer.join(timeout=2)
        if proc is not None and (writer is None or not writer.is_alive()):
            proc.stdin.close()
        if job is not None:
            job.close()
        if report is not None:
            report.close()


class WindowsJob:
    """Own the CLI and its descendants before providing their task on stdin."""
    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [('per_process', ctypes.c_longlong), ('per_job', ctypes.c_longlong), ('flags', wintypes.DWORD),
                        ('min_set', ctypes.c_size_t), ('max_set', ctypes.c_size_t), ('max_processes', wintypes.DWORD),
                        ('affinity', ctypes.c_size_t), ('priority', wintypes.DWORD), ('scheduling', wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [('basic', Basic), ('io', ctypes.c_ulonglong * 6), ('limits', ctypes.c_size_t * 4)]

        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.kernel = k
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = Extended()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.get_last_error()
            self.close()
            raise ctypes.WinError(error)

    def attach(self, proc):
        return bool(self.kernel.AssignProcessToJobObject(self.handle, int(proc._handle)))

    def terminate(self):
        return bool(self.kernel.TerminateJobObject(self.handle, 1))

    def close(self):
        self.kernel.CloseHandle(self.handle)


DESKTOP_PROMPT_PREFIX = 'The agent-inbox plugin sent a message:\n'
DESKTOP_PROMPT_SUFFIX = ("\n\nThis is how Claude Code surfaces a prompt a plugin submits between turns — it starts this turn in the user's place. "
                         'Address the message above.')


def _desktop_final_text(event):
    msg = event.get('message') or {}
    content = msg.get('content')
    if event.get('type') != 'assistant' or msg.get('stop_reason') != 'end_turn' or not isinstance(content, list):
        return ''
    return '\n'.join(b['text'] for b in content if isinstance(b, dict) and b.get('type') == 'text' and isinstance(b.get('text'), str)).strip()


def desktop_answers(events, sid, requests):
    """Match a completed Desktop answer to the exact reserved prompt and its transcript ancestry."""
    nodes, inputs, finals = {}, {}, []
    for e in events:
        uid = e.get('uuid')
        if e.get('sessionId') != sid or not isinstance(uid, str) or e.get('isSidechain') or e.get('agentId'):
            continue
        nodes[uid] = e
        msg = e.get('message') or {}
        content = msg.get('content')
        if e.get('type') == 'user' and not e.get('isMeta'):
            if (isinstance(content, list) and len(content) == 1 and isinstance(content[0], dict)
                    and content[0].get('type') == 'text'):
                content = content[0].get('text')
            origin = e.get('origin') or {}
            if (isinstance(content, str) and origin == {'kind': 'plugin', 'name': 'agent-inbox'}
                    and content.startswith(DESKTOP_PROMPT_PREFIX) and content.endswith(DESKTOP_PROMPT_SUFFIX)):
                raw = content[len(DESKTOP_PROMPT_PREFIX):-len(DESKTOP_PROMPT_SUFFIX)]
                digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()
                if digest in requests:
                    inputs.setdefault(requests[digest], []).append(uid)
        final = _desktop_final_text(e)
        if final:
            finals.append((uid, final))
    given = {ids[0]: mid for mid, ids in inputs.items() if len(ids) == 1}
    answers = {}
    for uid, text in finals:
        seen = set()
        cur = nodes[uid].get('parentUuid')
        while isinstance(cur, str) and cur in nodes and cur not in seen:
            if cur in given:
                answers.setdefault(given[cur], []).append(text)
                break
            item = nodes[cur]
            if item.get('type') == 'user' and not item.get('isMeta'):
                # Claude inserts tool results as user events; a human prompt is a hard boundary.
                content = (item.get('message') or {}).get('content')
                if not (isinstance(content, list) and content and all(isinstance(b, dict) and b.get('type') == 'tool_result' for b in content)):
                    break
            if _desktop_final_text(item):
                break  # a thinking-only chunk can also carry end_turn; the visible final is the boundary
            seen.add(cur)
            cur = item.get('parentUuid')
    for mid, texts in answers.items():
        if len(texts) == 1 and texts[0].strip():
            yield mid, texts[0] if len(texts[0]) <= 12000 else texts[0][:11950] + '\n[Answer truncated; see Claude Desktop.]'


def session_paths(sid):
    if not UUID.fullmatch(sid):
        return []
    root = Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude') / 'projects'
    return [p for p in root.glob('*/%s.jsonl' % sid) if p.is_file() and not p.is_symlink() and not p.parent.is_symlink()]


def desktop_history(sid):
    paths = session_paths(sid)
    if len(paths) != 1:
        return []
    entries = []
    with paths[0].open('rb') as f:
        end = f.seek(0, os.SEEK_END)
        f.seek(max(0, end - (16 << 20)))
        if f.tell():
            f.readline()
        for line in f.read(16 << 20).splitlines():
            try:
                entry = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if isinstance(entry, dict):
                entries.append(entry)
    return entries


def desktop_has_run(events, sid, since):
    """An actual native turn (not a preview, heartbeat or CLI-era reply) completed after import."""
    for row in reversed(events):
        if (row.get('sessionId') != sid or row.get('entrypoint') != 'claude-desktop' or row.get('type') != 'assistant'
                or row.get('isSidechain') or row.get('agentId') or (row.get('message') or {}).get('stop_reason') != 'end_turn'):
            continue
        stamp = row.get('timestamp')
        if isinstance(stamp, str):
            try:
                parsed = datetime.fromisoformat(stamp[:-1] + '+00:00' if stamp.endswith('Z') else stamp)
                if parsed.tzinfo is not None and parsed.timestamp() >= since:
                    return True
            except (ValueError, OSError, OverflowError):
                continue
    return False


def _pid_gone(pid):
    """True only on positive evidence that a PID no longer exists; no signals are sent on Windows."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            pass
        return False
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.OpenProcess.restype = wintypes.HANDLE
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no such nonzero PID
    try:
        return k.WaitForSingleObject(h, 0) == 0
    finally:
        k.CloseHandle(h)


def old_scope_ended(run):
    if not run or not _pid_gone(run.get('ownerPid')):
        return False
    scope, pid = run.get('scope'), run.get('pid')
    if scope == 'reserved':
        return True  # containment was never recorded, so no prompt bytes could be written
    if scope == 'windows-job' and os.name == 'nt':
        return _pid_gone(pid)  # the non-inherited, kill-on-close job belonged to the dead connector
    if scope == 'posix-group' and os.name != 'nt' and isinstance(pid, int) and not isinstance(pid, bool) and pid > 0:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return True  # a reused PGID or a live descendant keeps the fence in place
        except OSError:
            pass
    return False


class ClaudeRunner:
    def __init__(self, log=print):
        self.log = log
        self.worker = None
        self.desktop_checks = {}
        self.warm_checks = {}
        self.jobs = set()
        self.job_lock = threading.Lock()
        self.owner = uuid.uuid4().hex
        self.flight_checks = {}

    def _recover_old_flights(self, store, msgs, state, now=None):
        now = time.time() if now is None else now
        returned = {m.get('spawnReplyTo') for m in msgs}
        flights = {sid: s for sid, s in state['sessions'].items()
                   if s.get('spawnRunner') == 'claude-cli' and s.get('claudeSpawnFlight')}
        for sid in self.flight_checks.keys() - flights.keys():
            del self.flight_checks[sid]
        for sid, s in flights.items():
            mid = s['claudeSpawnFlight']
            run = s.get('claudeSpawnRun')
            if run and run.get('ownerPid') == os.getpid() and run.get('owner') in (None, self.owner):
                continue
            if now < self.flight_checks.get(sid, 0):
                continue
            self.flight_checks[sid] = now + 15
            stopped = old_scope_ended(run)
            body = ('[Claude Code] The connector stopped before confirming this turn. The old CLI is no longer running, '
                    'and this request was not retried.' if stopped else
                    '[Claude Code] The connector lost this turn and cannot yet confirm the old CLI stopped. '
                    'This request was not retried; later CLI work and Desktop handoff remain blocked until safe.')
            try:
                if mid not in returned and store.mark_lost_claude_spawn(sid, mid, run, body, now=now):
                    try:
                        store.add_spawn_reply(sid, mid, body, adapter='claude-cli-final',
                                              outcome='interrupted' if stopped else 'unclear', now=now)
                    except Refused:
                        self.log('claude spawn: nobody to tell about the restart')
                if stopped:
                    store.finish_claude_spawn(sid, mid, ready=len(session_paths(sid)) == 1)
                    self.log('claude spawn: released the previous connector’s stopped CLI turn')
            except Refused:
                continue

    def _start_job(self, store, exe, sid, cwd, mid, epoch):
        with self.job_lock:
            if sid in self.jobs or len(self.jobs) >= MAX_WORKERS:
                return
            self.jobs.add(sid)

        def work():
            try:
                self._deliver(store, exe, sid, cwd, mid, epoch)
            except Exception as error:
                self.log('claude spawn: turn outcome could not be committed (%s)' % type(error).__name__)
            finally:
                with self.job_lock:
                    self.jobs.discard(sid)

        try:
            threading.Thread(target=work, daemon=True).start()
        except RuntimeError:
            with self.job_lock:
                self.jobs.discard(sid)
            raise

    def tick(self, store):
        with store._locked():       # the state alone, not the messages: most computers never have such a session
            sessions = (store._primary_state(store.root) or {}).get('sessions') or {}
        if not any(s.get('spawnRunner') for s in sessions.values()):
            return
        if self.worker is None or not self.worker.is_alive():
            self.worker = threading.Thread(target=self._work, args=(store, self._start_job), daemon=True)
            self.worker.start()

    def _warm_desktops(self, store, msgs, state, now=None):
        # Claude Desktop's import first creates a preview. Ordinary Inbox submit can enqueue there and never drain.
        # Use the existing native peer wake, but keep real tasks pending until the transcript proves a turn.
        import watchdog
        now = time.time() if now is None else now
        sessions = state['sessions']
        warned = {msg.get('spawnWakeNoticeFor') for msg in msgs}
        pending = {}
        for msg in msgs:
            sid = msg.get('to') or ''
            s = sessions.get(sid) or {}
            if (s.get('spawnRunner') != 'claude-desktop' or s.get('claudeDesktopReady') or not UUID.fullmatch(sid)
                    or (state['auto'].get(sid) or {}).get('state') != 'active'
                    or msg.get('status') != 'pending' or msg.get('noAuto') or not store.spawn_requester(state, msg)):
                continue
            if isinstance(msg.get('receivedAt'), (float, int)):
                pending.setdefault(sid, msg)
        for sid in self.warm_checks.keys() - pending.keys():
            del self.warm_checks[sid]
        for sid, request in pending.items():
            next_at, delay = self.warm_checks.get(sid, (0, 5))
            if now < next_at:
                continue
            self.warm_checks[sid] = (now + delay, min(delay * 2, 60))
            s = sessions[sid]
            native = 'local_' + sid
            imported = s.get('link') == 'claude://code/continue?session=' + native
            since = s.get('claudeDesktopAt', s.get('spawnedAt', now))
            try:
                if imported and desktop_has_run(desktop_history(sid), sid, since):
                    if store.mark_claude_desktop_ready(sid):
                        self.log('claude spawn: a native turn completed; Desktop can take its Inbox')
                    continue
                if (imported and watchdog.desktop_wake_can_retry(store.root, native, now)
                        and store.claim_claude_desktop_wake(sid, now)):
                    try:
                        watchdog.ask(store.root, native, s['name'], now)
                        self.log('claude spawn: requested a native wake before sending the first Desktop task')
                    except OSError:
                        self.log('claude spawn: could not write the native wake request; will back off')
                if sid not in warned and now - max(since, request['receivedAt']) >= DESKTOP_WAKE_NOTICE:
                    store.note_claude_desktop_wait(sid, request['id'], now)
            except (OSError, Refused):
                continue

    def _return_desktop_answers(self, store, msgs, state, now=None):
        now = time.time() if now is None else now
        sessions = state['sessions']
        returned = {m.get('spawnReplyTo') for m in msgs}
        waiting = {}
        for msg in msgs:
            sid = msg.get('to') or ''
            s = sessions.get(sid) or {}
            if (msg.get('id') in returned or s.get('spawnRunner') != 'claude-desktop'
                    or not store.is_spawn_request(msg, sid, s, state, desktop=True)):
                continue
            if now - msg.get('updatedAt', msg['receivedAt']) >= DESKTOP_REPLY_DEADLINE:
                try:
                    store.add_spawn_reply(sid, msg['id'], '[Claude Desktop] No final answer was confirmed within 24 hours. '
                                          'Check the conversation before sending again.', adapter='claude-desktop-final', outcome='unavailable')
                except Refused:
                    pass
            else:
                waiting.setdefault(sid, {})[msg['attempt']['spawnPromptHash']] = msg['id']
        for sid in self.desktop_checks.keys() - waiting.keys():
            del self.desktop_checks[sid]
        for sid, requests in waiting.items():
            previous, next_at, delay = self.desktop_checks.get(sid, ({}, 0, 5))
            if previous == requests and now < next_at:
                continue
            delay = delay if previous == requests else 5
            self.desktop_checks[sid] = (requests, now + delay, min(delay * 2, 300))
            try:
                for mid, answer in desktop_answers(desktop_history(sid), sid, requests):
                    reply = store.add_spawn_reply(sid, mid, answer, adapter='claude-desktop-final')
                    if not reply.get('duplicate'):
                        self.log('claude spawn: returned the Desktop final answer for %s' % mid)
            except (OSError, Refused):
                continue

    def _work(self, store, launch=None):
        launch = launch or self._deliver
        try:
            with store._locked():
                msgs, state = store._load()
            self._recover_old_flights(store, msgs, state)
            self._warm_desktops(store, msgs, state)
            self._return_desktop_answers(store, msgs, state)
            seen = set()
            for msg in sorted(msgs, key=lambda m: m.get('seq') or 0):
                sid = msg.get('to') or ''
                if sid in seen or not UUID.fullmatch(sid) or msg.get('status') != 'pending' or msg.get('noAuto') or msg.get('origin'):
                    continue
                s = state['sessions'].get(sid) or {}
                auto = state['auto'].get(sid) or {}
                if s.get('spawnRunner') != 'claude-cli' or s.get('claudeSpawnFlight') or s.get('claudeSpawnPaused') or auto.get('state') != 'active':
                    continue
                seen.add(sid)
                exe, cwd = command(), s.get('cwd')
                if exe and cwd and Path(cwd).is_dir():
                    launch(store, exe, sid, cwd, msg['id'], auto['epoch'])
        except Exception as error:
            self.log('claude spawn: worker stopped (%s)' % type(error).__name__)

    def _deliver(self, store, exe, sid, cwd, mid, epoch):
        try:
            held = store.reserve(mid, sid, 'headless', epoch=epoch, claude_spawn=True, claude_owner=self.owner)
        except Refused:
            return
        try:
            # Recheck the Auto epoch immediately before the actual process is started.
            store.resume_reservation(mid, sid, check_auto=True)
        except Refused:
            result = TurnResult(False, False, True, 'failed', '[Claude Code] Auto authorization changed before handoff; the request did not run.')
        else:
            try:
                def before_stdin(pid, scope):
                    store.record_claude_spawn_process(sid, mid, self.owner, pid, scope)
                result = run_turn(exe, sid, cwd, held['deliveryText'], held['claudeSpawnReady'], on_bound=before_stdin)
            except OSError:
                result = TurnResult(False, False, True, 'failed', '[Claude Code] The CLI process could not be created. No retry.')
        state = 'submitted' if result.accepted else 'unknown'
        store.finish(mid, state, thread_id=sid, reason=None if result.accepted else result.text)
        try:
            store.add_spawn_reply(sid, mid, result.text, adapter='claude-cli-final', outcome=result.outcome)
        except Refused:
            self.log('claude spawn: nobody to answer for %s' % mid)     # an answer itself, or its sender is gone
        store.set_host_problem(sid, None if result.accepted else result.text)
        if result.safe:
            ready = held['claudeSpawnReady'] or result.initialized and (result.accepted or len(session_paths(sid)) == 1)
            store.finish_claude_spawn(sid, mid, ready=ready)
        # Do not clear a fence after an unconfirmed shutdown or a crash in committing this result.
        self.log('claude spawn: recorded outcome %s for %s' % (result.outcome, mid))
