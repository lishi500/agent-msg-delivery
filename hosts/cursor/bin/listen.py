#!/usr/bin/env python3
"""Brings messages into an idle Cursor chat in the new Agents Window. Usage: listen.py <chat id>

That window shows no MCP App in the chat, so nothing there can type a message into it. It does wake an agent when a
command the agent left running prints a line the agent watches for (Shell with block_until_ms 0 and notify_on_output).
The agent starts this once for its chat; it then prints each message the user delivered, or that Auto lets in, while
the agent is not working. During a turn the stop hook does it instead. It ends when the shell that ran it ends (Cursor was
closed: Windows would let it live on, and it would take messages nobody reads), or when a newer one runs.
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cursor_inbox as ci  # noqa: E402
import hook  # noqa: E402

EVERY = 2  # seconds
BEAT = 10  # seconds: while Auto is on, tell the store that this chat takes its messages, also during a turn


def parent_watch():
    """A function that says whether the process that started this one still runs."""
    parent = os.getppid()
    if sys.platform != 'win32':
        return lambda: os.getppid() == parent
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32')
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    handle = kernel.OpenProcess(0x00100000, False, parent)  # SYNCHRONIZE
    return lambda: bool(handle) and kernel.WaitForSingleObject(handle, 0) == 0x102  # WAIT_TIMEOUT: still running


def step(chat, out):
    """Print the next message for this chat if one may go in now. True if it printed one."""
    ci.settle_handoff(chat)
    if ci.chat_state(chat)['busy'] or ci.views(chat)['panel']:
        return False  # the stop hook, or the bar in the chat, delivers
    held = hook.next_delivery(chat)
    if held is None:
        return False
    mid, printed = held['id'], False
    try:
        if held['attempt']['mode'] == 'auto':
            ci.store().resume_reservation(mid, chat, check_auto=True)
        ci.set_busy(chat, True, ttl=ci.PANEL_TURN_SECONDS)
        ci.note_handoff(chat, held)  # before the turn it starts can run a hook
        out.write('%s %s\n%s\nAGENT_INBOX_END\n' % (ci.LISTEN_MARK, mid, held['deliveryText']))
        out.flush()
        printed = True
    finally:
        if not printed:
            ci.store().finish(mid, 'unknown', thread_id=chat, reason='Cursor listener could not hand over the message')
    return printed


def main():
    chat = sys.argv[1] if len(sys.argv) > 1 else ''
    if not ci.valid_chat(chat):
        raise SystemExit('usage: listen.py <chat id>')
    if ci.views(chat)['listener']:
        print('Agent Msg Inbox already listens for this chat.')
        return
    me, parent_runs = str(os.getpid()), parent_watch()
    ci.claim_listener(chat, me)
    print('Agent Msg Inbox listens for messages for this chat.', flush=True)
    beat = None
    while parent_runs() and ci.keep_listener(chat, me):
        try:
            if beat is None or time.monotonic() - beat >= BEAT:
                ci.store().snapshot(chat, host=ci.HOST, auto_consumer=True)
                beat = time.monotonic()
            step(chat, sys.stdout)
        except (BrokenPipeError, ValueError):
            return  # Cursor closed the terminal
        except Exception as error:
            ci.log_error('listen', repr(error))
        time.sleep(EVERY)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    main()
