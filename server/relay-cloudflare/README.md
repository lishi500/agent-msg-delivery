# Agent Msg Delivery relay on Cloudflare

The same relay as [`server/relay`](../relay), running on Cloudflare Workers with one SQLite-backed Durable Object.
It has the same API, so the connector, `send.py` and display names work unchanged. Use it when the team has no
server of its own.

|  | `server/relay` (your server) | `server/relay-cloudflare` |
|---|---|---|
| Certificate | self-signed; clients pin it (`--cert-sha256`) | real (`*.workers.dev` or your domain); no pin needed |
| Admin | `sudo agent-msg-relay …` on the server | `admin.py` with the `ADMIN_TOKEN` secret |
| Cost | the server | Cloudflare's free plan covers a small team (see below) |

Phase 1 security is the same on both: HTTPS and per-device tokens, but the relay can read the messages.

## Deploy (about five minutes)

A person does one thing: signs up for or signs in to Cloudflare, on the page that `deploy.py` opens in the browser. An
agent can do the rest, following [docs/agent-setup.md](../../docs/agent-setup.md), step 4b. Needs Node 22.12+ and npm.

```sh
cd server/relay-cloudflare
python3 deploy.py --join <this machine's name>       # Windows: python deploy.py ...
```

`deploy.py` does all of it on Windows, macOS and Linux, and joins this machine as the master. When nobody is signed in to
Cloudflare it opens the sign-in page and waits up to 8 minutes. A new account also needs a `workers.dev` name: run by an
agent, it gets one by itself (`agent-msg-…`); otherwise open "Workers & Pages" in the dashboard once. `--name agent-msg-<space>` makes another relay; `--upgrade`
updates one and keeps its machines, messages and token. The same by hand, in a Unix shell:

```sh
npm install                                   # wrangler, locally in this folder
npx wrangler login                            # a person: browser sign-in to Cloudflare
npx wrangler deploy                           # prints https://agent-msg-relay.<account>.workers.dev
(umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" > ~/.agent-msg-delivery/cloudflare-admin-token)
tr -d '\n' < ~/.agent-msg-delivery/cloudflare-admin-token | npx wrangler secret put ADMIN_TOKEN
```

The admin token stays in `~/.agent-msg-delivery/cloudflare-admin-token` (readable by you only). Then invite each machine:

```sh
export AGENT_MSG_DELIVERY_ADMIN_TOKEN=$(cat ~/.agent-msg-delivery/cloudflare-admin-token)
python3 admin.py --url https://agent-msg-relay.<account>.workers.dev invite        # prints the join command
python3 admin.py --url https://agent-msg-relay.<account>.workers.dev devices
python3 admin.py --url https://agent-msg-relay.<account>.workers.dev revoke <device>
```

The first machine to join becomes the master and invites the others with `connector.py invite` (below). On each
machine its agent follows the invitation: `connector.py connect <conversation> --relay … --invite … --machine <this-machine>`,
which joins, starts the connector, and is done only when it prints `CONNECTED`
([agent-setup.md, step 4](../../docs/agent-setup.md#4-join-a-relay-to-reach-other-machines)).

After `wrangler deploy`, check that the new code is live: `/v1/health` reports the relay's version. On 2026-11-20
the running Durable Object kept answering with the old code for two to five minutes after deploys that reported
success (the connectors' long-polls kept it busy; since 0.6.0 they no longer do, and the 0.6.0 deploy was live at
once). Wait for the new version before testing.

## Roles: master, admins, members

Every machine is the **master**, an **admin** or a **member**.

| | master (one) | admin | member |
|---|---|---|---|
| send, receive, set its own display name, leave | yes | yes | yes |
| invite | admins and members | members | no |
| see and cancel open invites | all | see all, cancel its own | no |
| kick | admins and members | members | no |
| make a member an admin, or an admin a member | yes | no | no |
| hand master over | yes | no | no |
| notice when a machine joins, leaves or is removed | yes | yes | no |

- The first machine to join an empty relay is master.
- The master hands over with `connector.py handover <machine>`; that machine runs `connector.py accept-master`
  within 24 hours, and the old master becomes an admin. The master cannot leave while others are in; it hands over
  first. The new master and the admins get a notice that **the relay still runs on the Cloudflare account of whoever
  deployed it**: that account can read messages while they wait on the relay, change its code and shut it down.
  Anyone who does not want that sets up their own relay and moves; staying is their call.
- A kicked machine's name stays taken. A machine that leaves frees its name.
- Notices are inbox messages from `relay`, not addressed to a session: deliver them by hand from any panel.
- The owner (the admin token, `admin.py`) is above all three: `admin.py role <machine> master|admin|member`, for
  example when the master's machine is lost. If the master is removed some other way, the oldest admin, else the
  oldest member, becomes master.

```sh
python3 ~/.agent-msg-delivery/core/connector.py status                  # role:    master / admin / member
python3 ~/.agent-msg-delivery/core/connector.py role win2 admin         # master only
python3 ~/.agent-msg-delivery/core/connector.py kick <machine>
python3 ~/.agent-msg-delivery/core/connector.py handover <machine>       # then, on that machine: connector.py accept-master
```

## Inviting a machine

The master or an admin runs `connector.py invite [--role member|admin] [--hours 24] [--note "their email"]`, or
uses the web page. Either prints **a message for the invitee to paste to their coding agent**: it says what to install,
asks the user for the names, and contains the exact `connector.py connect` command, which checks each step and says
`NOT CONNECTED` until a message has entered the invitee's conversation. The message also has a link to a page (`/join#<invite>`) with the same text and a copy button.

Send it privately. The web page offers, depending on the browser: Share… (phones), your email app (with the address
from the note filled in), copy the message, copy just the link, or select the text by hand. The relay itself does not
send email: on the free plan Cloudflare can only email addresses verified in your own account.

`connector.py invites` lists open invites; `connector.py invites --cancel <id>` cancels one.

## Which sessions other machines see

From 0.4.0 a connector publishes only the sessions other machines may reach: its front desk (addressed as
`@machine`), shared sessions with a one-line summary and online / away, and reply-only sessions (reachable, not listed).
Older connectors publish every recent session, all listed. `POST /v1/messages` accepts `to: "@machine"`; any other
session must be published or the relay answers 404. See [docs/reaching-sessions.md](../../docs/reaching-sessions.md).

## The web page

`connector.py web` prints a one-time link to `https://<relay>/admin`, valid for 5 minutes. It signs that browser in
as this machine, with its role, for one hour: machines, roles, kick, hand over, your display name, invites. The web
session can manage the relay but cannot read or send messages. The pages show the relay's data as text only, under a
strict Content-Security-Policy. Links and browser sessions end when the device leaves or is revoked; joining again
with the same name does not restore them. Web links and sessions issued before credential-generation binding also
need to be renewed with `connector.py web` (device credentials are unchanged). Use the relay's final URL directly:
the client and owner CLI reject redirects.

A machine's display name is a label, not its routing address. The web editor and `PUT /v1/me` accept up to
64 UTF-8 bytes after trimming and collapsing whitespace; `@` and control characters are not allowed. Leaving the
field blank clears it. Existing stored labels are not migrated.

Cloudflare blocks requests with Python's default User-Agent (`Python-urllib`, answered 403). The connector,
`send.py` and `admin.py` send their own; if you script against the relay yourself, set a User-Agent.

## Several spaces on one Cloudflare account

Each team or project can have its own relay (a **space**): its own address, machines, master, invites and data,
and none of them sees the others. Deploy once per space with its own name and admin token:

```sh
npx wrangler deploy --name agent-msg-clientb       # https://agent-msg-clientb.<account>.workers.dev
(umask 077; python3 -c "import secrets; print(secrets.token_urlsafe(32))" > ~/.agent-msg-delivery/cloudflare-admin-token-clientb)
tr -d '\n' < ~/.agent-msg-delivery/cloudflare-admin-token-clientb | npx wrangler secret put ADMIN_TOKEN --name agent-msg-clientb
```

A machine joins as many spaces as it needs (`connector.py join … --space clientb`; see
[docs/agent-setup.md](../../docs/agent-setup.md), "Several spaces"). Updating means deploying each name again.

**Cost:** the free plan's daily limits are for the whole account. Since 0.6.0 a waiting connector no longer keeps
a space's Durable Object awake, so several spaces fit; what limits them now is the number of requests, few since the WebSocket of 0.7.0 (below).
Workers Paid removes the concern.

## Limits and the free plan

The limits are the same as the self-hosted relay: 256 KiB of text, 10 files of 5 MiB each, 20 MiB per message,
1,000 undelivered messages / 200 MiB per device, 1 GiB in all, and 20 failed logins per IP per 10 minutes. Cloudflare
handles connections and TLS. Attachments require base64 text (an empty string is a real empty file). Inbox replies are
FIFO pages of up to 50 messages within a 32 MiB encoded JSON budget, including enough room for one maximum-sized
message. Connectors acknowledge the delivered IDs to advance.

The whole team is one Durable Object. Cloudflare bills it for wall-clock time while it holds a request or a timer.
Up to 0.5.0 a connector's long-poll waited inside the object, which kept it awake around the clock: about 11,000 GB-s
a day of the free plan's 13,000, so a second space on the same account ran out (it did on 2026-11-25).

**Since 0.7.0 a connector waits on a WebSocket** (`GET /v1/socket`, `openSocket` in `src/index.js`,
`core/relay_socket.py`). It is only a doorbell: the relay rings it when a message arrives, and the connector then
fetches and acknowledges the message over HTTPS as before. A lost ring or connection therefore never loses a message.

- The sockets hibernate: the object sleeps while they are open and is not billed. Opening one is a request; what the
  relay sends, and pings, are free (checked against Cloudflare's pricing page on 2026-12-23).
- A message arrives in well under a second (measured on 2026-12-23, also after 45 s of silence and right after a deploy).
- The connector pings after 25 s of silence and gives up a dead connection after 10 s more. It then connects again at
  once if the socket had worked for a minute, else after 5 s, 10 s, ... up to 5 minutes, and long-polls meanwhile. It
  looks in the inbox after every connect and every 10 minutes.
- `connector.log` says `waiting on a WebSocket`, or `no WebSocket (...); polling until it works`.
- Both sides need the new version; any other combination long-polls. The self-hosted relay has no WebSocket.

**The long-poll** waits in the Worker since 0.6.0 (`waitInWorker`): it asks the object for messages, and while there
are none asks again every 15 s (`CHECK_EVERY`) until the connector's wait runs out. The object sleeps in between, but
a message can take up to 15 s to arrive.

**Rows written** have their own limit, 100,000 a day per account. Up to 0.7.3 every machine's session list was written
again every minute, 3 rows per session: 11 shared sessions of one machine used half of the limit, and on 2026-12-25 one
account reached 90%. Since 0.7.4 the relay writes only the sessions that changed, and one row for the times: about 1,440
rows a day per machine and space, however many sessions there are.

**Requests** have a limit of 100,000 a day per account too. By calculation, per machine and space:

| | requests a day |
|---|---|
| WebSocket | about 1,700: the session list every minute (1,440), a look in the inbox every 10 minutes, health |
| long-poll, connector of 2026-12-23 or later | about 15,000 on relay 0.6.1 and later, 12,000 on 0.6.0 |
| long-poll, older connectors | up to 18,000: they also ask for the relay's version every minute |

A machine with reply-only sessions asks for the relay's version once a minute more (1,440). On the free plan, going
over the daily limit makes requests fail until 00:00 UTC; messages wait on the senders' side and are retried.

## Test locally

`wrangler dev` runs the Worker in workerd, the same runtime as Cloudflare, with a local SQLite store.

```sh
cd server/relay-cloudflare && npm install
python3 -m unittest discover -s tests       # API, attachments in chunks, long-poll, admin, real connector
# Windows: set PYTHONUTF8=1 first
```
