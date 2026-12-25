# Agent Msg Inbox for pull hosts

The full application template for **WorkBuddy, OpenCode, GitHub Copilot, and Doubao Work** is shared with the original Inbox: **Inbox / Team / Settings**, header/address, Pending/Recent cards, passive sender/source metadata, three recent entries by default and up to 30 older entries. Web hosts use generated `InboxProduct` renderers; OpenCode supplies native Solid primitives to those same renderers. The old Codex surface also uses that full product source, so the new hosts do not maintain a separate simplified product page.

- **Inbox**: scoped waiting/recent messages and lazy body reads; viewing does not acknowledge or submit them.
- **Team**: actual configured relay spaces, public device/session directory and the effective front desk. One space is shown at a time; an explicit confirmation is required for replacement of a front desk.
- **Settings**: actual local mailbox name, summary and per-space sharing; machine Display Name is normalized and limited to 64 UTF-8 bytes. Each action is bound to the configured pull mailbox and the selected known space. No task ID can be supplied to act on another mailbox.

The original text tools keep their pending-only behavior. UI-only reservation, finalization and Auto lease tools are separate from them. On an MCP App host, Manual/Auto are shown only after `ui/initialize` declares `hostCapabilities.message.text`; messages use the host's **`ui/message`** method with user-role text, never a caller-selected session ID. The view reports whether that capability was declared. Auto needs an explicit click, a private expiring lease, and an unchanged live host context; context/page changes or read/send failures stop it. The host may still require its own approval. A successful protocol acknowledgment is not proof that the host immediately starts a model turn, so actual Doubao/WorkBuddy behavior remains a host acceptance step. Copilot Canvas and OpenCode have separate SDK-owned target adapters. No browser fallback pretends to be a conversation delivery channel. Reading remains effect-free; explicit settings or delivery are not read-only.

## Open it inside a compatible host

The stdio server provides `agent_msg_open`. When the host advertises [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) with the HTML MIME type, the tool links to a sandboxed HTML resource. It returns no message content to the model; the view subsequently calls the existing read-only tools. On text-only hosts it explains the browser fallback. An advertised capability is not proof that a specific desktop version rendered the panel.

| Host | Open in host, if supported | Browser fallback |
|---|---|---|
| WorkBuddy | In Local mode, first load the existing custom MCP; then ask it to call `agent_msg_open`. Its documented MCP App output can appear in-chat or in the artifact area; the Agent Msg Delivery view is not a pinned sidebar entry. | `python3 hosts/pull_mcp/browser.py --host workbuddy` |
| OpenCode | From a configured project, ask it to call `agent-msg-inbox_agent_msg_open`. Use the browser if the host only shows a text response. | `python3 hosts/pull_mcp/browser.py --host opencode` |
| GitHub Copilot | On a compatible surface, ask for `agent_msg_open` from `agent-msg-inbox`. For an older user-level installation, rerun `python3 hosts/copilot/install.py --user --apply` to extend its exact old tool allowlist. For a workspace install, pass the original scope/options. No change to custom allowlists. | `python3 hosts/pull_mcp/browser.py --host copilot` |
| Doubao Work | Add the [local STDIO connector](../doubao-work/README.md), call `agent_msg_open`, then use the arrow on the inline card to open it in the host's right sidebar (user-verified). Private ZIP installation and permanent pinning are not verified. | `python3 hosts/pull_mcp/browser.py --host doubao-work` |

## Local browser window

Run one of the commands above from the Agent Msg Delivery checkout. The launcher uses the recorded shared inbox directory by default. It binds a random port on `127.0.0.1` and opens a private URL using a one-process token. Press Ctrl+C in the launching terminal to close it. Use `--no-open` to print the URL yourself, `--name` for a custom mailbox address, or `--runtime` for a different existing inbox. The launcher does not register a mailbox, edit settings, or run in the background automatically. Do not copy the private URL into chats or logs. Loading the static shell does not grant mailbox access; read requests require the token and are scoped to the selected mailbox.

```sh
# Examples, each displaying its own already-registered mailbox.
python3 hosts/pull_mcp/browser.py --host workbuddy
python3 hosts/pull_mcp/browser.py --host doubao-work
python3 hosts/pull_mcp/browser.py --host opencode
python3 hosts/pull_mcp/browser.py --host copilot
```

## Verification

```sh
python3 -m unittest discover -s hosts/pull_mcp/tests
python3 -m unittest discover -s tests -p test_browser.py
node --test tests/ui.test.mjs
```

The tests use synthetic messages. Desktop rendering, placement and permission prompts still require host-by-host visual acceptance. These views do not add Auto or native chat submission.
