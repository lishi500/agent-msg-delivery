#!/usr/bin/env python3
"""Bridge between the dsh agent-inbox plugin and the inbox store that Codex and Claude Code sessions also use.

The plugin host half has no file locking of its own, so every read and write goes through this script and the
flock-protected Store. One JSON object is printed per call: {"ok": true, ...} or {"ok": false, "refused"|"error": text}.

  inbox_bridge.py snapshot <sessionId>          register/refresh this session, return its view and new arrivals
  inbox_bridge.py rename   <sessionId> <name>
  inbox_bridge.py reserve  <sessionId> <messageId> <manual|auto> [epoch]
  inbox_bridge.py attachment <sessionId> <messageId> <index>   preview one attached file (read-only)
  inbox_bridge.py dismiss|restore <sessionId> <messageId>      ignore a waiting message, or undo that
  inbox_bridge.py finish   <sessionId> <messageId> <submitted|unknown>
  inbox_bridge.py auto-on  <sessionId>
  inbox_bridge.py auto-off <sessionId>
  inbox_bridge.py team <sessionId>              local sessions and all joined spaces
  inbox_bridge.py summary <sessionId> <text>    empty text clears the summary
  inbox_bridge.py share <sessionId> on|off [agent|person] [space]
  inbox_bridge.py front-desk <sessionId>|none|default [space]
  inbox_bridge.py invite <member|admin> [space]
  inbox_bridge.py cancel-invite <id> [space]
  inbox_bridge.py kick <machine> [space]
  inbox_bridge.py role <machine> <admin|member> [space]
  inbox_bridge.py set-name <display name> [space]
  inbox_bridge.py web [space]

dsh has no per-session URL, so dsh sessions register without a link; a notification for them shows
but cannot jump to the session.
"""
from inspect import signature
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

STORE_DIR = os.path.expanduser(os.environ.get('AGENT_INBOX_STORE_CODE') or os.path.join(
    os.environ.get('AGENT_MSG_DELIVERY_HOME') or '~/.agent-msg-delivery', 'core'))
sys.path.insert(0, STORE_DIR)
from inbox_store import PUBLISH_FRESH, Refused, Store, StoreError, default_runtime  # noqa: E402

RUNTIME = default_runtime()
HOST = os.environ.get('AGENT_INBOX_HOST', 'dsh')


def link():
    return None


def spaces():
    import relay_client
    return relay_client.load_spaces(migrate=False)


def client_for(cfg):
    import relay_client
    return relay_client.RelayClient.for_space(cfg, timeout=10)


def publish_now(store):
    """Tell every space at once who can be reached there (the running connector would within a minute). Never fails;
    True only if every space was told."""
    try:
        joined = spaces()
        if not joined:
            return False

        def publish(cfg):
            try:
                client_for(cfg).put_sessions(store.published(space=cfg['space']))
                return True
            except Exception:  # connector retries later; local writes still succeeded
                return False
        with ThreadPoolExecutor(max_workers=len(joined)) as pool:
            return all(list(pool.map(publish, joined)))
    except Exception:  # a missing module, anything
        return False


def space_view(cfg):
    import relay_client
    out = {'space': cfg['space'], 'relay': cfg['url'], 'device': cfg['device']}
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
           'desks': view.get('desks') or {}, 'spaces': []}
    joined = spaces()
    if not joined:
        return out
    # Each space needs up to three 10-second requests; do not multiply that wait by spaces.
    with ThreadPoolExecutor(max_workers=len(joined)) as pool:
        out['spaces'] = list(pool.map(space_view, joined))
    first = out['spaces'][0]  # the one-space fields, as before
    out.update(joined=True, relay=first['relay'], device=first['device'])
    for key in ('me', 'machines', 'invites', 'relayError'):
        if key in first:
            out[key] = first[key]
    return out


RELAY_ARGS = {'invite': 1, 'cancel-invite': 1, 'kick': 1, 'role': 2, 'set-name': 1, 'web': 0}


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
            return {'url': client.web_link()['url']}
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


def check_auto_handoff(store, session_id, message_id, epoch):
    """Validate the existing reservation and its Auto authority without renewing it."""
    resume = getattr(store, 'resume_reservation', None)
    if resume is None or 'check_auto' not in signature(resume).parameters:
        raise Refused('update the shared Agent Msg Delivery core to use Auto safely')
    message = resume(message_id, session_id, check_auto=True)
    attempt = message.get('attempt') or {}
    if message.get('to') != session_id or attempt.get('mode') != 'auto' or attempt.get('epoch') != epoch:
        raise Refused('Auto reservation is no longer valid for this session; not sending')
    return {}


def spawn_replies(store, live):
    """Only verified local spawn replies addressed to the current host's live agents."""
    if len(live) > 128 or any(not sid or len(sid) > 256 or '\0' in sid or '@' in sid for sid in live):
        raise Refused('invalid live session list')
    ready, eligible = [], set(live)
    with store._locked():
        msgs, state = store._load()
        sessions = state['sessions']
        seen = set()
        for msg in sorted(msgs, key=lambda item: item.get('seq') or 0):
            sid = msg.get('to')
            if (sid not in eligible or sid in seen or msg.get('status') != 'pending' or msg.get('noAuto')
                    or msg.get('origin') or msg.get('routingTeam')):
                continue
            child = msg.get('senderSessionId')
            sender = sessions.get(child) or {}
            auto = state['auto'].get(sid) or {}
            only = auto.get('only')
            if ((sessions.get(sid) or {}).get('host') != 'dsh' or sender.get('spawnedBy') != sid
                    or sender.get('host') not in ('codex', 'claude') or not (msg.get('spawnReplyTo') or msg.get('spawnWakeNoticeFor') == child)
                    or auto.get('state') != 'active' or auto.get('nativeLease') or isinstance(only, list) and child not in only):
                continue
            seen.add(sid)
            ready.append({'session': sid, 'id': msg['id'], 'epoch': auto['epoch']})
    # Session heartbeats rewrite state.json even when there are no new messages. The host's periodic full
    # check covers state-only changes, including enabling Auto for a reply that is already waiting.
    return {'ready': ready, 'watch': [str(store.inbox.resolve())]}


def main(argv):
    if not argv:
        raise Refused('usage: inbox_bridge.py <command> ...')
    cmd, args = argv[0], argv[1:]
    if cmd in RELAY_ARGS:
        n = RELAY_ARGS[cmd]
        if not n <= len(args) <= n + 1:
            raise Refused('invalid command arguments')
        if cmd == 'invite' and args[0] not in ('member', 'admin'):
            raise Refused('unknown role')
        if cmd == 'role' and args[1] not in ('member', 'admin'):
            raise Refused('unknown role')
        return relay_call(cmd, args)
    if cmd == 'spawn-replies':
        return spawn_replies(Store(RUNTIME), args)
    if not args:
        raise Refused('missing session')
    store = Store(RUNTIME)
    if cmd == 'send-local':
        # The trusted, policy-checked host supplies the exact source ID. This
        # command deliberately skips Space synchronization and relay operations.
        if len(args) != 2 or not args[0] or not args[1] or '@' in args[1] or len(args[1]) > 256:
            return {'ok': False, 'status': 'not_queued'}
        send = getattr(store, 'add_from_session', None)
        if send is None:
            return {'ok': False, 'status': 'not_queued'}
        try:
            raw = sys.stdin.buffer.read(48001)
            body = raw.decode('utf-8')
            if len(raw) > 48000 or not body.strip() or '\0' in body or len(body) > 12000:
                return {'ok': False, 'status': 'not_queued'}
            queued = send(args[0], body, args[1], host='dsh')
        except (Refused, UnicodeError):
            # Never include the Store's private list of known session names or input text.
            return {'ok': False, 'status': 'not_queued'}
        return {'status': 'queued', **{key: queued[key] for key in ('id', 'sender', 'senderSessionId', 'senderHost', 'to', 'toName')}}
    if cmd == 'check-auto':
        if len(args) != 3 or not args[0] or not args[1] or not args[2].isascii() or not args[2].isdecimal():
            raise Refused('check-auto requires a session ID, message ID, and Auto epoch')
        return check_auto_handoff(store, args[0], args[1], int(args[2]))
    try:
        store.set_spaces([c['space'] for c in spaces()])
    except Exception:  # keep known spaces if the optional relay module is unavailable
        pass
    if cmd == 'team':
        import time
        return {'team': team(store, args[0], time.time())}
    if cmd == 'snapshot':
        snap = store.snapshot(args[0], host=HOST, link=link())
        fresh = store.take_notifications(args[0])
        return {'snap': snap, 'fresh': fresh}
    if cmd == 'introduce':
        # True once per machine: the first web page after the install opens the panel, so the user sees that it exists.
        marker = os.path.join(str(RUNTIME), 'dsh-introduced')
        try:
            open(marker, 'x').close()
            return {'first': True}
        except OSError:
            return {'first': False}
    if cmd == 'rename':
        return {'session': store.rename(args[0], args[1] if len(args) > 1 else ''), 'published': publish_now(store)}
    if cmd == 'reserve':
        epoch = int(args[3]) if len(args) > 3 and args[3] != '' else None
        return {'message': store.reserve(args[1], args[0], args[2], epoch=epoch)}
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
        if len(args) < 2 or args[1] not in ('on', 'off'):
            raise Refused('share expects on or off')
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
        return {'auto': store.enable_auto(args[0])}
    if cmd == 'auto-off':
        return {'auto': store.disable_auto(args[0])}
    raise Refused('unknown command %r' % cmd)


if __name__ == '__main__':
    try:
        out = main(sys.argv[1:])
        if 'ok' not in out:
            out = dict(ok=True, **out)
    except Refused as error:
        out = {'ok': False, 'refused': str(error)}
    except StoreError as error:
        out = {'ok': False, 'error': str(error)}
    except Exception as error:  # report, never crash the plugin's poll
        out = {'ok': False, 'error': '%s: %s' % (type(error).__name__, error)}
    print(json.dumps(out, ensure_ascii=False))
