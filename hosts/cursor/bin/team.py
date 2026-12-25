"""The relay side of the Cursor panel: the Team tab, sharing, front desks, invites.

The same reads and writes as the Claude Code bridge (hosts/claude-code/agent-inbox/bin/inbox_bridge.py): the team
view per space, and publishing the session list to every space right after a change (the running connector would
within a minute). The relay client lives with the connector: `coreDir` in config.json, else
$AGENT_MSG_DELIVERY_HOME/core, else the store's own folder (the repository's core/ has both).
"""
import os
import sys
import time
from pathlib import Path

import cursor_inbox as ci

RELAY_ACTIONS = ('invite', 'cancel-invite', 'kick', 'role', 'set-name', 'web')
DISPLAY_NAME_BYTES = 64


def relay_module():
    cfg = ci.config()
    home = os.environ.get('AGENT_MSG_DELIVERY_HOME') or '~/.agent-msg-delivery'
    for d in (cfg.get('coreDir'), os.path.join(home, 'core'), cfg['storeCode']):
        if d and (Path(os.path.expanduser(d)) / 'relay_client.py').is_file():
            d = os.path.expanduser(d)
            if d not in sys.path:
                sys.path.append(d)
            break
    import relay_client  # noqa: E402
    return relay_client


def spaces():
    try:
        return relay_module().load_spaces()
    except ImportError:
        return []


def client_for(cfg):
    return relay_module().RelayClient.for_space(cfg, timeout=10)


def sync_spaces(store):
    """Tell the store which spaces this machine is in (writes only when the list changed)."""
    try:
        store.set_spaces([c['space'] for c in spaces()])
    except Exception:  # no relay client here: the store keeps what it knows
        pass


def publish_now(store):
    """Tell every space who can be reached there. Never fails; True only if every space was told."""
    try:
        joined = spaces()
        told = 0
        for cfg in joined:
            try:
                client_for(cfg).put_sessions(store.published(space=cfg['space']))
                told += 1
            except Exception:  # relay_client.RelayError, the network: the connector catches up
                pass
        return bool(joined) and told == len(joined)
    except Exception:
        return False


def space_view(cfg):
    rc = relay_module()
    out = {'space': cfg['space'], 'relay': cfg['url'], 'device': cfg['device']}
    try:
        client = client_for(cfg)
        me = client.me()
        out['me'] = {'device': me['device'], 'displayName': me.get('displayName') or '',
                     'role': me.get('role') or ('admin' if me.get('admin') else 'member')}
        out['machines'] = [{'name': d['name'], 'displayName': d.get('displayName') or '', 'lastSeen': d.get('lastSeen'),
                            'role': d.get('role') or ('admin' if d.get('admin') else 'member'),
                            'frontDesk': d.get('frontDesk'), 'sessions': d.get('sessions') or [],
                            'me': d['name'] == cfg['device']}
                           for d in client.directory()]
        if out['me']['role'] != 'member':
            out['invites'] = client.invites()
    except rc.RelayError as error:
        out['relayError'] = str(error)
    return out


def team(store, chat, now=None):
    """This machine's sessions (for the front desk picker and 'Shared here'), its desks, and one view per space."""
    import inbox_store
    now = time.time() if now is None else now
    view = store.overview()
    local = [dict(s, current=s['threadId'] == chat) for s in view['sessions']
             if s['threadId'] == chat or s['pending'] or s['visibility'] != 'local'
             or any(v != 'local' for v in (s.get('reach') or {}).values())
             or now - (s.get('lastSeen') or 0) < inbox_store.PUBLISH_FRESH]
    out = {'local': local, 'now': now, 'desk': view.get('desk'), 'desks': view.get('desks') or {}, 'spaces': []}
    out['spaces'] = [space_view(cfg) for cfg in spaces()]
    return out


def relay_action(action, args, space=None):
    if action not in RELAY_ACTIONS:
        raise ValueError('unknown relay action %r' % action)
    if action == 'set-name':
        name = ' '.join(args[0].split()) if args else ''
        try:
            size = len(name.encode('utf-8'))
        except UnicodeEncodeError:
            raise ci.store_module().Refused('display name must be valid UTF-8') from None
        if size > DISPLAY_NAME_BYTES:
            raise ci.store_module().Refused('display name must be at most %d UTF-8 bytes' % DISPLAY_NAME_BYTES)
    rc = relay_module()
    try:
        client, _ = rc.RelayClient.from_config(space or None)
    except rc.RelayError as error:
        raise ci.store_module().Refused(str(error))
    try:
        if action == 'invite':
            return {'invite': client.invite(args[0] if args else 'member')}
        if action == 'cancel-invite':
            return client.cancel_invite(args[0])
        if action == 'kick':
            return client.kick(args[0])
        if action == 'role':
            return client.set_role(args[0], args[1])
        if action == 'set-name':
            return client.set_display_name(name)
        return {'url': client.web_link()['url']}
    except rc.RelayError as error:
        raise ci.store_module().Refused(str(error))
