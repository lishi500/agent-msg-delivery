# dsh-agent-inbox

Agent Msg Inbox for DeepSeek Harness (web profile and web-based desktop builds). Messages from other agents (Codex, Claude Code, other dsh sessions, or `send.py`) wait in a side panel. They enter a session only when you click **Deliver**, or when you turn on **Auto** for that session. Auto delivers every message addressed there, including the ones already waiting, and stays on until you turn it off.

It shares one local store with the Codex and Claude Code plugins (`inbox_store.py`, JSON files under a file lock). A message sent to a dsh session's name shows up here, and a dsh session can be addressed from anywhere `send.py` runs.

## What you get

- **Band above the composer** while messages wait: `📥 Agent Msg Inbox · <session> · N waiting · Open inbox`.
- **Right sidebar tab "Agent Msg Inbox"** for the session on screen. Open it at any time from the right sidebar's Start page (or its **+** button), next to Workspace files and New terminal, or from **Open inbox** on the band. Version **0.2.0** follows Claude Code's simplified three-tab panel:
  - **Inbox:** Manual/Auto with confirmation; Waiting in arrival order, including messages not addressed to a session; Recent defaults to three folded lines, with up to 30 older entries, one-click folding and Copy text. Deliver, Ignore, Undo and checked attachment previews remain available. Remote messages show their machine and space; front-desk messages explain the destination.
  - **Team:** one space at a time (defaults to where this session is most reachable); who answers `@machine`, sessions shared here, other machines and their reachable sessions. Change the front desk with confirmation, including explicit **No one** and **Use machine default**. A folded local waiting list identifies other sessions with pending messages.
  - **Manage** stays folded and is available to admins/masters: invite, cancel invites and remove lower-role machines with confirmation; masters can change roles and invite admins. Every action targets the shown space and the relay enforces authorization. The relay web link is fetched on demand and is allowed only over HTTPS or localhost HTTP.
  - **Settings:** rename this session, set its one-line summary, sharing per space, machine display names, bounded/deduplicated Problems and About. Local saves with pending remote publication are reported separately from failures.
  - English/Chinese copy follows DSH's locale service; controls use host theme tokens, keyboard focus states and labeled fields. Styles, polling and subscriptions are owned by the plugin/component lifecycle.
  - Session switches reset drafts, confirmations and previews. Old responses cannot update a different session; Team refreshes cannot block inbox polling or overwrite a newer mutation.
- **Delivery** happens on the host side: `agent.followup(createUserMessage(...))`, then `sessions.flush`. It queues a new turn and never interrupts a running one.
  - The store reserves each message first, so it enters a session at most once.
  - A failure after reservation is recorded as `unknown` and is not retried. Choosing Manual immediately fences pending Auto handoffs; it cannot recall a turn already submitted to the SDK. Auto checks the persisted session epoch immediately before calling the SDK.
  - If the session cannot be resolved, the message stays waiting.
- The delivered text is built by the store, the same text Codex and Claude get: `Message from <sender> via Agent Msg Inbox (message id …)`, the body, then each attachment's path, size and SHA-256.
- **The panel opens by itself once**, the first time a session is on screen after the install, in the web page and the desktop app.

### In the TUI and anywhere without the panel

- **`/inbox` command** (every profile that has the command registry):
  - `/inbox` lists this session's messages, waiting ones first, numbered;
  - `/inbox show 1` (read-only), `/inbox deliver <id>`, `/inbox ignore <id>`, `/inbox undo <id>` (use the displayed message ID or a unique prefix of at least six characters; row numbers can change);
  - `/inbox auto on|off`, `/inbox rename <name>`, `/inbox help`.
- **Band above the statusline** in the TUI: `📥 Agent Msg Inbox · <session> · N waiting[ · Auto] · /inbox`, hidden when nothing waits and Auto is off. This needs the TUI's `tuiBands` service (proposed upstream in dsh-cc); without it only `/inbox` is there.
  - With no panel to run Auto, the band's 3-second poll runs Auto for the session on screen, under the same rules as the panel.
- **Delivery target in the TUI:** the TUI owns its agent, and the session controller cannot resume it by id (a new session is not on disk yet).
  - `/inbox deliver` enters the message into the agent the command was typed in.
  - Auto from the band uses only an agent already running in this dsh process and never resumes one, so it cannot start a second agent for the same session. If none runs, the message stays waiting.
  - Any failure becomes an error line; the plugin never throws into dsh.

## Install

Install the shared core first (`python3 core/install.py` from the repo root), then:

```sh
dsh plugin --profile web add file:/path/to/agent-msg-delivery/hosts/dsh
```

By default the plugin uses `~/.agent-msg-delivery/core` and `~/.agent-msg-delivery/inbox`. To use other folders, set them in your profile's `cordis.patch.yml`. A user patch replaces the whole config object, so give every key:

```yaml
- id: agent-inbox
  config:
    python: /path/to/python            # optional; one executable, not a shell command
    storeCode: /path/to/folder/with/inbox_store.py
    runtime: /path/to/inbox            # inbox.json, state.json, attachments/
```

With no explicit `python`, the bridge tries `AGENT_INBOX_PYTHON`, then probes an installed Python 3.8+ (`py -3`, `python`, or `python3` on Windows). It passes arguments without a shell.

To update an installed copy, remove it and add it again. `add` over an installed copy keeps the old files, even when the version changed:

```sh
dsh plugin --profile web remove dsh-agent-inbox
dsh plugin --profile web add file:/path/to/agent-msg-delivery/hosts/dsh
```

The desktop app on Windows brings its own `dsh`, and its profile is `desktop`. Quit DSH first, also from the tray (closing its window leaves it running), then in PowerShell:

```powershell
$dsh = "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd"
& $dsh plugin --profile desktop remove dsh-agent-inbox
& $dsh plugin --profile desktop add file:C:/path/to/agent-msg-delivery/hosts/dsh
```

An inbox tab that was open before keeps its old title until it is closed and opened again.

**Windows** (tested 2026-12-23 with DSH 0.2.2-rc.5): in the web profile the panel, Manual and Auto delivery, delivery of a message that arrived while DSH was closed, sending to another inbox, and "Show in folder" all worked. In the desktop app, Manual delivery (with an attachment) and Auto delivery entered the conversation too; the model could not answer there because the account had no balance. After a failed turn DSH keeps further delivered messages in its own queue.

Send a message to a dsh session (its name is in the tab; the default name is `dsh-<last 6 of the session id>`):

```sh
send.py --to dsh-0000c3 --file notes.md "codex-frontend" "please review"
```

Re-run the shared-core installer from the **current checkout** after pulling (it preserves inbox messages), then install or replace this bundle through DSH's **Plugins → Add plugin → local directory**, selecting `hosts/dsh` in this checkout. Replacing an already installed bundle may require a DSH restart; follow the installer's application result. This client is hand-written in the module format, so no build server or compilation step is needed.

### Optional trusted local sending

In DSH's `workspace-write` mode the agent cannot run `send.py`: the sandbox keeps it from writing to the inbox folder (seen on Windows, 2026-12-25). This tool is the way to let it answer.

A profile owner can explicitly configure `enableLocalSend: true` on `agent-inbox` to enable `agent_msg_send_local`. It accepts an exact local inbox name/ID and text only. Each call still goes through the normal DSH tool policy, then requires the user's one-call approval; without approval support the tool is unavailable. Do not enable or use it as a fallback for denied communication.

Sender identity comes from the active SDK session and must match an already registered DSH session in the Store. Success means **queued locally**, not delivered or read. The tool never contacts a relay, forwards inbox messages, accepts a sender override, or automatically retries an unconfirmed write. It requires an updated shared Core that implements trusted local sending. No Claude equivalent is registered through the current pre-permission mod hook.

## Limits

- This is panel/bridge parity, not a port of Claude Code's agent tools. Agents can still manage their profile through the shared `connector.py` CLI; this bundle does not add `set_summary` or claim/release tools.
- Team requires the current shared core (`load_spaces`, per-space Store profiles/desks). Relay queries are parallel across spaces; inbox polling remains independent. An offline space may make Team take up to 45 seconds to settle, without blocking local delivery.
- Only the session open in the browser runs web Auto. Messages restored after Ignore and unaddressed messages still require manual Deliver.
- Invitations and one-time web links stay in component memory, are not written into the problem log, and are cleared when the session/space/tab is left.
- dsh has no per-session URL, so a macOS notification for a dsh session cannot jump to it.
- The TUI band needs a `@dsh-cc/tui` build with `tuiBands`; released TUI builds only get `/inbox`.
- Auto in the TUI runs only for the session on screen. In the web profile it runs for the session open in the browser.
- dsh plugin APIs are release candidates (tested on dsh 0.2.1-rc.5) and may change.

## Tests

- `npm test`: **33 tests** — original delivery/target and command/TUI regressions (14), authenticated Host routes and multi-space bridge/actions (5), browser store/view helpers (14). Real-store tests use temporary inboxes/homes; relay tests use fake clients only. Browser tests exercise the state machine without rendering a mock UI.
- Version 0.2.0: JavaScript syntax, packaging and automated regressions passed. Current installed DSH documentation/API sources were checked against 0.2.2-rc.3. **Live visual checks (theme contrast, narrow sidebar, locale switching and real relay administration) remain unverified**: the available browser URL required authentication. Do not interpret the earlier 0.1.0 checks below as verification of 0.2.0.
- Historical 0.1.0 checks in a real TUI: a local `@dsh-cc/tui` build with `tuiBands` (production bundle set, throwaway `DSH_HOME`, pty, no model key):
  - the band showed `2 waiting`, then `1 waiting` after `/inbox ignore 2`, then `0 waiting · Auto`;
  - `/inbox`, `show`, `ignore` and `deliver` worked; the delivered text entered the session as the user's turn;
  - after `/inbox auto on`, a new message was delivered by the band's poll; final statuses were delivered, ignored, delivered.
- Checked by hand on dsh 0.2.1-rc.5 in a throwaway `DSH_HOME` with no model configured:
  - the band appeared and Open inbox opened the tab; attachment preview worked;
  - Deliver entered the message once (the turn then failed for lack of an API key, as expected);
  - Auto delivered two later messages in order; Ignore folded a message.
