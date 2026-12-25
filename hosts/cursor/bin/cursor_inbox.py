"""Shared helpers for the Cursor Agent Msg Inbox plugin (MCP server and hooks).

Older Cursor builds only provide `conversation_id` to hooks. The hooks keep local records:

- `cursor/chat-<id>.json`: whether the chat's agent is working (busy from `beforeSubmitPrompt` to `stop`). A
  message entered while it works would stop its turn under Cursor's default queue setting, so nothing is
  sent then; the `stop` hook delivers held messages when the turn ends.
- `cursor/panel-call.json`: fresh `beforeMCPExecution` candidates, claimed atomically by the MCP server.
"""
from host_lock import exclusive_lock
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Real Cursor chat ids are UUIDs. A new, empty chat fires sessionStart with the placeholder 'empty-state-draft',
# which must not be registered; the chat registers on its first prompt instead.
CHAT_ID = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
PANEL_CALL_MAX_AGE = 20  # seconds between the hook and the server seeing the same inbox_panel call
HOST = 'cursor'


def config():
    path = Path(os.environ.get('AGENT_INBOX_CURSOR_CONFIG') or ROOT / 'config.json')
    data = json.loads(path.read_text())
    for key in ('storeCode', 'runtime'):
        if not data.get(key):
            raise ValueError('config.json needs "%s"' % key)
    return data


def store():
    cfg = config()
    if cfg['storeCode'] not in sys.path:
        sys.path.insert(0, cfg['storeCode'])
    import inbox_store  # noqa: E402
    return inbox_store.Store(cfg['runtime'])


def store_module():
    store()
    import inbox_store  # noqa: E402
    return inbox_store


def chat_dir():
    d = Path(config()['runtime']) / 'cursor'
    d.mkdir(parents=True, exist_ok=True)
    return d


def valid_chat(chat_id):
    return isinstance(chat_id, str) and bool(CHAT_ID.match(chat_id))


def _write_json(path, data):
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix='.tmp-')
    with os.fdopen(fd, 'w') as out:
        json.dump(data, out)
    os.replace(tmp, path)


def _read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


# A turn the panel starts (MCP Apps ui/message) runs without Cursor's hooks (seen in Cursor 3.30.14): no
# beforeSubmitPrompt, no stop. So busy set by a panel delivery ends by itself after this long, unless a hook
# says otherwise first; busy set by the hooks has no end of its own.
PANEL_TURN_SECONDS = 120


def set_busy(chat_id, busy, now=None, ttl=None):
    if not valid_chat(chat_id):
        return
    now = time.time() if now is None else now
    data = {'busy': bool(busy), 'at': now}
    if busy and ttl:
        data['until'] = now + ttl
    _write_json(chat_dir() / ('chat-%s.json' % chat_id), data)


def chat_state(chat_id, now=None):
    """{'busy': bool, 'at': epoch seconds or None}. Unknown chats count as idle; a busy that ran out is idle."""
    data = _read_json(chat_dir() / ('chat-%s.json' % chat_id)) if valid_chat(chat_id) else None
    if not isinstance(data, dict):
        return {'busy': False, 'at': None}
    busy = bool(data.get('busy'))
    if busy and data.get('until') and (time.time() if now is None else now) >= float(data['until']):
        busy = False
    return {'busy': busy, 'at': data.get('at')}


# Which views of a chat's inbox run now: the bar inside the chat (only it can type a message into the chat) and the
# page beside it. Each reads the inbox every 3 s; a page in a hidden tab may be slowed to once a minute. In the new
# Agents Window listen.py takes the bar's place.
VIEW_SECONDS = {'panel': 15, 'side': 90, 'listener': 10}
_view_at = {}


def _view_path(chat_id, view):
    return chat_dir() / ('view-%s-%s' % (view, chat_id.lower()))


def note_view(chat_id, view, now=None):
    now = time.time() if now is None else now
    if now - _view_at.get((chat_id, view), 0) >= 5:
        _view_path(chat_id, view).write_text(str(now))
        _view_at[(chat_id, view)] = now


def views(chat_id, now=None):
    now = time.time() if now is None else now
    out = {}
    for view, seconds in VIEW_SECONDS.items():
        try:
            out[view] = 0 <= now - float(_view_path(chat_id, view).read_text()) <= seconds
        except (OSError, ValueError):
            out[view] = False
    return out


# Cursor does not say whether it took a message a hook or the listener handed over. The hooks of the turn it starts do:
# until then the message stays "submitting", and without any sign it ends as unknown. It is never sent again.
HANDOFF_SECONDS = 600


def _handoff_path(chat_id):
    return chat_dir() / ('handoff-%s.json' % chat_id.lower())


def note_handoff(chat_id, message):
    settle_handoff(chat_id, False)
    _write_json(_handoff_path(chat_id), {'id': message['id'], 'text': message['deliveryText'][:200], 'at': time.time()})


def settle_handoff(chat_id, taken=None, prompt=None):
    """taken: True (its turn ran), False (it did not), None (only close it when it is too old)."""
    path = _handoff_path(chat_id)
    data = _read_json(path)
    if not isinstance(data, dict):
        return
    if prompt is not None:
        taken = data['id'] in prompt or data['text'] in prompt
    if taken is None:
        if time.time() - data['at'] < HANDOFF_SECONDS:
            return
        taken = False
    path.unlink()
    try:
        if taken:
            store().finish(data['id'], 'submitted', thread_id=chat_id, reason='the turn it started ran in Cursor')
        else:
            store().finish(data['id'], 'unknown', thread_id=chat_id, reason='handed to Cursor, but no turn was seen for it')
    except store_module().Refused as error:
        log_error('settle %s' % data['id'], error)


LISTEN_MARK = 'AGENT_INBOX_MESSAGE'  # the line the agent's Shell watches for


def _listener_path(chat_id):
    return chat_dir() / ('listener-%s' % chat_id.lower())


def claim_listener(chat_id, owner):
    _listener_path(chat_id).write_text(owner)
    note_view(chat_id, 'listener')


def keep_listener(chat_id, owner):
    """False once a newer listener took over this chat."""
    try:
        if _listener_path(chat_id).read_text() != owner:
            return False
    except OSError:
        return False
    note_view(chat_id, 'listener')
    return True


def note_window(chat_id, version):
    """The new Agents Window runs hooks with this version name; it shows no MCP App in the chat (Cursor 3.35)."""
    path = chat_dir() / ('new-window-%s' % chat_id.lower())
    if version == 'headless':
        path.touch()
    elif path.exists():
        path.unlink()


def in_new_window(chat_id):
    return (chat_dir() / ('new-window-%s' % chat_id.lower())).exists()


def theme():
    """Cursor's own light or dark, as the bar in a chat last reported it; the side Browser only knows the system's."""
    data = _read_json(chat_dir() / 'theme.json')
    return data.get('theme') if isinstance(data, dict) and data.get('theme') in ('light', 'dark') else None


def set_theme(value):
    if value in ('light', 'dark') and value != theme():
        _write_json(chat_dir() / 'theme.json', {'theme': value})


def open_session(link):
    """Open another agent's session in its app. MCP Apps may only open web links. Only these two exact forms."""
    if not re.fullmatch(r'claude://code/continue\?session=local_[0-9A-Za-z-]{1,64}|codex://threads/[0-9a-fA-F-]{36}', link or ''):
        return False
    if sys.platform == 'win32':
        argv = ['rundll32.exe', 'url.dll,FileProtocolHandler', link]
    else:
        argv = ['/usr/bin/open' if sys.platform == 'darwin' else 'xdg-open', link]
    try:
        return subprocess.run(argv, timeout=15, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def panel_call_id(data):
    """Only identifiers in the host envelope, never model-supplied tool arguments."""
    value = data.get('tool_call_id') or data.get('toolCallId')
    return value if isinstance(value, str) and 0 < len(value) <= 256 else None


def _panel_records(path, now):
    rows = _read_json(path)
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and valid_chat(r.get('chat'))
            and isinstance(r.get('at'), (int, float)) and 0 <= now - r['at'] <= PANEL_CALL_MAX_AGE]


def record_panel_call(chat_id, now=None, call_id=None):
    if not valid_chat(chat_id):
        return
    now = time.time() if now is None else now
    directory = chat_dir()
    path = directory / 'panel-call.json'
    with exclusive_lock(directory / '.panel-call.lock'):
        rows = _panel_records(path, now)
        rows.append({'chat': chat_id, 'at': now, 'callId': call_id})
        _write_json(path, rows)


def take_panel_call(now=None, call_id=None, host_chat=None):
    """Claim an exact host match, or a single fresh hook record on older hosts.

    Without a correlation ID, multiple fresh records are ambiguous, even for
    the same chat. Never fall back to the last writer or discard other records.
    """
    now = time.time() if now is None else now
    directory = chat_dir()
    path = directory / 'panel-call.json'
    with exclusive_lock(directory / '.panel-call.lock'):
        rows = _panel_records(path, now)
        if host_chat is not None:
            if not valid_chat(host_chat):
                return None
            # Consume an associated hook record when it is identifiable, so it
            # cannot be mistaken for the next opener using the legacy fallback.
            by_id = [r for r in rows if call_id and r.get('callId') == call_id]
            if by_id and any(r['chat'] != host_chat for r in by_id):
                return None
            matched = by_id or [r for r in rows if r['chat'] == host_chat]
            if matched:
                _write_json(path, [r for r in rows if r not in matched])
            return host_chat
        matched = [r for r in rows if r.get('callId') == call_id] if call_id else rows
        if len(matched) != 1 or not valid_chat(matched[0]['chat']):
            return None
        chat = matched[0]['chat']
        _write_json(path, [r for r in rows if r is not matched[0]])
        return chat


def log_error(where, error):
    try:
        with (chat_dir() / 'errors.log').open('a') as out:
            out.write('%s %s: %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), where, error))
    except Exception:
        pass
