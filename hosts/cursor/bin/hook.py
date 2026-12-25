#!/usr/bin/env python3
"""Cursor hooks for Agent Msg Inbox. Usage: hook.py <event> [user], with Cursor's hook JSON on stdin.

The new Agents Window runs only the hooks in ~/.cursor/hooks.json, not a plugin's own (Cursor 3.35); the old window
runs both. install.py writes them there with `user`; the plugin's own then do nothing, so no event counts twice.

Every event prints valid JSON and exits 0, even on errors (they go to <runtime>/cursor/errors.log), so the
inbox can never block a prompt, a tool or a turn.

- sessionStart        register the chat in the inbox (senders can address it) and mark it idle
- beforeSubmitPrompt  mark the chat busy (a turn is starting); never blocks the prompt
- postToolUse         keep Auto alive while the agent works (heartbeat), only when Auto is on here
- beforeMCPExecution  remember which chat asked for the inbox panel, so the server can bind the panel to it
- stop                mark the chat idle; after a completed turn, hand Cursor the next message to enter:
                      one you approved while the agent worked, else one that Auto may send
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cursor_inbox as ci  # noqa: E402

LOOP_GUARD = 9  # hooks.json sets loop_limit 10 for this stop hook; stay below it so Cursor never drops a followup


def chat_of(data):
    chat = data.get('conversation_id') or data.get('session_id')
    return chat if ci.valid_chat(chat) else None


def next_delivery(chat):
    """Reserve the next message to enter this chat, or None. Approved ones first, then Auto, oldest first."""
    store = ci.store()
    snap = store.snapshot(chat, host=ci.HOST)
    auto = snap['auto'] if snap['auto']['state'] == 'active' else None
    due = []
    for m in snap['messages']:
        if m['status'] != 'pending':
            continue
        if m.get('approvedBy') == chat:
            due.append((0, m['seq'], m, 'approved'))
        elif auto and not m.get('noAuto') and m.get('seq', 0) > auto['cutoff']:
            due.append((1, m['seq'], m, 'auto'))
    errors = ci.store_module()
    for _, _, m, mode in sorted(due, key=lambda d: (d[0], d[1])):
        try:
            return store.reserve(m['id'], chat, mode, auto['epoch'] if mode == 'auto' else None)
        except errors.Refused as error:
            ci.log_error('stop reserve %s' % m['id'], error)
    return None


def handle(event, data, handoff):
    chat = chat_of(data)
    if event == 'beforeSubmitPrompt':
        if chat:
            ci.settle_handoff(chat, prompt=str(data.get('prompt') or ''))
            ci.set_busy(chat, True)
            ci.store().snapshot(chat, host=ci.HOST)
        return {'continue': True}
    if chat is None:
        return {}
    if event == 'sessionStart':
        ci.store().snapshot(chat, host=ci.HOST)
        ci.set_busy(chat, False)
        return {}
    if event in ('postToolUse', 'beforeMCPExecution', 'stop'):
        ci.settle_handoff(chat, True)
    if event == 'postToolUse':
        if ci.store().snapshot_auto(chat):
            ci.store().snapshot(chat, host=ci.HOST)
        return {}
    if event == 'beforeMCPExecution':
        if str(data.get('tool_name', '')).endswith('inbox_panel'):
            ci.note_window(chat, data.get('cursor_version'))
            ci.record_panel_call(chat, call_id=ci.panel_call_id(data))
        return {}
    if event == 'stop':
        ci.set_busy(chat, False)
        if data.get('status') != 'completed' or int(data.get('loop_count') or 0) >= LOOP_GUARD:
            return {}
        held = next_delivery(chat)
        if held is None:
            return {}
        # Stop is a one-way hook. Writing this response asks Cursor to start a
        # turn, but the hook gets no acceptance result: the hooks of that turn give it.
        handoff.append((held, chat, held['attempt']['mode']))
        return {'followup_message': held['deliveryText']}
    return {}


def user_hooks_installed():
    """Whether ~/.cursor/hooks.json also runs this file (this file is <.cursor>/plugins/local/agent-inbox/bin/hook.py)."""
    here = Path(__file__).resolve()
    try:
        return (here.parents[3].name == 'plugins'
                and json.dumps(str(here))[1:-1] in (here.parents[4] / 'hooks.json').read_text(encoding='utf-8'))
    except (OSError, UnicodeError, IndexError):
        return False


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else ''
    fallback = {'continue': True} if event == 'beforeSubmitPrompt' else {}
    if sys.argv[2:] != ['user'] and user_hooks_installed():
        print(json.dumps(fallback))
        return
    handoff = []
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        out = handle(event, data if isinstance(data, dict) else {}, handoff)
    except Exception as error:  # never break Cursor
        ci.log_error('hook %s' % event, repr(error))
        out = fallback
    handed_off = False
    try:
        if handoff:
            held, chat, mode = handoff[0]
            try:
                if mode == 'auto':
                    ci.store().resume_reservation(held['id'], chat, check_auto=True)
                ci.set_busy(chat, True, ttl=ci.PANEL_TURN_SECONDS)
            except Exception as error:
                ci.log_error('stop handoff %s' % held['id'], repr(error))
                out = fallback  # Authorization no longer current, or an older core lacks the check.
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        sys.stdout.flush()
        handed_off = bool(out.get('followup_message'))
    finally:
        for held, chat, _mode in handoff:
            try:
                if handed_off:
                    ci.note_handoff(chat, held)
                else:
                    ci.store().finish(held['id'], 'unknown', thread_id=chat, reason='Cursor stop hook could not confirm handoff')
            except Exception as error:
                ci.log_error('finish stop handoff %s' % held['id'], repr(error))


if __name__ == '__main__':
    # Host pipes carry UTF-8 regardless of the Windows console code page.
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    main()
