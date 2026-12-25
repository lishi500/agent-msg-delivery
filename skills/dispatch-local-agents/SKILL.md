---
name: dispatch-local-agents
description: Hand a task to Codex (codex exec) or Antigravity (agy -p) on this machine and collect the result automatically when it finishes. Use when the user asks to give work to Codex or Antigravity, to run tasks in parallel on other agents, or to get a second agent's answer.
---

# Dispatch work to Codex and Antigravity, and collect it

`dispatch.py` (next to this file) runs one task on a worker CLI and **exits when the worker is done**, printing the
result. Run it as a Claude Code background task. Claude Code wakes you up when it exits, so you never have to
guess when to collect, and you never poll.

```bash
python "<this skill folder>/dispatch.py" run --to codex --task <name> --cwd "<workdir>" --prompt-file <file>
python "<this skill folder>/dispatch.py" run --to agy   --task <name> --cwd "<workdir>" --prompt "<prompt>"
```

(Use `python3` where `python` is not Python 3.)

## First use on a machine

If `dispatch-settings.json` does not exist next to `dispatch.py`, run this once first (in the background, like a
task; it takes a minute or two):

```bash
python "<this skill folder>/dispatch.py" check
```

It runs a one-word task on Codex and on agy. When Codex refuses its configured model, it tries models from the
Codex login's own list. It then saves what works to `dispatch-settings.json`, and every later `run` uses those
settings. Its report also says when a worker is missing, or when agy's answer or conversation id could not be
read. Tell the user what it found. Run it again after either CLI is updated or its login changes.

## Rules

- Start every task with the Bash tool and `run_in_background: true`. Never detach it yourself (`&`, `nohup`,
  `start`, `Start-Process`): then nothing tells you when it ends.
- Do not wait with `sleep`, and do not re-read its files while it runs. Do other work or end your turn; the exit
  notification arrives on its own.
- Always go through `dispatch.py`; do not call `codex exec` or `agy -p` directly. It closes the worker's stdin
  (`codex exec` otherwise never exits), keeps the prompt away from shell quoting, enforces a timeout, and records
  the session id.
- One task per run, each with its own `--task` name (letters, digits, `. _ -`). For parallel work, start several.
- Write the prompt so it stands alone: the goal, the files or folder, what "done" means, and the exact form of
  the answer you want. The worker cannot see this conversation. For anything longer than a line, write it to a
  file and pass `--prompt-file`.
- Codex works in `--sandbox workspace-write` by default; use `--sandbox read-only` for tasks that only look and
  report. Codex follow-ups also pass this sandbox on `exec` before `resume`; the dispatcher refuses extra worker
  flags on those follow-ups rather than let them override the sandbox. A CLI that rejects the argument fails the
  task; there is no fallback to the session’s old sandbox.
- `--timeout` is in minutes (default 60, 0 = none) and covers the worker reading its prompt. Allow a short cleanup
  period after the deadline or cancellation.
- Both workers run commands in a sandbox limited to `--cwd`. If the task must read or write anything outside it
  (another repo, a shared folder, a tool's script), pass those folders after `--`:
  `... -- --add-dir <folder> --add-dir <other folder>` (works for codex and agy). Without that, the command fails
  with "Operation not permitted" even though the worker has permission to run commands.

## When the exit notification arrives

The tool's output ends with the outcome:

- `DONE`: the result follows `--- result ---`. Also in `<workdir>/.dispatch/<task>/result.md`.
- `FAILED`: the last lines of the worker's log follow. Read `.dispatch/<task>/output.log` for more. A common one
  is a model the login does not allow: run `check` again.
- `TIMEOUT` (124) and `CANCELLED` (128 + signal) preserve partial output and record the terminal state. Catchable
  interrupts stop the owned process group; detached descendants and forcibly killing the dispatcher cannot be
  covered. Windows tries a graceful console break, then a forced tree stop if the worker is still present. Check
  any cleanup warning; a graceful worker exit alone does not confirm all descendants stopped.

Then:

1. Check the claim before you rely on it: look at the files or diff the worker says it changed, or rerun its test.
2. Tell the user what the worker did and what you verified, then continue the user's task.

## Follow-ups and status

- Follow-up on the same task: `run --to codex --task <new name> --resume <session id> --prompt "..."`. The id is
  printed at the end of the first run and kept in `status.json`. For agy, `--resume` takes the conversation id.
- `dispatch.py status --cwd <workdir>` lists tasks and their state.
- `dispatch.py result --task <name> --cwd <workdir>` prints a result again, for example after a new session.
- More worker flags go after `--`, for example `... -- --add-dir C:/other`.

## Antigravity notes

- Install: `irm https://antigravity.google/cli/install.ps1 | iex` (Windows PowerShell) or
  `curl -fsSL https://antigravity.google/cli/install.sh | bash` (macOS/Linux). It uses the Antigravity app's sign-in.
- `agy -p --output-format json` prints `{"conversation_id", "status": "SUCCESS", "response", ...}`; the tool
  reads `response` as the result and treats any other `status` as a failure.
- `agy -p` cannot ask anyone to approve a tool. If a task fails because a permission was refused, tell the user
  which permission it needs; do not add `--dangerously-skip-permissions` on your own.

## Windows

Claude Code's Bash tool runs Git Bash on Windows; the commands above work there as written. Use forward slashes
in paths (`C:/work/repo`). `codex` and `agy` must be on PATH, or pass `--exe <full path>`. When `agy` is a
`.cmd` shim, the tool passes it a one-line pointer to the prompt file instead of the prompt itself, because
cmd.exe would re-read quotes and `& | < >` in it.
