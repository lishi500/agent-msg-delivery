# Agent Msg Delivery relay

Lets the Agent Msg Inbox on one machine send messages to sessions on another machine. Each team runs its own relay;
it is not a public service. One Python file, standard library only, SQLite for storage.

```
mac: send.py --to codex-0f12ab@win ...  ──HTTPS──▶  relay  ◀──HTTPS (long-poll)──  win: connector.py run
                                                                                     └─▶ win's local inbox
```

- Machines join with a one-time **invite code** and get a **device token**. The relay stores only the token's
  SHA-256.
- Each machine's connector publishes that machine's session names. Other machines address them as
  `session@machine`.
- A message waits on the relay until the receiving connector has put it into the local inbox and acknowledged it.
  Then the relay deletes it. Messages nobody picks up are deleted after 30 days.
- Message ids are chosen by the sender, so a retried send or a lost acknowledgement never adds a message twice.
- The sending machine's name comes from its token, never from the message.
- Once a message is in the local inbox, the usual rules apply: it waits in the session's panel until someone clicks
  **Deliver**, or Auto takes it.

**Phase 1 security:** traffic is HTTPS and every device has its own token, but the relay itself can read the
messages. End-to-end encryption is planned for phase 2. Run the relay only on a machine your team controls.

## Security on a shared server

The installer applies defence in depth for a dedicated `agentrelay` service account. Use a host or VM you control,
restrict ingress to your clients where practicable, and audit the effective firewall. These controls are not a
substitute for isolating the relay from sensitive workloads.

**The relay program:**

- only answers its own JSON API;
- never opens a connection, runs a command or reads a path that a request names;
- uses SQL only with bound parameters, against its own SQLite file.

**Limits, before anything else is done:**

- requests without a valid token are refused before their body is read;
- 20 failed logins or invites from one address block it for 10 minutes;
- at most 64 connections in all and 16 per address;
- 45 s socket timeouts, including during the TLS handshake;
- at most 4 uploads over 1 MB are read at once;
- 1,000 messages / 200 MB undelivered per device, 1 GB in all.

**What the service may do** (set up by `deploy/setup.sh` on Linux with systemd):

| Rule | Effect |
|---|---|
| user `agentrelay`: system user, no shell, no home, no capabilities, `NoNewPrivileges` | cannot become anyone else |
| IPv4 and IPv6 OUTPUT verification for `agentrelay` | only replies on established connections precede the account-wide DROP rule; if the policy is missing or out of order, the relay's pre-start check fails |
| `ProtectHome`, `InaccessiblePaths`, `ProtectSystem=full`, private `/tmp`, `RestrictAddressFamilies` | constrains file and socket access; the service receives a dedicated persistent data directory |
| `MemoryLimit=300M`, `CPUQuota=50%`, 256 open files | bounds service resource use |
| TLS 1.2+; root-owned private key accessible to the dedicated group | clients can pin the certificate's SHA-256 when they join |

Keep `agentrelay` dedicated to this relay. Do not run any other application under that UID. The guard is checked
on service startup and by the installer. Firewall changes outside these scripts must preserve its two first rules in
both OUTPUT chains, or you must stop the relay while changing policy.

## Run it locally (for testing)

```sh
python3 server/relay/relay.py serve --db /tmp/relay.db            # http://127.0.0.1:8787
python3 server/relay/relay.py invite --db /tmp/relay.db           # one code per machine, valid 24 h
```

On each machine (two `AGENT_MSG_DELIVERY_HOME` folders work for testing on one machine):

```sh
python3 ~/.agent-msg-delivery/core/connector.py join --relay http://127.0.0.1:8787 --invite <code> --name mac
python3 ~/.agent-msg-delivery/core/connector.py run                # for a test; on a real machine: autostart install
python3 ~/.agent-msg-delivery/core/send.py --list --all          # sessions here and on other machines
python3 ~/.agent-msg-delivery/core/send.py --to codex-0f12ab@win --file notes.md "claude-review" "please look"
```

Plain `http://` is accepted only for `localhost`. Anything else must be `https://`.

## Device names and display names

A device's **name** (`mac`, `win2`) is its address and its identity: it is part of every `session@device`, and
the relay stamps it on every message from that device. It cannot be changed. If a machine needs another name,
join again with a new invite and revoke the old device. Revoked names stay taken, so nobody else can pick them up
and receive messages meant for the old machine.

A **display name** is a label a device sets for itself, so people can tell machines apart. New values are limited
to 64 UTF-8 bytes after whitespace is trimmed and collapsed into single spaces. Existing values are not migrated.

```sh
python3 ~/.agent-msg-delivery/core/connector.py set-name "Alex's PC"     # "" clears it
```

It is shown after the real name, never instead of it: `codex-0f12ab@win2 (Alex's PC)`. It is never used for
routing. A device that calls itself "mac" still shows as `…@win2 (mac)`. Replying to a sender copied exactly as
shown works, because `send.py` drops the part in brackets.

## Leaving, kicking and the admin device

(The Cloudflare relay, 0.3.0, has replaced this with master, admin and member roles, invites from machines and a web
page; see [../relay-cloudflare/README.md](../relay-cloudflare/README.md). This relay gets the same next.)

Any machine can leave the relay by itself:

```sh
python3 ~/.agent-msg-delivery/core/connector.py leave
```

The relay deletes the device, its published sessions and the messages still waiting for it, and the machine forgets
its `relay.json`. Its token stops working at once. Its name is free again, so the machine (or another one) can join
later under the same name with a new invite.

The device that joined first, and is still in, is the relay's **admin device**. It may remove another machine:

```sh
python3 ~/.agent-msg-delivery/core/connector.py kick <device>
python3 ~/.agent-msg-delivery/core/connector.py status       # "admin: this machine is the relay's admin"
python3 ~/.agent-msg-delivery/core/connector.py directory    # the admin device is marked [admin]
```

A kicked device is cut off at once and its waiting messages are deleted. Unlike leaving, its name stays taken, so
nobody can take it over and receive messages meant for that machine. The admin device cannot kick itself; it leaves.

When the admin device leaves or is removed, admin passes to the next oldest device, in the order they joined.
Nothing is stored about who is admin: it is always the oldest device still in, so it cannot get out of step. A
device that leaves and joins again becomes the newest, not the admin again.

The person who runs the relay keeps the server-side admin below (invites, `devices`, `revoke`), whatever device is
admin.

## Admin

All admin is on the command line, on the relay machine. There is no admin over HTTP.

```sh
relay.py invite  --db relay.db [--hours 24] [--uses 1]
relay.py devices --db relay.db               # marks the admin device ADMIN
relay.py revoke  --db relay.db <device>      # its token stops working at once
```

## Deploying on a Linux server

The managed installer requires Linux, systemd 219+, GNU core utilities, Python 3.7+, OpenSSL with hostname
verification (`-verify_hostname`, 1.0.2+), `iptables` and `ip6tables` with working owner/conntrack/comment matches, and a free TCP port
(1024–65535, default 8790). It refuses to start the relay if either firewall family cannot apply and verify the guard.
On systemd 231+ the relay unit also runs a privileged pre-start firewall check (`ExecStartPre=+`); on systemd 219–230 (such as Amazon Linux 2) the required root firewall unit enforces `add` and `check` before the relay starts. This self-hosted relay is not the
[Cloudflare relay](../relay-cloudflare): it has no web administration, modern roles or `@device` front-desk addresses.

Stage reviewed files together in a private, preferably root-owned directory on the target host. Execute these commands
only after authorizing the target and its ingress policy. From the repository, stage these files:

```sh
stage=$(mktemp -d)
cp server/relay/relay.py server/relay/deploy/setup.sh server/relay/deploy/firewall.sh \
   server/relay/deploy/ownership.sh server/relay/deploy/uninstall.sh "$stage/"
# Transfer the reviewed staging directory to the approved host if needed.
# On that host, from the same staging directory, run:
sudo bash setup.sh --host relay.example.com --port 8790
```

The installer owns code and a checksum receipt in `/opt/agent-msg-relay`, two systemd unit files and its admin
command. It stores the database in `/var/lib/agent-msg-relay` and keeps TLS material in the protected
`/opt/agent-msg-relay/tls` directory. It will not adopt an unowned or edited installation, follow legacy data
file paths as root, or overwrite systemd overrides. Setup stops a recognized existing service before changing code
or policy and prints the TLS fingerprint only after startup checks pass. **Ingress and verification:** `setup.sh` only
configures the service's outbound guard; on cloud hosts (AWS EC2, GCP, Azure, etc.), you must also allow inbound TCP on
the chosen port (default 8790) in the cloud security group / firewall, scoped to your team's clients where practicable.
Always verify `https://<host>:<port>/v1/health` **from another machine** before routing real traffic—connecting to the
public address from the relay host itself does not prove external ingress is open. A failed setup does not automatically roll back code, certificates or SQLite;
if startup was attempted it tries to stop the relay and leaves the firewall guard in place. Check the command error,
managed receipt and systemd state before retrying. If a process was forcibly killed, inspect the stale
`/run/agent-msg-relay-deploy.lock` before clearing it; never clear a live deployment's lock.

**Migration and rollback:** before upgrading an existing relay, stop its service and take a verified, consistent SQLite
backup (use SQLite's backup facility or include any WAL sidecars; do not copy a live database alone). Securely back up
TLS material and deployed files. Legacy installs without a receipt need an explicit, audited migration; take the
backup before removing legacy units or rules and validate the DNS name and certificate pin. The installer will not
copy a key from the old service-owned data folder; have the operator migrate an audited, matching certificate/key
pair into the protected TLS location (directory `0750`, files `0640`, owned by `root:agentrelay`), or issue a new pair
and distribute its new pin securely. The new SQLite migration changes the `sessions` table shape; an earlier relay
that uses a column-less four-value insert cannot publish sessions against this database. For a rollback, stop the
service, restore the matching older code and its pre-migration database backup, and reconcile messages accepted or
acknowledged after that backup. Do not simply replace the code while keeping the upgraded DB.

To remove a **verified** installation, run `sudo bash uninstall.sh` from the reviewed staging directory. It stops
and disables both services, verifies they are inactive before removing managed firewall rules, and removes only
receipt-owned code and unit files. The database, TLS pair, dedicated account and unrelated files are retained. An
explicit `--purge` also removes only the expected database files and protected certificate/key after validating their
ownership and paths, and leaves the dedicated account and unrelated files in place. Use `--purge` during uninstall;
with no receipt remaining the script will not purge retained data in a separate invocation. Back up anything needed
before using `--purge`.

Admin, on the server:

```sh
sudo agent-msg-relay invite [--hours 24] [--uses 1]   # prints the whole join command, pin included
sudo agent-msg-relay devices
sudo agent-msg-relay revoke <device>
sudo journalctl -u agent-msg-relay                    # joins, refused joins, errors; never tokens
```

On each machine, run the printed command with its own `--name`, then `connector.py autostart install`. The invite code is a
secret: send it privately, and it works once.

With a real domain and a CA-signed certificate (for example from a TLS proxy), leave out `--cert-sha256`. The
system's CAs are then used.

## API (v1)

All requests and replies are JSON. Every call except `health` and `join` needs `Authorization: Bearer <token>`.
Configure clients with the final API URL: the relay client does not follow redirects, including when joining.

| Call | What |
|---|---|
| `GET /v1/health` | `{ok, version}` |
| `POST /v1/join` `{invite, name}` | `{device, token}`. Name: `^[a-z0-9][a-z0-9-]{1,31}$`. Revoked names stay taken |
| `GET /v1/me` | `{device, displayName, admin}` |
| `PUT /v1/me` `{displayName}` | sets this device's display name (at most 64 UTF-8 bytes after whitespace normalization, no `@`, no control characters; `""` clears it) |
| `PUT /v1/sessions` `{sessions:[{name, host}]}` | replaces this device's session list (at most 200) |
| `GET /v1/directory` | `{devices:[{name, displayName, admin, sessions:[…]}]}` |
| `POST /v1/messages` `{id, to:"session@device", sender, body, attachments:[{name, data(base64)}]}` | `{id, seq, duplicate}` |
| `GET /v1/inbox?wait=N` | FIFO page of waiting messages, each with `from` and `fromDisplayName` (up to 50 and 32 MiB of encoded JSON; fits one maximum-sized message). Waits up to N seconds, at most 30, if there are none. ACK received IDs to advance. |
| `POST /v1/ack` `{ids}` | deletes those messages, if they were for this device |
| `POST /v1/leave` `{}` | `{left}`. Deletes this device, its sessions and its waiting messages; its name is free again |
| `POST /v1/kick` `{device}` | `{kicked}`. Admin device only (403 otherwise; 400 for itself; 404 if unknown). Revokes that device; its name stays taken |

Limits: 256 KiB of text, 10 files, 5 MiB each, 20 MiB per message, 32 MiB per request. Attachment `data` must be
base64 text; `""` represents an empty file. Older queued messages with missing attachment data retain their text
with a note rather than blocking the queue.

## Tests

```sh
(cd server/relay && python3 -m unittest discover -s tests)     # the relay over HTTP
(cd core && python3 -m unittest tests.test_relay_e2e)          # two machines, real relay process, pinned TLS
```
