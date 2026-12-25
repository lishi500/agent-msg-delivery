"""Delivery for Antigravity: the sidecar's background worker, the only part that sends.

A conversation is known here only because Antigravity's own hook input named it (see hook.py). It takes messages while
Auto is on for it in the store (off by default), and single messages its user released with Deliver in the panel. The
panel only records that decision in the store; it cannot send, nor name a conversation a message is not addressed to.

One message goes in at a time, when the conversation is idle, with `agentapi send-message`: Antigravity's channel for
one agent to message another. It is sent at most once; a failed send is recorded as unknown and not repeated. The
conversation is looked up first, so while Antigravity cannot reach it, messages simply keep waiting.
"""
import json
import os
import subprocess
import time

import ag_inbox as ag

POLL_SECONDS = 2
SETTLE = 1.0            # after a turn ended, before the next message
SEND_TIMEOUT = 60
TURN_START_WAIT = 60    # an accepted message starts a turn; without a hook by then the conversation counts as idle
RETRY_AFTER = 5 * 60    # after a failed send, or a turn that was stopped or ended in an error
HEARTBEAT = 60          # how often a conversation with Auto on is looked up and reported as reachable
NORMAL_END = {'', 'NO_TOOL_CALL', 'TERMINAL_STEP_TYPE'}
WINDOWS_COMMAND_MAX = 30000   # CreateProcess takes 32767 UTF-16 units
ARGUMENT_MAX = 100000         # bytes; Linux takes 128 KiB for one argument


class SendFailed(Exception):
    pass


def agentapi_command():
    """The app gives its sidecars the program. On Windows a PATH lookup would find a .bat file, and cmd.exe would
    interpret characters of the message, so only the program itself is accepted there."""
    exe = os.environ.get('ANTIGRAVITY_AGENTAPI_EXE')
    if os.name == 'nt' and not (exe and exe.lower().endswith('.exe')):
        raise SendFailed('Antigravity did not give this sidecar its agentapi program')
    return [exe, 'agentapi'] if exe else ['agentapi']


def agentapi(args, project=None):
    """Run `agentapi <args>` and return its JSON. The sidecar environment holds the address and token."""
    env = dict(os.environ)
    if project:
        env['ANTIGRAVITY_PROJECT_ID'] = project
    try:
        done = subprocess.run(agentapi_command() + list(args), stdin=subprocess.DEVNULL, capture_output=True,
                              encoding='utf-8', errors='replace', timeout=SEND_TIMEOUT, env=env,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        # Never the exception text: it can hold the whole command line, message included.
        raise SendFailed('agentapi did not run: %s' % type(error).__name__) from None
    try:
        out = json.loads(done.stdout) if done.stdout.strip() else {}
    except ValueError:
        out = {}
    out = out if isinstance(out, dict) else {}
    if done.returncode != 0 or out.get('error'):
        raise SendFailed('agentapi exited %d: %s' % (done.returncode, str(out.get('error') or done.stderr).strip()[:300]))
    return out


def project_of(conv):
    """The conversation's project (send-message runs in it) or None. Raises SendFailed if the app cannot reach it."""
    data = agentapi(['get-conversation-metadata', conv]).get('response') or {}
    meta = (data.get('conversationMetadata') or data.get('conversation_metadata') or {}).get('metadata') or {}
    return meta.get('projectId') or meta.get('project_id') or None


def argument_text(message):
    """The text to pass. One too long for a command line goes in as a file the agent can read."""
    text = message['deliveryText']
    if os.name == 'nt':
        fits = len(subprocess.list2cmdline([text]).encode('utf-16-le')) // 2 <= WINDOWS_COMMAND_MAX
    else:
        fits = len(text.encode('utf-8')) <= ARGUMENT_MAX
    if fits and '\0' not in text:
        return text
    folder = ag.state_dir() / 'long'
    folder.mkdir(exist_ok=True)
    path = folder / (message['id'] + '.md')
    path.write_text(text, encoding='utf-8')
    return ('Message from %s via Agent Msg Inbox (message id %s):\n\nIt is too long to show here. Read all of it in this '
            'file: %s' % (message['sender'], message['id'], path))


class Worker:
    def __init__(self):
        self.seen = {}      # conversation -> inbox file signature when nothing was due
        self.retry = {}     # conversation -> do not touch it before this time
        self.beat = {}      # conversation -> last time it was found reachable
        self.failing = {}   # conversation -> its current problem, already in the log
        self.released = (None, frozenset())     # inbox file signature, conversations with a message released by hand

    def nudge(self, conv):
        """The user pressed Deliver: do not sit out a pause."""
        self.retry.pop(conv, None)

    def conversations(self):
        """Conversations with Auto on, or with a message released by hand. A plain read: the store checks everything
        again when a message is reserved."""
        signature = self.signature()
        if signature != self.released[0]:
            inbox = ag.read_json(ag.runtime() / 'inbox.json')
            if inbox is None and signature is not None:
                signature = None    # caught mid-write; read it again next time
            self.released = (signature, frozenset(
                m['to'] for m in inbox or [] if isinstance(m, dict) and m.get('status') == 'pending' and m.get('to')
                and m.get('approvedBy') == m['to']))
        state = ag.read_json(ag.runtime() / 'state.json')
        if not isinstance(state, dict):
            return []
        sessions, autos = state.get('sessions') or {}, state.get('auto') or {}
        wanted = {c for c, a in autos.items() if (a or {}).get('state') == 'active'} | self.released[1]
        return sorted(c for c in wanted if ag.valid_conv(c) and (sessions.get(c) or {}).get('host') == ag.HOST)

    @staticmethod
    def signature():
        try:
            st = (ag.runtime() / 'inbox.json').stat()
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    @staticmethod
    def ready(conv, now, released=False):
        """Idle, as far as Antigravity's hooks told us. A message released by hand does not wait out a stopped turn."""
        state = ag.conv_state(conv, now)
        if not state['known'] or state['busy']:
            return False
        age = now - float(state['at'] or 0)
        if state['sentActivity'] == state['activity'] and now - float(state['sentAt'] or 0) < TURN_START_WAIT:
            return False    # its message has not started a turn yet
        return age >= (SETTLE if released or (state['stopReason'] or '') in NORMAL_END else RETRY_AFTER)

    def tick(self, now=None):
        """One round over all conversations. Returns the ids of the messages sent."""
        sent = []
        for conv in self.conversations():
            at = time.time() if now is None else now
            if at < self.retry.get(conv, 0):
                continue
            try:
                message_id = self.visit(conv, at)
                self.failing.pop(conv, None)
                if message_id:
                    sent.append(message_id)
            except Exception as error:  # one conversation must not stop the others
                self.retry[conv] = at + HEARTBEAT
                known, self.failing[conv] = conv in self.failing, str(error)[:300] or type(error).__name__
                if not known:       # tried again every minute, logged once
                    ag.log_error('auto %s' % conv, error if isinstance(error, SendFailed) else repr(error))
        return sent

    def visit(self, conv, now):
        signature = self.signature()
        beat_due = now - self.beat.get(conv, 0) >= HEARTBEAT
        released = conv in self.released[1]
        ready = self.ready(conv, now, released) and signature != self.seen.get(conv)
        if not ready and not beat_due:
            return None
        project = project_of(conv)      # raises while the app cannot reach the conversation: nothing is reserved
        store = ag.store()
        snap = store.snapshot(conv, host=ag.HOST, auto_consumer=True)
        self.beat[conv] = now
        if not ready:
            return None
        auto = snap['auto']['state'] == 'active' and self.ready(conv, now)
        due = sorted((m for m in snap['messages'] if m['status'] == 'pending'
                      and (m.get('approvedBy') == conv or auto and not m.get('noAuto'))),
                     key=lambda m: (m.get('approvedBy') != conv, m.get('seq', 0)))
        refused = ag.store_module().Refused
        with ag.conversation_lock(conv, transport=True) as owner:
            if not owner:
                return None         # another sidecar is sending into it
            for waiting in due:
                with ag.conversation_lock(conv):    # the hooks take this lock: the state cannot change in between
                    by_hand = waiting.get('approvedBy') == conv
                    if not self.ready(conv, now, by_hand):
                        return None
                    try:
                        message = store.reserve(waiting['id'], conv, 'approved' if by_hand else 'auto',
                                                None if by_hand else snap['auto']['epoch'])
                    except refused as error:
                        ag.log_error('reserve %s' % waiting['id'], error)
                        continue
                    ag.update_conv(conv, now=now, sentAt=now, sentActivity=ag.conv_state(conv, now)['activity'])
                return self.send(store, conv, message, project, now)
        self.seen[conv] = signature
        return None

    def send(self, store, conv, message, project, now):
        try:
            agentapi(['send-message', conv, argument_text(message)], project)
        except Exception as error:
            self.retry[conv] = now + RETRY_AFTER
            reason = str(error) if isinstance(error, SendFailed) else type(error).__name__
            store.finish(message['id'], 'unknown', thread_id=conv, reason=reason)
            ag.log_error('send %s to %s' % (message['id'], conv), reason)
            return None
        store.finish(message['id'], 'submitted', thread_id=conv)
        return message['id']

    def run(self):
        while True:
            try:
                self.tick()
            except Exception as error:
                ag.log_error('auto worker', repr(error))
            time.sleep(POLL_SECONDS)
