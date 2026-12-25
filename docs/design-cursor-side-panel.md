# Design: the Cursor inbox beside the chat

Status: built 2026-11-24 (Cursor plugin 0.3.0), later turned off because its key was not bound to one chat, and
back since 2026-12-24 (0.4.0) with a key per chat. What 0.4.0 changed is at the end.

## The problem

In Cursor the inbox is an MCP App panel inside the chat: `/inbox` asks the agent to call `inbox_panel`, and the
panel is drawn under that tool call. Every new message in the chat pushes it up, out of sight. A panel cannot pin
itself: MCP Apps let it ask for another display mode (`ui/request-display-mode`), but Cursor 3.30's code answers
every such request with `inline`, in both the IDE and the Agents window, and offers no other mode.

Cursor does have a place that stays put: the **Browser** in its right sidebar. Its agent can open a page there
(`browser_navigate` of the built-in `cursor-ide-browser` server, `position: "side"`).

## What was checked (2026-11-24, Cursor 3.30.14)

- `availableDisplayModes: ["inline"]` and `ui/request-display-mode` → always `inline` (both workbench bundles).
- `browser_navigate` takes `position: "side"`; `open_resource` opens http(s) URLs through the default opener.
- An inline panel scrolled out of view keeps running: its chat's `lastSeen` still moves every 3 s.
- A turn the panel starts with `ui/message` runs without the plugin's hooks (no `beforeSubmitPrompt`, no `stop`);
  hence the 120 s busy expiry already shipped (6b37412).

## The idea

The inbox lives **beside the chat**, in Cursor's side Browser. In the chat stays only a one-line bar.

    /inbox  →  the agent calls inbox_panel       →  in the chat: one line, "Agent Msg Inbox · 2 waiting   Open beside"
            →  the agent calls browser_navigate  →  the whole inbox, beside the chat, at
               http://127.0.0.1:<port>/inbox?chat=<id>#<token>

- **The bar in the chat** is small on purpose: the count of waiting messages, the delivery mode, and **Open beside**
  (asks the host to open the side page; if Cursor sends the link to the system browser instead, the bar says to
  run `/inbox` again). It still scrolls away with the chat, but it is one line, not a panel. It also has to stay:
  it is the only thing that can type a message into the chat (`ui/message`).
- **Nothing can stay above Cursor's input box.** Claude Code lets a plugin add a row there; Cursor's plugins can
  add commands, hooks, MCP servers, rules and skills, but no UI in the chat window. A count that never scrolls
  away would need a VS Code extension with a status bar item, which only the IDE window shows (the Agents window
  has no status bar). Left for later.

- **One page, two transports.** `panel.html` already talks to the server through one function (`callTool`). In the
  chat it uses MCP Apps `tools/call` over postMessage; opened as a page it uses `POST /rpc` to the same server and
  the same tool code. The tabs, the cards, Team and Settings are the same file.
- **Deliver from the side.** A page outside the chat cannot type into it (no `ui/message`). So Deliver there means
  *approve for this chat* (`store.approve`, already used while the agent works), and the message goes in:
  1. within 3 s, from the chat's own panel, which keeps running out of view and already delivers approved
     messages (`runQueue`) when the agent is idle;
  2. otherwise when the agent's current reply ends (the `stop` hook, as today);
  3. otherwise it waits, and the side page says so: "Goes in when this chat's panel is open or its next reply ends".
  Auto needs nothing new: it already runs in the chat's panel and the `stop` hook.
- **Which chat.** The URL names the chat that ran `/inbox`. A small picker at the top lists this Mac's Cursor chats
  (sessions with host `cursor`, most recent first) to follow another one without a new `/inbox`.

## The local server

The Cursor plugin's MCP server (`bin/server.py`, running while Cursor runs) also listens on HTTP:

- **127.0.0.1 only**, a free port picked at start; one per server process (Cursor may run several; each URL
  comes from the process that answered `/inbox`).
- **A token per process** (32 random bytes), carried in the URL fragment and sent by the page as a header on every
  call; a request without it is refused. The fragment never reaches logs or the `Referer`.
- **DNS rebinding and other sites:** the `Host` header must be `127.0.0.1:<port>`; no CORS headers, so another
  site's page cannot read replies; `POST /rpc` only accepts `Content-Type: application/json` with the token header,
  which a cross-site form cannot send.
- **Fewer tools than the chat panel:** list, team, attachment preview, reveal, ignore/undo, approve, rename,
  summary, sharing, front desk, invite/manage, Auto on/off. Not `inbox_reserve`/`inbox_finish`: those exist for
  `ui/message`, which only the chat's panel has.
- Standard library only (`http.server.ThreadingHTTPServer`), like the rest of the core.

## What changes

| Part | Change |
|---|---|
| `bin/server.py` | an HTTP thread: `GET /inbox` (the page), `POST /rpc` (the tool calls above); `inbox_panel` returns the side URL too |
| `bin/team.py` / `cursor_inbox.py` | nothing new; the HTTP side calls the same `call_tool` |
| `panel.html` | pick the transport (inside an MCP App host or a plain page); in the chat, the one-line bar that delivers; in a page, the full inbox where Deliver approves, with a chat picker |
| `commands/inbox.md` | after `inbox_panel`, open the returned URL with `browser_navigate` and `position: "side"` |
| tests | the HTTP server: token, Host check, refused tools, approve and the hand-over to the chat's panel |

## Decisions (2026-11-24)

1. The inbox goes beside the chat; `/inbox` opens the side page and leaves a one-line bar in the chat.
2. The HTTP server lives in the Cursor plugin (runs only while Cursor runs). The connector stays as it is.
3. The side page has a chat picker, starting on the chat that ran `/inbox`.

## Not in scope

- Codex and Antigravity: their panels are separate; the connector option (question 2) would make this reusable.
- Anything reachable from another machine: the page is for this Mac only.

## 0.4.0 (2026-12-24, Cursor 3.35.19)

- **Key per chat.** The key in the URL fragment is an HMAC of the chat id under a secret in the runtime folder. The
  page can act for that chat only, and there is no chat picker. Port and secret are kept
  in `cursor/side.json`, so an open page keeps working when another process of the plugin takes over.
- **The new Agents Window** runs chats in a daemon of its own. Found there:
  - It loads hooks from `~/.cursor/hooks.json`, not from plugins, so the installer writes them there too. The
    plugin's own copy does nothing when that file has them, so no event is handled twice.
  - It draws no MCP Apps, so there is no bar and nothing that can send `ui/message`.
  - A background terminal started with `notify_on_output` wakes the idle agent when a line matches. `bin/listen.py`
    uses this: one per chat, it prints the next approved or Auto message while the chat is idle.
  - Windows leaves that process running when Cursor quits, so it watches the shell that started it and ends with it.
- **Delivered or not.** Neither the listener nor the `stop` hook learns whether Cursor took the message. The message
  stays "submitting" until a hook of the turn it started is seen, and becomes "unknown" after 10 minutes without one.
