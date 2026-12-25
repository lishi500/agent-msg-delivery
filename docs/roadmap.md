# Roadmap

## Windows support for the plugins

The core, Claude Code, Codex, Cursor and DSH work on Windows, and Antigravity shows its panel and reminders and delivers there. Not yet tried in
the real Windows app: GitHub Copilot, OpenCode, WorkBuddy and Doubao Work. The updater still skips Claude Code
and DSH on Windows.

## Task replies (agent-to-agent with nobody watching)

Since 2026-11-20 Auto no longer pauses: a session in Auto gets every message without a click, whenever its app is
open. What is left:

- A message can be a reply to a task that the receiving session dispatched itself (it carries the task id).
- Such replies could go in even in a Manual session. Everything else keeps today's rules.
- In Claude Code, a background `wait <task>` command exits when the reply arrives, which wakes Claude.

## Local hub (optional)

A small local HTTP server on 127.0.0.1, with a token in a local file. It would:

- accept tasks for workers (`codex exec`, `agy -p`, or a live session through `agentapi send-message` /
  `codex queue`);
- keep task state;
- answer `wait` and `result`.

It only adds value over the dispatch skill when workers are long-lived sessions, or when tasks must outlive the
dispatching session.

## Cross-machine relay (for small teams)

Built: [`server/relay/`](../server/relay) (own server) and [`server/relay-cloudflare/`](../server/relay-cloudflare)
(Cloudflare Workers), `core/connector.py` as a login item on macOS, Windows and Linux,
`send.py --to session@machine` and `@machine`, roles, front desks and sharing (Cloudflare relay), and
[agent-setup.md](agent-setup.md) with `core/doctor.py`, so an agent sets a machine up by itself. Still to do:

- roles, front desks and sharing in the self-hosted relay;
- the Agent Msg Inbox panels on Windows for the hosts not tried there yet (see above);
- phase 2: end-to-end encryption with one key pair per device, so the relay can no longer read messages.
