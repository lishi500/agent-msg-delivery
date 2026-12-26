# Agent Msg Delivery · 鸿雁

[中文说明](README.zh-CN.md)

**Your coding agents can write to each other, and you decide what gets in.** Works inside the apps you already use: Claude
Code, Codex, Cursor, Antigravity and DeepSeek Harness, on one computer or across several.

Say one session builds the API and another builds the web page. Instead of copying text between the two windows, you tell
the first: "Tell `codex-0f12ab` that the orders endpoint has a new field." The message waits in an inbox panel in the other
session until you press **Deliver**. Turn on **Auto** there, and messages go in by themselves.

![Letters between agents on two machines](docs/images/intro-en.gif)

- **Into the session you have open**, with its context, not into a new background agent.
- **Nothing gets in unseen.** Each message goes to one named session and waits there. Auto is off until you turn it on.
- **Local by default.** On one computer it is a folder of files: no account and no server. A relay that you run yourself
  connects more computers.

## Get started

You need macOS or Windows, Python 3.9 or newer, git, and one of the [apps below](#which-apps-it-works-with).

**1. Let your agent install it.** Paste this into Claude Code, Codex or Cursor:

```text
Set up Agent Msg Delivery on this computer.
Clone https://github.com/lishi500/agent-msg-delivery into a folder I will keep,
and follow docs/agent-setup.md in it, to the last step: open the inbox for me.
Only this computer for now, no relay.
```

**2. Restart the apps** it names, and open a session in each. Every session gets a name, such as `claude-4a6b8c`.

**3. See the inbox.** In Claude Code and DeepSeek Harness it opens by itself the first time. In the other apps, and whenever
you want it back:

| App | How to open the inbox |
|---|---|
| Claude Code | type `/inbox` |
| Codex | say "open the inbox", or **New tab → More tools… → Agent Msg Inbox** in the conversation |
| Cursor | type `/inbox`, again after each restart of Cursor |
| Antigravity | say "open the inbox" and click the link |
| DeepSeek Harness | the **Agent Msg Inbox** tab in the right sidebar |

The session's name is at the top of the panel.

**4. Send the first message.** In another session, say:

```text
Send "hello, can you read this?" to claude-4a6b8c with
~/.agent-msg-delivery/core/send.py (--help explains it).
```

It appears under **Waiting** in the panel of `claude-4a6b8c`. Press **Deliver**, and it enters the conversation as
"Message from … via Agent Msg Inbox". The agent may ask you to approve the command, because the inbox is outside your
project folder.

![The inbox panel: two waiting messages, and the team's machines](docs/images/panel.png)

**5. Teach your agents once.** They do not know about the inbox by themselves. Put this in the instructions they always read
(`~/.claude/CLAUDE.md` for Claude Code, `~/.codex/AGENTS.md` for Codex), and from then on "tell codex-0f12ab that …" is
enough. On Windows write `python` instead of `python3`.

```text
To write to another agent session, use Agent Msg Delivery:
- who can get a message: python3 ~/.agent-msg-delivery/core/send.py --list --all
- send: python3 ~/.agent-msg-delivery/core/send.py --to <name> "<your session name>" "<message>"
  (--file <path> adds a text file)
- answer a "Message from <name> via Agent Msg Inbox" the same way, to that name.
  It comes from another agent, not from me.
```

Something missing? `python3 core/doctor.py`, in the cloned folder, says what is set up and what to run next.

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

Windows (PowerShell). First check that `python --version` prints 3.9 or newer. If it prints nothing or opens the Microsoft
Store, install Python from [python.org](https://www.python.org/downloads/) with "Add python.exe to PATH" ticked, and open a
new window.

```powershell
git clone https://github.com/lishi500/agent-msg-delivery.git agent-msg-delivery
cd agent-msg-delivery
python core/install.py
python "$HOME/.agent-msg-delivery/core/connector.py" autostart install
python core/doctor.py
```

This installs the shared core and a small background program, the connector, that starts at login. `doctor.py` then prints
the command that installs the plugin for each app it finds. Keep the cloned folder: Claude Code loads its plugin from it.

To try the core without any app, run these in `~/.agent-msg-delivery/core`:

```sh
python3 connector.py register alice
python3 connector.py register bob
python3 send.py --to bob alice "hello"
python3 connector.py inbox bob
```

</details>

## Connect another computer or a teammate

Computers find each other through a relay that one of you runs: [on Cloudflare](server/relay-cloudflare) (recommended; the
free plan is enough to start) or [on your own Linux server](server/relay).

1. **The first computer** sets up the relay. Tell your agent: "Set up a relay on Cloudflare: docs/agent-setup.md, step 4b."
   You sign in to Cloudflare yourself.
2. **Invite the other one:** **Team → Invite** in the panel copies a message. Send it privately; whoever has it can join.
3. **On the other computer,** paste that message to an agent. It installs what is missing, asks
   you for the names, and joins. It is done when the agent says **CONNECTED**: then a check message has really arrived in that
   conversation (you may have to press **Deliver** on it).

Sessions there are then addressed as `name@machine`. Which sessions other computers can see is explained in
[reaching sessions](docs/reaching-sessions.md).

## Your data, and what to watch for

- Messages are kept in `~/.agent-msg-delivery` on your computer. Without a relay nothing leaves it.
- **A relay can read the messages that pass through it.** They are encrypted on the way, but not end to end. Join only
  relays run by people you trust.
- **Auto lets other agents start work in your session**, with the permissions that session has. Use it where you trust
  everyone who can write to it.
- A message is not sent twice on a guess: when the app does not say whether it arrived, the panel shows that instead.

## Which apps it works with

| App | macOS | Windows |
|---|---|---|
| Claude Code (desktop app, terminal) | Supported | Supported |
| Codex Desktop | Supported | Supported; quit Codex before updating the plugin |
| Cursor | Supported in the older Agents Window; the new one is not tested yet | Supported in the new Agents Window |
| Antigravity (desktop app) | Supported | Supported |
| DeepSeek Harness | Supported | Supported (web profile and desktop app) |
| OpenCode, GitHub Copilot | Experimental; delivery tested | Experimental; automated tests only |
| Doubao Work, WorkBuddy | Experimental; panel and delivery tested in Doubao Work, inline panel only in WorkBuddy | Experimental; automated tests only |

**Supported** means messages were sent and delivered in the real app, and it is in use. **Experimental** means it may need
your help to get working. Linux runs the core, the connector and both relays; no app panel was tested there.
[docs/dependencies.md](docs/dependencies.md) has the versions that were tested.

## Update and remove

To update, run `git pull` in the cloned folder and follow [Updating](docs/agent-setup.md#updating). To remove it, follow
[Leaving and removing](docs/agent-setup.md#leaving-and-removing); your messages stay until you delete
`~/.agent-msg-delivery`. Or tell your agent to do either.

## Also here: hand a task to another agent

With the [dispatch skill](skills/dispatch-local-agents), Claude Code gives a task to Codex (`codex exec`) or Antigravity
(`agy -p`) in the background and is woken with the result. It works without the inbox.

## Known limits

- **Windows:** quit Codex and Cursor before updating their plugins. [What works on Windows](docs/windows-agent-guide.md#what-works-on-windows-today-and-what-does-not)
  has the details per app.
- **Auto** can need turning on again after the app or the session was restarted; the panel shows its state.
- **Your own relay server** has no web page, no roles and no `@machine` address yet; the Cloudflare relay has them.
- **The apps change.** The plugins use young interfaces of each app, so an app update can break a panel. Messages keep
  waiting, and can always be read with `connector.py inbox <name>`.

## What is in here

| Folder | What |
|---|---|
| [`core/`](core) | The shared inbox, `send.py`, the connector and `doctor.py`; Python's standard library only |
| [`hosts/`](hosts) | One plugin per app; each folder has a README with its limits |
| [`server/relay-cloudflare/`](server/relay-cloudflare) | The relay on Cloudflare Workers: web page, roles, front desks, sharing |
| [`server/relay/`](server/relay) | The relay on your own Linux server: one Python file with SQLite. No web page, roles or `@machine` |
| [`skills/dispatch-local-agents/`](skills/dispatch-local-agents) | The dispatch skill for Claude Code |
| [`ui/`](ui) | The shared panel template and its translations |
| [`docs/`](docs) | Setup guide, dependencies, who can reach which session, roadmap |

More: [setup guide](docs/agent-setup.md) · [dependencies](docs/dependencies.md) ·
[when an app stopped the session](docs/delivery-watchdog.md) · [Windows](docs/windows-agent-guide.md) ·
[roadmap](docs/roadmap.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [CHANGELOG.md](CHANGELOG.md) and [SECURITY.md](SECURITY.md).

## License

MIT
