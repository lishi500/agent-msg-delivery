"""Deliver Auto messages to Codex conversations that have no Agent Msg Inbox panel open.

Codex only lets an open, visible Inbox panel put a message into a conversation (`ui/message`). When no panel is
polling, the connector does it through Codex's own thread queue, which is what Codex uses for follow-ups typed
while a turn runs:

1. start a short-lived `codex app-server` (stdio JSON-RPC), and only when it answers reserve the message (pending ->
   submitting, mode "headless"); nothing is ever sent twice. A start that fails or hangs leaves the message pending;
2. `thread/queue/add` on that app-server: the text joins that conversation's queue, stored by Codex on disk. Accepted -> the message is submitted. A definite refusal -> back to pending
   (nothing was queued), at most MAX_REFUSALS times, then unknown;
3. open `codex://threads/wake/<thread>`: the Codex desktop app, which owns the conversation, resumes it and runs
   the queue (after the current turn, if one is running). It does not switch the window;
4. if the item is still queued after WAKE_GRACE seconds, the wake link is opened again, less and less often (up to
   every MAX_WAIT). The connector never takes the conversation itself: while another process holds a conversation,
   the person cannot use it in the Codex app. The item is never taken out of the queue: it cannot be lost or run
   twice, and it runs when the Codex app next runs that conversation;
5. one message at a time: while one of ours is still in a conversation's Codex queue, the next ones stay pending in the
   inbox (visible there as waiting, and still possible to ignore). The message says `hostQueue` until Codex took it.

Only sessions with host=codex and Auto on, with no live panel consumer, and only messages that arrived after the
agent's last explicit read (inbox --ack-read). Set AGENT_MSG_DELIVERY_NO_CODEX_HEADLESS=1 to turn it off.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from inbox_store import Refused, StoreError, Store, codex_spawn_client_id

AFTER = 5            # seconds a message waits first, so an open panel can take it
WAKE_GRACE = 90      # seconds a queued item may wait for the desktop app before the fallback looks at it
CHECK = 15           # while more messages wait: seconds until the queue is looked at (no wake), a little longer each time
CHECK_MAX = 60
MAX_WAIT = 15 * 60   # longest pause between fallback checks while another process holds the conversation
START_WAIT = 60      # seconds the app server may take to start and answer; then this try is given up
TIMEOUT = 30 * 60    # one fallback turn may take this long
MAX_REFUSALS = 3     # definite refusals in a row before a conversation is paused (its message stays pending)
PAUSE = 30 * 60      # how long such a conversation is left alone; an open panel still delivers meanwhile
FINISH_TRIES = 4     # attempts at recording a delivery result (a busy Store lock, a reader with the file open)
FINISH_RETRY = 3     # seconds between them
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


POSIX_CODEX_PATHS = (
    '/Applications/Codex.app/Contents/Resources/codex',
    '/opt/homebrew/bin/codex',
    '/usr/local/bin/codex',
)


def _node_for(script_path):
    """Find a Node executable for a `#!/usr/bin/env node` CLI when PATH is minimal (macOS launchd)."""
    candidates = [str(Path(script_path).with_name('node')), '/opt/homebrew/bin/node', '/usr/local/bin/node']
    for candidate in candidates:
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def codex_command():
    """argv prefix that runs the Codex CLI without a console script (pythonw cannot run codex.cmd/.ps1)."""
    explicit = os.environ.get('AGENT_MSG_DELIVERY_CODEX')
    if explicit:
        return [explicit]
    shim = shutil.which('codex')
    node = shutil.which('node')
    if shim and node:
        js = Path(shim).parent / 'node_modules' / '@openai' / 'codex' / 'bin' / 'codex.js'
        if js.is_file():
            return [node, str(js)]
    exe = shutil.which('codex.exe') if os.name == 'nt' else shim
    if exe:
        return [exe]
    if os.name != 'nt':   # launchd's PATH is /usr/bin:/bin:/usr/sbin:/sbin: look where Codex is usually installed
        for path in (*POSIX_CODEX_PATHS, str(Path.home() / '.local/bin/codex')):
            if not os.access(path, os.X_OK):
                continue
            if not _node_script(path):
                return [path]
            paired = _node_for(path)
            if paired:
                return [paired, path]
    return None


def _node_script(path):
    """npm's `codex` is a `#!/usr/bin/env node` script: it fails where PATH has no node."""
    try:
        with open(path, 'rb') as f:
            first = f.readline(200)
        return first.startswith(b'#!') and b'node' in first
    except OSError:
        return True


class RpcError(Exception):
    """The app server answered with an error: the request was refused (definite)."""


class AppServer:
    """A short-lived `codex app-server` over stdio, for a few JSON-RPC calls."""

    def __init__(self, argv, wait=30):
        self.wait = wait
        self.proc = subprocess.Popen(argv + ['app-server'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        self.replies, self.next, self.events = {}, 1, []
        threading.Thread(target=self._read, daemon=True).start()
        try:
            self.call('initialize', {'clientInfo': {'name': 'agent-msg-delivery', 'title': None, 'version': '1'},
                                     'capabilities': {'experimentalApi': True}})
            self._send({'jsonrpc': '2.0', 'method': 'initialized'})
        except Exception:
            self.close()    # nobody else has this process yet
            raise

    def _read(self):
        for line in self.proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict) and 'id' in msg and ('result' in msg or 'error' in msg):
                self.replies[msg['id']] = msg
            elif isinstance(msg, dict) and 'method' in msg and 'id' not in msg:
                self.events.append(msg)

    def _send(self, msg):
        # A process that does not read would block the write for good: it is stopped then, which ends the write.
        stop = threading.Timer(self.wait, self.proc.kill)
        stop.daemon = True
        stop.start()
        try:
            self.proc.stdin.write((json.dumps(msg) + '\n').encode('utf-8'))
            self.proc.stdin.flush()
        finally:
            stop.cancel()

    def call(self, method, params):
        i, self.next = self.next, self.next + 1
        self._send({'jsonrpc': '2.0', 'id': i, 'method': method, 'params': params})
        end = time.time() + self.wait
        while i not in self.replies:
            if time.time() > end or self.proc.poll() is not None:
                raise TimeoutError('%s: no answer from codex app-server' % method)
            time.sleep(0.05)
        reply = self.replies.pop(i)
        if 'error' in reply:
            raise RpcError('%s: %s' % (method, (reply['error'] or {}).get('message', reply['error'])))
        return reply['result']

    def wait_event(self, method, match, timeout):
        """Wait for a notification `method` whose params satisfy `match`; True if seen."""
        end = time.time() + timeout
        while time.time() < end and self.proc.poll() is None:
            for e in list(self.events):
                if e.get('method') == method and match(e.get('params') or {}):
                    return True
            time.sleep(0.5)
        return False

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.proc.kill()


def open_wake(thread_id):
    if not isinstance(thread_id, str) or not re.fullmatch(r'[0-9A-Za-z-]{1,128}', thread_id):
        return False
    url = 'codex://threads/wake/%s' % thread_id
    try:
        if os.name == 'nt':
            subprocess.Popen(['rundll32', 'url.dll,FileProtocolHandler', url], creationflags=NO_WINDOW)
        elif shutil.which('open'):
            subprocess.Popen(['open', '-g', url])
        else:
            subprocess.Popen(['xdg-open', url])
        return True
    except OSError:
        return False


REPLY_START = 5
REPLY_MAX_INTERVAL = 300
REPLY_DEADLINE = 24 * 3600  # send a final uncertainty notice instead of polling indefinitely


def spawned_answers(turns, requests):
    """One result or terminal notice per exact native input. Another human input may steer the turn."""
    for turn in turns:
        status = turn.get('status')
        if (status not in ('completed', 'failed', 'interrupted') or (status == 'interrupted' and turn.get('completedAt') is None)
                or turn.get('itemsView') not in (None, 'full')):
            continue
        items = turn.get('items') or []
        matched = [requests[item['clientId']] for item in items if item.get('type') == 'userMessage' and item.get('clientId') in requests]
        if not matched:
            continue
        if len(matched) != 1:
            for mid in dict.fromkeys(matched):
                yield mid, 'unclear', '[Codex] Multiple paired requests entered the same turn; no individual final answer was returned.'
            continue
        mid = matched[0]
        declined = any(item.get('status') == 'declined' for item in items)
        notice = ' One or more commands were not approved and were not retried.' if declined else ''
        if status != 'completed' or turn.get('error'):
            outcome = 'interrupted' if status == 'interrupted' else 'failed'
            yield mid, outcome, '[Codex] The turn was %s, and no final answer was returned.%s' % (outcome, notice)
            continue
        answers = [item for item in items if item.get('type') == 'agentMessage' and item.get('phase') == 'final_answer']
        text = answers[0].get('text') if len(answers) == 1 and not answers[0].get('moderation') else None
        if not isinstance(text, str) or not text.strip():
            yield mid, 'declined' if declined else 'unclear', '[Codex] The turn ended without a returnable final answer.' + notice
            continue
        if declined:
            text = '[Codex]%s Final answer follows:\n\n%s' % (notice, text)
        yield mid, 'declined' if declined else 'answered', (text if len(text) <= 12000 else
                                                           text[:11950] + '\n[Answer truncated; see the Codex conversation.]')


class HeadlessCodex:
    """Runs deliveries on one background worker so the connector loop never waits on Codex."""

    def __init__(self, log=print, log_dir=None, server=AppServer, wake=open_wake):
        self.log, self.log_dir, self.server, self.wake = log, log_dir, server, wake
        self._lock = threading.Lock()
        self.busy = set()        # threads with a delivery in progress
        self.queued = {}         # message id -> dict(thread, name, item, at) awaiting the desktop app
        self.fallback = {}       # thread -> message id whose fallback is running
        self.backlog = set()     # threads with more messages waiting behind one that is still in the Codex queue
        self.paused = {}         # thread -> until when headless delivery leaves it alone
        self.refused = {}        # thread -> definite refusals in a row
        self.missing_cli = 0.0   # when "Codex CLI not found" was last logged
        self.jobs = queue.Queue()
        self.worker = None
        self.reply_worker = None
        self.spawned = False         # is there a session here whose answers we return?
        self.reply_checks = {}       # child -> (unresolved request IDs, next check, backoff)

    def _collect_spawn_answers(self, store, now=None):
        now = time.time() if now is None else now
        with store._locked():
            msgs, state = store._load()
        sessions = state['sessions']
        returned = {m.get('spawnReplyTo') for m in msgs}
        known, waiting = {}, {}
        for msg in msgs:
            child = msg.get('to')
            s = sessions.get(child) or {}
            if s.get('spawnReply') != 'codex-final' or not store.is_spawn_request(msg, child, s, state):
                continue
            mid = msg['id']
            known.setdefault(child, {})[codex_spawn_client_id(mid)] = mid
            if mid in returned:
                continue
            stamp = msg.get('updatedAt', msg['receivedAt'])
            if now - stamp >= REPLY_DEADLINE:
                self._record_spawn_answer(store, child, mid, 'unavailable',
                                          '[Codex] No final answer was confirmed within 24 hours. Check the conversation before sending again.')
            else:
                waiting.setdefault(child, set()).add(mid)
        for child in self.reply_checks.keys() - waiting.keys():
            del self.reply_checks[child]
        due = {}
        for child, mids in waiting.items():
            previous, next_at, delay = self.reply_checks.get(child, (set(), 0, REPLY_START))
            if previous != mids or now >= next_at:
                delay = delay if previous == mids else REPLY_START
                self.reply_checks[child] = (mids, now + delay, min(delay * 2, REPLY_MAX_INTERVAL))
                due[child] = mids
        argv = codex_command() if due else None
        if not argv:
            return
        server = self.server(argv, wait=8)
        try:
            for child, mids in due.items():
                try:
                    turns = server.call('thread/read', {'threadId': child, 'includeTurns': True})['thread'].get('turns') or []
                except RpcError as error:
                    if re.search(r'\b(?:thread(?: id)? (?:[^ ]+ )?not found|no rollout found for thread)\b', str(error), re.I):
                        for mid in mids:
                            self._record_spawn_answer(store, child, mid, 'unavailable', '[Codex] The original conversation could not be found.')
                    continue
                except (KeyError, OSError, TimeoutError):
                    continue
                for mid, outcome, text in spawned_answers(turns, known[child]):
                    if mid in mids:
                        self._record_spawn_answer(store, child, mid, outcome, text)
        finally:
            server.close()

    def _record_spawn_answer(self, store, child, mid, outcome, text):
        try:
            reply = store.add_spawn_reply(child, mid, text, adapter='codex-final', outcome=outcome)
            if not reply.get('duplicate'):
                self.log('codex headless: returned spawned outcome %s for %s' % (outcome, mid))
        except Refused:
            pass

    def _return_spawn_answers(self, store):
        try:
            self._collect_spawn_answers(store)
        except Exception as error:  # a disconnected host or busy store is retried on a later check
            self.log('codex headless: spawned answer check failed (%s)' % type(error).__name__)

    # -- picking work ----------------------------------------------------------------------------------------
    def candidates(self, store, now):
        with store._locked():
            msgs, state = store._load()
        self.spawned = any(s.get('spawnReply') == 'codex-final' for s in state['sessions'].values())
        with self._lock:
            # Taken up again after a restart of the connector: what is still in a Codex queue, as far as we know.
            for m in msgs:
                t = m.get('to')
                if (m.get('hostQueue') and m['id'] not in self.queued and t not in self.busy and t not in self.fallback
                        and (state['sessions'].get(t) or {}).get('host') == 'codex'):
                    at = m.get('updatedAt') if isinstance(m.get('updatedAt'), (int, float)) else now
                    self.queued[m['id']] = {'thread': t, 'name': state['sessions'][t].get('name'), 'item': m['hostQueue'],
                                            'at': at, 'queuedAt': at}
            busy = set(self.busy)
            paused = dict(self.paused)
            queued = {q['thread'] for q in self.queued.values()} | set(self.fallback)
        out, self.backlog = [], set()
        for thread, s in state['sessions'].items():
            if s.get('host') != 'codex' or thread in busy or paused.get(thread, 0) > now:
                continue
            auto = state['auto'].get(thread) or {}
            if not auto or auto.get('state', 'active') != 'active' or auto.get('nativeLease'):
                continue
            if Store.consumer_view(state, thread, now)['consumer'] == 'live':
                continue  # an open panel delivers itself
            read_at = s.get('lastReadAt') if isinstance(s.get('lastReadAt'), (int, float)) else 0
            waiting = sorted((m for m in msgs if m.get('to') == thread and m.get('status') == 'pending'
                              and not m.get('noAuto') and isinstance(m.get('receivedAt'), (int, float))
                              and m['receivedAt'] > read_at and now - m['receivedAt'] >= AFTER),
                             key=lambda m: m.get('seq') or 0)
            if waiting and thread in queued:
                self.backlog.add(thread)
            elif waiting:
                out.append((thread, s.get('name'), auto.get('epoch'), waiting[0]))
        return out

    def tick(self, store, now=None):
        if os.environ.get('AGENT_MSG_DELIVERY_NO_CODEX_HEADLESS'):
            return
        now = time.time() if now is None else now
        for thread, name, epoch, msg in self.candidates(store, now):
            with self._lock:
                if thread in self.busy:
                    continue
                self.busy.add(thread)
            self._submit((store, thread, name, epoch, msg))
        due = []
        with self._lock:
            for mid, q in list(self.queued.items()):
                if q['thread'] in self.fallback:
                    continue
                remind = now - q['at'] >= q.get('wait', WAKE_GRACE)
                if remind or (q['thread'] in self.backlog and
                              now - q.get('checkedAt', q['at']) >= min(CHECK * (q.get('checks', 0) + 1), CHECK_MAX)):
                    del self.queued[mid]
                    self.fallback[q['thread']] = mid
                    due.append((mid, q, remind))
        for job in due:
            threading.Thread(target=self._fallback_then_clear, args=(store, *job), daemon=True).start()
        if self.spawned and (self.reply_worker is None or not self.reply_worker.is_alive()):
            self.reply_worker = threading.Thread(target=self._return_spawn_answers, args=(store,), daemon=True)
            self.reply_worker.start()

    def _submit(self, job):
        if self.worker is None or not self.worker.is_alive():
            self.worker = threading.Thread(target=self._work, daemon=True)
            self.worker.start()
        self.jobs.put(job)

    def _work(self):
        while True:
            job = self.jobs.get()
            try:
                self._deliver(*job)
            except Exception as error:  # noqa: BLE001 - never stop the worker
                self.log('codex headless: error %s (%s)' % (type(error).__name__, str(error)[:160]))

    # -- delivering ------------------------------------------------------------------------------------------
    def _start(self, argv):
        """An app server that answers, or an error after START_WAIT. Starting a process can itself hang (2026-12-28: a
        driver was failing, no new process came up for 15 minutes until Windows crashed), and nothing can interrupt
        that, so it happens on its own thread. One that comes up too late is closed again."""
        box, lock, done = {}, threading.Lock(), threading.Event()

        def start():
            try:
                server = self.server(argv)
            except Exception as error:  # noqa: BLE001 - handed to the caller
                box['error'] = error
            else:
                with lock:
                    late = box.get('late')
                    if not late:
                        box['server'] = server
                if late:
                    server.close()
            done.set()

        threading.Thread(target=start, daemon=True).start()
        done.wait(START_WAIT)
        with lock:
            if 'server' in box:
                return box['server']
            box['late'] = True
        raise box.get('error') or TimeoutError('codex app-server did not start in %d s' % START_WAIT)

    def _deliver(self, store, thread, name, epoch, msg):
        try:
            argv = codex_command()
            if not argv:
                should_log = False
                with self._lock:
                    if time.time() - self.missing_cli > 3600:
                        self.missing_cli = time.time()
                        should_log = True
                if should_log:
                    self.log('codex headless: Codex CLI not found (set AGENT_MSG_DELIVERY_CODEX); cannot deliver to %s' % name)
                return
            # Started before the message is reserved: whatever happens to the start, or to this computer meanwhile, the
            # message is still pending and goes out later.
            try:
                server = self._start(argv)
            except Exception as error:  # noqa: BLE001 - not started: nothing was queued or reserved
                pause = self._count_refusal(thread)
                self.log('codex headless: %s for %s not queued (codex app-server did not start: %s); still pending%s' % (
                    msg['id'], name, type(error).__name__,
                    '; leaving %s alone for %d min' % (name, PAUSE // 60) if pause else ''))
                return
            try:
                held = store.reserve(msg['id'], thread, 'headless', epoch=epoch)
            except (Refused, StoreError) as error:
                server.close()
                self.log('codex headless: %s not reserved for %s: %s' % (msg['id'], name, error))
                return
            except BaseException:
                server.close()
                raise
            text = held['deliveryText']
            try:
                item = server.call('thread/queue/add', {
                    'threadId': thread, 'clientUserMessageId': codex_spawn_client_id(held['id']),
                    'input': [{'type': 'text', 'text': text, 'text_elements': []}]})['queuedSubmission']['id']
            except RpcError as error:
                self._unreserve(store, held['id'], thread, name, str(error))
                return
            except Exception as error:  # noqa: BLE001 - no answer: it may or may not be queued; never resend
                self._finish(store, held['id'], name, 'unknown', 'queue add unanswered: %s' % type(error).__name__)
                return
            finally:
                server.close()
            with self._lock:
                self.refused.pop(thread, None)
            self._finish(store, held['id'], name, 'submitted', 'queued in Codex (%s)' % item, item)
            with self._lock:
                self.queued[held['id']] = {'thread': thread, 'name': name, 'item': item, 'at': time.time(), 'queuedAt': time.time()}
            woke = self.wake(thread)
            self.log('codex headless: %s queued in %s; %s' % (held['id'], name,
                                                              'woke the Codex app' if woke else 'could not open the wake link'))
        finally:
            with self._lock:
                self.busy.discard(thread)

    def _fallback(self, store, mid, q, remind=True):
        """Has the Codex app run the queued item? If not, remind it (`remind`), or only look again later. Never take the
        conversation here."""
        server = None
        try:
            argv = codex_command()
            if not argv:
                raise OSError('Codex CLI not found')
            server = self._start(argv)
            pending = server.call('thread/queue/list', {'threadId': q['thread'], 'limit': 100})['data']
            if not any(i.get('id') == q['item'] for i in pending):
                store.host_took(mid)
                self.log('codex headless: %s taken by the Codex app' % mid)
                return
            if not remind:
                self._check_later(mid, q)
                return
            # Never take the conversation here (thread/resume): while this process held it, the person could not use
            # it in the Codex app ("open in another app"), seen 2026-12-20. The item stays in the
            # Codex queue, where the app runs it; this only reminds the app, less and less often.
            self._later(mid, q)
            self.wake(q['thread'])
            if q['tries'] in (1, 10, 40):
                self.log('codex headless: %s still in the Codex queue of %s after %ds; woke the Codex app again' % (
                    mid, q['name'], time.time() - q.get('queuedAt', q['at'])))
        except Exception as error:  # noqa: BLE001 - left in the Codex queue; never risk a second copy
            if not remind:
                self._check_later(mid, q)
                return
            self._later(mid, q)
            if q['tries'] in (1, 10, 40):
                self.log('codex headless: %s left in the Codex queue (%s)' % (mid, type(error).__name__))
        finally:
            if server:
                server.close()

    def _later(self, mid, q):
        """Look at this item again, after a longer pause each time."""
        with self._lock:
            q['at'], q['tries'] = time.time(), q.get('tries', 0) + 1
            q['wait'] = min(WAKE_GRACE * (q['tries'] + 1), MAX_WAIT)
            self.queued[mid] = q

    def _check_later(self, mid, q):
        with self._lock:
            q['checkedAt'], q['checks'] = time.time(), q.get('checks', 0) + 1
            self.queued[mid] = q

    def _fallback_then_clear(self, store, mid, q, remind=True):
        try:
            self._fallback(store, mid, q, remind)
        finally:
            with self._lock:
                self.fallback.pop(q['thread'], None)

    def _count_refusal(self, thread):
        """True when that was one too many in a row and the conversation is now left alone for a while."""
        with self._lock:
            self.refused[thread] = self.refused.get(thread, 0) + 1
            pause = self.refused[thread] >= MAX_REFUSALS
            if pause:
                self.paused[thread], self.refused[thread] = time.time() + PAUSE, 0
        return pause

    def _unreserve(self, store, mid, thread, name, why):
        pause = self._count_refusal(thread)
        try:
            store.unreserve_headless(mid, thread, why, max_refusals=None)
            self.log('codex headless: %s for %s not queued (%s); back to pending%s' % (
                mid, name, why, '; leaving %s alone for %d min' % (name, PAUSE // 60) if pause else ''))
        except (Refused, StoreError) as error:
            self.log('codex headless: %s for %s not queued (%s); %s' % (mid, name, why, error))

    def _finish(self, store, mid, name, status, why=None, item=None):
        # Retried: a result left unrecorded turns a delivered message into "result unknown" an hour later. finish is
        # safe to repeat; a refusal is final. Any error stays here, so the queued item is still tracked.
        for attempt in range(FINISH_TRIES):
            try:
                store.finish(mid, status, reason=why, host_queue=item)
                break
            except Refused as error:
                why = '%s; result not recorded: %s' % (why or 'ok', error)
                self.log('codex headless: %s: result not recorded: %s' % (mid, error))
                break
            except (StoreError, OSError) as error:
                if attempt + 1 == FINISH_TRIES:
                    why = '%s; result not recorded: %s' % (why or 'ok', error)
                    self.log('codex headless: %s: result not recorded: %s' % (mid, error))
                else:
                    time.sleep(FINISH_RETRY)
        if status != 'submitted':
            self.log('codex headless: %s -> %s %s (%s)' % (mid, name, status, why))
