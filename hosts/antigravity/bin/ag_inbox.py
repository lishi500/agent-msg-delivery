"""Shared helpers for trusted local Antigravity hooks, Auto delivery and legacy outbox retirement.

The hooks register observed conversations and maintain busy/notice state under
`<runtime>/antigravity/`. The sidecar's worker (deliver.py) reads that state to send Auto
messages; its HTTP side cannot bind a browser request to a trusted conversation and never does.
Only explicit local maintenance reads existing outbox journals.
"""
from contextlib import contextmanager
from host_lock import exclusive_lock
import json
import os
import re
import sys
import tempfile
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = 'antigravity'
CONV_ID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
# A conversation whose last PreInvocation was this long ago counts as idle again, so a crash mid-turn cannot
# hold messages forever. Long enough for a slow tool call.
BUSY_EXPIRES = 30 * 60
PANEL_LINK = 'sidecar://agent-inbox/inbox/'


def config():
    path = Path(os.environ.get('AGENT_INBOX_ANTIGRAVITY_CONFIG') or ROOT / 'config.json')
    data = json.loads(path.read_text(encoding='utf-8'))
    for key in ('storeCode', 'runtime'):
        if not data.get(key):
            raise ValueError('config.json needs "%s"' % key)
    return data


def store_module():
    code = config()['storeCode']
    if code not in sys.path:
        sys.path.insert(0, code)
    import inbox_store  # noqa: E402
    return inbox_store


def store():
    return store_module().Store(config()['runtime'])


def runtime():
    return Path(config()['runtime'])


def state_dir():
    d = runtime() / 'antigravity'
    d.mkdir(parents=True, exist_ok=True)
    return d


def outbox_dir():
    d = state_dir() / 'outbox'
    d.mkdir(parents=True, exist_ok=True)
    return d


def valid_conv(conv_id):
    return isinstance(conv_id, str) and bool(CONV_ID.fullmatch(conv_id))


def write_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.tmp-')
    with os.fdopen(fd, 'w') as out:
        json.dump(data, out)
    os.replace(tmp, path)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


@contextmanager
def conversation_lock(conv, *, transport=False):
    """Shared by hook processes and sidecars; transport lock never blocks hooks."""
    if not valid_conv(conv):
        raise ValueError('invalid conversation')
    name = 'send' if transport else 'state'
    with exclusive_lock(state_dir() / ('.%s-%s.lock' % (name, conv)), blocking=not transport) as acquired:
        yield acquired


def outbox_for(conv):
    """Call under the conversation state lock before reserving the next item."""
    for path in outbox_dir().iterdir():
        if path.suffix in ('.json', '.sending'):
            entry = read_json(path)
            if isinstance(entry, dict) and entry.get('conversation') == conv and entry.get('id') == path.stem:
                return path
    return None


def _conv_path(conv_id):
    return state_dir() / ('conv-%s.json' % conv_id)


def conv_state(conv_id, now=None):
    """{'busy', 'at', 'stopReason', 'noticed'}. Unknown conversations count as idle."""
    data = read_json(_conv_path(conv_id)) if valid_conv(conv_id) else None
    data = data if isinstance(data, dict) else {}
    now = time.time() if now is None else now
    busy = bool(data.get('busy')) and now - float(data.get('at') or 0) < BUSY_EXPIRES
    return {'busy': busy, 'at': data.get('at'), 'stopReason': data.get('stopReason'), 'noticed': int(data.get('noticed') or 0),
            'activity': data.get('activity', 0), 'known': bool(data),
            'sentAt': data.get('sentAt'), 'sentActivity': data.get('sentActivity')}


def update_conv(conv_id, now=None, **fields):
    if not valid_conv(conv_id):
        return
    path = _conv_path(conv_id)
    data = read_json(path)
    data = data if isinstance(data, dict) else {}
    data.update(fields)
    if 'busy' in fields:
        data['activity'] = int(data.get('activity', 0)) + 1
    data['at'] = time.time() if now is None else now
    write_json(path, data)


def set_busy(conv_id, busy, now=None, **fields):
    update_conv(conv_id, now=now, busy=bool(busy), **fields)


def relay_module():
    """Use the installed Agent Msg Delivery client next to the store, not a bundled copy."""
    store_module()  # adds the configured core directory to sys.path
    import relay_client  # noqa: E402
    return relay_client


def joined_spaces():
    try:
        return relay_module().load_spaces(migrate=False)
    except ImportError:
        # Older core installs may have only the store; local inbox still works.
        return None


def relay_client_for(cfg):
    return relay_module().RelayClient.for_space(cfg, timeout=8)


def _in_parallel(fn, configs):
    if not configs:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(configs))) as pool:
        return list(pool.map(fn, configs))


def _space_view(cfg):
    out = {'space': cfg['space'], 'relay': cfg['url'], 'device': cfg['device'], 'machines': []}
    try:
        client = relay_client_for(cfg)
        me = client.me()
        out['me'] = {'device': me['device'], 'displayName': me.get('displayName') or '',
                     'role': me.get('role') or ('admin' if me.get('admin') else 'member')}
        out['machines'] = [{'name': d['name'], 'displayName': d.get('displayName') or '',
                            'lastSeen': d.get('lastSeen'), 'role': d.get('role') or ('admin' if d.get('admin') else 'member'),
                            'frontDesk': d.get('frontDesk'), 'sessions': d.get('sessions') or [],
                            'me': d['name'] == cfg['device']}
                           for d in client.directory()]
    except relay_module().RelayError as error:
        out['relayError'] = str(error)
    except (KeyError, TypeError, ValueError, AttributeError, OSError):
        out['relayError'] = 'Unable to read this relay’s directory.'
    return out


def team_view(s, conv):
    joined = joined_spaces()
    view, now = s.overview(), time.time()
    fresh = store_module().PUBLISH_FRESH
    local = [dict(x, current=x['threadId'] == conv) for x in view['sessions']
             if x['threadId'] == conv or x['pending'] or x['visibility'] != 'local'
             or any(v != 'local' for v in (x.get('reach') or {}).values())
             or now - (x.get('lastSeen') or 0) < fresh]
    return {'local': local, 'spaces': _in_parallel(_space_view, joined), 'desks': view.get('desks') or {},
            'desk': view.get('desk'), 'frontDesk': view.get('frontDesk'), 'joined': bool(joined), 'now': now}


def publish_now(s, joined):
    """Best-effort directory refresh; the connector catches up if a relay is offline."""
    def publish(cfg):
        try:
            relay_client_for(cfg).put_sessions(s.published(space=cfg['space']))
            return True
        except Exception:
            return False
    return bool(joined) and all(_in_parallel(publish, joined))


def selected_space(joined, name, required=False):
    """Resolve only locally configured spaces. Mutations never guess among multiple relays."""
    if not joined:
        if required or name is not None:
            raise ValueError('no joined relay space; check your Agent Msg Delivery connector settings')
        return None
    if name is not None:
        cfg = next((c for c in joined if c['space'] == name), None)
        if cfg is None:
            raise ValueError('unknown relay space')
        return cfg
    if len(joined) != 1:
        raise ValueError('choose a relay space')
    return joined[0]


def normalized_display_name(value):
    if not isinstance(value, str):
        raise ValueError('display name must be text')
    name = ' '.join(value.split())
    if '@' in name or any(unicodedata.category(c).startswith('C') for c in name):
        raise ValueError('display name may not contain @ or control characters')
    if len(name.encode('utf-8')) > 64:
        raise ValueError('display name must be at most 64 UTF-8 bytes')
    return name


def log_error(where, error):
    try:
        with (state_dir() / 'errors.log').open('a') as out:
            out.write('%s %s: %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), where, error))
    except Exception:
        pass
