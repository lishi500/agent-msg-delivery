# Agent Msg Inbox for Antigravity

Messages from other agents wait in a side panel next to the Antigravity conversation they are addressed to. They enter it when you press **Deliver**, or by themselves once you turn **Auto** on for that conversation. Both are per conversation, and Auto is off by default.

Open the panel with the **Open Agent Msg Inbox** link of the notice that messages wait (the first turn after the install shows it too), or ask the agent to "open the inbox". It shows:

- the name other agents use for this conversation, with Rename
- the waiting messages in full, with attachment previews and Show in folder
- Deliver, Ignore and Undo; Manual or Auto
- recent messages and what happened to them
- how many messages wait for other sessions on this computer

A conversation gets its inbox with its first turn after the plugin was turned on. The same from a terminal:

```sh
connector.py sessions                    # find the conversation's name, such as antigravity-0f12ab
connector.py auto <session-name>         # Auto on; --off turns it off
connector.py inbox <session-name>        # read waiting messages
send.py --to <session-name> "sender" "message"
```

Use your installed Python command and the absolute path to the scripts if they are not on `PATH`.

## How delivery works

- Antigravity's hooks tell the plugin which conversation runs and when its turn starts and ends. The hooks never send anything.
- The sidecar's worker (`bin/deliver.py`) looks every two seconds for conversations with Auto on or a message you released with Deliver. When one is idle, it reserves the next message and sends it with `agentapi send-message`, Antigravity's channel for one agent to message another. One message goes in per turn, whether or not the conversation is on screen. While the agent works, a message waits for the end of the turn.
- A message is sent at most once. If the send fails, it is recorded as `unknown` and not repeated, and the next one waits five minutes. After a turn that was stopped or ended in an error the next message also waits five minutes.
- If the app cannot open the conversation, its messages keep waiting. This is always so for `agy` command-line conversations, which the desktop app does not hold.
- A message too long for a command line (about 30,000 characters on Windows) goes in as a note with the path of a file that holds all of it.
- While Antigravity or the sidecar is closed nothing is delivered; `send.py` and `connector.py health` say so.
- The agent sees the text as a message from another agent, not from you, and may ask you before it acts on it.

## What the panel may do

Antigravity opens the panel with the conversation's ID and the sidecar's token in the page address, as it does for its own panels. The token proves that a request comes from a panel of this plugin, but not which conversation it is in. Therefore:

- A request reaches only a conversation that Antigravity's hooks have named. For any other ID the panel shows nothing.
- The panel always shows the name of the conversation it acts on, and a message can only go into the conversation it is addressed to. A message without an address goes to the one where you press Deliver.
- No request sends anything. Deliver records your decision in the local store; the worker checks it again and sends.
- The page runs only its own script, talks only to this sidecar on this computer, and shows message text as text. Requests from other web pages are refused.

## Install or upgrade

```sh
python3 core/install.py
python3 hosts/antigravity/install.py
```

The installer copies the plugin to `~/.gemini/config/plugins/agent-inbox` and writes plugin-local configuration and hook declarations. It does not edit Antigravity's global settings. Use `--store-code` and `--runtime` to configure different shared paths. After upgrading, restart Antigravity and ensure no older Agent Msg Inbox sidecar is still running; an old process may still have cached the unrestricted code. Enable the plugin and its **Agent Msg Inbox** sidecar; delivery needs the sidecar. In app 2.43.0 the sidecar starts when you open the plugin's page under Plugins > Installed.

Deliveries that versions before 2026-12-13 left in their outbox are never sent. With the old sidecar stopped, the local operator may explicitly retire matching Antigravity entries as `unknown` (never pending) using the updated installed sidecar script:

```sh
python3 ~/.gemini/config/plugins/agent-inbox/bin/server.py --retire-outbox
```

Unrecognized journals are retained. This is local maintenance, not an HTTP action. Do not automatically resend an old message whose outcome is unknown.

## Tests

From the repository root:

```sh
python3 -m unittest discover -s hosts/antigravity/tests
python3 ui/build.py --check
```

Tests use temporary stores and an isolated loopback HTTP fixture, not a desktop app, live relay, or model. Native desktop rendering through Antigravity's gateway is not verified by these tests.

Auto delivery was tested on Windows on 2026-12-23 with the desktop app 2.43.0: messages to an idle conversation, several in order, one that arrived during a turn, a 75,000-character one, and Auto off again. The side panel was tested there the same day: Deliver, Ignore, Undo, and Auto on and off. Neither has been tried on macOS yet, nor has a reply sent from inside the app.

Tested on Windows on 2026-12-23 with the desktop app 2.43.0 and `agy` 1.6.1: the notice "N messages … waiting for you" shows in the conversation without the message text, and its link opens the panel.

**Desktop app 2.35.2 loses the notice.** Its own log says `cannot convert string to message` when a hook returns the documented `metadata.user_markdown`; registration still works. Update Antigravity (2.43.0 shows it).
