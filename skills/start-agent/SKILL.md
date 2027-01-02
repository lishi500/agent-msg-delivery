---
name: start-agent
description: Start a new Codex or Claude Code conversation on this computer for a task, which writes its answers back into this conversation, takes corrections in the same conversation, and can be opened by the user. Use when the user asks to bring in, open or start another Codex or Claude ("拉一个 Codex 来做…", "再开个 Claude 对话") that they can also see and talk to, or work that goes back and forth. For one task whose result is only collected once, dispatch-local-agents is enough.
---

# Start another conversation and work with it

Needs Agent Msg Delivery on this computer (`~/.agent-msg-delivery/core/spawn.py`), and for `codex` the Codex desktop app,
for `claude` the Claude Code CLI (the one in the Windows desktop app counts), signed in. Use `python3` where `python` is not
Python 3.

```bash
python ~/.agent-msg-delivery/core/spawn.py codex --cwd "<folder>" --task-file "<file>"
python ~/.agent-msg-delivery/core/spawn.py claude --cwd "<folder>" --task-file "<file>"
```

1. **Folder:** the one the user named, else the project you are working in. It is given as a full path.
2. **Task:** write it to a file. The new conversation does not see this one, so say what to do, which files matter, what
   "done" means, where to save results, and what to answer. It is told how to answer; you need not explain that.
3. **Run it** and tell the user the name, how to open it and the access it has, as printed. It works with the user's own
   settings for that app, which may be full access: say so.
4. **Then go on or end your turn.** The answer comes into this conversation by itself, as a message. Do not poll and do not
   sleep. Nothing is done before that message is here.
5. **Check the result yourself** (open the picture, look at the diff, run the test) before you tell the user it is done.
6. **Corrections go to the same conversation:** `send.py --to <name> <your session> "..."`, as printed. Do not start a second
   one for them. The user can write in that conversation too; what they say there counts.

**Opening it:** a Codex conversation is in the Codex app from the start. A Claude one runs in the background, one turn per
message; when the user wants to see it, they run `spawn.py handoff <name>` in their own terminal after its first answer, and
it goes on in the Claude desktop app.

If it says `NOT STARTED`, nothing was made: tell the user the reason it gives. `ALREADY STARTED` means this very task is
there already; use `--new` only if the user wants it done a second time. When no answer comes:
`spawn.py status <name>` says whether it waits, works, failed or stopped without answering. A notice that something was
declined, failed or interrupted is not an answer, and nothing was tried again.

Auto is on in the new conversation: every session on this computer reaches it without a click. In this one, only its answers
come in by themselves, unless the user had switched Auto on here before.
