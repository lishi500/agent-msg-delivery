# Dependencies

What each part needs. Everything in Python uses only the standard library: there is nothing to `pip install`.
`python3 core/doctor.py` checks what is relevant on a machine (see [agent-setup.md](agent-setup.md)).

## Every machine

| Needs | For | Notes |
|---|---|---|
| Python 3.7 or newer | the core: inbox, `send.py`, `connector.py`, `doctor.py` | tested on 3.7, 3.9, 3.10 and 3.12; Windows: the python.org installer or the Microsoft Store |
| Python 3.9 or newer | the app plugins and their installers, `update.py`, the test suites | on macOS the system `/usr/bin/python3` is enough |
| git | getting and updating the repository | macOS: `xcode-select --install` or Homebrew |
| network to the relay (HTTPS, outgoing only) | only to reach other machines | no port is opened on the machine itself |

The connector runs as a login item without administrator rights: a LaunchAgent (macOS), a hidden launcher in the
Startup folder using `pythonw` (Windows), a systemd user unit (Linux).

## The apps (one plugin each, all optional)

| App | Tested version | Plugin needs | Status |
|---|---|---|---|
| Claude Code (desktop app or terminal) | 2.1.317 (macOS), 2.1.355 (Windows) | mods turned on; Python resolver (`py -3` or `python` on Windows) | macOS and Windows |
| Codex Desktop | codex-cli 0.170 | the `codex` CLI to register the plugin (`install.py --register`) | macOS; Windows with codex-cli 0.177.1 |
| Cursor | 3.30 (macOS), 3.35.19 (Windows) | `/usr/bin/python3` on macOS, or `install.py --python` | macOS with the older Agents Window; Windows with the new one |
| Antigravity | 2.29 | the person turns the plugin and its sidecar on | macOS with app 2.43.1; Windows with app 2.43.0, reminders also with `agy` 1.6.1 |
| dsh | 0.2.1-rc.5 | Node 20+, the `web` profile | macOS; Windows with 0.2.2-rc.5 (also the desktop app) |
| Perplexity | CLI 2026.12.27 (Windows) | a plan with the CLI, signed in, and this computer connected (`perplexity connect`) | Windows; macOS and Linux only by automated tests |

See the [Windows host matrix](windows-agent-guide.md#what-works-on-windows-today-and-what-does-not) for per-host platform support and remaining acceptance tests. Where the native panel is not available, there is only an address (`connector.py register <name>`, read with `connector.py inbox`), and no conversation gets its messages.

## Optional extras

| Needs | For |
|---|---|
| `terminal-notifier` (macOS, `brew install terminal-notifier`) | a banner when a message arrives |
| the `codex` CLI and/or `agy` (Antigravity CLI) | the dispatch skill (`skills/dispatch-local-agents`): Claude Code hands tasks to them |
| `openssl` | only the core's end-to-end relay tests (`test_relay_e2e`); they are skipped without it |

## Running a relay (one per team)

| Choice | The person provides | The agent needs | Cost |
|---|---|---|---|
| Cloudflare Workers ([`server/relay-cloudflare`](../server/relay-cloudflare)) | a Cloudflare account; sign in once on the page `deploy.py` opens | Node 22.12+ and npm (wrangler 4, installed locally by `npm install`) | the free plan covers a small team |
| Own Linux server ([`server/relay`](../server/relay)), e.g. EC2 | the server, SSH with sudo, one open TCP port (e.g. 8790) | on the server: Python 3.7+, systemd, openssl, iptables | the server |

The self-hosted relay is one Python file with SQLite, run as a locked-down systemd service with its own user, its own
folder and only its own port; it never needs ports 80 or 443.

## Developing and testing

| Needs | For |
|---|---|
| Python 3.9+ | `python3 -m unittest` in `core`, `server/relay`, `server/relay-cloudflare`, `hosts/cursor`, `hosts/antigravity`, `skills/dispatch-local-agents` |
| Node 22.12+ and `npm install` in `server/relay-cloudflare` | the Cloudflare relay tests (they run `wrangler dev` locally) |
| Node 20+ | `hosts/dsh` tests (`node --test`) |
| Claude Code | `claude plugin validate` and `claude plugin test` for `hosts/claude-code/agent-inbox` |
