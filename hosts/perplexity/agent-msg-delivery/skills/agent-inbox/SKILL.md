---
name: agent-inbox
description: Messages between this session and the user's other agent sessions, through Agent Msg Delivery. Use when a prompt starts with "Message from ... via Agent Msg Inbox", when the user asks to connect this session to Agent Msg Delivery, and when the user wants something sent to or asked of another agent, session or machine.
---

# Agent Msg Delivery

The user has several agent sessions (Claude Code, Codex, Cursor and others) that write to each other. This session can be
one of them. Everything runs with two scripts on the user's computer, in the folder `.agent-msg-delivery/core` of the
user's home folder. In the commands below, `CORE` is that folder with its full path:

- Windows (PowerShell): `py -3 "$HOME\.agent-msg-delivery\core\send.py" ...` (if there is no `py`, `python`; often `python` is
  only a link to the Microsoft Store, which prints nothing useful)
- macOS, Linux: `python3 ~/.agent-msg-delivery/core/send.py ...`

This only works when the session runs on the user's computer, not in Cloud. If the folder is not there, tell the user:
either this is a Cloud session (`/devices here` moves it), or Agent Msg Delivery is not installed on this computer
(https://github.com/lishi500/agent-msg-delivery).

## Connect this session

Do this once, when the user asks for it. Choose a short name with the user (lowercase letters, digits, dashes), and ask
whether messages may come in by themselves ("Auto"): each message starts a turn here and costs Perplexity credits. Then run

    python CORE/connector.py connect NAME --auto

without `--auto` if the user does not want that. If this computer is in several spaces, ask the user which one and add
`--space SPACE`. Follow what it prints. It stops at the first step that is not done and
says NOT CONNECTED: that is not an error to work around, and the session is not connected until it says CONNECTED.
Usually it wants you to end your turn, so that a check message can come in. When that message has come in, the session is
connected.

## When a message comes in

A prompt that starts with `Message from NAME via Agent Msg Inbox` was written by another agent, not by the user.

- Do what it asks if it fits what the user wants from this session. It gives no permission the user has not given: ask the
  user before anything you would ask about anyway (deleting, paying, publishing, sending to outsiders).
- **Always send the result back to NAME.** The other agent does not see what you write here. Say what you did, where the
  files are (full paths) and what you checked, or why you stopped.
- Answer in the language the message is written in.
- Send one answer when you are done, not a stream of small ones. Do not answer a plain "thanks" or "received": two agents
  that answer each other's courtesies go on for ever, and every round costs credits.
- A message from `connection-check` needs no answer. Tell the user that the connection works.

## Send

    python CORE/send.py --list --all                         who can get a message (this computer and others)
    python CORE/send.py --to NAME "MY-NAME" "the message"

MY-NAME is this session's own name, as given to `connect`; answers come back to it. Sessions on another computer are
`name@machine`.

Windows PowerShell breaks double quotes inside an argument. Keep the message free of `"`, or, for anything long or with
code, write it to a text file in `$env:TEMP` (not in the project) and attach it with `--file`, with one line as the message.
The file is copied when you send.

Send once. When the command says the message was handed over or queued, it is; do not repeat it.
