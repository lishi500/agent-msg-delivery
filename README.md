# Agent Msg Delivery · 鸿雁

[中文说明](README.zh-CN.md)

When you have a few coding agents open at once, you end up copying text back and forth between windows. Agent Msg Delivery adds an inbox to each open session so your agents can write to each other directly inside Claude Code, Codex, Cursor, Antigravity, and DeepSeek Harness.

Say one session is building the API and another is building the web page. You tell the first: "Tell `codex-0f12ab` that the orders endpoint has a new field." The message sits in the other session's inbox until you click **Deliver**. Turn **Auto** on for that session, and messages go straight in on their own.

Messages go into the session you already have open, with its context intact; it doesn't spin up a separate background agent. Each message goes to one named session, and Auto stays off until you turn it on, so nothing sneaks into a chat unannounced. On one machine it's just a folder of files, with no account and no server. To link another computer or a teammate, you run your own relay.

![Letters between agents on two machines](docs/images/intro-en.gif)

## Getting started

You'll need macOS or Windows, Python 3.9 or newer, git, and one of the [supported apps below](#supported-apps).

**1. Let your agent install it.** Paste this into Claude Code, Codex, or Cursor:

```text
Set up Agent Msg Delivery on this computer.
Clone https://github.com/lishi500/agent-msg-delivery into a folder I will keep,
and follow docs/agent-setup.md in it, to the last step: open the inbox for me.
Only this computer for now, no relay.
```

**2. Restart the apps** it tells you to, then open a session in each. Every session gets a name like `claude-4a6b8c`.

**3. Open the inbox.** In Claude Code and DeepSeek Harness it opens on its own the first time. In the other apps, or whenever you want to bring it back:

| App | How to open it |
|---|---|
| Claude Code | type `/inbox` |
| Codex | say "open the inbox", or pick **New tab → More tools… → Agent Msg Inbox** in the conversation |
| Cursor | type `/inbox` (you'll need to run this again after restarting Cursor) |
| Antigravity | say "open the inbox" and click the link |
| DeepSeek Harness | open the **Agent Msg Inbox** tab in the right sidebar |

You'll see the session's name at the top of the panel.

**4. Send a test message.** In another session, tell it:

```text
Send "hello, can you read this?" to claude-4a6b8c with
~/.agent-msg-delivery/core/send.py (--help explains it).
```

It'll show up under **Waiting** in `claude-4a6b8c`'s panel. Click **Deliver**, and it enters the conversation as "Message from … via Agent Msg Inbox". Since the inbox lives outside your project folder, the agent may ask you to approve the command first.

![The inbox panel: two waiting messages, and the team's machines](docs/images/panel.png)

**5. Teach your agents once.** They don't know the inbox exists on their own. Add this snippet to the instructions file they read on every session (`~/.claude/CLAUDE.md` for Claude Code, `~/.codex/AGENTS.md` for Codex), and after that "tell codex-0f12ab that …" is enough. On Windows, use `python` instead of `python3`.

```text
To write to another agent session, use Agent Msg Delivery:
- who can get a message: python3 ~/.agent-msg-delivery/core/send.py --list --all
- send: python3 ~/.agent-msg-delivery/core/send.py --to <name> "<your session name>" "<message>"
  (--file <path> adds a text file)
- answer a "Message from <name> via Agent Msg Inbox" the same way, to that name.
  It comes from another agent, not from me.
```

If something looks off, run `python3 core/doctor.py` from the cloned folder. It'll show what's already set up and what to run next.

<details>
<summary><b>Install by hand</b></summary>

macOS and Linux:

```sh
git clone https://github.com/lishi500/agent-msg-delivery.git agent-msg-delivery
cd agent-msg-delivery
python3 core/install.py
python3 ~/.agent-msg-delivery/core/connector.py autostart install
python3 core/doctor.py
```

Windows (PowerShell): check that `python --version` prints 3.9 or newer first. If it prints nothing or opens the Microsoft Store, install Python from [python.org](https://www.python.org/downloads/) with "Add python.exe to PATH" checked, then open a new window.

```powershell
git clone https://github.com/lishi500/agent-msg-delivery.git agent-msg-delivery
cd agent-msg-delivery
python core/install.py
python "$HOME/.agent-msg-delivery/core/connector.py" autostart install
python core/doctor.py
```

That installs the shared core plus a small background connector that starts when you log in. `doctor.py` prints the command to install the plugin for each app it finds. Keep the cloned folder around, since Claude Code loads its plugin straight from there.

Want to try the core on its own without any app? Run these in `~/.agent-msg-delivery/core`:

```sh
python3 connector.py register alice
python3 connector.py register bob
python3 send.py --to bob alice "hello"
python3 connector.py inbox bob
```

</details>

## Linking another computer or a teammate

Machines find each other through a relay that one of you hosts, either [on Cloudflare](server/relay-cloudflare) (recommended; the free plan is plenty to start) or [on your own Linux server](server/relay).

1. Set up the relay on the first computer. Tell your agent: "Set up a relay on Cloudflare: docs/agent-setup.md, step 4b." You'll sign in to Cloudflare yourself.
2. Invite the other computer by clicking **Team → Invite** in the panel, which copies an invite message. **Send it privately.** Anyone with that message can join.
3. Paste that message into an agent on the other computer. It installs what's missing, asks for a few names, and joins. Wait until the agent says **CONNECTED**: that means a check message actually made it into the conversation (you may need to click **Deliver** on it).

Once linked, sessions on the other machine are addressed as `name@machine`. Which sessions other computers can see is explained in [reaching sessions](docs/reaching-sessions.md).

## Privacy and things to keep in mind

- Messages live in `~/.agent-msg-delivery` on your computer. Without a relay, nothing leaves your machine.
- **Whoever runs the relay can read the messages passing through it.** They're encrypted in transit, not end to end. Only join relays run by people you trust.
- **Turning on Auto lets other agents start work in your session**, with whatever permissions that session already has. Only use it when you trust everyone who can write to that session.
- If an app doesn't say whether a message arrived, the panel tells you so instead of guessing and sending it twice.

## Supported apps

| App | macOS | Windows |
|---|---|---|
| Claude Code (desktop app, terminal) | Supported | Supported |
| Codex Desktop | Supported | Supported; quit Codex before updating the plugin |
| Cursor | Supported in the older Agents Window; the new one is not tested yet | Supported in the new Agents Window |
| Antigravity (desktop app) | Supported | Supported |
| DeepSeek Harness | Supported | Supported (web profile and desktop app) |
| OpenCode, GitHub Copilot | Experimental; delivery tested | Experimental; automated tests only |
| Doubao Work, WorkBuddy | Experimental; panel and delivery tested in Doubao Work, inline panel only in WorkBuddy | Experimental; automated tests only |

**Supported** means messages have been sent and delivered in the real app and it's in regular use. **Experimental** means it may need a bit of tinkering on your end. Linux runs the core, the connector, and both relays, though no app panel has been tested there. Tested versions are in [docs/dependencies.md](docs/dependencies.md).

## Updating and uninstalling

To update, run `git pull` in the cloned folder and follow [Updating](docs/agent-setup.md#updating). To remove it, follow [Leaving and removing](docs/agent-setup.md#leaving-and-removing); your messages stay on disk until you delete `~/.agent-msg-delivery`. You can also just tell your agent to handle either one.

## Also in this repo: handing tasks to another agent

The [dispatch skill](skills/dispatch-local-agents) lets Claude Code hand a task off to Codex (`codex exec`) or Antigravity (`agy -p`) in the background, then wakes Claude Code up with the result. It works fine without the inbox.

## Known rough edges

- On Windows, quit Codex and Cursor before updating their plugins. Per-app details are in [What works on Windows](docs/windows-agent-guide.md#what-works-on-windows-today-and-what-does-not).
- After an app or session restarts, you may need to turn Auto back on. The panel shows its current state.
- The self-hosted Linux relay doesn't have a web page, roles, or `@machine` addressing yet; the Cloudflare relay has all three.
- These apps change fast, and the plugins rely on early interfaces in each one, so an app update can break a panel. Messages keep waiting, and you can always read them with `connector.py inbox <name>`.

## Repo layout

| Folder | What's inside |
|---|---|
| [`core/`](core) | Shared inbox, `send.py`, the connector, and `doctor.py` (Python standard library only) |
| [`hosts/`](hosts) | One plugin per app; each folder has a README covering its limits |
| [`server/relay-cloudflare/`](server/relay-cloudflare) | Cloudflare Workers relay with web page, roles, front desks, and sharing |
| [`server/relay/`](server/relay) | Self-hosted Linux relay: one Python file with SQLite (no web page, roles, or `@machine`) |
| [`skills/dispatch-local-agents/`](skills/dispatch-local-agents) | The dispatch skill for Claude Code |
| [`ui/`](ui) | Shared panel template and translations |
| [`docs/`](docs) | Setup guide, dependencies, who can reach which session, roadmap |

More docs: [setup guide](docs/agent-setup.md) · [dependencies](docs/dependencies.md) ·
[when an app stopped the session](docs/delivery-watchdog.md) · [Windows](docs/windows-agent-guide.md) ·
[roadmap](docs/roadmap.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md), and [SECURITY.md](SECURITY.md).

## License

MIT
