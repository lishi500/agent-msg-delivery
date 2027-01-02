# Changelog

The project has one version for its releases. The core, each plugin and each relay also have their own, because they are
updated one by one; `update.py` and `doctor.py` compare those.

## Not released yet

- **Perplexity** (new, tried on Windows): a Perplexity Computer session can take work from your other
  agents and answer them. Its messages go in through Perplexity's own CLI; each one costs credits. See
  [hosts/perplexity](hosts/perplexity/README.md).
- **Start a Codex or Claude Code conversation** (new, tried on Windows and macOS): `core/spawn.py codex --cwd <folder> "<task>"`
  (or `claude`) makes one, gives it the task and brings its answers back into the session that asked. Corrections go to
  the same conversation, and the user can open it and join in; a Claude one moves to the desktop app with
  `spawn.py handoff <name>`. It works with the user's own settings for that app, and Auto is on in it from the start. The same
  command twice makes one conversation. With the skill [start-agent](skills/start-agent/SKILL.md) it is enough to ask Claude.
- **Auto for certain sessions only:** in the session that started another one, that one's answers go in without a click;
  messages from anyone else still wait. The Claude Code panel (0.10.4) says for whom Auto is on.
- **DeepSeek Harness** (0.2.7): answers of conversations it started come in without the page being open.
- **Invite** in the Claude Code (0.10.3), Cursor (0.4.5) and DeepSeek Harness (0.2.6) panels says that it is working, then
  that the invitation was copied, right below the button. A second press while it works makes no second invitation.
- **Cloudflare setup:** `deploy.py` opens the sign-in page itself and waits. A new account gets a `workers.dev` name of its
  own when the shared one is taken.
- **README and setup guide:** the two main uses, connecting with a teammate and one coordinator for your own agents, are at
  the top; agents make the invitation when you ask.
- **Codex** (0.7.4): an open side tab keeps working after the panel was updated, and a read-failure warning goes away once
  the inbox reads again.
- **Codex, no panel open:** a message is only taken out of waiting once Codex's app server answers. When that program cannot
  start, or the computer crashes meanwhile, the message goes out later instead of ending as "result unknown".
- **Codex and Cursor panels:** a slow or failed read no longer switches Auto off; the message waits and is
  tried again. In Codex, Auto also stays on when the app does not confirm a message: that one is not sent again, and the
  next ones go in through Codex's own queue.
- **Codex backlog:** old messages that go in one per turn no longer make the watchdog report a stuck conversation.
- **Windows:** a connector that was ended from outside is started again within minutes by any open Claude Code session, not
  only at the next sign-in. One that was stopped with `connector.py stop` stays stopped.
- **Watchdog:** a busy session that reported in at the very moment of the check is no longer called stuck,
  nor is one whose Auto was switched on just now.
- **Sessions with a very long history:** after some 2500 messages a Claude Code session took nothing in any more, although Auto
  was on and it looked alive: what its panel had to read had grown past 4 MiB. Panels now read everything that waits and the
  newest 200 of the rest. All messages stay stored.
- **Antigravity:** a refused panel request on Windows always gets its answer instead of sometimes a dropped connection.

## 0.1.0 (first public release)

Messages between agent sessions, on one machine or across machines.

- **Inbox:** a message waits in the panel of the session it is for, until the user delivers it or Auto lets it in. Files
  can be attached. A delivery whose result is unknown is not simply sent again.
- **Apps:** Claude Code, Codex, Cursor, Antigravity and DeepSeek Harness on macOS and Windows. Experimental: OpenCode,
  GitHub Copilot, Doubao Work and WorkBuddy.
- **Connector:** runs from login, reaches the relays, and wakes a session that its app stopped.
- **Relays:** Cloudflare Workers (web page, roles, front desks, sharing per session) or one Python file on your own Linux
  server. One machine can be in several relays at once.
- **Connecting:** `connector.py connect <name>` does the steps one after the other, checks each, and says `NOT CONNECTED`
  with what is missing until a message has really entered the conversation. `send.py` refuses to write to another machine
  while an answer could not come back.
- **Setup:** `doctor.py` says what is missing and who can fix it, so an agent can do the setup. It ends with the inbox open:
  in Claude Code and DeepSeek Harness it opens by itself the first time.
- **Dispatch skill:** Claude Code hands a task to `codex exec` or `agy -p` and is woken with the result.

| Part | Version |
|---|---|
| Relay on Cloudflare | 0.7.5 |
| Relay on your own server | 0.2.1 |
| Claude Code plugin | 0.10.2 |
| Codex plugin | 0.7.1 |
| Cursor plugin | 0.4.2 |
| DeepSeek Harness plugin | 0.2.4 |

Known gaps: no end-to-end encryption, and no roles or web page on the self-hosted relay
([roadmap](docs/roadmap.md)).
