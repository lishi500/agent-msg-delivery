# Agent Msg Inbox for Codex Desktop

Agent Msg Inbox brings messages from other coding agents into a Codex conversation. Messages wait for **Deliver** unless you explicitly enable **Auto** for that thread. The app-wide overview never delivers anything.

## Open the inbox

| What you want | How to open it |
|---|---|
| **Check all sessions quickly** | In the desktop app's left sidebar, find **Agent Msg Inbox** under Explore / `…`, then pin it if your build offers pinning. After that, the pinned entry opens the fullscreen overview in one click. |
| **Open the overview by link** | On a desktop build supporting [global app deep links](https://github.com/openai/mcp-extensions/blob/main/docs/spec.md#deep-links), use `codex://plugins/agent-inbox@agent-msg-delivery/app/inbox_home`. On macOS you can run `open 'codex://plugins/agent-inbox@agent-msg-delivery/app/inbox_home'` or save the link as a shortcut. |
| **Read or deliver in the current conversation** | In the conversation's content tabs choose **New tab → More tools… → Agent Msg Inbox**. Menu wording and placement depend on the host build. From the overview, **Open conversation** navigates to the receiving Codex conversation, not directly to its inbox tab. |

OpenAI now documents [conversation panels and sidebar apps](https://developers.openai.com/plugins/build/extensions) for the current ChatGPT Desktop app, which includes Codex. The plugin already declared both entrypoints before 0.6.0. The public protocol lets a plugin declare a thread tab, but exposes no API to pin a tab in every conversation, register a permanent right-side button, or deep-link to a thread's plugin panel. The one-click shortcut above is for the **global overview**, not a shortcut to deliver in the active chat. Older builds may not support deep links; use the local menu instead.

## Install or update

From the repository root:

```sh
python3 core/install.py
python3 hosts/codex/install.py --register
```

Without `--register`, the installer stages the local marketplace under `~/.agent-msg-delivery/codex-marketplace` and prints the Codex CLI commands. Reopen Codex Desktop after installation. The marketplace and plugin IDs remain `agent-inbox@agent-msg-delivery` so sidebar links do not need a new ID. If you still have the earlier `desktop-inbox-probe@desktop-widget-poc` installed, it is a separate plugin and may show a second Agent Msg Inbox entry. Disable it from Plugins after checking the new entry and its inbox path.

**Windows** (tested 2026-12-23 with codex-cli 0.177.1): install, update and repeat runs work. Codex keeps an inbox process running in the plugin folder for each open conversation, and Windows does not let that folder be replaced meanwhile. Quit Codex completely before updating; if it is still open, `update.py` says so and changes nothing.

## Inside the thread panel

- **Inbox** — Waiting items first; Recent has compact rows with a full-text view. Incoming cross-machine messages identify their space when available. Attachment preview, Deliver, Ignore and Undo stay thread-scoped. Unaddressed and restored messages still need a manual click.
- **Team** — See one relay space at a time, its front desk, shared sessions, other machines and their last-seen status. Open Codex conversations with local waiting messages from this tab. Front desk changes are confirmed: this panel can select this conversation, no one, or the machine default; changing the holder to a different conversation is not supported here. Relay admin management remains available through Agent Msg Delivery's CLI or other hosts, not in this panel.
- **Settings** — Set the thread's name and summary, share it per space and edit the machine's display name. Clear the panel's problem history without changing inbox data.

Send to a thread from anywhere with `python3 ~/.agent-msg-delivery/core/send.py --to codex-ab12cd "sender" "message"`. On macOS, `terminal-notifier` can open the addressed thread from a new-message notification. It does not open the thread's panel.

## Optional diagnostics

The plugin does not write diagnostic event files by default. For a short troubleshooting capture, set `AGENT_MSG_DELIVERY_CODEX_DIAGNOSTICS` to `1` in the Codex MCP server's environment, then restart the plugin process. The staged plugin's `.mcp.json` uses `mcpServers.inbox_probe.env`; leave the setting absent or unset it and restart when done.

Opted-in processes share one `<inbox runtime>/codex-events-v1.jsonl`, capped at **256 KiB**. At capacity, new records are dropped; to begin a fresh capture, archive that file after stopping the opted-in processes. Records contain a timestamp, a fixed event label, and selected fixed values such as tool, surface, or outcome. They do not contain request or response bodies, user-provided names, session/message IDs, paths, tokens, or raw errors. Existing `events-<pid>.jsonl` are neither read, modified, nor deleted; older logs may contain private data, so review them before sharing.

## Delivery and compatibility

The thread panel uses MCP Apps `ui/message`. The shared store reserves a message before sending and never retries after an uncertain submission. The panel needs the thread identity provided by Codex; it never guesses the target. Auto preference is separate from the delivery consumer. The visible, bound thread panel refreshes the consumer heartbeat only if the host declares text `ui/message` support during initialization; it expires after 90 seconds without a refresh. With Auto enabled but no heartbeat, waiting messages stay queued and the overview says the panel is not ready. Open that conversation’s Agent Msg Inbox to resume; the global overview never starts Auto. A stale or replaced reservation cannot be submitted when the panel returns. While the consumer is unavailable, a host that accepts elicitation may offer a notification; Agent Msg Inbox cannot promise a Windows desktop notification or a host submission while the panel is closed.

The previous panel was manually tested on macOS for thread routing, manual/Auto delivery, thread links and attachment previews. A real Codex CLI 0.171.0 installed and upgraded 0.5.0 to 0.6.0 in a temporary profile. The current automated tests cover backend requests, panel state and installation boundaries; updated desktop rendering, pinning and direct links still need a live desktop smoke test.

```sh
python3 -m unittest discover -s hosts/codex/tests
node --test hosts/codex/tests/*.test.mjs
```
