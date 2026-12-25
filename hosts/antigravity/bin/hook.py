#!/usr/bin/env python3
"""Antigravity hooks for Agent Msg Inbox. Usage: hook.py <event>, with Antigravity's hook JSON on stdin.

Every event prints valid JSON and exits 0, even on errors (they go to <runtime>/antigravity/errors.log), so the
inbox can never block a model call, a tool or a turn. No hook ever sends anything to the model.

- SessionStart    register the conversation in the inbox (senders can address it) and mark it idle
- PreInvocation   mark the conversation busy and show a user-only notice when new messages wait
- Stop            mark the conversation idle when all host work has stopped

No hook reserves or sends messages; with Auto on, the sidecar's worker (deliver.py) sends them once this
state says the conversation is idle. PostToolUse is accepted as a no-op
for compatibility with existing installed hook declarations.
"""
import json
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ag_inbox as ag  # noqa: E402

def introduced():
    """True once, at the first turn after the install: the user has not seen yet that there is an inbox."""
    try:
        with open(ag.state_dir() / 'introduced', 'x'):
            return True
    except OSError:
        return False


def notice(conv, snap):
    """The user-only line for PreInvocation, or None."""
    auto = snap['auto']['state'] == 'active'    # those go in by themselves; nothing for the user to do
    waiting = sum(1 for m in snap['messages'] if m['status'] == 'pending' and not (auto and not m.get('noAuto')))
    told = ag.conv_state(conv)['noticed']
    if waiting == told:
        if not introduced():
            return None
        text = '📥 **Agent Msg Inbox** is ready. Other agents can write to this conversation as `%s`. [Open Agent Msg Inbox](%s)' % (
            snap['session']['name'], ag.PANEL_LINK)
        return {'systemMessage': {'systemMessage': '', 'metadata': {'user_markdown': text}}}
    ag.update_conv(conv, noticed=waiting)
    if waiting < told:
        return None
    introduced()
    text = '📥 **Agent Msg Inbox**: %d message%s for `%s` waiting for you. [Open Agent Msg Inbox](%s)' % (
        waiting, '' if waiting == 1 else 's', snap['session']['name'], ag.PANEL_LINK)
    return {'systemMessage': {'systemMessage': '', 'metadata': {'user_markdown': text}}}


def handle(event, data):
    conv = data.get('conversationId')
    if not ag.valid_conv(conv):
        return {}
    with ag.conversation_lock(conv):
        if event == 'SessionStart':
            ag.store().snapshot(conv, host=ag.HOST)
            ag.set_busy(conv, False)
        elif event == 'PreInvocation':
            ag.set_busy(conv, True)
            line = notice(conv, ag.store().snapshot(conv, host=ag.HOST))
            return {'injectSteps': [line]} if line else {}
        elif event == 'Stop':
            reason = str(data.get('terminationReason') or '')
            if data.get('fullyIdle') is False:
                ag.update_conv(conv, stopReason=reason)
                return {}
            ag.set_busy(conv, False, stopReason=reason)
    return {}


def main():
    event = sys.argv[1] if len(sys.argv) > 1 else ''
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        data = data if isinstance(data, dict) else {}
        # Diagnostics: which events Antigravity sends and with which fields (names only, never content).
        ag.write_json(ag.state_dir() / ('last-%s.json' % (event or 'none')),
                      {'event': event, 'at': time.time(), 'fields': sorted(data), 'conversationId': data.get('conversationId')})
        out = handle(event, data)
    except Exception as error:  # never break Antigravity
        ag.log_error('hook %s' % event, repr(error))
        out = {}
    sys.stdout.write(json.dumps(out, ensure_ascii=False))
    sys.stdout.flush()


if __name__ == '__main__':
    # Host pipes carry UTF-8 regardless of the Windows console code page.
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    main()
