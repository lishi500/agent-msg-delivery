"""Agent Msg Inbox MCP behaviour. Reloaded by server.py when this file or inbox_store.py changes."""
import hashlib
import inspect
import base64
import json
import os
import re
import stat
from concurrent.futures import ThreadPoolExecutor
import time
import unicodedata
from pathlib import Path

import inbox_store
from inbox_store import Refused, StoreError

if os.name == 'nt':
    import msvcrt
else:
    import fcntl

RUNTIME = Path(inbox_store.default_runtime())
PANEL = Path(__file__).parent / 'panel.html'
DIAGNOSTICS_FILE = 'codex-events-v1.jsonl'
DIAGNOSTICS_MAX_BYTES = 256 * 1024
_DIAGNOSTIC_EVENTS = frozenset((
    'thread_bound', 'entrypoint_called', 'store_error', 'reveal', 'inbox_dismiss', 'inbox_restore', 'rename',
    'reserve', 'finish', 'auto_enable', 'auto_disable', 'refused', 'tool_error', 'mcp_initialize', 'resource_read',
    'mcp_error', 'panel_changed', 'notify_sent', 'notify_answer', 'approve_refused', 'reloaded', 'tick_error',
    'mcp_process_started', 'mcp_process_ended', 'inbox_read', 'auto_check',
))
_DIAGNOSTIC_TOOLS = frozenset((
    'inbox_panel', 'inbox_home', 'inbox_team', 'inbox_summary', 'inbox_share', 'inbox_front_desk', 'inbox_set_name',
    'inbox_overview', 'inbox_attachment', 'inbox_reveal', 'inbox_dismiss', 'inbox_restore', 'inbox_list',
    'inbox_rename', 'inbox_reserve', 'inbox_finish', 'inbox_check_auto', 'auto_enable', 'auto_disable',
))
_DIAGNOSTIC_FIELDS = {
    'entrypoint_called': {'tool': _DIAGNOSTIC_TOOLS},
    'store_error': {'tool': _DIAGNOSTIC_TOOLS},
    'refused': {'tool': _DIAGNOSTIC_TOOLS},
    'tool_error': {'tool': _DIAGNOSTIC_TOOLS},
    'inbox_read': {'consumer': ('panel', 'read_only')},
    'reserve': {'mode': ('manual', 'approved', 'auto')},
    'finish': {'status': ('submitted', 'unknown')},
    'resource_read': {'surface': ('thread', 'global')},
    'notify_answer': {'action': ('accept', 'decline', 'cancel')},
}


def panel_html(mode='unknown'):
    if mode not in ('thread', 'global', 'unknown'):
        raise ValueError('unknown panel surface')
    html = PANEL.read_text(encoding='utf-8')
    marker = "/* AGENT_INBOX_SURFACE */ 'unknown'"
    if html.count(marker) != 1:
        raise ValueError('panel surface marker missing or ambiguous')
    return html.replace(marker, '/* AGENT_INBOX_SURFACE */ ' + json.dumps(mode))


def resource_uri(mode='thread'):
    # Never change this. A Codex side tab remembers the URI it was opened with, and once the tool names another one the tab
    # only shows "MCP app tool is no longer available"; Retry does not help. Codex reads the page again each time it shows
    # a tab, so a new panel needs no new URI. The value is the one of the first public panels: their tabs work again too.
    if mode not in ('thread', 'global'):
        raise ValueError('unknown panel surface')
    return 'ui://desktop-inbox-probe/panel-%s-b3c39eb1d6dd.html' % mode


def panel_digest():
    return hashlib.sha256(PANEL.read_bytes()).hexdigest()[:12]


def store():
    return inbox_store.Store(RUNTIME)


def _regular_diagnostic_file(info):
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
            not getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def _append_diagnostic(path, line):
    # Never rotate or replace the inode being locked; all Codex processes share
    # the same nonblocking lock and on-disk budget. A busy/full log drops events.
    try:
        if not _regular_diagnostic_file(path.lstat()):
            return
    except FileNotFoundError:
        pass
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    fd = os.open(path, flags, 0o600)
    try:
        info, current = os.fstat(fd), path.lstat()
        if not _regular_diagnostic_file(info) or not _regular_diagnostic_file(current) or not os.path.samestat(info, current):
            return
        if os.name == 'nt':
            # A Windows byte lock is mandatory; place it well beyond the log.
            os.lseek(fd, 1 << 30, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        size = os.lseek(fd, 0, os.SEEK_END)
        if size + len(line) <= DIAGNOSTICS_MAX_BYTES:
            if os.write(fd, line) != len(line):
                os.ftruncate(fd, size)  # discard only our partial record
    finally:
        os.close(fd)  # releases the lock even if the write failed


def record(kind, **fields):
    if os.environ.get('AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS') != '1' or kind not in _DIAGNOSTIC_EVENTS:
        return
    row = {'time': int(time.time()), 'kind': kind}
    for key, allowed in _DIAGNOSTIC_FIELDS.get(kind, {}).items():
        value = fields.get(key)
        if type(value) is str and value in allowed:
            row[key] = value
    line = (json.dumps(row, separators=(',', ':')) + '\n').encode('ascii')
    try:
        RUNTIME.mkdir(parents=True, exist_ok=True)
        _append_diagnostic(RUNTIME / DIAGNOSTICS_FILE, line)
    except OSError:
        pass  # best effort: diagnostics must never affect tool delivery or MCP startup


def ok(data, text='ok'):
    return {'content': [{'type': 'text', 'text': text}], 'structuredContent': data}


def err(text):
    return {'content': [{'type': 'text', 'text': text}], 'isError': True}


def obj(props, required=()):
    return {'type': 'object', 'properties': props, 'required': list(required), 'additionalProperties': False}


S = {'type': 'string'}
# Reuse this repository's MIT-licensed inbox geometry; no runtime asset dependency.
ICON = {'src': 'data:image/svg+xml;base64,' + base64.b64encode('<svg xmlns="http://www.w3.org/2000/svg" width="36" height="36" viewBox="0 0 36 36" fill="none" stroke="#5677a3" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">\n  <path d="M8 19l3-8a1.2 1.2 0 0 1 1.1-.8h11.8a1.2 1.2 0 0 1 1.1.8l3 8"/>\n  <path d="M8 19v6a1.2 1.2 0 0 0 1.2 1.2h17.6A1.2 1.2 0 0 0 28 25v-6h-5.6a4.4 4.4 0 0 1-8.8 0H8z"/>\n</svg>\n'.encode()).decode(), 'mimeType': 'image/svg+xml', 'sizes': ['36x36']}


def tools():
    RESOURCE = resource_uri('thread')
    GLOBAL_RESOURCE = resource_uri('global')
    APP_ONLY = {'ui': {'resourceUri': RESOURCE, 'visibility': ['app']}}
    return [
        {'name': 'inbox_panel', 'title': 'Agent Msg Inbox', 'icons': [ICON],
         'description': 'Open the Agent Msg Inbox panel for this chat. It shows messages other agents sent to this session; nothing reaches the chat until the user delivers it.',
         'inputSchema': obj({}), 'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False},
         '_meta': {'ui': {'resourceUri': RESOURCE}, 'openai/outputTemplate': RESOURCE,
                   'openai/ui': {'entrypoints': [{'type': 'thread'}]}}},
        # App-wide entry in Codex's top-level sidebar. It opens outside any chat, so it shows an overview of all
        # sessions with an Open link each; delivery stays in each chat's own panel.
        {'name': 'inbox_home', 'title': 'Agent Msg Inbox', 'icons': [ICON],
         'description': 'Open the Agent Msg Inbox overview: which sessions have messages from other agents waiting. Nothing is delivered from here.',
         'inputSchema': obj({}), 'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False},
         '_meta': {'ui': {'resourceUri': GLOBAL_RESOURCE, 'visibility': ['model', 'app']}, 'openai/outputTemplate': GLOBAL_RESOURCE,
                   'openai/ui': {'entrypoints': [{'type': 'global'}]}}},
        {'name': 'inbox_team', 'title': 'Team', 'description': 'Panel only; per-space directory, read-only on global surfaces.', 'inputSchema': obj({}), 'annotations': {'readOnlyHint': True, 'openWorldHint': True}, '_meta': APP_ONLY},
        {'name': 'inbox_summary', 'title': 'Session summary', 'description': 'Panel only; this thread only.', 'inputSchema': obj({'text': {'type': 'string', 'maxLength': 140}}, ['text']), '_meta': APP_ONLY},
        {'name': 'inbox_share', 'title': 'Session sharing', 'description': 'Panel only; this thread only; space required with several spaces.', 'inputSchema': obj({'on': {'type': 'boolean'}, 'space': {'type': 'string', 'maxLength': 32}}, ['on']), '_meta': APP_ONLY},
        {'name': 'inbox_front_desk', 'title': 'Front desk', 'description': 'Panel only; choose this thread, none or a space default; never another thread.', 'inputSchema': obj({'target': S, 'space': {'type': 'string', 'maxLength': 32}}, ['target']), '_meta': APP_ONLY},
        {'name': 'inbox_set_name', 'title': 'Machine display name', 'description': 'Panel only; the selected space.', 'inputSchema': obj({'name': {'type': 'string', 'description': 'At most 64 UTF-8 bytes after normalizing spaces; empty clears it.'}, 'space': {'type': 'string', 'maxLength': 32}}, ['name']), '_meta': APP_ONLY},
        {'name': 'inbox_overview', 'title': 'All sessions', 'description': 'Panel only.', 'inputSchema': obj({}), 'annotations': {'readOnlyHint': True}, '_meta': APP_ONLY},
        {'name': 'inbox_attachment', 'title': 'Preview attached file', 'description': 'Panel only.', 'inputSchema': obj({'id': S, 'index': {'type': 'integer'}}, ['id', 'index']), 'annotations': {'readOnlyHint': True}, '_meta': APP_ONLY},
        {'name': 'inbox_reveal', 'title': 'Show attached file in its folder', 'description': 'Panel only.', 'inputSchema': obj({'id': S, 'index': {'type': 'integer'}}, ['id', 'index']), 'annotations': {'readOnlyHint': True}, '_meta': APP_ONLY},
        {'name': 'inbox_dismiss', 'title': 'Ignore message', 'description': 'Panel only.', 'inputSchema': obj({'id': S}, ['id']), '_meta': APP_ONLY},
        {'name': 'inbox_restore', 'title': 'Undo ignore', 'description': 'Panel only.', 'inputSchema': obj({'id': S}, ['id']), '_meta': APP_ONLY},
        {'name': 'inbox_list', 'title': 'Inbox snapshot', 'description': 'Panel only. A mounted thread consumer may renew its Auto heartbeat.', 'inputSchema': obj({'consumer': {'type': 'boolean'}}), '_meta': APP_ONLY},
        {'name': 'inbox_rename', 'title': 'Rename session', 'description': 'Panel only.', 'inputSchema': obj({'name': S}, ['name']), '_meta': APP_ONLY},
        {'name': 'inbox_reserve', 'title': 'Reserve delivery', 'description': 'Panel only.', 'inputSchema': obj({'id': S, 'mode': {'type': 'string', 'enum': ['manual', 'approved', 'auto']}, 'epoch': {'type': 'integer'}}, ['id', 'mode']), '_meta': APP_ONLY},
        {'name': 'inbox_check_auto', 'title': 'Verify Auto handoff', 'description': 'Panel only; check the current Auto generation before submission.', 'inputSchema': obj({'id': S}, ['id']), 'annotations': {'readOnlyHint': True}, '_meta': APP_ONLY},
        {'name': 'inbox_finish', 'title': 'Finish delivery', 'description': 'Panel only.', 'inputSchema': obj({'id': S, 'status': {'type': 'string', 'enum': ['submitted', 'unknown']}}, ['id', 'status']), '_meta': APP_ONLY},
        {'name': 'auto_enable', 'title': 'Turn on Fully Auto', 'description': 'Panel only.', 'inputSchema': obj({}), '_meta': APP_ONLY},
        {'name': 'auto_disable', 'title': 'Switch to Manual', 'description': 'Panel only.', 'inputSchema': obj({'reason': S, 'epoch': {'type': 'integer'}}), '_meta': APP_ONLY},
    ]


def thread_of(params, ctx, thread_entrypoint=False):
    """A connection is bound once. Missing metadata never authorizes a different thread."""
    meta = params.get('_meta') or {}
    if not isinstance(meta, dict):
        raise Refused('invalid tool metadata')
    first, second = meta.get('threadId'), meta.get('thread_id')
    if first and second and first != second:
        raise Refused('conflicting Codex session ids')
    thread_id = first or second
    if thread_id is not None and (not isinstance(thread_id, str) or not thread_id or len(thread_id) > 256
                                  or re.search(r'[\x00-\x1f\x7f]', thread_id)):
        raise Refused('invalid Codex session id')
    if ctx.get('surface') == 'global' and not thread_entrypoint and not ctx.get('threadRequested'):
        return None
    if thread_id:
        if ctx.get('threadId') and ctx['threadId'] != thread_id:
            raise Refused('this connection belongs to another Codex session')
        if not ctx.get('threadId'):
            ctx['threadId'] = thread_id
            record('thread_bound')
    return thread_id


def spaces():
    import relay_client
    return relay_client.load_spaces(migrate=False)


def client_for(cfg):
    import relay_client
    return relay_client.RelayClient.for_space(cfg, timeout=10)


def space_view(cfg):
    """Read using machine tokens, but never return credentials or fetch administrative invites."""
    import relay_client
    out = {'space': cfg['space'], 'relay': cfg['url'], 'device': cfg['device']}
    try:
        client = client_for(cfg)
        me = client.me()
        out['me'] = {'device': me['device'], 'displayName': me.get('displayName') or '',
                     'role': me.get('role') or ('admin' if me.get('admin') else 'member')}
        out['machines'] = [{'name': d['name'], 'displayName': d.get('displayName') or '',
                            'lastSeen': d.get('lastSeen'), 'role': d.get('role') or ('admin' if d.get('admin') else 'member'),
                            'frontDesk': d.get('frontDesk'), 'sessions': d.get('sessions') or [],
                            'me': d['name'] == cfg['device']} for d in client.directory()]
    except relay_client.RelayError as error:
        out['relayError'] = str(error)
    return out


def team_view(s, thread_id=None):
    # overview is genuinely read-only: global cannot register a session, claim a desk or set known spaces.
    view, now = s.overview(), time.time()
    local = [dict(x, current=x['threadId'] == thread_id) for x in view['sessions']
             if x['threadId'] == thread_id or x['pending'] or x['visibility'] != 'local'
             or any(v != 'local' for v in (x.get('reach') or {}).values())
             or now - (x.get('lastSeen') or 0) < inbox_store.PUBLISH_FRESH]
    joined = spaces()
    with ThreadPoolExecutor(max_workers=max(1, min(16, len(joined)))) as pool:
        views = list(pool.map(space_view, joined))
    return {'local': local, 'spaces': views, 'desks': view.get('desks') or {}, 'desk': view.get('desk'),
            'frontDesk': view.get('frontDesk'), 'joined': bool(joined), 'now': now}


def sync_spaces(s):
    s.set_spaces([cfg['space'] for cfg in spaces()])


def publish_now(s):
    try:
        joined = spaces()
        def publish(cfg):
            try:
                client_for(cfg).put_sessions(s.published(space=cfg['space']))
                return True
            except Exception:
                return False
        with ThreadPoolExecutor(max_workers=max(1, min(16, len(joined)))) as pool:
            return bool(joined) and all(list(pool.map(publish, joined)))
    except Exception:
        return False


def validate_args(name, args):
    tool = next((t for t in tools() if t['name'] == name), None)
    if tool is None:
        raise Refused('unknown tool')
    schema = tool['inputSchema']
    if not isinstance(args, dict) or any(k not in schema['properties'] for k in args):
        raise Refused('invalid or unexpected tool arguments')
    if any(k not in args for k in schema['required']):
        raise Refused('missing tool arguments')
    for key, value in args.items():
        prop = schema['properties'][key]
        typ = prop['type']
        if (typ == 'string' and not isinstance(value, str)
                or typ == 'integer' and (not isinstance(value, int) or isinstance(value, bool))
                or typ == 'boolean' and not isinstance(value, bool)):
            raise Refused('invalid %s' % key)
        if isinstance(value, str) and (len(value) > prop.get('maxLength', 1024)
                                      or re.search(r'[\x00-\x1f\x7f]', value)):
            raise Refused('invalid %s' % key)
        if 'enum' in prop and value not in prop['enum']:
            raise Refused('invalid %s' % key)
    if name == 'inbox_set_name':
        value = ' '.join(args['name'].split())
        if '@' in value or any(unicodedata.category(c).startswith('C') for c in value):
            raise Refused('invalid name')
        if len(value.encode('utf-8')) > 64:
            raise Refused('display name must be at most 64 UTF-8 bytes')
    if 'space' in args and not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,31}', args['space']):
        raise Refused('invalid space')
    if 'index' in args and args['index'] < 0 or 'epoch' in args and args['epoch'] < 0:
        raise Refused('invalid index or epoch')
    if 'id' in args and not args['id']:
        raise Refused('missing message id')


def call_tool(name, a, thread_id, ctx=None):
    ctx = ctx if ctx is not None else {}
    try:
        validate_args(name, a)
    except Refused as error:
        return err(str(error))
    if name in ('inbox_panel', 'inbox_home'):
        record('entrypoint_called', tool=name)
        mode = 'global' if name == 'inbox_home' else 'thread'
        # A thread process can host both native entrypoints. Resource prefetch never grants this authority.
        if mode == 'thread':
            ctx['threadRequested'] = True
        if mode == 'thread' and thread_id:
            ctx['threadSurface'] = True
            ctx['surface'] = 'thread'
        elif mode == 'global' and not ctx.get('threadSurface'):
            ctx['threadRequested'] = False
            ctx['surface'] = 'global'
            ctx.setdefault('elicitations', {}).clear()
        uri = resource_uri(mode)
        return {'content': [{'type': 'text', 'text': 'Agent Msg Inbox panel opened. Messages are shown to the user only.'}], 'structuredContent': {'surface': {'mode': mode, 'threadId': thread_id if mode == 'thread' else None}},
                '_meta': {'ui': {'resourceUri': uri}, 'openai/outputTemplate': uri}}
    if name == 'inbox_overview':
        try:
            return ok(store().overview())
        except StoreError as error:
            record('store_error', tool=name)
            return err(str(error))
    if name == 'inbox_team':
        try:
            return ok({'team': team_view(store(), thread_id if ctx.get('surface') != 'global' else None)})
        except (StoreError, Refused, ImportError) as error:
            return err(str(error))
    if ctx.get('threadRequested') and thread_id:
        ctx['threadSurface'] = True
        ctx['surface'] = 'thread'
    if ctx.get('surface') == 'global':
        return err('Global inbox is read-only; open this tool in its Codex thread.')
    if not thread_id:
        return err('No Codex session id on this call; refusing.')
    s = store()
    try:
        if name == 'inbox_summary':
            sync_spaces(s)
            profile = s.set_profile(thread_id, summary=a['text'])
            return ok({'profile': profile, 'published': publish_now(s)})
        if name == 'inbox_share':
            sync_spaces(s)
            space = a.get('space')
            if space is None and len(s.spaces()) > 1:
                raise Refused('this machine is in several spaces: choose one')
            profile = s.set_profile(thread_id, shared=a['on'], by='person', space=space)
            return ok({'profile': profile, 'published': publish_now(s)})
        if name == 'inbox_front_desk':
            target, space = a['target'], a.get('space')
            if target not in (thread_id, 'none', 'default'):
                raise Refused('front desk target must be this thread, none or default')
            sync_spaces(s)
            if space is None and len(s.spaces()) > 1:
                raise Refused('this machine is in several spaces: choose one')
            if target == 'default' and not space:
                raise Refused('default front desk requires a space')
            result = s.set_front_desk(thread_id if target == thread_id else None, by='person', space=space, default=target == 'default')
            return ok(dict(result, published=publish_now(s)))
        if name == 'inbox_set_name':
            import relay_client
            result = client_for(relay_client.pick_space(a.get('space'))).set_display_name(' '.join(a['name'].split()))
            return ok(result)
        if name == 'inbox_attachment':
            return ok({'file': s.read_attachment(a['id'], a['index'], thread_id)})
        if name == 'inbox_reveal':
            # Same checks as the preview (addressed to this session, inside the inbox, hash as sent), then Finder or Explorer.
            f = s.read_attachment(a['id'], a['index'], thread_id, limit=0)
            inbox_store.reveal_file(f['path'])
            record('reveal')
            return ok({'path': f['path']})
        if name in ('inbox_dismiss', 'inbox_restore'):
            msg = (s.dismiss if name == 'inbox_dismiss' else s.restore)(a['id'], thread_id)
            record(name)
            return ok({'message': msg})
        if name == 'inbox_list':
            sync_spaces(s)
            # Only the conversation's own mounted panel sends `consumer` (the tool is panel-only, and a global surface was
            # refused above). Not tied to inbox_panel having run in this process: a panel that is already open stays
            # open when Codex restarts this server (an update, an app restart), and nothing calls inbox_panel again.
            consumer = a.get('consumer') is True
            renew = consumer and 'auto_consumer' in inspect.signature(s.snapshot).parameters
            snap = s.snapshot(thread_id, host='codex', **({'auto_consumer': True} if renew else {}))
            record('inbox_read', consumer='panel' if renew else 'read_only')
            return ok(snap)
        if name == 'inbox_rename':
            r = s.rename(thread_id, a['name'])
            record('rename')
            return ok(dict(r, published=publish_now(s)))
        if name == 'inbox_reserve':
            msg = s.reserve(a['id'], thread_id, a['mode'], a.get('epoch'))
            record('reserve', mode=a['mode'])
            return ok({'message': msg})
        if name == 'inbox_check_auto':
            if s.resume_reservation(a['id'], thread_id, check_auto=True) is None:
                raise Refused('Auto reservation is no longer current; nothing was sent.')
            record('auto_check')
            return ok({'current': True})
        if name == 'inbox_finish':
            msg = s.finish(a['id'], a['status'], thread_id=thread_id)
            record('finish', status=a['status'])
            return ok({'message': msg})
        if name == 'auto_enable':
            view = s.enable_auto(thread_id)
            record('auto_enable')
            return ok({'auto': view})
        if name == 'auto_disable':
            view = s.disable_auto(thread_id, a.get('reason'), expected_epoch=a.get('epoch'))
            record('auto_disable')
            return ok({'auto': view})
    except Refused as error:
        record('refused', tool=name)
        return err(str(error))
    except (StoreError, ImportError) as error:
        record('store_error', tool=name)
        return err(str(error))
    except Exception as error:
        # Relay errors use MCP tool errors, not unhandled transport exceptions.
        record('tool_error', tool=name)
        return err(str(error))
    raise ValueError('unknown tool')


def dispatch(method, params, ctx):
    if method == 'initialize':
        record('mcp_initialize')
        capabilities = params.get('capabilities') or {}
        elicitation = capabilities.get('elicitation')
        ctx['canElicit'] = isinstance(elicitation, dict) and ('form' in elicitation or not elicitation)
        supported = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25')
        requested = params.get('protocolVersion')
        version = requested if requested in supported else '2025-11-25'
        return {'protocolVersion': version, 'capabilities': {'tools': {'listChanged': True}, 'resources': {'listChanged': True}},
                'serverInfo': {'name': 'agent-inbox', 'version': '0.7.4', 'title': 'Agent Msg Inbox'}}
    if method == 'tools/list':
        ctx['announcedPanel'] = panel_digest()
        return {'tools': tools()}
    if method == 'tools/call':
        name = params.get('name')
        if name == 'inbox_home':
            # Desktop global apps may carry their own thread metadata: it is not delivery authorization.
            thread_id = None
        else:
            try:
                thread_id = thread_of(params, ctx, thread_entrypoint=name == 'inbox_panel')
            except Refused as error:
                return err(str(error))
        return call_tool(name, params.get('arguments', {}), thread_id, ctx)
    if method == 'resources/list':
        return {'resources': [{'uri': resource_uri(mode), 'name': 'agent-inbox-' + mode, 'mimeType': 'text/html;profile=mcp-app'} for mode in ('thread', 'global')]}
    if method == 'resources/templates/list':
        return {'resourceTemplates': []}
    if method == 'resources/read':
        uri = params.get('uri') or ''
        match = re.fullmatch(r'ui://desktop-inbox-probe/panel-(thread|global)-[0-9a-f]{12}\.html', uri)
        if not match:
            raise ValueError('unknown UI resource; reopen the panel')
        mode = match.group(1)
        # Resource reads/prefetches never change authorization. Both HTML variants are pure reads.
        html = panel_html(mode)
        record('resource_read', surface=mode)
        return {'contents': [{'uri': uri, 'mimeType': 'text/html;profile=mcp-app', 'text': html, '_meta': {'ui': {'prefersBorder': True}, 'openai/ui': {'availableDisplayModes': ['fullscreen'] if mode == 'global' else ['inline', 'fullscreen'], 'preferredDisplayMode': 'fullscreen' if mode == 'global' else 'inline'}}}]}
    if method == 'ping':
        return {}
    raise LookupError(method)


def handle(request, ctx, emit):
    if 'method' not in request:
        on_response(request, ctx)
        return None
    reqid = request.get('id')
    if reqid is None:
        return None
    try:
        return {'jsonrpc': '2.0', 'id': reqid, 'result': dispatch(request['method'], request.get('params') or {}, ctx)}
    except LookupError:
        return {'jsonrpc': '2.0', 'id': reqid, 'error': {'code': -32601, 'message': 'Unsupported method'}}
    except Exception as error:
        record('mcp_error')
        return {'jsonrpc': '2.0', 'id': reqid, 'error': {'code': -32602, 'message': str(error)}}


# --- notifications: a native Codex prompt in the addressed session --------------------------
def tick(ctx, emit):
    digest = panel_digest()
    if ctx.get('announcedPanel') != digest:
        ctx['announcedPanel'] = digest
        emit({'jsonrpc': '2.0', 'method': 'notifications/tools/list_changed'})
        emit({'jsonrpc': '2.0', 'method': 'notifications/resources/list_changed'})
        record('panel_changed')
    thread_id = ctx.get('threadId')
    if ctx.get('surface') == 'global' or not thread_id or not ctx.get('canElicit', False):
        return
    for m in store().take_notifications(thread_id):
        ctx['next'] += 1
        rid = 'inbox-notify-%d' % ctx['next']
        ctx['elicitations'][rid] = {'id': m['id'], 'threadId': thread_id}
        origin = m.get('origin') or {}
        sender = next((name.strip() for name in (m.get('displaySender'), origin.get('displayName'),
                                                   origin.get('sender'), m.get('sender'))
                       if isinstance(name, str) and name.strip()), 'Unknown sender')
        if len(sender) > 64:
            sender = sender[:63] + '…'
        emit({'jsonrpc': '2.0', 'id': rid, 'method': 'elicitation/create', 'params': {
            'mode': 'form',
            'message': 'New message for this session from %s:\n\n%s' % (sender, m['preview']),
            'requestedSchema': {'type': 'object', 'properties': {
                'deliver': {'type': 'boolean', 'title': 'Deliver it to this chat now', 'default': True}}},
        }})
        record('notify_sent')


def on_response(response, ctx):
    rid = response.get('id')
    held = ctx['elicitations'].pop(rid, None)
    if not isinstance(held, dict) or ctx.get('surface') == 'global' or held['threadId'] != ctx.get('threadId'):
        return
    mid = held['id']
    result = response.get('result') or {}
    action = result.get('action')
    content = result.get('content') or {}
    record('notify_answer', action=action)
    if action == 'accept' and content.get('deliver', True):
        try:
            store().approve(mid, ctx['threadId'])
        except (Refused, StoreError):
            record('approve_refused')
