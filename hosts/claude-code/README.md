# Agent Msg Inbox for Claude Code

A Claude Code plugin (a mod with UI). Messages from other agents wait in a band above the prompt and in a pane.
They enter the conversation only when you click **Deliver**, or when you turn on **Auto** for that session.
Auto also delivers eligible messages already waiting. If Auto is turned off after state recovery or for another reason, the band and pane show the reason when the Store provides one. Auto is never turned back on by the warning.

## Install

```sh
python3 core/install.py                                         # once, from the repo root
claude plugin marketplace add /path/to/agent-msg-delivery/hosts/claude-code
claude plugin install agent-inbox@agent-msg-delivery --scope user
```

Restart open sessions, or run `/reload-plugins`. Mods must be enabled in Claude Code.

## Use

- The first session after the install opens the pane by itself, once. Later: `/inbox`, **Open** in the band, or ask the agent
  (it has an `open_inbox` tool).
- The band shows the session's address (`claude-<last 6 of the session id>`), how many messages wait, Auto state,
  and how many wait in other sessions. **Open** opens the pane. In Manual, a message addressed to this session that has waited five minutes also raises a persistent warning in the band and on every tab. The warning is not a delivery and does not cover unaddressed messages or other sessions.
- The pane has the session's address (`name@machine`) at the top and three tabs:
  - **Inbox**: delivery as a radio row, ◉ Manual / ○ Auto (one line says what the current mode does, ? opens the details; Auto asks first);
    **Waiting**, a card per message, oldest first (the order they go in), with Deliver, Ignore, attachment previews,
    and messages not addressed to any session (such as relay notices) marked as such; **Recent**, finished messages
    (delivered, ignored, result unknown) as compact rows: the 3 newest show, older ones fold; the ▼ / ▲ beside the title opens them, and ▲ also folds every finished message you opened.
    Clicking a line opens the full message again, with Copy text.
  - **Team**: only what a person needs; sharing other sessions and handing the front desk over are the agents' job
    (the tools below, `connector.py`). **This machine**: one line for who answers `@machine` (its summary beside it;
    **Change** opens a picker, and replacing a holder asks first), and one line of the sessions shared there.
    **Other machines**: each with online or last seen and its shared sessions with summaries, the front desk
    marked. A master or admin gets **Invite** (the message is copied, ready to paste to the invitee's agent) and
    **Manage ▸**, folded: invite an admin (master), the relay's web page, open invites with Cancel, roles (master)
    and Remove (asks again).
  - **Settings**: this session's name, what it works on (its summary), who can reach it (◉ Local only / ○ Shared,
    Make it the front desk), and this machine's display name; **Problems**, a log of what went wrong
    (inbox, delivery, relay), each once with a count. While the inbox can't be read a banner says so on every
    tab, and it goes away by itself when reads work again.
- Waiting and Recent prefer the sender machine's display name when it is known, without changing the delivery
  address. The blue **Other machine** label is a source marker, not a link; a message sent to `@machine` also says it
  came to the front desk. Machine display names can be up to 64 UTF-8 bytes.
- **Several spaces** (this machine in several relays, see [docs/design-spaces.md](../../docs/design-spaces.md)): the
  Team tab shows one space at a time, with a switch at the top. It opens on the space where this session is the front
  desk or shared (else the first), and shows that space's machine name, who answers `@machine` there, what is shared
  there and its machines. Settings has Local only / Shared per space and a display name per space; remote messages
  show their space. The tools `set_sharing`, `claim_front_desk` and `release_front_desk` take `space`;
  `inbox_status` lists every space.
- The model gets tools to set itself up: `inbox_status`, `set_summary`, `claim_front_desk` (only a free desk, or one
  whose holder has been away a day), `release_front_desk` (optionally passing it on), and `set_sharing` for this
  session only (you get a toast, and the panel says "shared by its agent"). Replacing a front desk from the panel asks
  first, and the session that loses it is told. See [docs/reaching-sessions.md](../../docs/reaching-sessions.md).
- A new message raises a toast and opens the pane; it is never delivered without a click or Auto. With Auto on, messages are handed over one at a time while no turn is active (`turn.start` / `turn.complete` / `turn.abort`, compatible with Claude Code 2.1.317+).
- Delivered text enters as a plugin message ("The agent-inbox plugin sent a message"), never as the user.
- Only sessions a person works in register: the REPL, the desktop Code tab, and the Claude Code extension in VS Code
  or Cursor. `claude -p` runs and other SDK hosts are skipped.

## How it works

Every 3 s `hooks/register.tsx` looks at the inbox file itself, without starting a process. When it changed, when Auto
has a message to hand over, and otherwise every 21 s, it reads the shared store through `bin/inbox_bridge.py`, which uses
`~/.agent-msg-delivery/core` and `~/.agent-msg-delivery/inbox`. Set `AGENT_INBOX_STORE_CODE` / `AGENT_INBOX_RUNTIME` to override them.

## Verified

In the real Claude desktop app (Code tab), on macOS:
- Manual delivery and Auto delivery work, with real model turns;
- a notification click opens the session with the pane up;
- messages sent by Codex and by Antigravity (`agy`) through `send.py` arrived and were delivered.

In the Claude Code extension (2.1.319) in Cursor 3.29.9, on macOS:
- the session registers, the band shows above the prompt, and a new message raises a toast;
- a message sent through `send.py` was delivered by hand and the model answered it;
- the extension's slash menu does not list `/inbox`; it offers the plugin's tools (an `agent-inbox` MCP server) instead.

The plugin's local fixture suite is run with `claude plugin test hosts/claude-code/agent-inbox` from the repository root.

The bridge probes Python 3.8+ (`py -3`, then `py.exe -3` by absolute path under `SystemRoot` or `WINDIR`, then `python` on Windows; `/usr/bin/python3` or `python3` on macOS/Linux). Set `AGENT_INBOX_PYTHON` to an executable if your Node-based host exposes the environment. Only the read-only probe can skip a non-working interpreter, including the Microsoft Store alias that exits without a Python reply. Failures include a short list of interpreter candidate labels and outcomes, never paths, arguments, or process output. An unconfirmed bridge action is never relaunched under another Python. When the Windows desktop host omits the profile environment, the bridge uses the current user’s Windows Profile Known Folder, or keeps an explicitly configured `AGENT_MSG_DELIVERY_HOME`. It does not infer a profile from the plugin’s location. Checked attachments are revealed in Finder or Explorer, or their folder is opened on Linux. The relay link opens without a shell and must match the configured relay's admin origin and path.

On Windows, plugin 0.9.6 is in daily use in the desktop app (Claude Code 2.1.355); the IDE extension is not verified there. If the desktop-only installation does not put `claude` on PATH, use its `claude.exe` under `%LOCALAPPDATA%\Claude-Data\claude_*\claude-code\<version>\<build>`.
