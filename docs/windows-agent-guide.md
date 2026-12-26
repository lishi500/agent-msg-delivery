# Guide for the agent on the Windows machine

You are a coding agent on the user's Windows computer. This page says what works on Windows, how to set it up, and how to
test the dispatch skill.

To set up Agent Msg Delivery itself (the core, the relay, the connector, your session's address), follow
[agent-setup.md](agent-setup.md): it covers Windows. This file adds what is different on Windows, and the tests for
the dispatch skill.

## Ground rules

- Ask the user before installing anything, and before any step that changes their global settings.
- Never pass `--dangerously-*` flags to `codex` or `agy`. Never change Claude Code, Codex or Antigravity settings
  files by hand.
- Work on a local branch, not `main`. Do not push, open a pull request, or merge without the user's explicit approval of the target repository and branch.
- Use a commit identity the user approves; prefer a public noreply address for public contributions.
- Report what you actually saw. Sanitize output before saving it or sharing it: remove credentials, private paths, account identifiers, conversation IDs and unrelated data. If a step was skipped, say so.

## What works on Windows today, and what does not

| Part | On Windows |
|---|---|
| `skills/dispatch-local-agents` (Claude hands tasks to `codex exec` / `agy -p`) | Works; tested. |
| `core/` (inbox, `send.py`, `doctor.py`) | Works; ported and tested. |
| `core/connector.py` + the team relay | Works, with the Cloudflare relay. `autostart install` keeps it running. |
| Claude Code | Works in the desktop app (Claude Code 2.1.355): band, panel, Manual and Auto delivery, waking a stopped session. `update.py` does not update it on Windows; `doctor.py` prints the commands that do. |
| WorkBuddy and Doubao STDIO; OpenCode stdio / local GUI build | Windows-compatible launch declarations and process tests; native desktop UI, sidebar and delivery require separate Windows host testing. Follow the individual host guide; do not assume a Mac path. |
| Copilot Desktop Canvas | A private Windows loopback handoff replaces the POSIX inherited socket. Isolated Node/Python tests exercise that path; Windows Copilot Desktop acceptance is pending. |
| Codex | Works: `python hosts/codex/install.py --register`, later `python update.py --host codex --apply`. Quit Codex completely before an update. |
| Antigravity | Reminders work (app 2.43.0, `agy` 1.6.1; app 2.35.2 loses them, so update it): the user sees how many messages wait. The side panel delivers into desktop conversations, by hand or with Auto (off by default; also `connector.py auto <session>`). `agy` conversations only get the reminder; read theirs with `connector.py inbox`. |
| Cursor | Works with 3.35.19 in the new Agents Window: `/inbox` opens the inbox in the side panel; Deliver, Auto and replies tested. After Cursor restarts, type `/inbox` again. |
| DSH | Works in the web profile and the desktop app (0.2.2-rc.5): panel, Manual and Auto delivery; sending was tested in both, with the optional send tool. To update, remove the plugin and add it again ([commands](../hosts/dsh/README.md#install)). |

## Set up and test the dispatch skill

### 1. Check the tools

Run in Claude Code's Bash tool, which is Git Bash on Windows:

```bash
python --version || py --version        # need Python 3.8+; note which command works
command -v codex && codex --version
command -v agy && agy --version
```

If `agy` is missing, ask the user, then install it with PowerShell:
`irm https://antigravity.google/cli/install.ps1 | iex`. It installs to `%LOCALAPPDATA%\agy\bin`. If Git Bash still
cannot find it, open a new shell, or pass `--exe "<full path to agy.exe>"` later. `agy` uses the Antigravity app's
sign-in. Codex must be signed in too (`codex login`).

### 2. Install the skill

```bash
mkdir -p ~/.claude/skills
cp -r skills/dispatch-local-agents ~/.claude/skills/
```

`~` in Git Bash is `%USERPROFILE%`. Start a new Claude Code session, or reload, so the skill is picked up.

### 3. First-use check

```bash
python ~/.claude/skills/dispatch-local-agents/dispatch.py check
```

Run it as a background task. It runs a one-word task on each worker. If Codex refuses its configured model, it
tries the models your login lists. It then saves what works to `dispatch-settings.json` next to `dispatch.py`.
Record only the sanitized output relevant to validation.

### 4. Real tasks

Make a scratch folder with a small file, for example `C:/tmp/dispatch-try/words.txt` containing three lines
`alpha`, `beta`, `gamma`. Then, each as a **background** task, one at a time:

| # | Command (`D=~/.claude/skills/dispatch-local-agents/dispatch.py`) | Expected |
|---|---|---|
| A | `python $D run --to codex --task w-codex --cwd C:/tmp/dispatch-try --sandbox read-only --timeout 10 --prompt "Count the lines in words.txt. Reply with exactly: lines: <n>"` | `DONE`, `lines: 3`, a session id |
| B | `python $D run --to codex --task w-codex-2 --cwd C:/tmp/dispatch-try --timeout 10 --resume <session id from A> --prompt "Which word was on the last line? Reply with exactly: last: <word>"` | `DONE`, `last: gamma` |
| C | `python $D run --to agy --task w-agy --cwd C:/tmp/dispatch-try --timeout 10 --prompt "Read words.txt. Reply with exactly: first: <first word>, lines: <n>"` | `DONE`, `first: alpha, lines: 3`, a conversation id |
| D | `python $D run --to agy --task w-agy-2 --cwd C:/tmp/dispatch-try --timeout 10 --resume <conversation id from C> --prompt "Without reading any file again: what was the first word? Reply with exactly: remembered: <word>"` | `DONE`, `remembered: alpha` |
| E | `python $D run --to codex --task w-timeout --cwd C:/tmp/dispatch-try --timeout 0.2 --prompt "Run a command that waits 60 seconds, then say done."` | `TIMEOUT` after about 12 s, exit code 124, and no `codex` process left over (check with `tasklist \| grep -i codex`) |
| F | A and C at the same time, as two background tasks | both finish on their own, each wakes you once |

For each one, also check:
- you were notified when it ended, without polling;
- `.dispatch/<task>/status.json` shows the right state;
- the prompt never appeared on a command line. On Windows, if `agy` resolves to a `.cmd` file, `agy` gets a one-line
  pointer to `prompt.md` instead of the prompt.

### 5. The unit tests

`python -m unittest discover -s skills/dispatch-local-agents/tests` uses fake `codex` and `agy` programs and passes on
Windows and macOS. On Windows the fakes are real `.exe` files made with pip's launcher; without pip the tests are skipped.

## Windows notes for the setup

Follow [agent-setup.md](agent-setup.md) with these differences. `$c` below is
`"$env:USERPROFILE\.agent-msg-delivery\core\connector.py"`.

- **Commands.** `python` instead of `python3`; `%USERPROFILE%\.agent-msg-delivery` (PowerShell
  `$env:USERPROFILE\.agent-msg-delivery`) instead of `~/.agent-msg-delivery`. `python core\doctor.py` gives the right commands
  for Windows.
- **Connect the conversation with `connect`.** Run `python $c connect <name>` inside it (`--space <space>` with several
  spaces), and go on until it prints `CONNECTED` ([agent-setup.md, step 4](agent-setup.md#4-join-a-relay-to-reach-other-machines)).
- **Only if there is no panel for the app, register an address.** That is not a connection: no conversation gets its messages,
  they wait until somebody reads them. Tell the user so. Give it a name the other machines can reach, for example
  `win-claude`:

  ```powershell
  python $c register win-claude --address-only     # shares an address without claiming the front desk
  python $c describe win-claude "Claude Code on the office PC: Windows tests"
  python $c inbox win-claude                       # what waits for it
  python $c inbox win-claude --ack-read            # record an explicit read; leaves messages pending
  python $c inbox win-claude --done <id> <id>      # handled: they stop showing
  python $c watch win-claude                      # continuous NDJSON pending hints, until Ctrl+C
  ```

  Sending: `python "$env:USERPROFILE\.agent-msg-delivery\core\send.py" --to @mac win-claude "..."`. Messages arrive in
  `inbox win-claude` once the connector has fetched them; a person reading them out to you works as well.
- **Autostart.** `python $c autostart install` puts a hidden launcher in the Startup folder (no administrator
  rights). It runs `connector.py run --service` with `pythonw`, so no window opens; the log is
  `%USERPROFILE%\.agent-msg-delivery\connector.log`. Installing does not stop an existing Connector. The launcher waits for its lock: launch requested is not a readiness check. When convenient, stop a foreground old connector in its own terminal with Ctrl+C, then confirm the replacement with `health`. The new `stop` can target only a Connector running the updated lock protocol; it refuses older or unverifiable processes rather than guessing a PID. Never force-stop a working process just to test startup.
  Use `python $c health --json` first: it reads only local diagnostics and separates Connector process, Store, each Space's Relay transport, and session activity. `python $c status` also probes the Relay, without changing local state. `no-notification` from `send.py` only means a desktop notification wasn't shown, not that a message failed or was read.
- **If `state.json` is damaged, do not replace it with `{}`.** Keep the original files and use `health` to see recovery eligibility. The upgraded Store preserves damaged bytes and automatically restores only its own verified current checkpoint; Auto stays off afterward and the message queue is not rolled back. A manually made `state.bak` is reported but never adopted automatically. Upgrade every writer before relying on automatic recovery; old copies do not maintain the checkpoint.
- **Forwarding locally:** an authorized local operator may use `forward-local --source <exact-session-id> --to <exact-session-id> --id <message-id>` for one explicit, addressed text message. It marks the original handled in the same write as queuing a manual-only copy, so repeating the same request does not duplicate it. This is not a Relay send or permission override. Do not use it if the host denied the communication.
- **Old messages addressed to missing sessions:** `python $c orphans` is a read-only preview (no message text). After checking the listed target IDs, use `python $c orphans --archive <id> <id>` for the selected messages. This removes them from the pending count without deleting their contents, attachments, or delivery history. Registered sessions that are merely offline are excluded. Do not archive while a lost session registry is still being investigated or rebuilt.
- **Tests.** `python -m unittest discover -s core/tests`. The end-to-end relay tests need `openssl` and are skipped
  without it; say so in a report.

## Updating to a new version

```powershell
git switch main
git pull
python core\install.py               # keeps the inbox and relay.json
python $c stop                       # on Windows the next line does not stop the old connector
python $c autostart install          # the connector starts again on the new code
python core\doctor.py
```

## Reports

Keep local reports on the chosen local review branch. Never include invite codes, tokens, `connector.py web` links, or live session identifiers in repository files. Publish only sanitized reports after explicit approval.
