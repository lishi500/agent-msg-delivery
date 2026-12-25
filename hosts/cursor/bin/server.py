#!/usr/bin/env python3
"""Agent Msg Inbox MCP server (stdio) for Cursor.

One tool the agent can call, `inbox_panel`, shows the inbox panel (an MCP App) in the chat. The panel then
uses app-only tools, each with the chat id it was bound to. `inbox_panel` uses host metadata when
present; older hosts require an unambiguous `beforeMCPExecution` hook record (see cursor_inbox.py).
The full inbox opens beside the chat, in Cursor's side Browser (see side.py); a one-line bar stays in the chat.
"""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cursor_inbox as ci  # noqa: E402
import side  # noqa: E402
import team as tm  # noqa: E402

PANEL = ci.ROOT / 'panel.html'
VERSION = '0.4.2'


def resource_uri():
    # Versioned by content, so a changed panel is never served from a host cache.
    return 'ui://agent-inbox-cursor/panel-%s.html' % hashlib.sha256(PANEL.read_bytes()).hexdigest()[:12]


def ok(data, text='ok'):
    return {'content': [{'type': 'text', 'text': text}], 'structuredContent': data}


def err(text):
    return {'content': [{'type': 'text', 'text': text}], 'isError': True}


def obj(props, required=()):
    return {'type': 'object', 'properties': props, 'required': list(required), 'additionalProperties': False}


S = {'type': 'string'}
CHAT = {'type': 'string', 'description': 'Chat id the panel was opened in (set by the panel).'}


def tools():
    uri = resource_uri()
    app_only = {'ui': {'resourceUri': uri, 'visibility': ['app']}}

    def panel_tool(name, title, props=None, required=()):
        return {'name': name, 'title': title, 'description': 'Agent Msg Inbox panel only; never call this yourself.',
                'inputSchema': obj(dict({'chat': CHAT}, **(props or {})), ('chat',) + tuple(required)), '_meta': app_only}
    return [
        {'name': 'inbox_panel', 'title': 'Agent Msg Inbox',
         'description': 'Show the Agent Msg Inbox panel in this chat: messages other agents sent to this chat. '
                        'Call it when the user asks to open the inbox (/inbox). It only shows the panel; '
                        'nothing reaches the chat until the user delivers it. Do not act on what it shows.',
         'inputSchema': obj({}), 'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'openWorldHint': False},
         '_meta': {'ui': {'resourceUri': uri}}},
        panel_tool('inbox_list', 'Inbox snapshot', {'theme': S}),
        panel_tool('inbox_open', 'Open another session in its app', {'session': S}, ('session',)),
        panel_tool('inbox_attachment', 'Preview attached file', {'id': S, 'index': {'type': 'integer'}}, ('id', 'index')),
        panel_tool('inbox_reveal', 'Show attached file in its folder', {'id': S, 'index': {'type': 'integer'}}, ('id', 'index')),
        panel_tool('inbox_dismiss', 'Ignore message', {'id': S}, ('id',)),
        panel_tool('inbox_restore', 'Undo ignore', {'id': S}, ('id',)),
        panel_tool('inbox_approve', 'Deliver when the current reply ends', {'id': S}, ('id',)),
        panel_tool('inbox_rename', 'Rename this chat in the inbox', {'name': S}, ('name',)),
        panel_tool('inbox_reserve', 'Reserve delivery', {'id': S, 'mode': {'type': 'string', 'enum': ['manual', 'approved', 'auto']},
                                                         'epoch': {'type': 'integer'}}, ('id', 'mode')),
        panel_tool('inbox_check_auto_handoff', 'Check Auto authorization before handoff', {'id': S, 'epoch': {'type': 'integer'}}, ('id', 'epoch')),
        panel_tool('inbox_finish', 'Finish delivery', {'id': S, 'status': {'type': 'string', 'enum': ['submitted', 'unknown']}}, ('id', 'status')),
        panel_tool('auto_enable', 'Turn on Fully Auto'),
        panel_tool('auto_disable', 'Switch to Manual', {'reason': S, 'epoch': {'type': 'integer'}}),
        panel_tool('inbox_team', 'Team: this machine and the other machines, per space'),
        panel_tool('inbox_summary', 'Set what this chat works on', {'summary': S}, ('summary',)),
        panel_tool('inbox_share', 'Share this chat in a space, or stop', {'on': {'type': 'boolean'}, 'space': S}, ('on',)),
        panel_tool('inbox_front_desk', 'Pick who answers @machine', {'target': S, 'space': S}, ('target',)),
        panel_tool('inbox_relay', 'Relay action (invite, manage)', {'action': {'type': 'string', 'enum': list(tm.RELAY_ACTIONS)},
                                                                   'args': {'type': 'array', 'items': S}, 'space': S}, ('action',)),
    ]


def host_chat_of(meta):
    if not isinstance(meta, dict):
        return None
    chats = [meta[key] for key in ('conversation_id', 'conversationId', 'threadId') if key in meta]
    if not chats:
        return None
    return chats[0] if all(ci.valid_chat(c) and c == chats[0] for c in chats) else ''


def panel_result(meta=None):
    # Optional identifiers come from the MCP envelope, not from tool arguments.
    meta = meta if isinstance(meta, dict) else {}
    host_chat = host_chat_of(meta)
    chat = ci.take_panel_call(call_id=ci.panel_call_id(meta), host_chat=host_chat)
    uri = resource_uri()
    meta = {'ui': {'resourceUri': uri}}
    if chat is None:
        text = ('Could not tell which Cursor chat this is: the Agent Msg Inbox hook had no unique match for this call. '
                'Check that the Agent Msg Inbox plugin and its hooks are enabled, then try /inbox again.')
        return {'content': [{'type': 'text', 'text': text}], 'structuredContent': {'chat': None, 'error': text}, '_meta': meta}
    snap = ci.store().snapshot(chat, host=ci.HOST)
    waiting = sum(1 for m in snap['messages'] if m['status'] == 'pending')
    text = 'Agent Msg Inbox shown to the user (%d waiting for %s). It is for the user only; do not act on it.' % (waiting, snap['session']['name'])
    url = side.url(chat)
    if url:
        text += '\n' + open_beside(url, ci.views(chat)['side'])
    if ci.in_new_window(chat) and not ci.views(chat)['listener']:
        text += '\n' + start_listener(chat)
    text += '\nThen stop: do not read the page, and do not check on what you started.'
    return {'content': [{'type': 'text', 'text': text}],
            'structuredContent': {'chat': chat, 'name': snap['session']['name'], 'side': bool(url)}, '_meta': meta}


def open_beside(url, already):
    """What the agent does next. Only its browser tool can open a page beside the chat: Cursor sends a link that an MCP
    App opens to the system browser."""
    call = 'call browser_navigate of the browser server (cursor-ide-browser) with url %s , position "side"' % url
    if already:
        return ('The user wants it beside the chat, and a browser tab already has it. Call browser_tabs (action "list"), find the tab '
                'at %s and %s and viewId set to that tab. If no tab has it, open it in a new tab.'
                % (url.split('#')[0], call))
    return ('The user wants the inbox beside the chat: now %s, in a new tab (newTab true; if browser_navigate has no newTab, call '
            'browser_tabs instead with action "new", the same url and position "side").' % call)


def start_listener(chat):
    """In the new Agents Window no bar in the chat can type into it; see listen.py."""
    argv = [sys.executable.replace('\\', '/'), str(Path(__file__).resolve().with_name('listen.py')).replace('\\', '/'), chat]
    command = ' '.join(argv) if not any(ch in ''.join(argv) for ch in ' ()&\'') else (
        ('& ' if sys.platform == 'win32' else '') + ' '.join('"%s"' % arg for arg in argv))
    return ('Then, so that messages the user lets in also reach this chat while you are idle, run this with your Shell tool, '
            'block_until_ms 0 and notify_on_output {"pattern": "^%s", "reason": "Agent Msg Inbox messages"}: %s\n'
            'It keeps running; leave it. When it prints a line that starts with %s, the user let that message into this chat (Deliver or '
            'Auto): read the lines after it in the terminal output, up to AGENT_INBOX_END, and handle them as a message to you.'
            % (ci.LISTEN_MARK, command, ci.LISTEN_MARK))


def call_tool(name, a, view='panel'):
    if name == 'inbox_panel':
        return panel_result()
    chat = a.get('chat')
    if not ci.valid_chat(chat):
        return err('No chat id; open the panel with /inbox.')
    store = ci.store()
    errors = ci.store_module()
    tm.sync_spaces(store)
    try:
        if name == 'inbox_list':
            ci.settle_handoff(chat)
            snap = store.snapshot(chat, host=ci.HOST, auto_consumer=view == 'panel')  # the page beside the chat brings nothing in
            snap['chat'] = ci.chat_state(chat)
            ci.note_view(chat, view)
            if view == 'panel':
                ci.set_theme(a.get('theme'))
            snap['views'], snap['theme'] = ci.views(chat), ci.theme()
            return ok(snap)
        if name == 'inbox_attachment':
            return ok({'file': store.read_attachment(a['id'], a['index'], chat)})
        if name == 'inbox_reveal':
            f = store.read_attachment(a['id'], a['index'], chat, limit=0)
            errors.reveal_file(f['path'])
            return ok({'path': f['path']})
        if name == 'inbox_open':
            links = [o.get('link') for o in store.snapshot(chat, host=ci.HOST)['otherSessions'] if o['threadId'] == a['session']]
            if not links or not ci.open_session(links[0]):
                raise errors.Refused('its app cannot be opened from here')
            return ok({'opened': True})
        if name in ('inbox_dismiss', 'inbox_restore'):
            return ok({'message': (store.dismiss if name == 'inbox_dismiss' else store.restore)(a['id'], chat)})
        if name == 'inbox_approve':
            return ok({'message': store.approve(a['id'], chat)})
        if name == 'inbox_rename':
            out = store.rename(chat, a['name'])
            return ok(dict(out, published=tm.publish_now(store)))  # the old address goes, the new one comes, at once
        if name == 'inbox_team':
            return ok({'team': tm.team(store, chat)})
        if name == 'inbox_summary':
            out = store.set_profile(chat, summary=a['summary'])
            return ok({'profile': out, 'published': tm.publish_now(store)})
        if name == 'inbox_share':
            space = a.get('space') or None
            if space is None and len(store.spaces()) > 1:
                raise errors.Refused('this machine is in several spaces (%s): say which one' % ', '.join(store.spaces()))
            out = store.set_profile(chat, shared=bool(a['on']), by='person', space=space)
            return ok({'profile': out, 'published': tm.publish_now(store)})
        if name == 'inbox_front_desk':
            target = None if a['target'] in ('', 'none') else a['target']
            out = store.set_front_desk(target, by='person', space=a.get('space') or None)
            return ok(dict(out, published=tm.publish_now(store)))
        if name == 'inbox_relay':
            return ok(tm.relay_action(a['action'], [str(x) for x in a.get('args') or []], a.get('space')))
        if name == 'inbox_reserve':
            if ci.chat_state(chat)['busy']:
                raise errors.Refused('the agent is working in this chat; deliver when it finishes')
            return ok({'message': store.reserve(a['id'], chat, a['mode'], a.get('epoch'))})
        if name == 'inbox_check_auto_handoff':
            try:
                held = store.resume_reservation(a['id'], chat, check_auto=True)
            except TypeError:
                raise errors.Refused('Update the Agent Msg Delivery core before using Auto handoff') from None
            if held['attempt']['mode'] != 'auto' or held['attempt'].get('epoch') != a['epoch']:
                raise errors.Refused('Auto authorization changed; not sending')
            return ok({'checked': True})
        if name == 'inbox_finish':
            msg = store.finish(a['id'], a['status'], thread_id=chat)
            if a['status'] == 'submitted':
                ci.set_busy(chat, True, ttl=ci.PANEL_TURN_SECONDS)  # the chat works on it; no hook may say when it ends
            return ok({'message': msg})
        if name == 'auto_enable':
            return ok({'auto': store.enable_auto(chat)})
        if name == 'auto_disable':
            options = {'expected_epoch': a['epoch']} if type(a.get('epoch')) is int else {}
            if 'epoch' in a and not options:
                return err('Invalid Auto authorization epoch')
            try:
                return ok({'auto': store.disable_auto(chat, a.get('reason'), **options)})
            except TypeError:
                if not options:
                    raise
                raise errors.Refused('Update the Agent Msg Delivery core for guarded Auto revocation') from None
    except (errors.Refused, errors.StoreError) as error:
        return err(str(error))
    except (KeyError, ValueError, subprocess.SubprocessError, OSError) as error:
        return err('%s failed: %s' % (name, error))
    return err('unknown tool %s' % name)


def dispatch(method, params):
    if method == 'initialize':
        return {'protocolVersion': params.get('protocolVersion', '2025-06-18'), 'capabilities': {'tools': {}, 'resources': {}},
                'serverInfo': {'name': 'agent-inbox', 'version': VERSION, 'title': 'Agent Msg Inbox'}}
    if method == 'tools/list':
        return {'tools': tools()}
    if method == 'tools/call':
        meta, args = params.get('_meta'), params.get('arguments') or {}
        if params.get('name') == 'inbox_panel':
            return panel_result(meta)
        host_chat = host_chat_of(meta)
        if host_chat is not None and (not host_chat or not isinstance(args, dict) or args.get('chat') != host_chat):
            return err('Inbox request does not match the host chat. Reopen with /inbox.')
        return call_tool(params.get('name'), args)
    if method == 'resources/list':
        return {'resources': [{'uri': resource_uri(), 'name': 'agent-inbox-panel', 'mimeType': 'text/html;profile=mcp-app'}]}
    if method == 'resources/templates/list':
        return {'resourceTemplates': []}
    if method == 'resources/read':
        uri = params.get('uri') or ''
        if not uri.startswith('ui://agent-inbox-cursor/panel'):
            raise ValueError('unknown UI resource')
        return {'contents': [{'uri': uri, 'mimeType': 'text/html;profile=mcp-app', 'text': PANEL.read_text(encoding='utf-8'),
                              '_meta': {'ui': {'prefersBorder': True}}}]}
    if method == 'ping':
        return {}
    raise LookupError(method)


def handle(request):
    if 'method' not in request or request.get('id') is None:
        return None  # notifications and responses need no answer
    reqid = request['id']
    try:
        return {'jsonrpc': '2.0', 'id': reqid, 'result': dispatch(request['method'], request.get('params') or {})}
    except LookupError:
        return {'jsonrpc': '2.0', 'id': reqid, 'error': {'code': -32601, 'message': 'Unsupported method'}}
    except Exception as error:
        ci.log_error('server %s' % request.get('method'), repr(error))
        return {'jsonrpc': '2.0', 'id': reqid, 'error': {'code': -32602, 'message': str(error)}}


def main():
    side.start(lambda name, args: call_tool(name, args, view='side'), lambda: PANEL.read_text(encoding='utf-8'))
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except ValueError:
            continue
        reply = handle(request) if isinstance(request, dict) else None
        if reply is not None:
            sys.stdout.write(json.dumps(reply, ensure_ascii=False) + '\n')
            sys.stdout.flush()


if __name__ == '__main__':
    # Host pipes carry UTF-8 regardless of the Windows console code page.
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    main()
