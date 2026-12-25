# Design: one machine in several spaces

Status: built 2026-11-24 (steps 1-4); step 5, the idle cost, is being measured.

## The problem

A **space** is one relay: one team, one set of machines, one master. Today a machine joins exactly one. The user
works on several projects with different collaborators, and wants each project in its own space: project A's
collaborators must not see project B's machines, sessions or messages. Their Mac has to be in both.

Several spaces on one Cloudflare account already work (one `wrangler deploy --name …` each). What is missing is the
machine side:

- `~/.agent-msg-delivery/relay.json` holds one relay; `connector.py` serves one relay; there is one login item.
- `shared` is one flag per session: shared means shared everywhere. Two spaces with today's code would show project
  A's collaborators every session shared for project B.
- There is one front desk per machine, so `@mac` in project A and `@mac` in project B land in the same session.
- `session@machine` names a machine by its name on the one relay. In two spaces, `win2` may be two different
  machines.

## What stays the same

- **The relay and its API.** A space is still one relay; nothing in `server/relay-cloudflare` or `server/relay`
  has to change, and machines on older versions keep working. A space can be a Cloudflare relay or a self-hosted
  one.
- **The inbox.** One inbox per machine, one panel per session, the same delivery rules (Deliver, Auto, attachments).
- **One connector, one login item, one lock.** It serves every space the machine joined.
- **A machine in a single space works and reads exactly as today.** The space name appears only once there are two.

## The model

### Spaces on this machine

Each joined space gets a short local name, chosen at join (`--space projecta`; by default the first part of the
relay's host name, e.g. `agent-msg-projecta` → `projecta`). It is only this machine's label for the relay.
Settings move to one file per space:

    ~/.agent-msg-delivery/spaces/projecta.json      {url, device, token, ca?, joinedAt}
    ~/.agent-msg-delivery/spaces/clientb.json

The existing `relay.json` becomes the first space at the first run of the new code (moved, not copied; the token
stays readable by the user only). `AGENT_MSG_DELIVERY_RELAY_CONFIG` keeps working for tests (it is a single-space
machine).

The machine name can differ per space (`mac` in one, `alex-mac` in another), as can the display name and the role
(master in its own project, member in a client's).

### Who can reach a session: per space

Today's visibility (local / replies only / shared / front desk) applies **per space**. In the store, a session's
`shared` flag becomes a set of spaces:

    "sharedIn": ["projecta"]             (was "shared": true)
    "repliesUntil": {"clientb": 1795…}   (was one time stamp)

- `connector.py share <session> --space projecta` (`--off` to stop). The pane's "Who can reach it" shows one switch
  per space. The agent's `set_sharing` tool takes a `space`.
- **Nothing is shared into a space by default.** A session that was shared before the upgrade stays shared in the
  space it was shared in (the first space). Joining a new space shares nothing.
- **Replies only stay in their space.** A session that writes to `x@win2.clientb` can be answered through
  `clientb` for 7 days. Nobody in `projecta` can reach it because of that.
- The one-line summary is the same everywhere. It goes only to the spaces where the session is shared.

### Front desk: per space, with a machine default

    "frontDesk": {"*": t1, "clientb": t2}

- `*` is the machine's default front desk: today's front desk becomes it, and the claim rules stay as they are
  (claimed, not overwritten; first panel takes a free one; the loser is told).
- A space without its own front desk uses the default. `connector.py front-desk <session> --space clientb` gives
  that space its own; `--space clientb --release` goes back to the default.
- The relay of each space hears only that space's front desk. A session is never the front desk of a space it is
  not meant for unless the default is used. The Team tab shows only who answers `@machine` in the space shown,
  whichever way it got there.

### Addresses

    review@win2              the only machine called win2 in the spaces this machine joined
    review@win2.clientb      win2 in the space this machine calls clientb
    @win2.clientb            its front desk

Machine names cannot contain dots, so the `.space` part is unambiguous. `send.py` picks the space like this:

1. `.space` given: that space.
2. Otherwise, the spaces whose directory has that machine. One: that space. Several: refused, naming them
   ("win2 is in projecta and clientb: write review@win2.projecta or review@win2.clientb").
3. Replying keeps the space: a relayed message's sender is shown as `codex-0f12ab@win2.clientb (Alex's PC)` once
   the machine has two spaces, so copying the sender as the address answers through the right space.

The space part is local: other machines never see it. They see this machine under the name it has in their space.

### The connector

`connector.py run` starts one thread per space. Each thread publishes that space's session list
(`store.published(space)`) every minute and long-polls that space's inbox. Each message is routed with
`store.route(name, space)` and keeps `origin.space`. The threads share the store (file-locked, as today) and one
log, and one space failing (401, network) does not stop the others. A removed machine's space is marked "left"
and its thread ends. `run --once` and the tests keep working on one space.

### Commands

    connector.py join --relay … --invite … --name … [--space projecta]   # adds a space; never replaces one
    connector.py spaces                                                   # each space: url, machine name, role, front desk
    connector.py leave --space clientb
    connector.py status | directory | invite | invites | kick | role | set-name | web   [--space …]
    connector.py share <session> --space … [--off]
    connector.py front-desk <session> [--space …] [--take-over | --release]
    send.py --list --all                                                  # grouped by space

A command that needs one space takes `--space`. With one space joined it can be left out; with several it is
required, and the refusal lists the spaces. `join --force` (replace the relay) goes away: joining adds a space, and
`leave --space` removes one.

### The pane (Claude Code) and the other panels

- **Inbox:** a remote message's badge shows its space when the machine has two ("↗ win2 · clientb").
- **Team:** one section per space: its machines and their sessions, its front desk, invites (for master or admin),
  and this machine's role there.
- **Settings → Who can reach it:** a switch per space, plus front desk per space.
- **Tools:** `inbox_status` lists the session's visibility per space; `set_sharing` and `claim_front_desk` take an
  optional `space` (required with several).
- The Codex, Cursor, Antigravity and dsh panels only show messages, so they need nothing beyond the sender text.

### doctor.py

One "relay" check per space, plus the connector, autostart and front desk checks per space. It warns when a session
is shared in more than one space ("review is shared in projecta and clientb: both see its summary"), since that is
the case most likely to be a mistake.

## Cost of several spaces on one Cloudflare account

The free plan's daily limits are per account. One relay keeps its Durable Object busy with long-polls: up to about
10,800 of the 13,000 GB-s a day. **Two always-on spaces on a free account go over** and fail until 00:00 UTC.
Options, independent of the design above:

1. **Workers Paid** (from $5 a month): enough for many spaces. Nothing to build.
2. **One Worker for all spaces:** `/s/<space>/v1/…` with one Durable Object per space (`idFromName(space)`), each
   space with its own owner token. One deploy and one URL to keep updated instead of one per space. It does not lower
   the cost by itself.
3. **Lower the idle cost:** the connector polls every 30-60 s without long-polling, or holds a hibernatable
   WebSocket (the object is not billed while it waits). Polling costs delivery delay. WebSocket needs a small client
   written with the standard library only. Before choosing, measure what one idle space really costs per day.

Chosen: (3). Measure first, then lower the idle cost; Workers Paid stays the fallback.

Done in relay 0.6.0 (2026-11-26), after two spaces on one account ran out on 2026-11-25: the long-poll waits in the
Worker, which asks the Durable Object every 15 s, so the object sleeps between asks. No connector change; messages
take up to 15 s. Requests are now the limit: about 12,000 a day per machine and space against 100,000 (the relay
README, "Limits and the free plan"). Relay 0.7.0 (2026-12-23) added the hibernating WebSocket, as a doorbell: about
1,700 requests a day, delivery at once, and long-polling as the fallback and for connectors not updated yet.

## Migration

At the first run of the new code (connector, `send.py`, the bridge, whichever comes first, under the store lock):

- `relay.json` → `spaces/<name>.json`, `<name>` from the relay URL.
- `shared: true` → `sharedIn: [<first space>]`, `shared: false` → `sharedIn: []`, absent stays absent (the name
  rule still decides, for the first space only).
- `repliesUntil: t` → `{<first space>: t}`; `frontDesk: t` → `{"*": t}`.
- Older code reading the new state: the old keys are written too while there is only one space, so going back a
  version on a single-space machine is safe. With several spaces, old code is refused with a clear message.

## Tests

- Store: per-space visibility and replies, a session shared in A is not in B's list, front desk fallback and
  override, migration of old state both ways.
- Connector: two in-process relays (the test relay already runs locally): a message in each, a 401 in one does not
  stop the other, routing to each space's front desk, `origin.space`.
- `send.py`: address resolution (unique, `.space`, ambiguous refused), replying through the sender's space.
- Pane: per-space switches and team sections, tools with and without `space`.
- Both relays unchanged: their suites must pass untouched.

## Decisions (2026-11-24)

1. Address form: `review@win2.clientb`; the space part is needed only when the machine name is ambiguous.
2. Front desk: one per space, falling back to the machine's default front desk.
3. Hosting: first measure what an idle space costs per day on Cloudflare, then lower it (polling or a hibernating
   WebSocket) so several spaces fit the free plan. Workers Paid stays the fallback.

## Steps

1. Store and migration (per-space visibility, replies, front desk) with tests.
2. Space files and the connector's threads; commands with `--space`.
3. `send.py` addresses and listing; doctor.
4. Claude Code pane and tools; the invite text and docs (`agent-setup.md`, `reaching-sessions.md`).
5. Measure an idle space's daily cost, then lower it (decision 3). Done: relay 0.6.0 waits in the Worker, 0.7.0
   rings a hibernating WebSocket.
