#!/usr/bin/env python3
"""Bridge between the Claude Code agent-inbox mod and the inbox store Codex sessions also use.

The mod has no file locking of its own, so every read and write goes through this script and the
flock-protected Store. One JSON object is printed per call: {"ok": true, ...} or {"ok": false, "refused"|"error": text}.

  inbox_bridge.py snapshot <sessionId> [can-wake]   register/refresh this session, return its view and new arrivals;
                                                can-wake: also a stopped session that this one is to start, if any;
                                                watch: what the mod looks at itself, to call again only after a change
  inbox_bridge.py woke <sessionId> <desktop session> ok|failed [detail]   how that went
  inbox_bridge.py rename   <sessionId> <name>
  inbox_bridge.py reserve  <sessionId> <messageId> <manual|auto> [epoch]
  inbox_bridge.py attachment <sessionId> <messageId> <index>   preview one attached file (read-only)
  inbox_bridge.py dismiss|restore <sessionId> <messageId>      ignore a waiting message, or undo that
  inbox_bridge.py finish   <sessionId> <messageId> <submitted|unknown>
  inbox_bridge.py auto-on  <sessionId>
  inbox_bridge.py auto-off <sessionId>
  inbox_bridge.py summary  <sessionId> <text>   one line on what the session works on ("" clears it)
  inbox_bridge.py share    <sessionId> on|off [agent|person] [space]   whether other machines (in that space) can reach it
  inbox_bridge.py front-desk <sessionId>|none|default [space]   a person picks the front desk (replaces the holder);
                                                in a space, default: that space uses the machine's front desk again
  inbox_bridge.py claim-front-desk <sessionId> [space]  its agent asks for the desk (refused while another holds it)
  inbox_bridge.py release-front-desk <sessionId> [<to session>] [space]
  inbox_bridge.py status   <sessionId>          name, address, who can reach it, summary, front desk (for its agent)

Team (the relays, "spaces", this machine joined, read with its own tokens; nothing is printed but the JSON line).
The relay commands take the space last; it may be left out when the machine is in one space only:
  inbox_bridge.py team <sessionId>              this machine's sessions, and per space: its machines and open invites
  inbox_bridge.py invite <member|admin> [space] a new invite: the message to paste to the invitee's agent
  inbox_bridge.py cancel-invite <id> [space]
  inbox_bridge.py kick <machine> [space]
  inbox_bridge.py role <machine> <admin|member> [space]
  inbox_bridge.py set-name <display name> [space]   this machine's display name there ("" clears it)
  inbox_bridge.py web [space]                   a one-time link to the relay's web page

The Claude desktop app sets CLAUDE_CODE_HOST_SESSION_ID (local_...) for its Code sessions; it becomes the
session's link, claude://code/continue?session=<id>, so a notification click can open this session.
"""
from inspect import signature
import json
import os
from queue import Empty, Queue
import re
import sys
from threading import Thread
from time import monotonic
from urllib.parse import urlsplit


def windows_profile():
    """Read the current Windows user's Profile Known Folder without launcher env."""
    import ctypes
    from ctypes import wintypes
    from uuid import UUID

    class GUID(ctypes.Structure):
        _fields_ = [('a', wintypes.DWORD), ('b', wintypes.WORD), ('c', wintypes.WORD), ('d', ctypes.c_ubyte * 8)]

    # Load only OS copies of the DLLs, never ones beside a plugin or in cwd.
    lookup = ctypes.WinDLL('shell32', winmode=0x800).SHGetKnownFolderPath
    lookup.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    lookup.restype = ctypes.c_long
    free = ctypes.WinDLL('ole32', winmode=0x800).CoTaskMemFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    folder = GUID.from_buffer_copy(UUID('5e6c858f-0e22-4760-9afe-ea3317b67173').bytes_le)
    result = ctypes.c_void_p()
    try:
        if lookup(ctypes.byref(folder), 0, None, ctypes.byref(result)) == 0 and result.value:
            return ctypes.wstring_at(result)
    finally:
        if result.value:
            free(result)
    return None


def bridge_core_paths(platform=None):
    env = os.environ
    if (platform or os.name) == 'nt':
        import ntpath
        explicit = env.get('AGENT_MSG_DELIVERY_HOME') or ''
        expanded = ntpath.expanduser('~')
        absolute = lambda p: bool(ntpath.splitdrive(p)[0] and ntpath.isabs(p))
        if not absolute(expanded) and not absolute(explicit):
            try:
                profile = windows_profile()
            except (OSError, AttributeError, ValueError):
                profile = None
            if profile and absolute(profile):
                # Used by both inbox_store.Path.home() and relay_client.expanduser().
                env['USERPROFILE'] = profile
                if not env.get('HOME'):
                    env['HOME'] = profile
            elif not explicit:
                raise RuntimeError('Windows profile folder unavailable; set AGENT_MSG_DELIVERY_HOME to your Agent Msg Delivery directory.')
        path = ntpath
    else:
        path = os.path
    home = env.get('AGENT_MSG_DELIVERY_HOME')
    home = path.expanduser(home or path.join('~', '.agent-msg-delivery'))
    store = path.expanduser(env.get('AGENT_INBOX_STORE_CODE') or path.join(home, 'core'))
    if (platform or os.name) == 'nt' and any(p == '~' or p.startswith(('~/', '~\\')) for p in (home, store)):
        raise RuntimeError('Could not expand the configured path; use an absolute AGENT_MSG_DELIVERY_HOME or AGENT_INBOX_STORE_CODE.')
    return store, path.join(home, 'core')


try:
    STORE_DIR, CORE_DIR = bridge_core_paths()
except RuntimeError as error:
    if __name__ != '__main__':
        raise
    print(json.dumps({'ok': False, 'error': str(error)}))
    sys.exit(1)
sys.path.insert(0, STORE_DIR)
from inbox_store import PUBLISH_FRESH, Refused, Store, StoreError, default_runtime  # noqa: E402

# The relay client lives with the connector (the same folder in a normal install).
if CORE_DIR not in sys.path:
    sys.path.append(CORE_DIR)

# The mod gives this process 20s. Keep an aggregate deadline below that, even
# if several spaces time out or a peer keeps a response stream open.
RELAY_BUDGET = 12
RELAY_TIMEOUT = 5
RELAY_WORKERS = 8

RUNTIME = default_runtime()
HOST_ID_RE = re.compile(r'^local_[A-Za-z0-9-]{1,100}$')


def link():
    host_id = os.environ.get('CLAUDE_CODE_HOST_SESSION_ID', '')
    return 'claude://code/continue?session=%s' % host_id if HOST_ID_RE.match(host_id) else None


def revive_connector():
    """On Windows, nothing else notices before the next sign-in that the connector was ended."""
    try:
        import autostart
        autostart.revive(os.path.dirname(CORE_DIR))
    except Exception:  # an older core, or none here
        pass


def wake_request():
    """A stopped session on this computer that this one, running in the same desktop app, is to start (see watchdog.py)."""
    own = os.environ.get('CLAUDE_CODE_HOST_SESSION_ID', '')
    try:
        if not HOST_ID_RE.match(own) or not any(n.endswith('.ask') for n in os.listdir(os.path.join(RUNTIME, 'wake'))):
            return None
        import watchdog
        return watchdog.claim_ask(RUNTIME, own)
    except Exception:  # an older core, or no such folder: an extra must not cost the snapshot
        return None


def spaces():
    import relay_client
    return relay_client.load_spaces()


def client_for(cfg):
    import relay_client
    return relay_client.RelayClient.for_space(cfg, timeout=RELAY_TIMEOUT)


def each_space(joined, query, fallback):
    """Return ordered partial results within the subprocess's shared budget."""
    tasks = Queue()
    done = Queue()
    deadline = monotonic() + RELAY_BUDGET
    for index, cfg in enumerate(joined):
        tasks.put((index, cfg))

    def worker():
        while monotonic() < deadline:
            try:
                index, cfg = tasks.get_nowait()
            except Empty:
                return
            try:
                result = query(cfg)
            except Exception:
                result = fallback(cfg, 'Could not read or update this relay.')
            done.put((index, result))

    for _ in range(min(len(joined), RELAY_WORKERS)):
        # This is a one-command subprocess. A stuck network call must not delay
        # printing local success/partial results or hold up process exit.
        Thread(target=worker, daemon=True).start()
    results = [fallback(cfg, 'Timed out waiting for this relay.') for cfg in joined]
    for _ in joined:
        try:
            index, result = done.get(timeout=max(0, deadline - monotonic()))
        except Empty:
            break
        results[index] = result
    return results


def publish_now(store):
    """Publish after local commit; report a pending sync instead of a failed save."""
    def publish(cfg):
        client_for(cfg).put_sessions(store.published(space=cfg['space']))
        return True

    try:
        joined = spaces()
        if not joined:
            return None
        return all(each_space(joined, publish, lambda cfg, detail: False))
    except Exception:
        return False


def space_identity(cfg):
    return {'space': cfg['space'], 'relay': cfg['url'], 'device': cfg['device']}


def space_view(cfg):
    import relay_client
    out = space_identity(cfg)
    try:
        client = client_for(cfg)
        me = client.me()
        out['me'] = {'device': me['device'], 'displayName': me.get('displayName') or '',
                     'role': me.get('role') or ('admin' if me.get('admin') else 'member'), 'handover': me.get('handover')}
        out['machines'] = [{'name': d['name'], 'displayName': d.get('displayName') or '', 'lastSeen': d.get('lastSeen'),
                            'role': d.get('role') or ('admin' if d.get('admin') else 'member'),
                            'frontDesk': d.get('frontDesk'), 'sessions': d.get('sessions') or [],
                            'me': d['name'] == cfg['device']}
                           for d in client.directory()]
        if out['me']['role'] != 'member':
            out['invites'] = client.invites()
    except relay_client.RelayError as error:
        out['relayError'] = str(error)
    return out


def team(store, thread_id, now):
    view = store.overview()
    local = [dict(s, current=s['threadId'] == thread_id) for s in view['sessions']
             if s['threadId'] == thread_id or s['pending'] or s['visibility'] != 'local'
             or any(v != 'local' for v in (s.get('reach') or {}).values())
             or now - (s.get('lastSeen') or 0) < PUBLISH_FRESH]
    out = {'local': local, 'joined': False, 'now': now, 'frontDesk': view.get('frontDesk'), 'desk': view.get('desk'),
           'desks': view.get('desks') or {}}
    joined = spaces()
    if not joined:
        return out
    out['spaces'] = each_space(joined, space_view, lambda cfg, detail: dict(space_identity(cfg), relayError=detail))
    first = out['spaces'][0]  # the one-space fields, as before
    out.update(joined=True, relay=first['relay'], device=first['device'])
    for key in ('me', 'machines', 'invites', 'relayError'):
        if key in first:
            out[key] = first[key]
    return out


RELAY_ARGS = {'invite': 1, 'cancel-invite': 1, 'kick': 1, 'role': 2, 'set-name': 1, 'web': 0}


def relay_web_url(raw, relay):
    """Only open the configured relay's admin page, never an arbitrary bridge URL."""
    try:
        if not isinstance(raw, str) or re.search(r'[\x00-\x20\x7f\\]', raw):
            raise ValueError
        link, configured = urlsplit(raw), urlsplit(relay)
        def origin(parts):
            return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == 'https' else 80)
        if (link.scheme not in ('http', 'https') or not link.hostname or link.username is not None
                or link.password is not None or link.query or origin(link) != origin(configured)
                or (link.scheme == 'http' and link.hostname not in ('localhost', '127.0.0.1', '::1'))
                or link.path != configured.path.rstrip('/') + '/admin'
                or not re.fullmatch(r'login=[A-Za-z0-9_-]{1,256}', link.fragment)):
            raise ValueError
    except (TypeError, ValueError):
        raise Refused('the relay did not return a trusted admin login link') from None
    return raw


def relay_call(cmd, args):
    import relay_client
    n = RELAY_ARGS[cmd]
    space = args[n] if len(args) > n and args[n] else None
    try:
        client = client_for(relay_client.pick_space(space))
        if cmd == 'invite':
            return {'invite': client.invite(args[0] if args else 'member')}
        if cmd == 'cancel-invite':
            return client.cancel_invite(args[0])
        if cmd == 'kick':
            return client.kick(args[0])
        if cmd == 'role':
            return client.set_role(args[0], args[1])
        if cmd == 'set-name':
            return client.set_display_name(args[0] if args else '')
        if cmd == 'web':
            reply = client.web_link()
            return {'url': relay_web_url(reply.get('url') if isinstance(reply, dict) else None, client.url)}
    except relay_client.RelayError as error:
        raise Refused(str(error))
    raise Refused('unknown command %r' % cmd)


def finish_delivery(store, session_id, message_id, status):
    if 'thread_id' in signature(store.finish).parameters:
        return store.finish(message_id, status, thread_id=session_id)
    # An older Store has no atomic thread check. Its reservation owner is still
    # immutable once set: visibility plus the stored attempt must agree before
    # asking it to finish. Its finish call rechecks the current status.
    snap = store.snapshot(session_id)
    held = next((m for m in snap['messages'] + snap['unaddressed'] if m['id'] == message_id), None)
    if not held or (held.get('attempt') or {}).get('threadId') != session_id:
        raise Refused('delivery belongs to another session')
    return store.finish(message_id, status)


def require_auto_check(store):
    resume = getattr(store, 'resume_reservation', None)
    if resume is None or 'check_auto' not in signature(resume).parameters:
        raise Refused('Update the Agent Msg Delivery core before using Auto delivery.')
    return resume


def main(argv):
    if not argv:
        raise Refused('usage: inbox_bridge.py <command> ...')
    cmd, args = argv[0], argv[1:]
    if cmd in RELAY_ARGS:
        return relay_call(cmd, args)
    if not args:
        raise Refused('usage: inbox_bridge.py <command> ...')
    store = Store(RUNTIME)
    try:
        store.set_spaces([c['space'] for c in spaces()])  # writes only when the list changed
    except Exception:  # no relay client here: the store keeps what it knows
        pass
    if cmd == 'team':
        import time
        return {'team': team(store, args[0], time.time())}
    if cmd == 'snapshot':
        revive_connector()
        snap = store.snapshot(args[0], host='claude', link=link())
        fresh = store.take_notifications(args[0])
        return {'snap': snap, 'fresh': fresh, 'watch': {'inbox': os.path.abspath(str(store.inbox)), 'wake': os.path.abspath(os.path.join(RUNTIME, 'wake'))},
                'wake': wake_request() if args[1:2] == ['can-wake'] else None}
    if cmd == 'woke':
        import watchdog
        with store._locked():
            name = (store._load()[1]['sessions'].get(args[0]) or {}).get('name')
        return {'recorded': watchdog.answer_ask(RUNTIME, args[1], args[2] == 'ok', args[3] if len(args) > 3 else '', by=name)}
    if cmd == 'rename':
        out = store.rename(args[0], args[1] if len(args) > 1 else '')
        return {'session': out, 'published': publish_now(store)}  # the old address goes, the new one comes, at once
    if cmd == 'reserve':
        epoch = int(args[3]) if len(args) > 3 and args[3] != '' else None
        if args[2] == 'auto':
            require_auto_check(store)
        return {'message': store.reserve(args[1], args[0], args[2], epoch=epoch)}
    if cmd == 'check-auto-reservation':
        if len(args) != 2 or not all(args):
            raise Refused('check-auto-reservation requires a session ID and message ID')
        require_auto_check(store)(args[1], args[0], check_auto=True)
        return {}
    if cmd == 'finish':
        if len(args) != 3 or not args[0]:
            raise Refused('finish requires a session ID, message ID, and status')
        session_id, message_id, status = args
        return {'message': finish_delivery(store, session_id, message_id, status)}
    if cmd == 'attachment':
        return {'file': store.read_attachment(args[1], int(args[2]), args[0])}
    if cmd == 'dismiss':
        return {'message': store.dismiss(args[1], args[0])}
    if cmd == 'restore':
        return {'message': store.restore(args[1], args[0])}
    if cmd == 'summary':
        out = store.set_profile(args[0], summary=args[1] if len(args) > 1 else '')
        return {'profile': out, 'published': publish_now(store)}
    if cmd == 'share':
        by = 'agent' if args[2:3] == ['agent'] else 'person'
        space = args[3] if len(args) > 3 and args[3] else None
        if space is None and len(store.spaces()) > 1:
            raise Refused('this machine is in several spaces (%s): say which one' % ', '.join(store.spaces()))
        out = store.set_profile(args[0], shared=(args[1:] or ['on'])[0] == 'on', by=by, space=space)
        return {'profile': out, 'published': publish_now(store)}
    if cmd == 'front-desk':
        space = args[1] if len(args) > 1 and args[1] else None
        target = None if args[0] in ('none', 'default') else args[0]
        out = store.set_front_desk(target, by='person', space=space, default=args[0] == 'default')
        return dict(out, published=publish_now(store))
    if cmd == 'claim-front-desk':
        out = store.claim_front_desk(args[0], by='agent', space=args[1] if len(args) > 1 and args[1] else None)
        return dict(out, published=publish_now(store))
    if cmd == 'release-front-desk':
        out = store.release_front_desk(args[0], to=args[1] if len(args) > 1 and args[1] else None, by='agent',
                                       space=args[2] if len(args) > 2 and args[2] else None)
        return dict(out, published=publish_now(store))
    if cmd == 'status':
        joined = spaces()
        return {'status': dict(store.status(args[0]), machine=joined[0]['device'] if joined else None,
                               machines={c['space']: c['device'] for c in joined})}
    if cmd == 'auto-on':
        require_auto_check(store)
        return {'auto': store.enable_auto(args[0])}
    if cmd == 'auto-off':
        return {'auto': store.disable_auto(args[0])}
    raise Refused('unknown command %r' % cmd)


if __name__ == '__main__':
    try:
        out = dict(ok=True, **main(sys.argv[1:]))
    except Refused as error:
        out = {'ok': False, 'refused': str(error)}
    except StoreError as error:
        out = {'ok': False, 'error': str(error)}
    except Exception as error:  # report, never crash the mod's poll
        out = {'ok': False, 'error': '%s: %s' % (type(error).__name__, error)}
    # Keep the wire format independent of the Windows console/pipe code page.
    print(json.dumps(out, ensure_ascii=True))
