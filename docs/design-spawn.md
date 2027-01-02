# Starting a conversation in another app (`core/spawn.py`)

One agent starts a conversation in another app on the same computer, gives it a task, gets the answers, and sends corrections
into the same conversation. The user can open it and join in. Nothing else: no task database, no scheduler, no fixed
master and worker, no choice of models.

| Target | State |
|---|---|
| Codex | works on Windows and macOS, in the Codex desktop app |
| Claude Code | works on Windows and macOS: turns run through the CLI, until the user moves the conversation to the desktop app |
| Antigravity | not built; see the end |

Tried with Claude Code and DeepSeek Harness as the session that asks.

## What all targets share

- **Order:** check everything → make an *empty* conversation, its ID from that very call, never "the latest one" → write the
  record → `Store.pair_spawned` → add the task as an ordinary message. Only the empty conversation can be made twice, and it
  does nothing; the task has a fixed message ID, so a repeated or cut-off command never runs work twice.
- **Record:** `<inbox>/spawn/<key>.json`, the key from sender, tool, folder and task. The same command again answers
  `ALREADY STARTED`; `--new` starts another one.
- **Permissions:** the user's own settings for that app. spawn.py passes no permission mode and no flag that skips questions.
- **Auto:** on in the new conversation from the start, for every session on this computer. It is the user's own, and it is not
  shared, whatever its name, so other machines cannot reach it. In the session that asked, which was there before, only the new
  one's answers go in by themselves: its Auto record carries `only: [thread IDs]`. Other messages there get `noAuto` and
  `outsideAuto` and wait for the user. One with an `origin` (another machine) is always outside, whatever name it carries. Auto
  that is on for everyone is left alone, and switching it on by hand makes it Auto for everyone.
- **Answers:** the final answer of a turn goes back to the local session whose message began it, once per message
  (`Store.spawn_requester`, `add_spawn_reply`). An answer is never answered itself, or two started conversations would go on
  for ever. What ends otherwise gives one notice (`spawnReplyOutcome`: declined, interrupted, failed, unclear, unavailable).
  Nothing is tried again. A message the user delivered by hand in the Codex panel carries the `send.py` line instead.
- **`status`** reads the inbox and the app. "Started", "works on it" and "has answered" are three things; only the last one means
  that both ways work.

A tool is a class in `TOOLS` with `check()`, `start(cwd, title) -> (thread, facts)`, `link(thread)` and `turns(thread)`.

## Codex

- `thread/start` alone puts the conversation on disk. With `thread/queue/add` and the link `codex://threads/wake/<id>` the
  **app runs even the first turn**, with the user's settings and its own approval prompts.
- The app server that made the conversation must be closed first: the app cannot run one that another process holds.
- Seen from another process, a running turn is `interrupted` with no `completedAt`.
- `project/create` with the same idempotency key gives the same project; `roots` is a list of `{"path": …}`.
- The queue's client ID is stable per message, so the connector finds the turn again (`thread/read`) and returns its
  `final_answer`. It looks less and less often, up to every five minutes, and stops at an outcome or after 24 hours.
- On macOS, Launch Services is asked who opens `codex://`; the app's file may be called `ChatGPT.app`.

## Claude Code

- The connector runs `claude -p --session-id <uuid>` for the first message and `--resume <uuid>` after that. `--permission-prompts
  none`: nobody is there to answer a question, so what the user's settings would ask about is refused and reported.
- One turn at a time per conversation, at most four conversations at once, one hour per turn. The process and all it starts are
  in a Windows job or a POSIX process group of their own.
- **One writer:** `claudeSpawnFlight` is written before the process starts, with its owner and container. After a restart of the
  connector it is taken away only when both are proved gone, and the sender is told. If that cannot be proved it stays.
- **Moving to the desktop app:** `spawn.py handoff <name>`, in a real terminal. From then on the CLI never writes that conversation
  again, also when the import failed (the user can repeat it). It keeps its ID (`local_<uuid>`). The app does not take a message
  before its first turn there, so the connector asks an open session to wake it, up to four times; after three minutes the sender
  is told that the user has to write something there. The answers are read from the transcript: the message is found by its hash,
  the answer by its ancestry. When that is not clear, nothing is guessed.
- The Windows desktop app brings a CLI that is on no PATH; `claude_cli.command()` finds it.

## DeepSeek Harness as the session that asks

Its host process takes in the answers of conversations it started without an open page (`hosts/dsh/lib/spawn-replies.js`). It uses
the same Auto and reservation as the panel, and changes nothing for other messages.

## Not tried for real

A wake that gets lost; the one-hour limit; a sign-in that expires during a turn; the Codex app closed at the start.

## Antigravity

Its CLI and its app keep separate histories. In a background run the CLI cannot ask, and it says `SUCCESS` although a command was
refused (`denied_actions` tells). `agy agentapi new-conversation` and the sidecar's `startConversation` would make a conversation in
the app, but only from inside it, with the address and token the app gives its sidecars; these are not to be copied out. A probe
on macOS got no further than the workspace: that build offers no way to open a folder as its project. `agy --new-project` writes one
into `~/.gemini/config/projects/`; whether the app shows it is not known. Before an adapter is built, three things have to be seen in the
real app: the new conversation's ID, a second message into the same one, and its final answer with any refusal.
