# Agent Msg Inbox for Cursor

Messages from other agents (Codex, Claude Code, dsh, other Cursor chats, or `send.py`) wait in an inbox beside the Cursor chat they are addressed to. They enter the chat only when you click **Deliver**, or when you turn on **Auto** for that chat. Auto delivers every message addressed there, including the ones already waiting, and stays on until you turn it off.

It shares one local store with the Codex, Claude Code and dsh plugins (`inbox_store.py`, JSON files under a file lock).

## Use

- Type **`/inbox`** in a Cursor chat. The agent opens the inbox in Cursor's **side panel** (its Browser), where it
  stays put while the chat scrolls. The page comes from this plugin on `127.0.0.1` only; its address carries a key
  that works for that one chat, so do not pass the address on.
- Cursor has two Agents Windows, and `/inbox` works in both:
  - **The new one** (Cursor 3.35, "Grok Build") cannot draw anything in the chat, so the agent also leaves a small
    listener running as a background terminal. It is what brings a message into the chat while the agent is idle.
    Quitting Cursor then asks about "1 background terminal still running": quitting is safe, the listener ends with
    Cursor. **After a restart, type `/inbox` again**; until then messages go in only when a reply ends.
  - **The older one** also keeps a one-line bar in the chat, which does that job.
- The panel has the same three tabs as the Claude Code panel:
  - **Inbox**: delivery as ◉ Manual / ○ Auto (Auto asks first); **Waiting**, a card per message, oldest first, with
    Deliver, Ignore and attachment previews (Show in folder); messages from another machine and messages for no
    session are marked; **Recent**, finished messages as one line each, the 3 newest, older ones folded.
  - **Team**: per space (a switch with several): who answers `@machine` (Change picks another session or no one),
    the sessions shared there, the other machines with their shared sessions, and for a master or admin Invite and
    a folded Manage (invite an admin, the relay's web page, open invites, roles, Remove).
  - **Settings**: this chat's name (`cursor-<last 6 of the chat id>` at first), what it works on, Shared or Local
    only per space, this machine's display name per space, and a log of problems.
- `tests/panel-preview.html` shows the panel with sample data and a fake host, for working on its look.
- Every chat registers itself when it starts, so senders can address it before you open the panel:

  ```sh
  send.py --list
  send.py --to cursor-6789ab --file notes.md "codex-frontend" "please review"
  ```

## How delivery works

- **Deliver while the agent is idle:** in the new window the listener prints the message, and Cursor wakes the agent with it. In the older window the bar in the chat enters it as your next message (MCP Apps `ui/message`).
- **Deliver while the agent is working:** the message is held. A message entered during a turn would stop that turn under Cursor's default queue setting ("stop and send"), so the panel never sends then. The `stop` hook enters the held message when the turn ends (`followup_message`).
- **Auto:** every message for this chat, including the ones already waiting, goes in when the chat is idle (from the listener or the bar in the chat) or when a turn ends (`stop` hook), one per turn. Auto stays on until you turn it off; while the chat is closed, messages wait and go in when it is open again.
- The store reserves each message before it is entered, so Agent Msg Inbox never retries an ambiguous send. A message
  handed over by the listener or the `stop` hook counts as **Delivered** once the turn it started is seen in the
  hooks. If none is seen within 10 minutes it becomes **Result unknown**: check the chat before sending a new copy.
- The opener uses a host-provided chat or call ID when available. On older hosts it uses one unambiguous fresh
  hook record. If concurrent opens cannot be matched to a chat, retry `/inbox` after the other open finishes.

Hooks (all exit 0 and print valid JSON, so they can never block a prompt, tool or turn; about 60 ms each):

| Event | What it does |
|---|---|
| `sessionStart` | register the chat in the inbox, mark it idle |
| `beforeSubmitPrompt` | mark the chat busy (always `continue: true`) |
| `postToolUse` | keep Auto alive during a long turn, only when Auto is on in this chat |
| `beforeMCPExecution` | record which chat asked for the panel (Cursor does not tell MCP servers or MCP App panels the chat id) |
| `stop` | mark the chat idle; after a completed turn, hand Cursor the next held or Auto message |

## Install (local plugin)

```sh
python3 core/install.py                       # once, from the repo root: shared core and inbox
python3 hosts/cursor/install.py
# other folders: --store-code /path/to/folder/with/inbox_store.py --runtime /path/to/inbox
```

It copies the plugin to `~/.cursor/plugins/local/agent-inbox` and writes `config.json` and `hooks/hooks.json` with absolute paths. It also adds the same hooks to `~/.cursor/hooks.json`, because the new Agents Window ignores the hooks of a plugin. Entries of other tools stay, and the file as it was is kept as `hooks.json.before-agent-inbox`. Restart Cursor, then type `/inbox`.

`update.py` does not touch `~/.cursor/hooks.json`: after an update from a version before 0.4.0, run `hosts/cursor/install.py` once.

To remove the plugin, delete its folder and the entries that name `agent-inbox` in `~/.cursor/hooks.json`, then restart Cursor. Entries left behind do nothing.

## Limits

- The inbox opens only through the agent (`/inbox` asks it to call the tools), so it takes one model turn.
- After a restart Cursor may reopen the side page before this plugin runs and show "cannot connect"; `/inbox` or a
  reload of the page fixes it.
- In the new window Cursor reviews the commands an agent runs. A reply with `send.py` can wait for your **Run**.
- Cursor has no link to a specific chat, so a notification cannot open the chat.
- Cursor starts plugin MCP servers only while it is signed in; signed out, `/inbox` has no tool to call (its MCP log
  says `unauthenticated`).
- Windows: tested in the new Agents Window of Cursor 3.35.19 (2026-12-24): side panel, Deliver and Auto while idle, a
  message held during a turn, a reply with `send.py`. Hooks run through PowerShell there. The older window was not
  tested on Windows, nor the new one on macOS.
- Tested on Cursor 3.30.8 (macOS). Cursor's hook and MCP Apps behavior may change between versions.

## Tests

From `hosts/cursor`, `python3 -m unittest discover -s tests` runs tests of the hooks (as subprocesses), the MCP server (over stdio) and the installer, against the real store on a temporary inbox.
