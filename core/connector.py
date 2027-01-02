#!/usr/bin/env python3
"""Connects this machine's Agent Msg Inbox to a team relay.

    python3 connector.py join --relay https://relay.example.com --invite <code> --name mac [--cert-sha256 <fp>]
    python3 connector.py run [--once]          # keep running in this terminal
    python3 connector.py autostart install     # better: start at login, restart after a crash (status / remove)
    python3 connector.py stop                  # ask the running connector to stop
    python3 connector.py status
    python3 connector.py set-name "Alex's PC"  # a label others see next to this machine's name ("" clears it)
    python3 connector.py leave                 # this machine leaves the relay and forgets its token
    python3 connector.py directory             # sessions on every machine, as session@machine
    python3 connector.py spaces [--rename old new]   # the relays ("spaces") this machine joined

Several spaces (one machine in several relays, docs/design-spaces.md): `join` adds a space (--space <name>), the
connector serves all of them, and commands that act on one take --space (needed when there are several). Sharing,
replies and front desks are per space; nothing is shared in a newly joined space.

Roles (relay 0.3.0 and later): one master, admins and members. The master kicks admins and members, sets roles and
can hand master over; admins invite and kick members; members send, receive and set their own display name.
    python3 connector.py invite [--role member|admin] [--hours 24] [--note ..]   # prints a message for the invitee's agent
    python3 connector.py invites [--cancel <id>]
    python3 connector.py kick <machine>
    python3 connector.py role <machine> admin|member                            # master only
    python3 connector.py handover <machine> | handover --cancel                 # master only; the other must accept
    python3 connector.py accept-master
    python3 connector.py web                   # a one-time link to the relay's web page, signed in as this machine

Connect a conversation (what an agent runs; each step is checked, and it says NOT CONNECTED until a message got in):
    python3 connector.py connect <name> [--space <space>]                       # in the conversation itself
    python3 connector.py connect <name> --relay <url> --invite <code> --machine <this machine> [--space <space>]

Who other machines can reach (each session is local only, replies only, shared, or the front desk):
    python3 connector.py sessions              # this machine's sessions, who can reach each, summaries, front desk
    python3 connector.py register <name>       # only an address, for a script or a terminal: its messages enter no
                                               # conversation; kept alive while the connector runs
    python3 connector.py inbox <name>          # what waits for it; --done <id> ... marks messages handled
    python3 connector.py share <session> [--off]
    python3 connector.py describe <session> "what it works on"
    python3 connector.py front-desk <session> [--take-over]   # refused while another session holds it
    python3 connector.py front-desk <session> --release [--to <other session>]
    python3 connector.py front-desk --clear
A session with an automatic name (dsh-0000c3) is local only until shared; one someone named is shared. A session that
sent a message to another machine can be answered for 7 days. Messages to @<this machine>, relay notices and
messages for a session other machines cannot reach go to the front desk (or to every session if there is none).
The master and admins get a notice in the inbox (from "relay") when a machine joins, leaves or is removed.

While running it:
- publishes the sessions other machines may reach (with summary, online or away, and the front desk) to the relay,
  so other machines can address them as `<session>@<this machine>`, or the front desk as `@<this machine>`;
- waits for messages for this machine and puts each into the local inbox, addressed to its session. Duplicates are
  tracked per relay; the original relay id is used for acknowledgement only after safe local storage.

A relayed message is like any other: it waits in the session's panel until you click Deliver, or Auto takes it.
Its sender shows as `<sender>@<machine it came from>`, followed by that machine's display name if it set one, as in
`codex-0f12ab@win2 (Alex's PC)`. The machine name comes from the relay, not the sender; the display name is only a
label the other machine chose, and is always shown after its real name.
"""
import argparse
import base64
import hashlib
import os
import json
import random
import shutil
import sys
import socket
import tempfile
import threading
import time
from pathlib import Path

if __name__ == '__main__':
    # Even the first health/watch invocation must not create bytecode under core.
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import inbox_store  # noqa: E402
import autostart  # noqa: E402
import connect  # noqa: E402
import connector_health  # noqa: E402
import relay_socket  # noqa: E402
from relay_client import home as relay_home  # noqa: E402
from relay_client import (RelayClient, RelayError, check_url, fetch_pinned_cert, forget_space, load_config,  # noqa: E402
                          load_spaces, pick_space, save_space, space_name_for)

PUBLISH_EVERY = 60          # refresh seen timestamps even if the published view is unchanged
PUBLISH_CHECK = 2           # check scoped, material changes independently of long polling
PUBLISH_MIN = 3             # coalesce rapid session/share changes
PUBLISH_TIMEOUT = 12
BELL_AGAIN = (5, 300)       # seconds before trying a failed WebSocket again: at first, at most (polling meanwhile)
BELL_STEADY = 60            # one that worked this long is replaced at once
BELL_LOOK = 600             # look in the inbox this often even if nothing rang
PROBE_FOLLOW_UP = 300       # after a readiness probe rang, look for unconfirmed ones this long
WAIT = 25                   # long-poll seconds
SESSION_RE = inbox_store.re.compile(r'^[a-z0-9][a-z0-9-]{1,63}$')
# Only local admission and worker/Space transitions take this lock. Network
# requests must not hold it; clients are pinned to the worker's original relay.
SPACE_TRANSITION_LOCK = threading.Lock()


def log(*parts):
    print(time.strftime('%Y-%m-%d %H:%M:%S'), *parts, flush=True)


def local_sessions(store, now=None, space=None):
    """What this machine publishes to one space: the sessions other machines there can reach (see inbox_store: local,
    reply, shared, front desk), with summary, online or away, and whether each is listed or reply-only."""
    return [p for p in store.published(now, space=space) if SESSION_RE.match(p['name'])]


def publish(store, client, space=None):
    """Send one space's list now (after a change here), instead of waiting for the running connector's next round."""
    try:
        client.put_sessions(local_sessions(store, space=space))
        return True
    except RelayError as error:
        log('could not publish the session list%s: %s' % (' to %s' % space if space else '', error))
        return False


def publish_all(store):
    """After a change here: every space hears its own list. Returns how many were told."""
    told = 0
    for cfg in load_spaces():
        told += publish(store, RelayClient.for_space(cfg, timeout=15), cfg['space'])
    return told


def stage_relay_attachments(tmp, entries):
    """Keep good files even if other stored entries cannot be decoded or retained."""
    if entries is None:
        return [], []
    if not isinstance(entries, list):
        return [], ['attachment list is unreadable']
    files, problems, total = [], [], 0
    for index, entry in enumerate(entries, 1):
        name = entry.get('name') if isinstance(entry, dict) else None
        label = repr(name[:96]) if isinstance(name, str) and name else 'attachment %d' % index
        if len(files) >= inbox_store.ATTACH_MAX_FILES:
            problems.append('remaining files exceed the attachment count limit')
            break
        try:
            if not isinstance(name, str) or not name:
                raise ValueError('missing file name')
            data = entry.get('data')
            if not isinstance(data, str):
                raise ValueError('missing base64 data')
            if len(data) > 4 * ((inbox_store.ATTACH_MAX_BYTES + 2) // 3):
                raise ValueError('file exceeds the size limit')
            raw = base64.b64decode(data, validate=True)
            if len(raw) > inbox_store.ATTACH_MAX_BYTES or total + len(raw) > inbox_store.ATTACH_MAX_TOTAL:
                raise ValueError('file exceeds the size limit')
            if 'size' in entry and (type(entry['size']) is not int or entry['size'] != len(raw)):
                raise ValueError('file size does not match')
            if hashlib.sha256(raw).hexdigest() != entry.get('sha256'):
                raise ValueError('checksum does not match')
            if b'\0' in raw[:8192]:
                raise ValueError('only text files can be attached')
        except (ValueError, TypeError) as error:
            problems.append('%s: %s' % (label, error))
            continue
        # Give each payload a separate directory; the Store preserves/disambiguates
        # display names after copying, including on case-insensitive filesystems.
        sub = tmp / str(index)
        sub.mkdir()
        base = inbox_store.UNSAFE_NAME.sub('_', name.replace('\\', '/').rsplit('/', 1)[-1]).lstrip('.')[:96] or 'file'
        if base.split('.', 1)[0].upper() in ('CON', 'PRN', 'AUX', 'NUL', *('COM%d' % i for i in range(1, 10)),
                                             *('LPT%d' % i for i in range(1, 10))):
            base = '_' + base
        path = sub / base
        path.write_bytes(raw)  # a local disk error is not an invalid remote file: don't acknowledge it
        files.append(str(path))
        total += len(raw)
    return files, problems


def deliver(store, msg, me, space=None, qualify=False, relay_url=None, legacy_unscoped=False, *, admit=None):
    """Put one relayed message from `space` into the local inbox. Returns the stored message (with 'duplicate' if it
    was already there). Raises StoreError if the inbox cannot be written, so the message is not acknowledged.
    `qualify` (this machine is in several spaces): the sender shows its space, so a reply finds the way back."""
    dot = '.%s' % space if qualify and space else ''
    sender = '%s@%s%s' % (msg['sender'], msg['from'], dot)
    label = msg.get('fromDisplayName') or ''
    if label:
        sender = '%s (%s)' % (sender, label)
    address = '%s@%s%s' % (msg['to'], me, dot) if msg['to'] else '@%s%s' % (me, dot)
    origin = {'device': msg['from'], 'sender': msg['sender'], 'to': address}
    if space:
        origin['space'] = space
    if label:
        origin['displayName'] = label
    body = msg['body']
    if msg.get('notice'):  # from the relay itself, for this machine rather than one session: the front desk
        to, _ = store.route('', space=space)
        sender = 'relay%s' % (' (%s)' % space if qualify and space else '')
        origin = {'device': 'relay', 'sender': 'relay', 'to': me}
        if space:
            origin['space'] = space
    else:
        # A session other machines in this space may reach gets it; anything else (the machine's own address @me, a
        # session that is gone or local only there) goes to that space's front desk, or to every session if none.
        to, why = store.route(msg['to'], space=space)
        if why:
            body = '(sent to %s, which is %s)\n\n%s' % (address, why, body)
    with tempfile.TemporaryDirectory(prefix='agent-msg-relay-') as tmp:
        files, problems = stage_relay_attachments(Path(tmp), msg.get('attachments'))
        if problems:
            body += '\n\n(Agent Msg Inbox could not keep some attached files: %s)' % '; '.join(problems[:10])
        if admit is not None and not admit():
            return None  # configuration changed while preparing a local commit
        if relay_url is not None:
            return store.add_relay(sender, body, to, files, msg['id'], inbox_store.relay_identity(relay_url), origin,
                                   legacy_unscoped=legacy_unscoped)
        return store.add(sender, body, to=to, files=files, msg_id=msg['id'], origin=origin)


def announce(store, stored):
    try:
        import notify
        auto_on = bool(stored.get('to') and store.snapshot_auto(stored['to']))
        notify.announce(stored, auto_on=auto_on)
    except Exception:
        pass


def space_binding(cfg):
    """The configured local name and exact remote credential used by this worker."""
    return (cfg['space'], cfg['url'], cfg['device'], cfg['token'], cfg.get('ca'), cfg.get('joinedAt'))


def active_spaces(cfg, stopping=None):
    """Recheck the authoritative configuration under SPACE_TRANSITION_LOCK."""
    if stopping is not None and stopping.is_set():
        return None
    spaces = load_spaces(migrate=False)
    binding = space_binding(cfg)
    if any(space_binding(current) == binding for current in spaces):
        return spaces
    if stopping is not None:
        stopping.set()  # don't resurrect this worker if the old config returns
    return None


def take(store, client, cfg, wait, qualify, stopping=None, *, polled=None, acknowledging=None):
    """Long-poll the bound relay, then admit and ACK only while still configured."""
    with SPACE_TRANSITION_LOCK:
        if active_spaces(cfg, stopping) is None:
            return 0
    msgs = client.inbox(wait=wait)
    with SPACE_TRANSITION_LOCK:
        if active_spaces(cfg, stopping) is None:
            return 0
        if polled is not None:
            polled()
    done = []
    for m in msgs:
        with SPACE_TRANSITION_LOCK:
            spaces = active_spaces(cfg, stopping)
            if spaces is None:
                break
            qualify_message = qualify or len(spaces) > 1
            legacy_unscoped = not qualify_message and store.spaces() == [cfg['space']]
            stored = deliver(store, m, cfg['device'], cfg['space'], qualify_message, relay_url=cfg['url'],
                             legacy_unscoped=legacy_unscoped, admit=lambda: active_spaces(cfg, stopping) is not None)
            if stored is None:
                break
            done.append(m['id'])
        if not stored.get('duplicate'):
            log('received %s from %s for %s%s' % (m['id'], stored['sender'], stored.get('toName') or 'no session',
                                                   ' (%s)' % cfg['space'] if qualify_message else ''))
            announce(store, stored)
    with SPACE_TRANSITION_LOCK:
        acknowledge = bool(done) and active_spaces(cfg, stopping) is not None
    if acknowledge:
        # Only ACK the original wire IDs on the original client. A transition
        # may overlap this HTTP call, but must not wait for it to finish.
        if acknowledging is not None:
            acknowledging()
        client.ack(done)
    return len(done)


def confirm_onboarding_probes(store, client, cfg, stopping=None):
    """Confirm only exact, locally published routing targets; probes never enter chat."""
    with SPACE_TRANSITION_LOCK:
        if active_spaces(cfg, stopping) is None:
            return 0
    view = client.onboarding_pending()
    rows = view.get('probes') if isinstance(view, dict) else None
    if not isinstance(rows, list) or len(rows) > 32:
        raise RelayError('invalid onboarding probe list')
    confirmed = 0
    for probe in rows:
        if not isinstance(probe, dict) or set(probe) != {'id', 'session'}:
            continue
        probe_id, target = probe['id'], probe['session']
        if not isinstance(probe_id, str) or not inbox_store.re.fullmatch('[a-f0-9]{12,32}', probe_id) or not isinstance(target, str) or not SESSION_RE.fullmatch(target):
            continue
        with SPACE_TRANSITION_LOCK:
            if active_spaces(cfg, stopping) is None:
                break
            if not any(row['name'] == target and row.get('listed') is True for row in local_sessions(store, space=cfg['space'])):
                continue
        try:
            result = client.onboarding_ack(probe_id, target)
        except RelayError as error:
            if error.status in (404, 409, 410):
                continue  # expiry or sharing changes while acknowledging
            raise
        if isinstance(result, dict) and result.get('status') == 'delivered':
            confirmed += 1
    return confirmed


def supports_onboarding_probes(client):
    try:
        return client.supports('onboardingProbes', kept=BELL_LOOK)
    except RelayError:
        return False


def _worker_error(error):
    """Classify errors, never exposing the relay's raw response in diagnostics."""
    if isinstance(error, inbox_store.StoreError):
        return 'store_unreadable'
    if isinstance(error, RelayError):
        status = error.status
        if status in (401, 403, 429):
            return {401: 'authorization', 403: 'forbidden', 429: 'rate_limited'}[status]
        if status in (408, 504) or (status is None and any(s in str(error).lower() for s in ('timed out', 'timeout'))):
            return 'timeout'
        if status is None:
            return 'network'
        return 'relay_server' if status >= 500 else 'relay_rejected'
    if isinstance(error, (socket.timeout, TimeoutError)):
        return 'timeout'
    return 'local_io' if isinstance(error, OSError) else 'internal'


def _directory_digest(sessions):
    # An ordinary heartbeat changes `seen` but not reachability, presence,
    # sharing, front desk or summary. Those material changes publish sooner.
    rows = [{k: v for k, v in row.items() if k != 'seen'} for row in sessions]
    rows.sort(key=lambda row: row['name'])
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).digest()


class SpaceWorker(threading.Thread):
    """Own independent polling and directory publication for one exact binding."""
    def __init__(self, cfg, store, wait, qualify, health=None, *, clock=time.monotonic):
        threading.Thread.__init__(self, name='space-%s' % cfg['space'], daemon=True)
        self.cfg, self.store, self.wait, self.qualify = dict(cfg), store, wait, qualify
        self.stopping = threading.Event()
        self.republish = threading.Event()
        self.removed = False
        self.health = health
        self.clock = clock
        self.bell, self.bell_due, self.bell_delay, self.bell_since, self.bell_quiet = None, 0, BELL_AGAIN[0], 0, False

    def key(self):
        return space_binding(self.cfg)

    def _bound(self):
        with SPACE_TRANSITION_LOCK:
            return active_spaces(self.cfg, self.stopping) is not None

    def _error(self, lane, operation, error, delay):
        category = _worker_error(error)
        with SPACE_TRANSITION_LOCK:
            if active_spaces(self.cfg, self.stopping) is None:
                return False, delay
            if self.health is not None:
                self.health.fail(lane, operation, category)
            if category == 'authorization':
                self.removed = True
                self.stopping.set()
                log('%s: relay rejected this device; waiting for a configuration change' % self.cfg['space'])
                return False, delay
        if category in ('store_unreadable', 'local_io', 'internal'):
            delay = max(delay, 5)
        # A local Store error's own text (lock busy, unreadable file, out of memory) is safe to log and is what tells
        # those apart; the relay's raw response is never logged.
        detail = ' (%s)' % str(error)[:160] if isinstance(error, inbox_store.StoreError) else ''
        log('%s: %s %s%s; retrying in %d s' % (self.cfg['space'], operation, category, detail, delay))
        return not self.stopping.wait(delay), min(delay * 2, 60)

    # --- the WebSocket doorbell (relay_socket.py); long-polling covers whenever there is none ---------------------
    def _connect_bell(self, client):
        """Open the doorbell when it is due and the relay has one. A 401 is raised: this device was removed."""
        if self.bell is not None or self.wait <= 0 or self.clock() < self.bell_due:
            return
        try:
            if client.supports('inboxSocket', kept=BELL_LOOK) is not True:
                self.bell_due = self.clock() + BELL_LOOK    # an older or self-hosted relay; it may be upgraded later
                return
            self.bell = relay_socket.Doorbell(client)
        except RelayError as error:
            if error.status == 401:
                raise
            self._bell_failed(error)
            return
        self.bell_since = self.clock()
        self.bell_quiet = False
        log('%s: waiting on a WebSocket' % self.cfg['space'])

    def _bell_failed(self, error):
        first, most = BELL_AGAIN
        if self.bell is not None:
            self.bell.close()
            self.bell = None
            if self.clock() - self.bell_since >= BELL_STEADY:
                self.bell_delay = first
                self.bell_due = self.clock() + random.uniform(0, 3)     # not every machine in the same instant
                log('%s: the WebSocket closed; connecting again' % self.cfg['space'])
                return
        self.bell_due = self.clock() + self.bell_delay * random.uniform(0.8, 1.2)
        self.bell_delay = min(self.bell_delay * 2, most)
        if not self.bell_quiet:     # once per outage
            self.bell_quiet = True
            log('%s: no WebSocket (%s); polling until it works' % (self.cfg['space'], _worker_error(error)))

    def publish_loop(self):
        previous, published, backoff = None, None, 2
        client = None
        while not self.stopping.is_set():
            try:
                # Client construction can also fail for a bad certificate/config.
                if client is None:
                    client = RelayClient.for_space(self.cfg, timeout=PUBLISH_TIMEOUT)
                with SPACE_TRANSITION_LOCK:
                    if active_spaces(self.cfg, self.stopping) is None:
                        return
                    sessions = local_sessions(self.store, space=self.cfg['space'])
                if self.health is not None:
                    self.health.store('publish', 'ok')
                digest = _directory_digest(sessions)
                elapsed = self.clock() - published if published is not None else None
                if (elapsed is None or elapsed >= PUBLISH_EVERY or
                        (elapsed >= PUBLISH_MIN and (digest != previous or self.republish.is_set()))):
                    if not self._bound():
                        return
                    self.republish.clear()
                    client.put_sessions(sessions)
                    if not self._bound():
                        return
                    previous, published = digest, self.clock()
                    if self.health is not None:
                        self.health.ok('publish')
                backoff = 2
                self.stopping.wait(PUBLISH_CHECK)
            except Exception as error:
                # Keep forcing a publish until the replacement list is confirmed,
                # even after recovery if it matches the previously accepted list.
                self.republish.set()
                keep, backoff = self._error('publish', 'publish', error, backoff)
                if not keep:
                    return

    def run(self):
        cfg, store = self.cfg, self.store
        publisher = threading.Thread(name=self.name + '-publish', target=self.publish_loop, daemon=True)
        client = None
        backoff, probe_capability, checked_probes = 2, False, None
        needs_publish = False
        looked, follow_probes = None, 0     # when the inbox was last fetched; None: do it now
        log('serving Space %s' % cfg['space'])
        try:
            publisher.start()
            while not self.stopping.is_set():
                operation = 'startup'
                try:
                    if not self._bound():
                        return
                    if client is None:
                        client = RelayClient.for_space(cfg)
                    had_bell = self.bell is not None
                    self._connect_bell(client)
                    if self.bell is not None and not had_bell:
                        looked = None       # something may have come in before it could ring

                    def polled():
                        if self.health is not None:
                            self.health.ok('poll')
                        if needs_publish:
                            self.republish.set()

                    message_rang = False
                    if self.bell is not None and looked is not None and self.clock() - looked < BELL_LOOK:
                        try:
                            rung = self.bell.wait(self.wait)
                        except RelayError as error:
                            self._bell_failed(error)
                            continue
                        if 'probe' in rung:
                            follow_probes = self.clock() + PROBE_FOLLOW_UP
                        if 'inbox' in rung:
                            looked, message_rang = None, True
                        elif self.clock() >= follow_probes:
                            polled()        # the connection answered; nothing to fetch
                            backoff, needs_publish = 2, False
                            continue
                    if checked_probes is None or self.clock() - checked_probes >= PUBLISH_EVERY:
                        probe_capability = supports_onboarding_probes(client)
                        checked_probes = self.clock()
                    if probe_capability and (not message_rang or self.clock() < follow_probes):
                        operation = 'probe'
                        try:
                            confirm_onboarding_probes(store, client, cfg, self.stopping)
                        except RelayError as error:
                            if error.status == 401:
                                raise
                            # Optional typed receipts must not stop ordinary inbox traffic.
                            pass
                    if self.bell is not None and looked is not None and self.clock() - looked < BELL_LOOK:
                        continue            # only a probe rang
                    operation = 'poll'

                    def acknowledging():
                        nonlocal operation
                        operation = 'ack'

                    wait = self.wait
                    if self.bell is not None:
                        wait = 0
                    elif wait > 0:
                        wait = max(1, min(wait, int(self.bell_due - self.clock())))     # be back when it is due
                    take(store, client, cfg, wait, self.qualify(), self.stopping,
                         polled=polled, acknowledging=acknowledging)
                    looked = self.clock()
                    if self.health is not None:
                        self.health.store('poll', 'ok')
                    backoff, needs_publish = 2, False
                    if self.wait <= 0:
                        self.stopping.wait(1)  # no tight loop for configured zero wait
                except Exception as error:
                    looked = None
                    if not isinstance(error, inbox_store.StoreError):
                        needs_publish = True
                    keep, backoff = self._error('poll', operation, error, backoff)
                    if not keep:
                        return
        finally:
            self.stopping.set()
            if self.bell is not None:
                self.bell.close()
            if self.health is not None:
                self.health.stop()


class Waker:
    """Inside the connector loop: wake Auto Claude sessions whose process the desktop app stopped, so a waiting
    message is delivered without anyone opening anything (see watchdog.py). Never raises; logs only changes."""
    EVERY = 5          # seconds between checks
    AFTER = 3          # a message must have waited this long (lets a live plugin take it first)
    COOLDOWN = 120     # per session, between wakes
    FIRST_RETRY = 45   # ... but this soon while it has been stuck for less than COOLDOWN (the link may have been lost)
    ALARM_AFTER = 180  # a message still not taken after this long is reported to the front desk (once per message)

    def __init__(self):
        self.last = 0.0
        self.reported = set()
        self.codex = None
        self.perplexity = None
        self.claude = None
        self.observed = 0.0

    def tick(self, store):
        if store is None or os.environ.get('AGENT_MSG_DELIVERY_NO_WAKE'):
            return
        now = time.time()
        if now - self.last < self.EVERY:
            return
        self.last = now
        try:
            import watchdog
            args = argparse.Namespace(after=self.AFTER, wake=True, cooldown=self.COOLDOWN, max_wakes=1,
                                      first_retry=self.FIRST_RETRY, park=True,
                                      alarm_to=self.front_desk(store), alarm_after=self.ALARM_AFTER)
            path = Path(store.root) / watchdog.STATE_NAME
            state = watchdog.load_state(path)
            lines = []
            stuck = watchdog.check(store, args, state, now, out=lines.append)
            watchdog.save_state(path, state)
            if self.codex is None:
                import codex_headless
                self.codex = codex_headless.HeadlessCodex(log=log, log_dir=Path(store.root).parent / 'codex-headless')
            self.codex.tick(store, now)
            if self.perplexity is None:
                import perplexity_cli
                self.perplexity = perplexity_cli.Perplexity(Path(store.root).parent / 'perplexity', log=log)
            self.perplexity.tick(store, now)
            if self.claude is None:
                import claude_cli
                self.claude = claude_cli.ClaudeRunner(log=log)
            self.claude.tick(store)
            self.observe(store, now)
            names = {r['threadId'] for r in stuck}
            for line in lines:
                if 'alarm sent to' in line or 'alarm to' in line or 'put the desktop app back' in line or 'without opening it' in line or 'lost message' in line:
                    log('waker: %s' % line.strip(' ->'))
            for r in stuck:
                if r['threadId'] not in self.reported or r['action'].startswith(('woken', 'wake failed')):
                    log('waker: %s (%s) %d waiting, consumer=%s -> %s' % (r['name'], r['host'], r['pending'],
                                                                       r['consumer'], r['action']))
            for gone in self.reported - names:
                log('waker: %s no longer stuck' % gone[:12])
            self.reported = names
        except Exception as error:  # noqa: BLE001 - the waker must never stop the connector
            log('waker error: %s (%s)' % (type(error).__name__, str(error)[:160]))

    def observe(self, store, now):
        """Every 30 minutes, one record in observe/observe-YYYYMMDD.jsonl (see observe.py report)."""
        import observe
        if now - self.observed < observe.INTERVAL:
            return
        self.observed = now
        try:
            observe.write(store.root, observe.snapshot(store.root, now))
        except Exception as error:  # noqa: BLE001 - observing must never stop delivery
            log('observe error: %s' % type(error).__name__)

    @staticmethod
    def front_desk(store):
        """The machine's front desk session name (who hears about stuck messages), or None."""
        try:
            with store._locked():
                _, state = store._load()
            desk = state.get('frontDesk')
            return state['sessions'][desk]['name'] if desk in state.get('sessions', {}) else None
        except Exception:  # noqa: BLE001
            return None


def run(once=False, wait=WAIT, service=False):
    """Take messages from every space this machine joined until stopped. `service` (what autostart starts): log to a
    file, wait for another connector to stop instead of running beside it, and exit 0 (no restart) when
    `connector.py stop` asks. Spaces joined or left while it runs are picked up. On a machine that is on no relay it still
    wakes stopped sessions and delivers to Codex (see Waker)."""
    home = relay_home()
    startup_generation = os.environ.get(autostart.STARTUP_GENERATION) if service and os.name == 'nt' else None
    if service:
        autostart.open_log(home)
    def startup_allowed():
        return startup_generation is None or autostart.launcher_current(startup_generation)
    if not startup_allowed():
        log('Windows login launcher was removed or replaced; not starting')
        return 0
    if not once and not autostart.acquire(home):
        if not service:
            print('another connector is already running here (pid %s); stop it with: connector.py stop'
                  % autostart.running(home), file=sys.stderr)
            return -1
        log('another connector is running; waiting for it to stop')
        while True:
            if startup_generation is not None and not startup_allowed():
                log('Windows login launcher was removed or replaced while waiting; not starting')
                return 0
            if startup_generation is None and not autostart.target_path().exists():
                log('the login item was removed; not starting')
                return 0
            if autostart.acquire(home):
                break
            time.sleep(2)
        if not startup_allowed():
            log('Windows login launcher was removed or replaced during lock acquisition; not starting')
            return 0
    elif not startup_allowed():
        log('Windows login launcher was removed or replaced during lock acquisition; not starting')
        return 0
    spaces = load_spaces()
    if not spaces and once:
        pick_space()  # raises the "join first" error
    log('connector for %s' % ('this machine only (no relay joined)' if not spaces else '') + ', '.join('%s -> %s' % (c['device'], c['url']) if len(spaces) == 1 else
                                       '%s in %s' % (c['device'], c['space']) for c in spaces))
    if once:
        store = inbox_store.Store(inbox_store.default_runtime())
        store.set_spaces([c['space'] for c in spaces])
        total = 0
        store.touch_owned()
        for cfg in spaces:
            client = RelayClient.for_space(cfg)
            with SPACE_TRANSITION_LOCK:
                if active_spaces(cfg) is None:
                    continue
                sessions = local_sessions(store, space=cfg['space'])
            client.put_sessions(sessions)
            if supports_onboarding_probes(client):
                confirm_onboarding_probes(store, client, cfg)
            total += take(store, client, cfg, 0, len(spaces) > 1)
        return total
    workers = {}
    qualify = lambda: len(workers) > 1  # noqa: E731
    touched = None
    store = None
    health = connector_health.Health(home)
    diagnosed_names = set()
    waker = Waker()
    try:
        while True:
            if autostart.stop_requested(home):
                log('stopped (connector.py stop)')
                return 0
            with SPACE_TRANSITION_LOCK:
                spaces = load_spaces()
                by_name = {cfg['space']: cfg for cfg in spaces}
                for name in diagnosed_names - by_name.keys():
                    health.detach(name)
                diagnosed_names = set(by_name)
                for name, worker in list(workers.items()):
                    cfg = by_name.get(name)
                    # A 401 is terminal for these credentials, even if there
                    # are other Spaces. Do not recreate the same worker forever.
                    if cfg is None or worker.key() != space_binding(cfg) or (worker.stopping.is_set() and not worker.removed):
                        worker.stopping.set()
                        health.detach(name)
                        del workers[name]
                        if cfg is None:
                            log('left %s; not serving it any more' % name)
                try:
                    if store is None:
                        store = inbox_store.Store(inbox_store.default_runtime())
                    store.set_spaces(list(by_name))
                    now = time.monotonic()
                    if touched is None or now - touched > PUBLISH_EVERY / 2:
                        store.touch_owned()
                        touched = now
                except (inbox_store.StoreError, OSError, MemoryError):
                    # MemoryError: the machine ran out of commit (seen 2026-12-20 during a 25 GB training job). Keep
                    # running and retry; exiting here left the machine with no connector at all.
                    if health.store != 'unreadable':
                        log('local Store unavailable; keeping Connector alive without starting unsynchronized Space workers')
                    health.store = 'unreadable'
                    for name in by_name:
                        health.blocked(name)
                else:
                    if health.store == 'unreadable':
                        log('local Store readable again')
                    health.store = 'ok'
                    for name, cfg in by_name.items():
                        if name not in workers:
                            worker = workers[name] = SpaceWorker(cfg, store, wait, qualify, health.attach(name))
                            worker.start()
            try:
                health.flush()
            except (OSError, ValueError):
                pass  # diagnostics are best effort and must not stop the Connector
            waker.tick(store)
            time.sleep(1 if not service else 5)
    finally:
        with SPACE_TRANSITION_LOCK:
            for worker in workers.values():
                worker.stopping.set()
        try:
            health.flush(running=False)
        except (OSError, ValueError):
            pass


def print_directory_entry(d, cfg, qualify):
    label = d.get('displayName') or ''
    dot = '.%s' % cfg['space'] if qualify else ''
    role = d.get('role') or ('admin' if d.get('admin') else '')
    for s in d['sessions']:
        print('%s@%s%s  %s(%s)%s%s%s' % (s['name'], d['name'], dot, '"%s"  ' % label if label else '', s['host'] or '?',
                                       '  [%s]' % role if role and role != 'member' else '',
                                       '  front desk' if s.get('front') else '',
                                       '  <- this machine' if d['name'] == cfg['device'] else ''))


VISIBILITY = {'front': 'front desk', 'shared': 'shared', 'reply': 'replies only', 'local': 'local only'}


DESK_SOURCE = {'space': 'its own', 'none': 'none in this space', 'default': 'the machine\'s front desk'}


def join_relay(url, invite, device, space=None, cert_sha256=None, force=False):
    """Join a relay as an extra space; never replaces one unless `force`. Returns its settings."""
    name = space or space_name_for(url)
    same = next((c for c in load_spaces() if c['url'].rstrip('/') == url.rstrip('/')), None)
    if same and same['space'] != name:
        raise RelayError('this machine is already in that relay, as the space %s' % same['space'])
    if load_config(name) and not force:
        raise RelayError('this machine already has a space called %s (%s): add this relay with --space <another name>'
                         % (name, load_config(name)['url']))
    ca = fetch_pinned_cert(url, cert_sha256) if cert_sha256 else None
    out = RelayClient(url, ca=ca).join(invite, device)
    cfg = {'url': url, 'device': out['device'], 'token': out['token'], 'space': name, 'joinedAt': time.time()}
    if ca:
        cfg['ca'] = ca
    save_space(cfg)
    inbox_store.remember_runtime()
    return cfg


def bind_hint(store, name):
    """Say so when the agent of a Claude Code or Codex conversation uses an address that is not its conversation: messages
    to such an address wait until somebody reads them, and nothing brings them into the conversation."""
    t = store.find(name)
    if not connect.conversations() or t is None or not store.is_address(t):
        return
    reach = next((s.get('reach') or {} for s in store.sessions() if s['threadId'] == t), {})
    shared = [sp for sp, how in reach.items() if how == 'shared']
    print('NOT CONNECTED: %s is only an address. Its messages do not enter this conversation; they wait until somebody looks '
          'here. Give the name to this conversation: %s' % (name, connect.again(name, shared[0] if shared else None, ' --take-over')))


def space_option(store, opts, needed):
    """The space a session command acts on. Keeps the inbox's list of spaces current. With several spaces, `needed`
    commands must name one; None means the first (or no) space."""
    names = [c['space'] for c in load_spaces()]
    store.set_spaces(names)
    chosen = getattr(opts, 'space', None)
    if chosen:
        if chosen not in names:
            raise inbox_store.Refused('no space called %r here (spaces: %s)' % (chosen, ', '.join(names) or 'none'))
        return chosen
    if needed and len(names) > 1:
        raise inbox_store.Refused('this machine is in several spaces (%s): name one with --space' % ', '.join(names))
    return None


def sessions_command(opts, p):
    """Inspect local sessions, or change this machine's inbox and publish changes."""
    from health_watch import read_inbox, snapshot
    runtime = inbox_store.default_runtime()
    if opts.cmd == 'sessions':
        report = snapshot(runtime, relay_home(), space=opts.space, include_summaries=True)
        if report['state']['status'] not in ('ok', 'uninitialized'):
            raise inbox_store.StoreError('state.json: %s; use connector.py health' % report['state']['status'])
        for s in report['sessions']:
            reach = s['spaces']
            if not opts.space and len(reach) == 1:
                where = VISIBILITY.get(next(iter(reach.values()))['visibility'], 'unknown')
            else:
                where = ', '.join('%s: %s' % (sp, VISIBILITY.get(row['visibility'], 'unknown')) for sp, row in reach.items())
            print('%-24s %-12s %-12s %s' % (s['name'] or '(invalid name)', s['host'],
                                            where or ('local only' if report['spaces'] else 'no relay yet'), s['summary']))
        print('\nfront desk: %s' % (report.get('defaultFrontDesk') or 'none'))
        for sp, desk in report['spaces'].items():
            print('  in %s: %s%s' % (sp, desk['frontDesk'] or ('unknown' if desk['publication'] == 'unknown' else 'none'),
                                      ' (%s)' % DESK_SOURCE['default'] if desk.get('frontDeskSource') == 'default' and desk['frontDesk'] else ''))
        return 0
    if opts.cmd == 'inbox' and not opts.done:
        t, msgs = read_inbox(runtime, opts.session, include_unaddressed=True)
        if opts.ack_read:
            inbox_store.Store(runtime).record_read(t)
        for m in msgs:
            origin = m.get('origin')
            space = origin.get('space') if isinstance(origin, dict) else None
            print('--- %s  from %s  %s%s%s' % (m['id'], m['sender'], time.strftime('%Y-%m-%d %H:%M', time.localtime(m['receivedAt'])),
                                            '  [%s]' % space if space else '',
                                            '' if m.get('to') else '  (not addressed to a session)'))
            print('(a connection check: it counts only when it enters the conversation, not when it is read here)'
                  if m['sender'] == connect.CHECK_SENDER else m['body'])
            for a in m.get('attachments') or []:
                print('  attached: %s' % a['path'])
        if msgs:
            print('\nwhen handled: connector.py inbox %s --done %s' % (opts.session, ' '.join(m['id'] for m in msgs)))
        else:
            print('nothing waiting for %s' % opts.session)
        bind_hint(inbox_store.Store(runtime), opts.session)
        return 0
    store = inbox_store.Store(runtime)
    if opts.cmd == 'bind':
        thread, host = opts.thread, opts.host
        for var, h in connect.SESSION_VARIABLES:
            if os.environ.get(var) and (not thread or thread == os.environ[var]):
                thread, host = os.environ[var], host or h
                break
        if not thread:
            p.error('bind needs --thread, or run it inside the session ($CLAUDE_CODE_SESSION_ID / $CODEX_THREAD_ID / $PERPLEXITY_TASK_ID)')
        sp = space_option(store, opts, True)
        if not host and not next((x.get('host') for x in store.sessions() if x['threadId'] == thread), None):
            p.error('which app is session %s in? Add --host claude or --host codex: without it nothing would deliver '
                    'its messages' % thread)
        out = store.bind(opts.session, thread, host=host, space=sp, share=not opts.local, auto=not opts.manual)
        if out['renamed']:
            print('old holder of %s renamed to %s (unshared, Auto off)%s' % (
                out['name'], out['renamed'], '; front desk handed over' if out['deskFrom'] else ''))
        print('moved %d pending message(s) here' % out['moved'] if out['renamed'] else 'no previous holder')
        if out.get('delivering'):
            print('NOTE: %d message(s) had already been handed to the old holder and stay with %s' % (
                out['delivering'], out['renamed']))
        print('%s -> %s; %s; Auto %s; %d pending' % (out['name'], thread, 'local only' if opts.local else
                                                     'shared%s' % (' in %s' % out['space'] if out['space'] else ''),
                                                     out['auto']['state'], out['pending']))
    elif opts.cmd == 'release':
        out = store.release(opts.session, move_to=opts.move_to, force=opts.force)
        print('%s released (registration %s deleted)%s' % (out['name'], out['threadId'],
              '; %d pending message(s) moved to %s' % (out['moved'], out['movedTo']) if out['moved'] else ''))
    elif opts.cmd == 'register':
        if connect.conversations() and not opts.address_only:
            print('NOT CONNECTED, nothing was registered: "register" only makes an address, and messages to it would never '
                  'enter this conversation.\nUse instead: %s\n(For an address without a conversation, on purpose: add '
                  '--address-only.)' % connect.again(opts.session, opts.space), file=sys.stderr)
            return 1
        sp = space_option(store, opts, True)
        t = store.register_named(opts.session, host=opts.host, space=sp, claim_default=False)
        view = store.overview()
        me = next(x for x in view['sessions'] if x['threadId'] == t)
        print('%s is registered (%s); it stays online while the connector runs (connector.py autostart install). '
              'Read its messages with: connector.py inbox %s'
              % (me['name'], VISIBILITY[(me.get('reach') or {}).get(sp, me['visibility'])] if sp or me.get('reach') else
                 'for this machine; no relay yet. Once this machine joins one, other machines there can reach it; '
                 'to keep it here: connector.py share %s --off' % me['name'], me['name']))
        bind_hint(store, me['name'])
    elif opts.cmd == 'inbox':
        t = store.find(opts.session)
        if t is None:
            raise inbox_store.Refused('no session named %r' % opts.session)
        for msg_id in opts.done:
            store.mark_read(msg_id, t)
        print('marked handled: %s' % ', '.join(opts.done))
        return 0
    elif opts.cmd == 'front-desk':
        sp = space_option(store, opts, False)
        where = ' in %s' % sp if sp else ''
        if opts.clear:
            store.set_front_desk(None, by='cli', space=sp)
            print('no front desk%s: messages for this machine%s show in every session' % (where, ' from that space' if sp else ''))
        elif opts.default:
            if not sp:
                p.error('--default needs --space')
            out = store.set_front_desk(None, by='cli', space=sp, default=True)
            print('%s uses the machine\'s front desk again (%s)' % (sp, out['frontDesk'] or 'none'))
        else:
            if not opts.session:
                p.error('front-desk needs a session name, or --clear')
            t = store.find(opts.session)
            if t is None:
                raise inbox_store.Refused('no session named %r' % opts.session)
            if opts.release:
                out = store.release_front_desk(t, to=opts.to, by='cli', space=sp)
                print('%s gave the front desk%s %s' % (opts.session, where, 'to %s' % out['frontDesk'] if out['frontDesk'] else 'up'))
            else:
                store.claim_front_desk(t, by='cli', take_over=opts.take_over, space=sp)
                print('%s is the front desk%s: messages to @<this machine>, relay notices and messages for sessions that '
                      'are not open to other machines go there' % (opts.session, where))
    else:
        t = store.find(opts.session)
        if t is None:
            raise inbox_store.Refused('no session named %r' % opts.session)
        if opts.cmd == 'auto':
            # The other hosts have this switch only in their own panel.
            if store.status(t)['host'] not in ('antigravity', 'perplexity'):
                raise inbox_store.Refused('auto is for Antigravity and Perplexity conversations; %s has the switch in its own Inbox panel' % opts.session)
            if opts.off:
                store.disable_auto(t)
                print('%s: Auto off; new messages wait' % opts.session)
            else:
                store.enable_auto(t)
                waiting = sum(1 for m in store.snapshot(t)['messages'] if m['status'] == 'pending' and not m.get('noAuto'))
                print('%s: Auto on; messages enter the conversation when it is idle%s' % (
                    opts.session, ' (%d waiting now)' % waiting if waiting else ''))
            return 0
        if opts.cmd == 'share':
            sp = space_option(store, opts, True)
            out = store.set_profile(t, shared=not opts.off, by='cli', space=sp)
            vis = (out.get('reach') or {}).get(sp, out['visibility'])
            print('%s: %s%s' % (out['name'], VISIBILITY[vis], ' in %s' % sp if sp else ''))
        else:
            out = store.set_profile(t, summary=opts.summary)
            print('%s: %s' % (out['name'], out['summary'] or '(no summary)'))
    if load_spaces():
        told = publish_all(store)
        print('(published to %s)' % ('the relay' if told == 1 else '%d spaces' % told))
    return 0


def routing_command(opts):
    store = inbox_store.Store(inbox_store.default_runtime())
    # This CLI is the trusted local OS operator surface, not a remote agent endpoint.
    actor = 'local-owner'
    if opts.cmd == 'team-set':
        result = store.set_team(opts.team, opts.background, opts.goal, actor=actor)
    elif opts.cmd == 'team-list':
        result = store.team_catalog()
    elif opts.cmd == 'team-session':
        store.set_team_session(opts.team, opts.session_id, opts.action == 'allow', actor=actor)
        result = store.routing_directory(opts.team)
    elif opts.cmd == 'team-admin':
        store.set_team_admin(opts.team, opts.principal, opts.action == 'grant', actor=actor)
        result = {'team': opts.team, 'principal': opts.principal, 'admin': opts.action == 'grant'}
    elif opts.cmd == 'team-permissions':
        result = store.team_permissions(opts.team, actor=actor)
    elif opts.cmd == 'routing-directory':
        result = store.routing_directory(opts.team)
    else:
        if opts.cmd == 'request-summary':
            result = store.request_team_summary(opts.team, opts.session_id, opts.message_id)
        else:
            try:
                body = sys.stdin.read(12001)
            except UnicodeDecodeError:
                raise inbox_store.Refused('route-message reads UTF-8 text from stdin') from None
            result = store.route_message(opts.team, opts.session_id, opts.sender, body, msg_id=opts.message_id)
        result = {k: result.get(k) for k in ('id', 'to', 'toName', 'status', 'duplicate')}
    print(json.dumps(result, ensure_ascii=False))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description='Connect this machine to an Agent Msg Delivery relay')
    sub = p.add_subparsers(dest='cmd', required=True)
    j = sub.add_parser('join')
    j.add_argument('--relay', required=True)
    j.add_argument('--invite', required=True)
    j.add_argument('--name', required=True, help='this machine\'s name on the relay, e.g. mac or win')
    j.add_argument('--cert-sha256', help='pin the relay\'s self-signed certificate (the admin prints it with the invite)')
    j.add_argument('--space', help='this machine\'s name for the relay (default: from its address, e.g. projecta)')
    j.add_argument('--force', action='store_true', help='replace a space of that name (joined again)')
    r = sub.add_parser('run')
    r.add_argument('--once', action='store_true', help='publish, take what is waiting, and exit')
    r.add_argument('--wait', type=int, default=WAIT)
    r.add_argument('--service', action='store_true', help='as started by autostart: log to a file, never give up')
    sub.add_parser('stop', help='ask the running connector to stop')
    a = sub.add_parser('autostart', help='start the connector at login and keep it running (install, remove, status)')
    a.add_argument('action', choices=('install', 'remove', 'status'))
    status = sub.add_parser('status', help='probe Relay status without changing local state; --offline for local diagnostics')
    status.add_argument('--offline', action='store_true', help='do not contact any Relay')
    diagnostic = sub.add_parser('health', help='inspect local Connector, Store and session health (no writes or network)')
    diagnostic.add_argument('--json', action='store_true', help='print a structured health report')
    message = sub.add_parser('message', help='look up one exact local message ID without writes or Relay requests')
    message.add_argument('id', metavar='MESSAGE_ID')
    message.add_argument('--json', action='store_true', help='print only status and recorded timestamps')
    orphans = sub.add_parser('orphans', help='preview or explicitly archive messages whose local target is missing')
    orphans.add_argument('--archive', nargs='+', metavar='MESSAGE_ID', help='archive only these exact IDs; without this flag, preview only')
    from health_watch import bounded_interval, bounded_wait
    observer = sub.add_parser('watch', help='stream read-only pending hints for one exact local session (NDJSON)')
    observer.add_argument('session', help='local session ID or unambiguous name; bound once and never rerouted')
    observer.add_argument('--include-unaddressed', action='store_true', help='also observe local items without a destination')
    observer.add_argument('--interval', type=bounded_interval, default=2, metavar='SECONDS', help='polling interval (default 2s)')
    observer.add_argument('--max-wait', type=bounded_wait, metavar='SECONDS', help='stop after this long (0: sample once)')
    n = sub.add_parser('set-name', help='set this machine\'s display name')
    n.add_argument('display_name', help='e.g. "Alex\'s PC"; "" clears it')
    sub.add_parser('leave', help='leave the relay: delete this machine there, and its token here')
    k = sub.add_parser('kick', help='remove another machine (the master: admins and members; an admin: members)')
    k.add_argument('device')
    sub.add_parser('directory')
    i = sub.add_parser('invite', help='invite a machine (master or admin); prints a message for the invitee\'s agent')
    i.add_argument('--role', choices=('member', 'admin'), default='member')
    i.add_argument('--hours', type=float, default=24)
    i.add_argument('--uses', type=int, default=1)
    i.add_argument('--note', default='', help='optional note (not interpreted as an onboarding command)')
    i.add_argument('--destination', metavar='SESSION', help='exact, listed local session for an automatic onboarding invite')
    i.add_argument('--recipient-space', metavar='SPACE', help='fixed local Space name on the invitee; requires --destination')
    v = sub.add_parser('invites', help='open invites (master or admin)')
    v.add_argument('--cancel', metavar='ID')
    o = sub.add_parser('role', help='make a machine an admin or a member (master only)')
    o.add_argument('device')
    o.add_argument('role', choices=('admin', 'member'))
    h = sub.add_parser('handover', help='offer master to another machine (master only); it must accept')
    h.add_argument('device', nargs='?')
    h.add_argument('--cancel', action='store_true')
    sub.add_parser('accept-master', help='accept a handover offered to this machine')
    sub.add_parser('web', help='print a one-time link to the relay\'s web page, signed in as this machine')
    sub.add_parser('sessions', help='this machine\'s sessions: who can reach each one, its summary, the front desk')
    cn = sub.add_parser('connect', help='connect this conversation: joins, starts the connector, names the conversation, and '
                                        'checks that a message enters it; stops at the first step that is not done')
    cn.add_argument('name', help='the name others write to')
    cn.add_argument('--relay', help='from an invitation')
    cn.add_argument('--invite', help='from an invitation')
    cn.add_argument('--machine', help='what to call this machine on that relay (only for joining)')
    cn.add_argument('--display-name', help='what people see next to the machine\'s name')
    cn.add_argument('--cert-sha256', help='from an invitation to a relay on its own server')
    cn.add_argument('--session', help='the conversation, by its present name (default: the one this command runs in)')
    cn.add_argument('--auto', action='store_true', help='let messages in without asking; only after the user agreed')
    cn.add_argument('--take-over', action='store_true', help='take the name, and its waiting messages, from an address made with register')
    rg = sub.add_parser('register', help='a session for an agent without an Agent Msg Inbox panel (kept alive by the connector)')
    rg.add_argument('session')
    rg.add_argument('--host', help='the app the agent runs in, for others to see (claude, codex, ...)')
    rg.add_argument('--address-only', action='store_true', help='register from inside a conversation all the same: messages '
                                                                'to this name will not enter it')
    bd = sub.add_parser('bind', help='make THIS host session the one called <name>: an old holder becomes <name>-old '
                                     '(unshared, Auto off), its pending messages move here, then share and Auto on')
    bd.add_argument('session', metavar='name')
    bd.add_argument('--thread', help='the session ID to bind (default: $CLAUDE_CODE_SESSION_ID, $CODEX_THREAD_ID, then $PERPLEXITY_TASK_ID)')
    bd.add_argument('--host', help='claude, codex or perplexity (default: from the environment variable that gave the ID)')
    bd.add_argument('--local', action='store_true', help='do not share it with other machines')
    bd.add_argument('--manual', action='store_true', help='leave Auto off')
    rl = sub.add_parser('release', help='give a name back: unshare, drop its front desk, Auto off, delete the registration')
    rl.add_argument('session', metavar='name')
    rl.add_argument('--move-to', help='move its pending messages to this session (required while any are pending)')
    rl.add_argument('--force', action='store_true', help='release even though a host session polls it right now')
    ib = sub.add_parser('inbox', help='view pending messages; no receipt unless --ack-read or --done is requested')
    ib.add_argument('session')
    receipt = ib.add_mutually_exclusive_group()
    receipt.add_argument('--done', nargs='+', metavar='ID', help='explicitly mark these IDs handled (they stop showing)')
    receipt.add_argument('--ack-read', action='store_true', help='record an explicit read timestamp without marking messages handled')
    sh = sub.add_parser('share', help='let other machines reach a session (listed, with its summary); --off: local only')
    sh.add_argument('session')
    sh.add_argument('--off', action='store_true')
    au = sub.add_parser('auto', help='let messages enter an Antigravity conversation by themselves; --off: only show that they wait')
    au.add_argument('session')
    au.add_argument('--off', action='store_true')
    de = sub.add_parser('describe', help='set what a session works on, one line other machines see ("" clears it)')
    de.add_argument('session')
    de.add_argument('summary')
    fd = sub.add_parser('front-desk', help='claim the front desk for a session (gets messages for @machine); refused '
                                           'while another session holds it, unless --take-over')
    fd.add_argument('session', nargs='?')
    fd.add_argument('--take-over', action='store_true', help='replace the current holder (only when the user says so)')
    fd.add_argument('--release', action='store_true', help='the named session gives the front desk up (or --to another)')
    fd.add_argument('--to', help='with --release: pass it to this session')
    fd.add_argument('--clear', action='store_true', help='no front desk (only when the user says so)')
    fd.add_argument('--default', action='store_true', help='with --space: that space uses the machine\'s front desk again')
    sp = sub.add_parser('spaces', help='the relays (spaces) this machine joined; --rename <old> <new>')
    sp.add_argument('--rename', nargs=2, metavar=('OLD', 'NEW'))
    team = sub.add_parser('team-set', help='set the locally stored routing team background and goal')
    team.add_argument('team')
    team.add_argument('--background', required=True)
    team.add_argument('--goal', required=True)
    sub.add_parser('team-list', help='show local routing teams (admin only)')
    grant = sub.add_parser('team-session', help='allow or revoke an exact ID in a local routing team')
    grant.add_argument('team')
    grant.add_argument('action', choices=('allow', 'revoke'))
    grant.add_argument('session_id')
    admin = sub.add_parser('team-admin', help='grant or revoke an admin as the local team owner')
    admin.add_argument('team')
    admin.add_argument('action', choices=('grant', 'revoke'))
    admin.add_argument('principal')
    perms = sub.add_parser('team-permissions', help='show the local operator role for this routing team')
    perms.add_argument('team')
    directory = sub.add_parser('routing-directory', help='show only sessions allowed in a routing team')
    directory.add_argument('team')
    send = sub.add_parser('route-message', help='enqueue to an allowlisted session ID; body from stdin')
    send.add_argument('team')
    send.add_argument('session_id')
    send.add_argument('--sender', required=True)
    send.add_argument('--message-id', required=True)
    forward = sub.add_parser('forward-local', help='explicitly forward one addressed message to an exact local session and mark handled')
    forward.add_argument('--source', required=True, help='immutable local recipient session ID of the original message')
    forward.add_argument('--to', required=True, help='exact local destination session ID')
    forward.add_argument('--id', required=True, help='exact original message ID')
    request = sub.add_parser('request-summary', help='queue a fixed summary refresh for an allowlisted session')
    request.add_argument('team')
    request.add_argument('session_id')
    request.add_argument('--message-id', required=True)
    local_routing = ('team-set', 'team-list', 'team-session', 'team-admin', 'team-permissions',
                     'routing-directory', 'route-message', 'request-summary')
    for name, parser in sub.choices.items():
        if name not in (*local_routing, 'join', 'run', 'stop', 'autostart', 'spaces', 'describe', 'auto', 'inbox', 'forward-local', 'watch', 'message', 'orphans'):
            parser.add_argument('--space', help='which space (needed when this machine is in several)')
    opts = p.parse_args(argv)
    try:
        if opts.cmd in local_routing:
            return routing_command(opts)
        if opts.cmd == 'forward-local':
            from local_forward import forward_local
            store = inbox_store.Store(inbox_store.default_runtime())
            print(json.dumps(forward_local(store, opts.source, opts.to, opts.id), ensure_ascii=False))
            return 0
        if opts.cmd == 'join':
            url = check_url(opts.relay)
            out = join_relay(url, opts.invite, opts.name, opts.space, opts.cert_sha256, opts.force)
            name = out['space']
            store = inbox_store.Store(inbox_store.default_runtime())
            names = store.set_spaces([c['space'] for c in load_spaces()])
            print('joined %s as %s (space %s)' % (url, out['device'], name))
            if len(names) > 1:
                print('this machine is now in %d spaces (%s). Nothing here is shared in %s yet: '
                      'connector.py share <session> --space %s. Its front desk is the machine\'s, unless you give it '
                      'its own: connector.py front-desk <session> --space %s' % (len(names), ', '.join(names), name, name, name))
            else:
                print('front desk (@%s): the first session that opens its Agent Msg Inbox panel here takes it; or run: '
                      'connector.py front-desk <session>' % out['device'])
            print('NOT CONNECTED YET: the machine has joined, but no conversation can get messages from there. Next, inside the '
                  'conversation: %s' % connect.again('<a name for it>', name if len(names) > 1 else None))
            return 0
        if opts.cmd == 'connect':
            return connect.run(opts, connector=__file__, join=join_relay, publish=publish_all)
        if opts.cmd == 'spaces':
            store = inbox_store.Store(inbox_store.default_runtime())
            if opts.rename:
                store.rename_configured_space(*opts.rename)
                print('the space %s is now called %s here (only this machine uses that name)' % tuple(opts.rename))
                return 0
            spaces = load_spaces()
            for c in spaces:
                print('%-14s %s as %s' % (c['space'], c['url'], c['device']))
            if not spaces:
                print('no spaces: this machine has not joined a relay')
            return 0
        if opts.cmd == 'stop':
            home = relay_home()
            if autostart.request_stop(home):
                print('asked the connector to stop (verified owner); use health to confirm exit')
                return 0
            if autostart.running(home) is None:
                print('no Connector is running here')
                return 0
            print('stop not sent: Connector ownership could not be verified for safe shutdown', file=sys.stderr)
            return 1
        if opts.cmd == 'autostart':
            if opts.action == 'install':
                print('inbox: %s' % inbox_store.remember_runtime())  # the same inbox for every command from now on
            fn = {'install': lambda: autostart.install(__file__, relay_home()), 'remove': lambda: autostart.remove(relay_home()),
                  'status': lambda: autostart.status(relay_home())}[opts.action]
            try:
                for line in fn():
                    print(line)
            except (OSError, RuntimeError) as error:
                print('autostart %s failed: %s' % (opts.action, error), file=sys.stderr)
                return 1
            return 0
        if opts.cmd == 'run':
            n = run(once=opts.once, wait=opts.wait, service=opts.service)
            if opts.once:
                print('took %d message(s)' % n)
            return 1 if n < 0 else 0
        if opts.cmd in ('sessions', 'share', 'describe', 'front-desk', 'register', 'inbox', 'bind', 'release', 'auto'):
            return sessions_command(opts, p)
        if opts.cmd == 'orphans':
            from health_watch import orphan_preview
            runtime = inbox_store.default_runtime()
            if opts.archive:
                orphan_preview(runtime)  # refuse missing or unreadable state without initializing the Store
                result = {'archived': inbox_store.Store(runtime).archive_orphans(opts.archive)}
            else:
                result = {'candidates': orphan_preview(runtime)}
            print(json.dumps(result, ensure_ascii=True))
            return 0
        if opts.cmd == 'message':
            from health_watch import message_status, print_message_status
            result = message_status(inbox_store.default_runtime(), opts.id)
            print_message_status(result, json_output=opts.json)
            return int(result['status'] in ('inbox_unavailable', 'ambiguous_local_id', 'not_found_locally'))
        if opts.cmd == 'watch':
            from health_watch import watch
            return watch(inbox_store.default_runtime(), opts.session, interval=opts.interval, max_wait=opts.max_wait,
                         include_unaddressed=opts.include_unaddressed)
        if opts.cmd == 'health' or (opts.cmd == 'status' and opts.offline):
            from health_watch import print_health, snapshot
            print_health(snapshot(inbox_store.default_runtime(), relay_home(), space=opts.space),
                         json_output=getattr(opts, 'json', False))
            return 0
        if opts.cmd == 'status':
            from health_watch import snapshot
            all_spaces = load_spaces(migrate=False)
            if not all_spaces:
                raise RelayError('this machine has not joined a relay')
            report = snapshot(inbox_store.default_runtime(), relay_home(), space=opts.space)
            spaces = [cfg for cfg in all_spaces if opts.space is None or cfg['space'] == opts.space]
            print('state:   %s; inbox: %s (local only)' % (report['state']['status'], report['inbox']['status']))
            for cfg in spaces:
                client = RelayClient.for_space(cfg, timeout=15)
                if len(all_spaces) > 1:
                    print('space:   %s' % cfg['space'])
                try:
                    version = client.health().get('version')
                    me = client.me()
                except RelayError as error:
                    print('relay:   unavailable (%s)' % (('HTTP %s' % error.status) if type(error.status) is int else 'network'))
                    continue
                print('relay:   %s (version %s)' % (cfg['url'], version))
                print('device:  %s%s' % (me['device'], ' (%s)' % me['displayName'] if me.get('displayName') else ''))
                role = me.get('role') or ('admin' if me.get('admin') else 'member')  # relays before 0.3.0 have no roles
                print('role:    %s%s' % (role, {'master': ' (kicks admins and members, sets roles, can hand over)',
                                                'admin': ' (invites and kicks members)'}.get(role, '')))
                offer = me.get('handover')
                if offer and offer['to'] == me['device']:
                    print('offer:   %s offers master to this machine; accept with: connector.py accept-master' % offer['from'])
                elif offer:
                    print('offer:   master offered to %s (cancel: connector.py handover --cancel)' % offer['to'])
                local = report['spaces'].get(cfg['space'], {}).get('locallyEligibleCount')
                print('eligible local sessions: %s (Relay publication not checked)\n' % (local if local is not None else 'unknown'))
            for line in autostart.status(relay_home()):
                print(line)
            return 0
        if opts.cmd == 'directory':
            spaces = [pick_space(opts.space)] if opts.space else load_spaces()
            if not spaces:
                pick_space()
            for cfg in spaces:
                if len(load_spaces()) > 1:
                    print('[%s]' % cfg['space'])
                for d in RelayClient.for_space(cfg, timeout=15).directory():
                    print_directory_entry(d, cfg, len(load_spaces()) > 1)
            return 0
        client, cfg = RelayClient.from_config(opts.space)
        if opts.cmd == 'leave':
            try:
                client.leave()
            except RelayError as error:
                if error.status != 401:  # 401: the relay no longer knows this token anyway
                    raise
            forget_space(cfg['space'])
            inbox_store.Store(inbox_store.default_runtime()).set_spaces([c['space'] for c in load_spaces()])
            print('%s left %s (space %s); its sessions there and the messages waiting for it are deleted, and this '
                  'machine\'s token for it is forgotten. A running connector stops serving it by itself. To come back: '
                  'join with a new invite.' % (cfg['device'], cfg['url'], cfg['space']))
            return 0
        if opts.cmd == 'kick':
            out = client.kick(opts.device)
            print('%s was removed from the relay; its name stays taken.' % out['kicked'])
            return 0
        if opts.cmd == 'invite':
            if bool(opts.destination) != bool(opts.recipient_space):
                raise RelayError('--destination and --recipient-space are required together')
            if opts.destination:
                if opts.role != 'member' or opts.uses != 1:
                    raise RelayError('an automatic onboarding invite is single-use and member-only')
                if not client.supports('onboardingProbes'):
                    raise RelayError('this Relay does not support scoped onboarding invitations')
                out = client.invite(opts.role, opts.hours, opts.uses, opts.note,
                                    destination=opts.destination, recipient_space=opts.recipient_space)
                # This output is the one confidential copyable invitation. A suffix
                # with a second URL would invalidate the strict host envelope.
                print(out['message'])
            else:
                out = client.invite(opts.role, opts.hours, opts.uses, opts.note)
                print(out['message'])
                print('\n(the same message as a page: %s)' % out['url'])
            return 0
        if opts.cmd == 'invites':
            if opts.cancel:
                print('cancelled %s' % client.cancel_invite(opts.cancel)['cancelled'])
                return 0
            invites = client.invites()
            for inv in invites:
                print('%-14s %-7s from %-12s until %s  %s' % (inv['id'], inv['role'], inv['createdBy'],
                      time.strftime('%Y-%m-%d %H:%M', time.localtime(inv['expires'])), inv['note']))
            if not invites:
                print('no open invites')
            return 0
        if opts.cmd == 'role':
            out = client.set_role(opts.device, opts.role)
            print('%s is now %s' % (out['device'], out['role']))
            return 0
        if opts.cmd == 'handover':
            if opts.cancel:
                print('handover offer cancelled' if client.cancel_handover()['cancelled'] else 'there was no offer')
                return 0
            if not opts.device:
                p.error('handover needs a machine name, or --cancel')
            client.handover(opts.device)
            print('offered master to %s; it becomes master when it runs: connector.py accept-master (within 24 hours)'
                  % opts.device)
            return 0
        if opts.cmd == 'accept-master':
            out = client.accept_master()
            print('this machine (%s) is now master; %s is an admin' % (out['master'], out['previous']))
            return 0
        if opts.cmd == 'web':
            out = client.web_link()
            print('Open within 5 minutes; it works once and signs you in as %s for an hour:\n%s' % (cfg['device'], out['url']))
            return 0
        if opts.cmd == 'set-name':
            out = client.set_display_name(opts.display_name)
            print('%s is now shown as: %s' % (out['device'], out['displayName'] or '(no display name)'))
            return 0
    except (RelayError, inbox_store.Refused, inbox_store.StoreError) as error:
        print('connector: %s' % error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    from cli_encoding import utf8_stdio
    utf8_stdio(stdin=True)
    sys.exit(main())
