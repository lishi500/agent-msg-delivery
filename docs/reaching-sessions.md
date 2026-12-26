# Who other machines can reach

A machine joins a relay once: one invite, one machine name (`mac`), one token in `~/.agent-msg-delivery/relay.json`.
Sessions never join and hold no token. The connector (`connector.py run`) is the machine's only door: it tells the
relay which sessions may be reached, takes messages for this machine, and hands each one to the right session's
inbox. The relay checks that a message comes from `mac`; the session part of a sender (`claude-1a2b3c@mac`) is the
name the sending session gives itself.

## Four kinds of session

| Kind | Listed for other machines | Can be reached | How it gets that way |
|---|---|---|---|
| **Local only** | no | no | the default for a session with an automatic name (`dsh-0000c3`, `claude-1a2b3c`) |
| **Replies only** | no | yes, for 7 days | it sent a message to another machine (`send.py --to x@win <its own name> ...`), so the answer gets through |
| **Shared** | yes, with its summary and online / away | yes | someone shared it: the pane's Team or Settings tab, or `connector.py share <session>` |
| **Front desk** | yes, as `@mac` | yes | one per machine: the first session that opens its panel, or claimed (below) |

The relay refuses a message for a session the machine does not publish, so a local session really cannot be reached.
A new name does not share a session by itself. Sessions named before this rule existed (no automatic name, such as
`win-claude`) start shared, so existing addresses keep working.

## Where a message for this machine lands

| Sent to | Lands in |
|---|---|
| `review@mac`, a shared, front desk or replies-only session | that session only; only it can deliver it |
| `@mac`, the machine itself | the front desk |
| a session that is gone, renamed or no longer shared (a message already on its way) | the front desk, with a first line saying where it was sent and why |
| a relay notice (a machine joined, left, was removed) | the front desk |
| any of the three above, with no front desk | every session's panel, marked "Not addressed to a session"; the first Deliver wins, Auto never takes it |

## The front desk is claimed, not overwritten

- **The first session takes it.** With no front desk, the first session that opens its Agent Msg Inbox panel becomes it.
  On a machine that just joined, that is the agent that followed the invite.
- **An agent claims only a free desk.** `claim_front_desk` (Claude Code tool) or `connector.py front-desk <session>`
  is granted when there is no front desk or the holder has been away for 24 hours; otherwise it is refused with who
  holds it ("the front desk is review (online)"). An agent only claims for its own session.
- **A person always can.** Picking another session in the pane replaces the holder after a confirmation;
  `connector.py front-desk <session> --take-over` does the same from a terminal, only when the user says so.
- **The holder lets go.** `release_front_desk` (optionally `pass_to` another session) or
  `connector.py front-desk <session> --release [--to <other>]`. After a release the next session to open its panel
  takes it, not the one that let go. Choosing "no front desk" keeps it empty.
- **Nobody is left guessing.** The session that loses the desk gets a message saying who took it and how; the Team
  tab shows the holder, since when, who set it (you, its agent, a command, automatically) and the last changes.

## What agents do themselves

The Claude Code plugin gives the model `inbox_status`, `set_summary`, `claim_front_desk`, `release_front_desk` and
`set_sharing` (this session only). When an agent shares its session, the person gets a toast and the panel says
"shared by its agent"; one click on Local only undoes it. Other hosts' agents use the `connector.py` commands below.

## What each session works on

Every session has a one-line summary (at most 140 characters). Other machines see it next to shared sessions; the
Team tab shows it for the front desk and for other machines' sessions. Set it in the pane (Settings, "What it works on"), with
`connector.py describe <session> "..."`, or let the agent keep it current: the Claude Code plugin gives the model a
`set_summary` tool.

## When a session ends

- A session's panel keeps it **online** (seen in the last 2 minutes); otherwise other machines see it as **away**.
  Messages for an away session wait in its inbox and show when it opens again.
- A session not seen for 7 days is no longer published, and a front desk not seen for 7 days stops being one; the
  next session that opens its panel takes it (after 24 hours away an agent may already claim it).
- An agent that finishes its work should release the front desk (or pass it on) and stop sharing itself.
- Stopping sharing takes a session off the relay at once; anything already sent to it goes to the front desk.
- Renaming a shared session frees the old address the same way; the front desk can tell the sender the new name.

## Several spaces

A machine can be in several relays ("spaces", see [design-spaces.md](design-spaces.md)). Everything above holds
**per space**: a session is local, replies only, shared or front desk in each space separately; nothing is shared in
a space that was just joined. The machine's front desk serves every space that has none of its own (listed there
without its summary unless shared there); a space can have its own (`front-desk <session> --space <space>`), or none.
Address a machine that is in two of your spaces as `session@machine.space`.

## Interrupted delivery

A delivery is reserved before it reaches the receiving host. If the host exits before saving the result, an
abandoned reservation appears as **Outcome unknown** the next time the inbox is read after its one-hour deadline.
It is never moved back to
Waiting or retried by Auto, with one exception: a message handed to a Claude session that the desktop app was just
stopping is queued again (within 2 hours, at most twice) when that conversation's own record shows it never arrived.
Check the receiving conversation before sending a new copy. A confirmed result can be
recorded again without submitting the message again.

## Commands

    python3 ~/.agent-msg-delivery/core/connector.py sessions                      # who can reach what, summaries, front desk
    python3 ~/.agent-msg-delivery/core/connector.py bind <name> --space <space>       # give the conversation this runs in (Claude Code, Codex) a name: messages enter it
    python3 ~/.agent-msg-delivery/core/connector.py register <name> [--host claude]   # an address for a session with no panel: messages only wait there
    python3 ~/.agent-msg-delivery/core/connector.py inbox <name> [--done <id> ...]   # what waits for it; --done: handled
    python3 ~/.agent-msg-delivery/core/connector.py share <session> [--off]
    python3 ~/.agent-msg-delivery/core/connector.py describe <session> "what it works on"
    python3 ~/.agent-msg-delivery/core/connector.py front-desk <session> [--take-over]     # refused while held, unless --take-over
    python3 ~/.agent-msg-delivery/core/connector.py front-desk <session> --release [--to <other>]
    python3 ~/.agent-msg-delivery/core/connector.py front-desk --clear                     # no front desk, and none taken by itself
    python3 ~/.agent-msg-delivery/core/send.py --list --all                       # other machines: @front desks, shared sessions
    python3 ~/.agent-msg-delivery/core/send.py --to @win <your session> "..."     # the other machine's front desk
    python3 ~/.agent-msg-delivery/core/connector.py spaces                        # several relays: their local names
    ... share|front-desk|register|status|directory|invite|kick|leave ... --space <space>

Cloudflare supports `@machine`, summaries and reply-only sessions from 0.4.0. Self-hosted Relay 0.2.1 supports reply-only privacy and exact `session@machine` addresses, but not `@machine`, summaries on the relay, or Web admin. Updated clients avoid publishing unlisted sessions to a relay that does not advertise or is not known to support reply-only privacy.

## Sender labels and Display Name

Inbox cards prefer the sending machine’s Display Name, then the short sender name. The source marker is informational, not a link. Messages delivered to an agent still carry the full sender address (and the Display Name when provided), so replying uses the same route as before.

A machine’s Display Name is a per-space label, not an address. After whitespace normalization it can be at most **64 UTF-8 bytes** (for example, 64 ASCII letters, 21 typical Chinese characters, or 16 four-byte emoji). Empty clears it. Existing messages are not rewritten. Older deployed relays may still enforce their previous 40-character limit until upgraded.
