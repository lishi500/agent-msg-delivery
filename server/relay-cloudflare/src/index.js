// Agent Msg Delivery relay on Cloudflare Workers.
//
// The same HTTP API (v1) as server/relay/relay.py, so the connector, send.py and relay_client.py work unchanged.
// Cloudflare serves it over HTTPS with a real certificate (*.workers.dev or your own domain), so clients join without
// --cert-sha256. All state lives in one SQLite-backed Durable Object: the team's relay.
//
// Differences from relay.py, because there is no server shell:
// - Admin (invite, devices, revoke) is HTTP under /v1/admin/, allowed only with the ADMIN_TOKEN secret
//   (`npx wrangler secret put ADMIN_TOKEN`). Without that secret, admin is switched off. Use admin.py.
// - Attachments are stored in 1 MB chunks (a SQLite row is limited in size).
// - A connector may wait on a WebSocket (GET /v1/socket) that rings when something arrives, instead of long-polling.
// - Cloudflare handles connections and TLS; the relay still limits failed logins per IP, long-polls per device,
//   and how much waits undelivered.
//
// Roles. Every device is the master, an admin or a member:
// - master (exactly one while any device is in): kicks admins and members, makes members admins and back, invites
//   admins and members, and may hand master over to another device, which must accept. The first device to join an
//   empty relay becomes master. The master cannot leave while other devices are in; it hands over first.
// - admin: kicks members and invites members.
// - member: sends and receives, sets its own display name, leaves.
// If the master is removed by other means (the ADMIN_TOKEN owner), the oldest admin, else the oldest member, becomes
// master. Whoever owns the Cloudflare account (ADMIN_TOKEN) stays above all of this; a handover notice says so.
// The master and admins get a notice (an unaddressed inbox message from "relay") when a device joins, leaves or is
// removed. Leaving frees the name; a kicked or revoked name stays taken.
//
// Web pages: /join#<invite> explains an invite and shows the text to paste to an agent; /admin#login=<code> is the
// management page, opened with a one-time link from `connector.py web` (POST /v1/web/link), valid 5 minutes, which
// becomes a 1-hour web session that can manage but not read or send messages.

import { adminPage, joinPage } from './pages.js'
import { bindProbePeer, handleProbe, initProbes, PROBE_PATH, purgeProbes } from './onboarding-probes.js'

const VERSION = '0.7.4'
const CAPABILITIES = { inboxSocket: true, replyOnly: true, frontDesk: true, webAdmin: true, ackReceipts: true, onboardingProbes: true }
const RANK = { member: 1, admin: 2, master: 3 }
const RESERVED_NAMES = new Set(['relay', 'admin', 'master', 'owner'])
const MAX_NOTE = 200
const HANDOVER_TTL = 24 * 3600
const WEB_LINK_TTL = 300
const WEB_SESSION_TTL = 3600
const DEFAULT_CLIENT_REPO = 'https://github.com/lishi500/agent-msg-delivery'
const NAME_RE = /^[a-z0-9][a-z0-9-]{1,31}$/
const SESSION_RE = /^[a-z0-9][a-z0-9-]{1,63}$/
const SPACE_RE = /^[a-z0-9][a-z0-9-]{0,31}$/
const MSG_ID_RE = /^[0-9a-f]{12,32}$/
const FILE_NAME_RE = /^[^/\\:\x00]{1,128}$/u
const B64_RE = /^[A-Za-z0-9+/]*={0,2}$/
const UNPAIRED_SURROGATE = /[\uD800-\uDFFF]/u
const MAX_REQUEST = 32 * 1024 * 1024
const MAX_SMALL_REQUEST = 1024 * 1024
const MAX_JOIN_REQUEST = 8 * 1024
const MAX_BODY = 256 * 1024
const MAX_FILES = 10
const MAX_FILE = 5 * 1024 * 1024
const MAX_FILES_TOTAL = 20 * 1024 * 1024
const MAX_SESSIONS = 200
const MAX_SUMMARY = 140
const MAX_WAIT = 30
// A long-poll waits in the Worker, not in the Durable Object: Cloudflare bills a Durable Object for wall-clock time
// while it holds a request or a timer (a connector waiting around the clock kept it awake all day: ~11,000 of the
// free 13,000 GB-s per relay). The Worker asks the object for messages every CHECK_EVERY seconds instead; each ask
// takes milliseconds and the object sleeps in between. A message can take up to CHECK_EVERY seconds to arrive.
// Connectors since relay 0.7.0 wait on a WebSocket instead (openSocket); this stays for older ones and as the fallback.
const CHECK_EVERY = 15
const MAX_INBOX_BYTES = 32 * 1024 * 1024 // includes escaped JSON and base64; fits one maximum-sized message
const INBOX_EMPTY = 'X-Agent-Msg-Inbox-Empty'
const MAX_DISPLAY_NAME_BYTES = 64
const KEEP_UNACKED = 30 * 24 * 3600
const KEEP_ACK_RECEIPTS = 7 * 24 * 3600
const MAX_ACK_RECEIPTS = 50_000
const MAX_WAITS_PER_DEVICE = 4
const MAX_SOCKETS_PER_DEVICE = 4
const MAX_PENDING_PER_DEVICE = 1000
const MAX_PENDING_BYTES_PER_DEVICE = 200 * 1024 * 1024
const MAX_STORE_BYTES = 1024 * 1024 * 1024
const FAILURES_ALLOWED = 20
const FAILURE_WINDOW = 600
const CHUNK = 1000000 // characters of base64 per stored chunk
const LAST_SEEN_EVERY = 60 // seconds; fewer SQLite writes (the free plan allows 100,000 a day)
const SESSION_ONLINE_SECONDS = 120 // match the local Inbox store's online/away threshold
const SESSION_MAX_FUTURE_SKEW = 30

// Presence comes from the host's observation time, not publication time or the
// connector's last request. Clamp modest clock skew; reject larger skew.
function sessionSeen(seen, publishedAt) {
  return typeof seen === 'number' && Number.isFinite(seen) && seen > 0 && seen <= publishedAt + SESSION_MAX_FUTURE_SKEW
    ? Math.min(seen, publishedAt) : null
}

function sessionPresence(seen, at) {
  return seen === null ? 'unknown' : at - seen < SESSION_ONLINE_SECONDS ? 'online' : 'away'
}

class Fail extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

const now = () => Date.now() / 1000
const chars = s => [...s].length
const json = (status, data) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  })

async function sha256Hex(data) {
  const bytes = typeof data === 'string' ? new TextEncoder().encode(data) : data
  const digest = await crypto.subtle.digest('SHA-256', bytes)
  return [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('')
}

function randomHex(n) {
  return [...crypto.getRandomValues(new Uint8Array(n))].map(b => b.toString(16).padStart(2, '0')).join('')
}

function randomToken() {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function decodeBase64(data) {
  if (typeof data !== 'string' || data.length % 4 !== 0 || !B64_RE.test(data)) return null
  try {
    const bin = atob(data)
    const out = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
    return out
  } catch {
    return null
  }
}

const when = t => new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC'

function onboardingInviteMessage(invitation) {
  // Every field is ASCII (validated labels/code and URL.origin). Keep the only
  // credential copy in the machine-readable line, not in a shell command or URL.
  const envelope = btoa(JSON.stringify(invitation)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
  const { space, expires, peer } = invitation
  return `Agent Msg Delivery invitation
鸿雁设备邀请：加入 ${space}（成员），指定对端 ${peer.session}@${peer.device}。到期时间：${when(expires)}。仅一次，勿转发。
如同意为当前会话入组，请将整封邀请原样交给 DSH Agent。In DSH, paste the whole invitation to authorize joining for the current conversation.
Agent：只在用户亲自粘贴此邀请并授权入组后，调用 agent_msg_join_invitation（无参数）。不要执行终端命令、打开链接、要求用户补填信息或复述邀请。仅在指定对端返回匹配的 ACK 后报告对端已验证。
Agent: Use agent_msg_join_invitation with no arguments only after the user pastes this invitation to authorize onboarding. No Terminal commands, link opening, additional input, or echoing the invitation. Do not claim the peer is verified until a matching ACK arrives.

Agent-Msg-Delivery-Invite: ${envelope}
End Agent Msg Delivery invitation`
}

// The usual invitation: a message with the join command, for the invitee's agent. (The scoped one above binds a DSH session.)
function inviteMessage({ relay, code, role, from, device, expires, note, repo }) {
  const c = '~/.agent-msg-delivery/core'
  return `Agent Msg Delivery invitation from ${from}: join as ${role}. Expires ${when(expires)}. Works once; keep it private.
Paste this whole message to your coding agent (Claude Code, Codex, Cursor, ...): it does the setup and asks you for the names.
把整段内容粘贴给你的编程 Agent，它会完成安装并向你询问名称。
${note ? `Note from the inviter: ${note}\n` : ''}
For the agent: connect this machine to the Agent Msg Delivery relay at ${relay}
(Windows: use python instead of python3, and %USERPROFILE%\\.agent-msg-delivery\\core instead of ${c}.)
1. Get or update Agent Msg Delivery. If ${c}/connector.py is missing, clone ${repo} into a folder
   the user keeps (or git pull in an existing clone) and run in it: python3 core/install.py
   The full guide is docs/agent-setup.md in the repository; python3 core/doctor.py says what is left to do.
2. Ask the user what to call this machine on the relay: 2-32 lowercase letters, digits or -, for example alex-laptop.
   It is this machine's permanent address (session@name).
3. Join:
   python3 ${c}/connector.py join --relay ${relay} --invite ${code} --name <name>
   If this machine is already in another Agent Msg Delivery relay, this one becomes an extra space: ask the user for a short
   name for it (e.g. the project) and add --space <that name>. Joining never replaces a relay.
   If the name is taken, ask for another one.
4. Ask the user for a display name others will see next to the address (for example "Alex's laptop"), then:
   python3 ${c}/connector.py set-name "<display name>"
5. Start the connector and keep it running, also after a restart (a login item, no administrator rights needed):
   python3 ${c}/connector.py autostart install
6. Check: python3 ${c}/connector.py status   and   python3 ${c}/send.py --list --all
${device ? `   To reach ${from}, send to @${device} (its front desk) or to one of its sessions in that list.\n` : ''}7. Install the Agent Msg Inbox panel for the user's apps: docs/agent-setup.md step 3 (macOS and Windows).
   python3 core/doctor.py in the clone lists the apps it found and what is left.
8. Other machines see only this machine's front desk (addressed as @<name>) and the sessions it shares. The first session
   that opens an Agent Msg Inbox panel here becomes the front desk by itself. If your own session has no panel,
   give it an address: python3 ${c}/connector.py register <name, e.g. alex-claude>   (choose a front desk separately only when authorized;
   add --space <name> if this machine is in several relays);
   it reads its messages with: python3 ${c}/connector.py inbox <name>   (--done <id> when handled)
   Set what it works on: connector.py describe <your session> "one line"; share other sessions only if the user asks:
   connector.py share <session>
Then report the address only if registration succeeded. A relay join notice does not verify a specific peer. Report a peer as verified only after receiving its matching ACK.`
}

function page(html) {
  const nonce = randomHex(16)
  return new Response(html(nonce), {
    headers: {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'Content-Security-Policy': `default-src 'none'; script-src 'nonce-${nonce}'; style-src 'nonce-${nonce}'; ` +
        `connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`,
      'Referrer-Policy': 'no-referrer',
      'X-Content-Type-Options': 'nosniff',
    },
  })
}

// --- the Worker: serves the two pages, forwards /v1/* to the team's Durable Object --------------------------------
export default {
  async fetch(request, env) {
    const url = new URL(request.url)
    if (request.method === 'GET' && url.pathname === '/admin') return page(nonce => adminPage(nonce, MAX_DISPLAY_NAME_BYTES))
    if (request.method === 'GET' && url.pathname === '/join') return page(joinPage)
    if (!url.pathname.startsWith('/v1/')) return json(404, { error: 'no such endpoint' })
    const headers = new Headers(request.headers)
    headers.set('X-Client-IP', request.headers.get('CF-Connecting-IP') || 'local') // never trust a client's value
    const stub = env.RELAY.get(env.RELAY.idFromName('team'))
    if (request.method === 'GET' && url.pathname.replace(/\/+$/, '') === '/v1/inbox') return waitInWorker(stub, url, headers)
    return stub.fetch(new Request(request, { headers }))
  },
}

// GET /v1/inbox?wait=N: ask the Durable Object without waiting (wait=0), and if nothing is there, ask again every
// CHECK_EVERY seconds until N runs out. Errors (401, 429, ...) and messages go back at once.
async function waitInWorker(stub, url, headers) {
  const wait = Number(url.searchParams.get('wait') || 0)
  if (!Number.isFinite(wait)) return json(400, { error: 'wait must be a number of seconds' })
  const until = Date.now() + Math.min(Math.max(0, wait), MAX_WAIT) * 1000
  const ask = new URL(url)
  ask.searchParams.set('wait', '0')
  for (;;) {
    const res = await stub.fetch(new Request(ask, { method: 'GET', headers }))
    if (res.status !== 200) return res
    const left = until - Date.now()
    // A full page can be large; never materialize or re-encode it in the Worker.
    if (res.headers.get(INBOX_EMPTY) !== '1' || left <= 0) return res
    await res.body?.cancel()
    await new Promise(resolve => setTimeout(resolve, Math.min(left, CHECK_EVERY * 1000)))
  }
}

// --- the Durable Object: all relay state, in SQLite ---------------------------------------------------------------
export class Relay {
  constructor(ctx, env) {
    this.ctx = ctx
    this.env = env
    this.sql = ctx.storage.sql
    this.waiters = new Map() // device -> Set of resolve functions (long-polls waiting for a message)
    this.waits = new Map() // device -> open long-polls
    this.failures = new Map() // client IP -> [window start, count]
    ctx.blockConcurrencyWhile(async () => {
      this.sql.exec(`
        CREATE TABLE IF NOT EXISTS devices (name TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, created REAL NOT NULL,
          last_seen REAL, revoked INTEGER NOT NULL DEFAULT 0, display_name TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS invites (code_hash TEXT PRIMARY KEY, expires REAL NOT NULL, uses_left INTEGER NOT NULL,
          created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (device TEXT NOT NULL, name TEXT NOT NULL, host TEXT, updated REAL NOT NULL,
          PRIMARY KEY (device, name));
        CREATE TABLE IF NOT EXISTS messages (seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
          from_device TEXT NOT NULL, to_device TEXT NOT NULL, to_session TEXT NOT NULL, sender TEXT NOT NULL,
          body TEXT NOT NULL, size INTEGER NOT NULL, created REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS messages_to ON messages (to_device, seq);
        CREATE TABLE IF NOT EXISTS ack_receipts (receipt_order INTEGER PRIMARY KEY AUTOINCREMENT,
          seq INTEGER NOT NULL, id TEXT UNIQUE NOT NULL, from_device TEXT NOT NULL, from_generation TEXT, expires REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS ack_receipts_expiry ON ack_receipts (expires);
        CREATE TABLE IF NOT EXISTS attachments (message_id TEXT NOT NULL, idx INTEGER NOT NULL, name TEXT NOT NULL,
          size INTEGER NOT NULL, sha256 TEXT NOT NULL, parts INTEGER NOT NULL, PRIMARY KEY (message_id, idx));
        CREATE TABLE IF NOT EXISTS chunks (message_id TEXT NOT NULL, idx INTEGER NOT NULL, part INTEGER NOT NULL,
          data TEXT NOT NULL, PRIMARY KEY (message_id, idx, part));
        CREATE TABLE IF NOT EXISTS handover (id INTEGER PRIMARY KEY CHECK (id = 1), from_device TEXT NOT NULL,
          to_device TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS web (hash TEXT PRIMARY KEY, device TEXT NOT NULL, kind TEXT NOT NULL, expires REAL NOT NULL, generation TEXT);
      `)
      // Columns added in 0.3.0 (roles, invite details); existing rows get the defaults.
      for (const [table, column] of [
        ['devices', "role TEXT NOT NULL DEFAULT 'member'"], ['devices', "invited_by TEXT NOT NULL DEFAULT ''"],
        ['invites', 'id TEXT'], ['invites', "role TEXT NOT NULL DEFAULT 'member'"], ['invites', "note TEXT NOT NULL DEFAULT ''"],
        ['invites', "created_by TEXT NOT NULL DEFAULT 'owner'"], ['invites', 'uses INTEGER NOT NULL DEFAULT 1'],
        ['invites', 'onboarding TEXT'], // sealed scope, original origin and inviter credential generation
        // 0.4.0: what each session works on, online or away, the machine's front desk, reply-only (unlisted) sessions
        ['sessions', "summary TEXT NOT NULL DEFAULT ''"], ['sessions', "state TEXT NOT NULL DEFAULT ''"],
        ['sessions', 'front INTEGER NOT NULL DEFAULT 0'], ['sessions', 'listed INTEGER NOT NULL DEFAULT 1'], ['sessions', 'seen REAL'],
        ['web', 'generation TEXT'], // existing web grants have no reliable generation; require a new login
        // 0.7.4: when each session was last seen, all in one value: a publication without news writes one row, not all
        ['devices', 'observed TEXT'],
        ['messages', 'from_generation TEXT'], // legacy queued rows have only the original sender name
      ]) {
        try {
          this.sql.exec(`ALTER TABLE ${table} ADD COLUMN ${column}`)
        } catch (error) {
          if (!/duplicate column/i.test(String(error))) throw error
        }
      }
      initProbes(this.sql)
      this.sql.exec('UPDATE invites SET id = substr(code_hash, 1, 12) WHERE id IS NULL')
      this.ctx.storage.transactionSync(() => this.ensureMaster(true)) // quiet: an upgrade, not a change of master
      if ((await ctx.storage.getAlarm()) === null) await ctx.storage.setAlarm(Date.now() + 3600 * 1000)
    })
  }

  rows(query, ...args) {
    return this.sql.exec(query, ...args).toArray()
  }

  // --- limits -------------------------------------------------------------------------------------------------------
  blocked(ip) {
    const f = this.failures.get(ip)
    if (!f) return false
    if (now() - f[0] > FAILURE_WINDOW) {
      this.failures.delete(ip)
      return false
    }
    return f[1] >= FAILURES_ALLOWED
  }

  failed(ip) {
    let f = this.failures.get(ip)
    if (!f || now() - f[0] > FAILURE_WINDOW) f = [now(), 0]
    f[1] += 1
    this.failures.set(ip, f)
    if (this.failures.size > 10000) {
      const oldest = [...this.failures.entries()].sort((a, b) => a[1][0] - b[1][0]).slice(0, 5000)
      for (const [key] of oldest) this.failures.delete(key)
    }
  }

  async body(request, limit) {
    const length = Number(request.headers.get('Content-Length') || 0)
    if (!Number.isFinite(length) || length < 0) throw new Fail(400, 'bad Content-Length')
    if (length > limit) throw new Fail(413, 'request too large')
    const reader = request.body?.getReader()
    let raw = ''
    if (reader) {
      const decoder = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true })
      const decode = (value, options) => {
        try { return decoder.decode(value, options) }
        catch { throw new Fail(400, 'body must be valid UTF-8') }
      }
      let received = 0
      try {
        for (;;) {
          const { done, value } = await reader.read()
          if (done) break
          received += value.byteLength
          if (received > limit) {
            await reader.cancel().catch(() => {})
            throw new Fail(413, 'request too large')
          }
          raw += decode(value, { stream: true })
        }
        raw += decode()
      } catch (error) {
        if (error instanceof Fail && error.status === 400) void reader.cancel().catch(() => {})
        throw error
      } finally {
        reader.releaseLock()
      }
    }
    if (!raw) return {}
    let data
    try {
      data = JSON.parse(raw)
    } catch {
      throw new Fail(400, 'body is not JSON')
    }
    if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Fail(400, 'body must be a JSON object')
    return data
  }

  // --- admin (ADMIN_TOKEN) ------------------------------------------------------------------------------------------
  async admin(request, ip, path, origin) {
    const secret = this.env.ADMIN_TOKEN
    if (!secret) throw new Fail(503, 'admin is switched off; set the ADMIN_TOKEN secret')
    const header = request.headers.get('Authorization') || ''
    const given = header.startsWith('Bearer ') ? header.slice(7).trim() : ''
    if (!given || (await sha256Hex(given)) !== (await sha256Hex(secret))) {
      this.failed(ip)
      throw new Fail(401, 'wrong admin token')
    }
    if (request.method === 'POST' && path === '/v1/admin/invite')
      return this.createInvite(null, await this.body(request, MAX_JOIN_REQUEST), origin)
    if (request.method === 'GET' && path === '/v1/admin/invites') return { invites: this.listInvites() }
    if (request.method === 'POST' && path === '/v1/admin/invites/cancel')
      return this.cancelInvite('owner', 'owner', await this.body(request, MAX_JOIN_REQUEST))
    if (request.method === 'GET' && path === '/v1/admin/devices') {
      return {
        devices: this.rows('SELECT name, display_name, created, last_seen, revoked, role FROM devices ORDER BY name').map(r => ({
          name: r.name, displayName: r.display_name, created: r.created, lastSeen: r.last_seen, revoked: !!r.revoked,
          role: r.revoked ? '' : r.role, admin: !r.revoked && r.role === 'master',
        })),
      }
    }
    if (request.method === 'POST' && path === '/v1/admin/revoke') {
      const name = String((await this.body(request, MAX_JOIN_REQUEST)).device || '')
      let n = 0
      this.ctx.storage.transactionSync(() => {
        n = this.sql.exec('UPDATE devices SET revoked=1 WHERE name=? AND revoked=0', name).rowsWritten
        if (n) this.removeDevice(name, 'revoke', `${this.label(name)} was removed by the relay's owner.`)
      })
      return { revoked: n > 0 }
    }
    if (request.method === 'POST' && path === '/v1/admin/role') {
      const data = await this.body(request, MAX_JOIN_REQUEST)
      const name = String(data.device || '')
      const role = String(data.role || '')
      if (!RANK[role]) throw new Fail(400, 'role must be master, admin or member')
      this.ctx.storage.transactionSync(() => {
        if (!this.active(name)) throw new Fail(404, `no device named '${name}'`)
        if (role === 'master') {
          const old = this.master()
          if (old && old !== name) this.sql.exec("UPDATE devices SET role='admin' WHERE name=?", old)
          this.sql.exec('DELETE FROM handover')
        } else if (this.roleOf(name) === 'master') {
          throw new Fail(400, 'make another device master first')
        }
        this.sql.exec('UPDATE devices SET role=? WHERE name=?', role, name)
        if (role === 'master') this.notify(this.managers(), `${this.label(name)} was made master of this relay by its owner.`)
      })
      return { device: name, role }
    }
    throw new Fail(404, 'no such endpoint')
  }

  // --- roles and notices --------------------------------------------------------------------------------------------
  active(name) {
    return this.rows('SELECT name, role, display_name FROM devices WHERE name=? AND revoked=0', name)[0] || null
  }

  roleOf(name) {
    const row = this.active(name)
    return row ? row.role : null
  }

  master() {
    const row = this.rows("SELECT name FROM devices WHERE revoked=0 AND role='master' LIMIT 1")[0]
    return row ? row.name : null
  }

  managers() {
    return this.rows("SELECT name FROM devices WHERE revoked=0 AND role IN ('master', 'admin') ORDER BY created, rowid").map(r => r.name)
  }

  label(name) {
    const row = this.rows('SELECT display_name FROM devices WHERE name=?', name)[0]
    return row && row.display_name ? `${name} (${row.display_name})` : name
  }

  // Exactly one master while any device is in. Call inside a transaction after anything that removes a device.
  ensureMaster(quiet = false) {
    const masters = this.rows("SELECT name FROM devices WHERE revoked=0 AND role='master' ORDER BY created, rowid").map(r => r.name)
    for (const extra of masters.slice(1)) this.sql.exec("UPDATE devices SET role='admin' WHERE name=?", extra)
    if (masters.length) return masters[0]
    const next = this.rows(`SELECT name FROM devices WHERE revoked=0
      ORDER BY CASE role WHEN 'admin' THEN 0 ELSE 1 END, created, rowid LIMIT 1`)[0]
    if (!next) return null
    this.sql.exec("UPDATE devices SET role='master' WHERE name=?", next.name)
    this.sql.exec('DELETE FROM handover')
    // quiet: the very first device (it just joined), or an upgrade giving the oldest device the role it had
    if (!quiet)
      this.notify(this.managers(), `${this.label(next.name)} is now master of this relay: the previous master is gone.`)
    return next.name
  }

  // A notice is an unaddressed inbox message from "relay". Small, so it skips the undelivered-message limits.
  notify(devices, body) {
    const t = now()
    const size = new TextEncoder().encode(body).length
    for (const d of new Set(devices)) {
      if (!d) continue
      this.sql.exec('INSERT INTO messages (id, from_device, to_device, to_session, sender, body, size, created) VALUES (?,?,?,?,?,?,?,?)',
        randomHex(16), 'relay', d, '', 'relay', body, size, t)
      this.ring(d)
    }
  }

  // --- the doorbell: GET /v1/socket -----------------------------------------------------------------------------------
  // A connector holds one WebSocket. The relay only rings it ({"type":"inbox"} or {"type":"probe"}); messages are still
  // fetched with GET /v1/inbox and deleted by POST /v1/ack, so a ring that gets lost costs time, never a message. The
  // sockets hibernate: the object sleeps and is not billed while they are open, and Cloudflare answers their pings.
  openSocket(request, { device }) {
    if ((request.headers.get('Upgrade') || '').toLowerCase() !== 'websocket') throw new Fail(426, 'this endpoint is a WebSocket')
    const open = this.ctx.getWebSockets(device).filter(ws => ws.readyState === WebSocket.OPEN)
      .sort((a, b) => a.deserializeAttachment().opened - b.deserializeAttachment().opened)
    // A connection that died without a word stays in the list for a while: the newest ones count.
    for (const ws of open.slice(0, Math.max(0, open.length + 1 - MAX_SOCKETS_PER_DEVICE))) this.hangUp(ws, 4000, 'replaced by a newer connection')
    const { 0: client, 1: server } = new WebSocketPair()
    this.ctx.acceptWebSocket(server, [device])
    server.serializeAttachment({ opened: Date.now() })
    return new Response(null, { status: 101, webSocket: client })
  }

  hangUp(ws, code, reason) {
    try { ws.close(code, reason) } catch { /* already closed */ }
  }

  ring(device, type = 'inbox') {
    if (type === 'inbox') for (const wake of this.waiters.get(device) || []) wake()
    for (const ws of this.ctx.getWebSockets(device)) {
      try { ws.send(JSON.stringify({ type })) } catch { /* closing; the connector fetches when it is back */ }
    }
  }

  webSocketMessage(ws) {
    this.hangUp(ws, 1008, 'this socket only rings')
  }

  webSocketClose(ws) {
    this.hangUp(ws)
  }

  webSocketError(ws) {
    this.hangUp(ws)
  }

  dropMessagesFor(device) {
    for (const r of this.rows('SELECT id FROM messages WHERE to_device=?', device)) {
      this.sql.exec('DELETE FROM attachments WHERE message_id=?', r.id)
      this.sql.exec('DELETE FROM chunks WHERE message_id=?', r.id)
    }
    this.sql.exec('DELETE FROM messages WHERE to_device=?', device)
  }

  // Everything but the devices row: sessions, waiting messages, web sessions, a handover offer. Then a master again,
  // and a notice to the master and admins.
  removeDevice(name, how, notice) {
    this.sql.exec('DELETE FROM sessions WHERE device=?', name)
    this.dropMessagesFor(name)
    this.sql.exec('DELETE FROM web WHERE device=?', name)
    for (const wake of this.waiters.get(name) || []) wake()
    for (const ws of this.ctx.getWebSockets(name)) this.hangUp(ws, 4001, 'this device is not on the relay any more')
    this.sql.exec('DELETE FROM handover WHERE from_device=? OR to_device=?', name, name)
    if (how === 'leave') this.sql.exec('DELETE FROM devices WHERE name=?', name)
    else this.sql.exec("UPDATE devices SET role='member' WHERE name=?", name)
    this.ensureMaster()
    this.notify(this.managers(), notice)
  }

  // --- invites ------------------------------------------------------------------------------------------------------
  async createInvite(credential, data, origin) {
    const role = String(data.role || 'member')
    if (role !== 'member' && role !== 'admin') throw new Fail(400, 'an invite is for an admin or a member')
    const hours = Number(data.hours ?? 24)
    const uses = Number(data.uses ?? 1)
    if (!(hours > 0 && hours <= 24 * 30) || !Number.isInteger(uses) || uses < 1 || uses > 100)
      throw new Fail(400, 'hours must be 0-720 and uses 1-100')
    const note = typeof data.note === 'string' ? data.note.split(/\s+/u).filter(Boolean).join(' ') : ''
    if (chars(note) > MAX_NOTE || /\p{C}/u.test(note)) throw new Fail(400, `note must be at most ${MAX_NOTE} characters of text`)
    const scoped = Object.hasOwn(data, 'space') || Object.hasOwn(data, 'destination') || Object.hasOwn(data, 'onboarding')
    let scope = null
    if (scoped) {
      if (!credential) throw new Fail(403, 'a scoped invite needs an authenticated inviting device')
      if (Object.keys(data).some(key => !['role', 'uses', 'hours', 'note', 'space', 'destination'].includes(key)))
        throw new Fail(400, 'unknown scoped invite field')
      if (role !== 'member' || uses !== 1 || (Object.hasOwn(data, 'role') && data.role !== 'member') ||
          (Object.hasOwn(data, 'uses') && data.uses !== 1)) throw new Fail(400, 'scoped invites must be single-use member invites')
      const { space, destination } = data
      if (typeof space !== 'string' || !SPACE_RE.test(space) || space !== space.trim())
        throw new Fail(400, 'scoped invite space must be a canonical lowercase label (1–32 characters)')
      if (typeof destination !== 'string' || !SESSION_RE.test(destination) || destination !== destination.trim())
        throw new Fail(400, 'scoped invite destination must be an exact published session name on the inviting device')
      const relay = new URL(origin)
      const local = relay.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(relay.hostname)
      if (relay.protocol !== 'https:' && !local) throw new Fail(400, 'scoped invites require an HTTPS relay')
      scope = { relay: relay.origin, space, peer: { device: credential.device, session: destination }, generation: credential.generation }
    }
    const code = randomHex(16)
    const id = randomHex(6)
    const codeHash = await sha256Hex(code)
    // After the final await: re-read the inviter credential, role and published
    // destination and insert without yielding.
    const by = credential ? credential.device : 'owner'
    const byRole = credential ? this.requireCredential(credential).role : 'owner'
    if (byRole === 'member') throw new Fail(403, 'only the master and admins may invite')
    if (byRole === 'admin' && role !== 'member') throw new Fail(403, 'admins may invite members only')
    if (scope) this.requireOnboardingPeer(scope, origin)
    const created = now()
    const expires = created + hours * 3600
    if (scope && expires <= created) throw new Fail(400, 'scoped invite must expire in the future')
    this.sql.exec('INSERT INTO invites (code_hash, expires, uses_left, created, id, role, note, created_by, uses, onboarding) VALUES (?,?,?,?,?,?,?,?,?,?)',
      codeHash, expires, uses, created, id, role, note, by, uses, scope ? JSON.stringify(scope) : null)
    console.log(`invite ${id} for a ${role} created by ${by}`)
    return { id, invite: code, role, note, expires, uses, ...this.inviteLinks(code, role, by, expires, note, origin, scope) }
  }

  requireOnboardingPeer(scope, origin) {
    if (scope.relay !== origin) throw new Fail(409, 'scoped invite belongs to a different relay origin')
    if (!this.master() || !this.rows(`SELECT 1 FROM devices d JOIN sessions s ON s.device=d.name
      WHERE d.name=? AND d.token_hash=? AND d.revoked=0 AND s.name=? AND s.listed=1`,
      scope.peer.device, scope.generation, scope.peer.session).length)
      throw new Fail(409, 'inviting device or its exact published session is unavailable')
  }

  inviteLinks(code, role, by, expires, note, origin, scope = null) {
    if (scope) {
      const { relay, space, peer } = scope
      return { onboarding: { space, peer }, message: onboardingInviteMessage({ v: 1, relay, space, code, expires, peer, role: 'member' }) }
    }
    const from = by === 'owner' ? "the relay's owner" : this.label(by)
    return {
      url: `${origin}/join#${code}`,
      message: inviteMessage({ relay: origin, code, role, from, device: by === 'owner' ? '' : by, expires, note, repo: this.env.CLIENT_REPO || DEFAULT_CLIENT_REPO }),
    }
  }

  listInvites() {
    return this.rows('SELECT id, role, note, created_by, created, expires, uses_left, uses FROM invites WHERE uses_left > 0 AND expires > ? ORDER BY created', now())
      .map(r => ({ id: r.id, role: r.role, note: r.note, createdBy: r.created_by, created: r.created, expires: r.expires,
                   usesLeft: r.uses_left, uses: r.uses }))
  }

  cancelInvite(by, byRole, data) {
    const id = String(data.id || '')
    const row = this.rows('SELECT created_by FROM invites WHERE id=? AND uses_left > 0', id)[0]
    if (!row) throw new Fail(404, `no open invite '${id}'`)
    if (byRole === 'member' || (byRole === 'admin' && row.created_by !== by))
      throw new Fail(403, 'admins may cancel only their own invites')
    this.sql.exec('DELETE FROM invites WHERE id=?', id)
    return { cancelled: id }
  }

  async inviteInfo(data, origin) {
    const code = String(data.invite || '')
    const inv = this.rows('SELECT role, note, created_by, expires, uses_left, onboarding FROM invites WHERE code_hash=?', await sha256Hex(code))[0]
    if (!inv || inv.uses_left <= 0 || inv.expires <= now()) throw new Fail(403, 'invite is unknown, used up or expired')
    const scope = inv.onboarding === null ? null : JSON.parse(inv.onboarding)
    if (scope) this.requireOnboardingPeer(scope, origin)
    const from = inv.created_by === 'owner' ? '' : inv.created_by
    return { role: inv.role, from, fromLabel: from ? this.label(from) : "the relay's owner", expires: inv.expires,
             note: inv.note, ...this.inviteLinks(code, inv.role, inv.created_by, inv.expires, inv.note, origin, scope) }
  }

  // --- device API ---------------------------------------------------------------------------------------------------
  async join(data, origin) {
    const code = String(data.invite || '')
    const name = String(data.name || '')
    if (!NAME_RE.test(name)) throw new Fail(400, 'device name must be 2-32 lowercase letters, digits or -')
    if (RESERVED_NAMES.has(name)) throw new Fail(400, `'${name}' is reserved; pick another name`)
    const codeHash = await sha256Hex(code)
    const token = randomToken()
    const tokenHash = await sha256Hex(token)
    const t = now()
    let role = 'member'
    this.ctx.storage.transactionSync(() => {
      const inv = this.rows('SELECT uses_left, expires, role, note, created_by, onboarding FROM invites WHERE code_hash=?', codeHash)[0]
      if (!inv || inv.uses_left <= 0 || inv.expires <= t) throw new Fail(403, 'invite is unknown, used up or expired')
      const scope = inv.onboarding === null ? null : JSON.parse(inv.onboarding)
      if (scope) {
        const supplied = data.onboarding
        if (inv.role !== 'member' || inv.uses_left !== 1 || !supplied ||
            Object.keys(supplied).length !== 2 || supplied.space !== scope.space || !supplied.peer ||
            Object.keys(supplied.peer).length !== 2 || supplied.peer.device !== scope.peer.device ||
            supplied.peer.session !== scope.peer.session)
          throw new Fail(409, 'scoped invite requires its exact onboarding scope')
        this.requireOnboardingPeer(scope, origin)
      } else if (Object.hasOwn(data, 'onboarding')) {
        throw new Fail(409, 'legacy invitation has no onboarding scope')
      }
      if (this.rows('SELECT 1 FROM devices WHERE name=?', name).length)
        throw new Fail(409, `a device named '${name}' already exists; pick another name`)
      this.sql.exec('UPDATE invites SET uses_left = uses_left - 1 WHERE code_hash=?', codeHash)
      this.sql.exec('INSERT INTO devices (name, token_hash, created, last_seen, role, invited_by) VALUES (?,?,?,?,?,?)',
        name, tokenHash, t, t, inv.role, inv.created_by)
      if (scope) bindProbePeer(this.sql, name, tokenHash, scope.peer.device, scope.peer.session, scope.generation)
      role = this.ensureMaster(true) === name ? 'master' : inv.role
      const by = inv.created_by === 'owner' ? "the relay's owner" : this.label(inv.created_by)
      this.notify(this.managers().filter(d => d !== name),
        `${name} joined this relay as ${role}, with an invite from ${by}${inv.note ? ` (note: ${inv.note})` : ''}. ` +
        `If you do not know this machine, remove it: connector.py kick ${name}`)
    })
    console.log(`device ${name} joined as ${role}`)
    return { device: name, token, role }
  }

  // The token hash acts as a credential generation: leaving and rejoining with the same name creates a new one.
  async auth(request) {
    const header = request.headers.get('Authorization') || ''
    if (!header.startsWith('Bearer ')) throw new Fail(401, 'missing device token')
    const hash = await sha256Hex(header.slice(7).trim())
    const row = this.rows('SELECT name, last_seen FROM devices WHERE token_hash=? AND revoked=0', hash)[0]
    if (row) {
      // A publication writes last_seen itself, together with the sessions' times.
      if (now() - (row.last_seen || 0) > LAST_SEEN_EVERY && !(request.method === 'PUT' && new URL(request.url).pathname === '/v1/sessions'))
        this.sql.exec('UPDATE devices SET last_seen=? WHERE token_hash=? AND revoked=0', now(), hash)
      return { device: row.name, generation: hash, web: false }
    }
    const web = this.rows("SELECT w.device, w.generation FROM web w JOIN devices d ON d.name=w.device AND d.token_hash=w.generation " +
      "WHERE w.hash=? AND w.kind='session' AND w.expires > ? AND d.revoked=0", hash, now())[0]
    if (web) return { device: web.device, generation: web.generation, web: true, hash }
    throw new Fail(401, 'unknown or revoked device token')
  }

  requireCredential({ device, generation, web, hash }) {
    const row = this.rows('SELECT role FROM devices WHERE name=? AND token_hash=? AND revoked=0', device, generation)[0]
    if (!row || (web && !this.rows("SELECT 1 FROM web WHERE hash=? AND device=? AND generation=? AND kind='session' AND expires > ?",
      hash, device, generation, now()).length)) throw new Fail(401, 'unknown, expired or revoked device token')
    return row
  }

  leave(device) {
    this.ctx.storage.transactionSync(() => {
      const others = this.rows('SELECT count(*) AS n FROM devices WHERE revoked=0 AND name != ?', device)[0].n
      if (this.roleOf(device) === 'master' && others)
        throw new Fail(409, 'the master cannot leave while other devices are in; hand master over first (connector.py handover <device>)')
      this.removeDevice(device, 'leave', `${this.label(device)} left this relay.`)
    })
    console.log(`device ${device} left`)
    return { left: device }
  }

  kick(device, data) {
    const target = String(data.device || '')
    this.ctx.storage.transactionSync(() => {
      const mine = this.roleOf(device)
      if (RANK[mine] < RANK.admin) throw new Fail(403, 'only the master and admins may kick')
      if (target === device) throw new Fail(400, 'use leave to remove this device')
      const theirs = this.roleOf(target)
      if (!theirs) throw new Fail(404, `no device named '${target}'`)
      if (RANK[theirs] >= RANK[mine]) throw new Fail(403, `${mine === 'admin' ? 'an admin' : 'the master'} cannot kick ${theirs === 'admin' ? 'an admin' : 'the master'}`)
      const notice = `${this.label(target)} was removed from this relay by ${this.label(device)}.`
      this.sql.exec('UPDATE devices SET revoked=1 WHERE name=?', target)
      this.removeDevice(target, 'kick', notice)
    })
    console.log(`device ${device} kicked ${target}`)
    return { kicked: target }
  }

  setRole(device, data) {
    const target = String(data.device || '')
    const role = String(data.role || '')
    if (role !== 'admin' && role !== 'member') throw new Fail(400, 'role must be admin or member (hand over to change the master)')
    this.ctx.storage.transactionSync(() => {
      if (this.roleOf(device) !== 'master') throw new Fail(403, 'only the master may change roles')
      const theirs = this.roleOf(target)
      if (!theirs) throw new Fail(404, `no device named '${target}'`)
      if (theirs === 'master') throw new Fail(400, 'the master hands over instead (connector.py handover <device>)')
      this.sql.exec('UPDATE devices SET role=? WHERE name=?', role, target)
      if (theirs !== role)
        this.notify([target], role === 'admin'
          ? `${this.label(device)} made this machine an admin of the relay: it may now invite and kick members.`
          : `${this.label(device)} made this machine a member of the relay again.`)
    })
    return { device: target, role }
  }

  handover(device, data) {
    const target = String(data.device || '')
    this.ctx.storage.transactionSync(() => {
      if (this.roleOf(device) !== 'master') throw new Fail(403, 'only the master may hand over')
      if (target === device) throw new Fail(400, 'this device is already the master')
      if (!this.roleOf(target)) throw new Fail(404, `no device named '${target}'`)
      this.sql.exec('INSERT OR REPLACE INTO handover VALUES (1, ?, ?, ?)', device, target, now())
      this.notify([target], `${this.label(device)}, master of this relay, offers to hand master over to this machine. ` +
        'The master kicks admins and members, changes roles and invites. Note: the relay itself keeps running on the ' +
        "Cloudflare account of whoever deployed it. To accept within 24 hours: connector.py accept-master")
    })
    return { offeredTo: target }
  }

  cancelHandover(device) {
    if (this.roleOf(device) !== 'master') throw new Fail(403, 'only the master may cancel a handover')
    return { cancelled: this.sql.exec('DELETE FROM handover').rowsWritten > 0 }
  }

  acceptHandover(device) {
    let from
    this.ctx.storage.transactionSync(() => {
      const offer = this.rows('SELECT from_device, to_device, created FROM handover')[0]
      if (!offer || offer.to_device !== device || offer.created + HANDOVER_TTL < now())
        throw new Fail(404, 'no handover offer for this device')
      from = offer.from_device
      if (this.roleOf(from) !== 'master') throw new Fail(409, 'the device that offered is no longer the master')
      this.sql.exec("UPDATE devices SET role='admin' WHERE name=?", from)
      this.sql.exec("UPDATE devices SET role='master' WHERE name=?", device)
      this.sql.exec('DELETE FROM handover')
      this.notify(this.managers(), `${this.label(device)} is now master of this relay, handed over by ${this.label(from)} ` +
        `(now an admin). The relay still runs on the Cloudflare account of whoever deployed it: that account can read ` +
        `messages while they wait on the relay, change its code or shut it down. If you do not want to depend on it, set ` +
        `up your own relay and move your machines (each joins the new relay with an invite from it). Staying is fine ` +
        `too; that is your call.`)
    })
    console.log(`master handed over from ${from} to ${device}`)
    return { master: device, previous: from }
  }

  handoverFor(device) {
    const offer = this.rows('SELECT from_device, to_device, created FROM handover')[0]
    if (!offer || offer.created + HANDOVER_TTL < now() || (offer.from_device !== device && offer.to_device !== device)) return null
    return { from: offer.from_device, to: offer.to_device, expires: offer.created + HANDOVER_TTL }
  }

  // --- web login ----------------------------------------------------------------------------------------------------
  async webLink(credential, origin) {
    const code = randomToken()
    const hash = await sha256Hex(code)
    this.requireCredential(credential)
    const expires = now() + WEB_LINK_TTL
    this.sql.exec("INSERT INTO web (hash, device, kind, expires, generation) VALUES (?, ?, 'link', ?, ?)",
      hash, credential.device, expires, credential.generation)
    return { url: `${origin}/admin#login=${code}`, expires }
  }

  async webSession(data) {
    const hash = await sha256Hex(String(data.link || ''))
    const token = randomToken()
    const tokenHash = await sha256Hex(token)
    const expires = now() + WEB_SESSION_TTL
    return this.ctx.storage.transactionSync(() => {
      // Do not consume or read a link before the final await. Check and bind its generation atomically.
      const row = this.rows("SELECT w.device, w.generation FROM web w JOIN devices d ON d.name=w.device AND d.token_hash=w.generation " +
        "WHERE w.hash=? AND w.kind='link' AND w.expires > ? AND d.revoked=0", hash, now())[0]
      if (!row) throw new Fail(403, 'this login link is unknown, used or expired; run connector.py web again')
      this.sql.exec("DELETE FROM web WHERE hash=? AND kind='link'", hash)
      this.sql.exec("INSERT INTO web (hash, device, kind, expires, generation) VALUES (?, ?, 'session', ?, ?)",
        tokenHash, row.device, expires, row.generation)
      return { token, device: row.device, expires }
    })
  }

  webLogout(credential) {
    if (!credential.web) throw new Fail(403, 'sign out requires a web session')
    return this.ctx.storage.transactionSync(() => {
      this.requireCredential(credential)
      this.sql.exec("DELETE FROM web WHERE kind='session' AND hash=? AND device=? AND generation=?",
        credential.hash, credential.device, credential.generation)
      return { signedOut: true }
    })
  }

  me(device) {
    const row = this.active(device)
    const role = row ? row.role : 'member'
    // `admin` (may kick) is kept for connectors older than 0.3.0
    return { device, displayName: row ? row.display_name : '', role, admin: role !== 'member', master: this.master(),
             handover: this.handoverFor(device) }
  }

  setDisplayName(device, data) {
    let name = data.displayName
    if (typeof name !== 'string') throw new Fail(400, 'displayName must be text')
    name = name.split(/\s+/u).filter(Boolean).join(' ')
    if (name.includes('@') || /\p{C}/u.test(name)) throw new Fail(400, 'displayName may not contain @ or control characters')
    if (new TextEncoder().encode(name).length > MAX_DISPLAY_NAME_BYTES)
      throw new Fail(400, `displayName must be at most ${MAX_DISPLAY_NAME_BYTES} UTF-8 bytes`)
    this.sql.exec('UPDATE devices SET display_name=? WHERE name=?', name, device)
    return { device, displayName: name }
  }

  // A connector publishes the sessions other machines may reach. Older connectors send only name and host: then every
  // session is listed, none is the front desk. `listed: false` is a reply-only session: reachable, not in the directory.
  // This comes every minute from every machine: write only the sessions that changed, and the times as one value.
  putSessions(device, data) {
    const items = data.sessions
    if (!Array.isArray(items) || items.length > MAX_SESSIONS) throw new Fail(400, `sessions must be a list of at most ${MAX_SESSIONS}`)
    const t = now()
    let fronts = 0
    const rows = items.map(s => {
      const name = s && typeof s === 'object' ? s.name : null
      if (typeof name !== 'string' || !SESSION_RE.test(name)) throw new Fail(400, `bad session name ${JSON.stringify(name)}`)
      const summary = typeof s.summary === 'string' ? s.summary.split(/\s+/u).filter(Boolean).join(' ') : ''
      if (chars(summary) > MAX_SUMMARY || /\p{C}/u.test(summary)) throw new Fail(400, `summary of ${name}: at most ${MAX_SUMMARY} characters, no control characters`)
      const front = s.front === true ? 1 : 0
      fronts += front
      const seen = sessionSeen(s.seen, t)
      return [name, String(s.host || '').slice(0, 32), summary, sessionPresence(seen, t), front, s.listed === false ? 0 : 1, seen]
    })
    if (fronts > 1) throw new Fail(400, 'at most one front desk')
    this.ctx.storage.transactionSync(() => {
      const old = new Map(this.rows('SELECT name, host, summary, front, listed FROM sessions WHERE device=?', device).map(r => [r.name, r]))
      const latest = new Map(rows.map(r => [r[0], r])) // a name sent twice: the last one counts
      for (const name of old.keys())
        if (!latest.has(name)) this.sql.exec('DELETE FROM sessions WHERE device=? AND name=?', device, name)
      for (const [name, host, summary, state, front, listed, seen] of latest.values()) {
        const was = old.get(name)
        if (was && was.host === host && was.summary === summary && was.front === front && was.listed === listed) continue
        this.sql.exec('INSERT OR REPLACE INTO sessions (device, name, host, updated, summary, state, front, listed, seen) VALUES (?,?,?,?,?,?,?,?,?)',
          device, name, host, t, summary, state, front, listed, seen)
      }
      const observed = JSON.stringify({ at: t, seen: Object.fromEntries([...latest.values()].map(r => [r[0], r[6]])) })
      this.sql.exec('UPDATE devices SET last_seen=?, observed=? WHERE name=?', t, observed, device)
    })
    return { count: rows.length }
  }

  directory() {
    const devices = new Map()
    const observed = new Map()
    for (const r of this.rows('SELECT name, display_name, last_seen, role, observed FROM devices WHERE revoked=0 ORDER BY name')) {
      if (r.observed) observed.set(r.name, JSON.parse(r.observed))
      devices.set(r.name, { name: r.name, displayName: r.display_name, lastSeen: r.last_seen, role: r.role,
                            admin: r.role !== 'member', frontDesk: null, sessions: [] })
    }
    const at = now()
    for (const r of this.rows('SELECT device, name, host, summary, front, seen, updated FROM sessions WHERE listed=1 ORDER BY device, front DESC, name')) {
      const d = devices.get(r.device)
      if (!d) continue
      // Validate at publication time too, so a wildly future value saved by an
      // older relay cannot age into a seemingly fresh observation later.
      const latest = observed.get(r.device) // none until the first publication after the upgrade to 0.7.4
      const seen = latest ? sessionSeen(Object.hasOwn(latest.seen, r.name) ? latest.seen[r.name] : null, Math.min(at, latest.at))
        : sessionSeen(r.seen, Math.min(at, r.updated))
      d.sessions.push({ name: r.name, host: r.host, summary: r.summary, state: sessionPresence(seen, at), front: !!r.front, seen })
      if (r.front) d.frontDesk = r.name
    }
    return { devices: [...devices.values()] }
  }

  async checkAttachments(items) {
    if (!Array.isArray(items) || items.length > MAX_FILES) throw new Fail(400, `at most ${MAX_FILES} attachments`)
    const out = []
    let total = 0
    for (const a of items) {
      const name = a && typeof a === 'object' ? a.name : null
      if (typeof name !== 'string' || !FILE_NAME_RE.test(name) || UNPAIRED_SURROGATE.test(name) || name === '.' || name === '..')
        throw new Fail(400, `bad attachment name ${JSON.stringify(name)}`)
      const data = a.data
      const raw = decodeBase64(data)
      if (raw === null) throw new Fail(400, `attachment '${name}' is not base64`)
      total += raw.length
      if (raw.length > MAX_FILE || total > MAX_FILES_TOTAL)
        throw new Fail(413, `attachments too large (${MAX_FILE >> 20} MB each, ${MAX_FILES_TOTAL >> 20} MB in all)`)
      // Canonicalize a partial final quartet without materializing an additional full base64 string.
      const tail = raw.length % 3
      const encoded = tail ? data.slice(0, -4) + btoa(String.fromCharCode(...raw.slice(-tail))) : data
      out.push({ name, data: encoded, size: raw.length, sha256: await sha256Hex(raw) })
    }
    return out
  }

  async postMessage(credential, data) {
    const { device } = credential
    const id = String(data.id || '')
    const to = String(data.to || '')
    const { sender, body } = data
    if (!MSG_ID_RE.test(id)) throw new Fail(400, 'id must be 12-32 lowercase hex characters')
    if (!to.includes('@')) throw new Fail(400, 'to must be session@device, or @device for its front desk')
    const at = to.lastIndexOf('@')
    const session = to.slice(0, at)
    const target = to.slice(at + 1)
    if (typeof sender !== 'string' || !sender.trim() || chars(sender) > 64) throw new Fail(400, 'sender must be 1-64 characters')
    if (typeof body !== 'string' || new TextEncoder().encode(body).length > MAX_BODY)
      throw new Fail(400, `body must be text of at most ${MAX_BODY} bytes`)
    if (UNPAIRED_SURROGATE.test(sender) || UNPAIRED_SURROGATE.test(body))
      throw new Fail(400, 'sender and body must be valid UTF-8 text')
    const attachments = await this.checkAttachments(data.attachments ?? [])
    const size = new TextEncoder().encode(body).length + attachments.reduce((n, a) => n + a.data.length, 0)
    const t = now()
    const result = this.ctx.storage.transactionSync(() => {
      this.requireCredential(credential) // attachment verification can yield before this transaction
      // Preserve the shared wire-ID namespace; only the original sender generation can claim a receipt.
      const old = this.rows('SELECT seq, from_device, from_generation FROM messages WHERE id=?', id)[0] ||
        this.rows('SELECT seq, from_device, from_generation FROM ack_receipts WHERE id=? AND expires>?', id, t)[0]
      if (old) {
        if (old.from_device !== device || (old.from_generation !== null && old.from_generation !== credential.generation))
          throw new Fail(409, 'message id already used')
        return { id, seq: old.seq, duplicate: true }
      }
      this.sql.exec('DELETE FROM ack_receipts WHERE id=?', id) // expired receipt, if any
      const dev = this.rows('SELECT revoked FROM devices WHERE name=?', target)[0]
      if (!dev || dev.revoked) throw new Fail(404, `no device named '${target}'`)
      // '@device' is the machine itself: its connector hands it to the front desk. Any other session must be one the
      // machine publishes (listed, or reply-only): the rest of its sessions cannot be reached from here.
      if (session !== '' && !this.rows('SELECT 1 FROM sessions WHERE device=? AND name=?', target, session).length) {
        const known = this.rows('SELECT name FROM sessions WHERE device=? AND listed=1 ORDER BY name', target).map(r => r.name)
        throw new Fail(404, `no session '${session}' on ${target}; known: ${known.join(', ') || 'none'}`)
      }
      const mine = this.rows('SELECT count(*) AS n, coalesce(sum(size), 0) AS bytes FROM messages WHERE to_device=?', target)[0]
      const all = this.rows('SELECT coalesce(sum(size), 0) AS bytes FROM messages')[0]
      if (mine.n >= MAX_PENDING_PER_DEVICE || mine.bytes + size > MAX_PENDING_BYTES_PER_DEVICE)
        throw new Fail(507, `${target} has too many undelivered messages; is its connector running?`)
      if (all.bytes + size > MAX_STORE_BYTES) throw new Fail(507, 'the relay is full; try again later')
      this.sql.exec('INSERT INTO messages (id, from_device, to_device, to_session, sender, body, size, created, from_generation) VALUES (?,?,?,?,?,?,?,?,?)',
        id, device, target, session, sender.trim(), body, size, t, credential.generation)
      attachments.forEach((a, idx) => {
        const parts = Math.max(1, Math.ceil(a.data.length / CHUNK))
        this.sql.exec('INSERT INTO attachments VALUES (?,?,?,?,?,?)', id, idx, a.name, a.size, a.sha256, parts)
        for (let p = 0; p < parts; p++) this.sql.exec('INSERT INTO chunks VALUES (?,?,?,?)', id, idx, p, a.data.slice(p * CHUNK, (p + 1) * CHUNK))
      })
      const seq = this.rows('SELECT seq FROM messages WHERE id=?', id)[0].seq
      return { id, seq, duplicate: false, target }
    })
    if (!result.duplicate) {
      this.ring(result.target)
      delete result.target
    }
    return result
  }

  pending(credential) {
    this.requireCredential(credential)
    const out = []
    // Read sizes first. size includes base64 and body bytes; the extra body weight bounds JSON escaping.
    // The fixed allowance covers the metadata of MAX_FILES (including escaped names) and envelope.
    const candidates = this.rows(`SELECT m.seq, m.size + 5 * length(CAST(m.body AS BLOB)) + 24576 AS wire_bound
      FROM messages m WHERE m.to_device=? ORDER BY m.seq LIMIT 50`, credential.device)
    let bytes = 32
    for (const candidate of candidates) {
      if (out.length && bytes + candidate.wire_bound > MAX_INBOX_BYTES) break
      bytes += candidate.wire_bound
      const r = this.rows(`SELECT m.*, coalesce(d.display_name, '') AS from_display
        FROM messages m LEFT JOIN devices d ON d.name=m.from_device WHERE m.seq=?`, candidate.seq)[0]
      const attachments = this.rows('SELECT idx, name, size, sha256 FROM attachments WHERE message_id=? ORDER BY idx', r.id).map(a => ({
        name: a.name,
        data: this.rows('SELECT data FROM chunks WHERE message_id=? AND idx=? ORDER BY part', r.id, a.idx).map(c => c.data).join(''),
        size: a.size,
        sha256: a.sha256,
      }))
      out.push({ id: r.id, seq: r.seq, from: r.from_device, fromDisplayName: r.from_display, to: r.to_session,
                 sender: r.sender, body: r.body, attachments, created: r.created, notice: r.from_device === 'relay' })
    }
    return out
  }

  async inbox(credential, wait) {
    const { device } = credential
    const messages = this.pending(credential)
    if (messages.length || wait <= 0) return { messages }
    if ((this.waits.get(device) || 0) >= MAX_WAITS_PER_DEVICE) return { messages } // enough long-polls open already
    this.waits.set(device, (this.waits.get(device) || 0) + 1)
    let wake, timer
    try {
      await new Promise(resolve => {
        wake = resolve
        if (!this.waiters.has(device)) this.waiters.set(device, new Set())
        this.waiters.get(device).add(resolve)
        timer = setTimeout(resolve, Math.min(wait, MAX_WAIT) * 1000)
      })
    } finally {
      clearTimeout(timer)
      const waiters = this.waiters.get(device)
      waiters?.delete(wake)
      if (!waiters?.size) this.waiters.delete(device)
      const left = this.waits.get(device) - 1
      if (left) this.waits.set(device, left)
      else this.waits.delete(device)
    }
    return { messages: this.pending(credential) }
  }

  ack(device, data) {
    const ids = data.ids
    if (!Array.isArray(ids) || !ids.every(i => typeof i === 'string')) throw new Fail(400, 'ids must be a list of message ids')
    let acked = 0
    const t = now()
    this.ctx.storage.transactionSync(() => {
      for (const id of new Set(ids)) {
        // The recipient can record only messages it owns; receipt and payload deletion are atomic.
        this.sql.exec(`INSERT OR REPLACE INTO ack_receipts (seq, id, from_device, from_generation, expires)
          SELECT seq, id, from_device, from_generation, ? FROM messages WHERE to_device=? AND id=?`,
          t + KEEP_ACK_RECEIPTS, device, id)
        const n = this.sql.exec('DELETE FROM messages WHERE to_device=? AND id=?', device, id).rowsWritten
        if (n) {
          acked += 1
          this.sql.exec('DELETE FROM attachments WHERE message_id=?', id)
          this.sql.exec('DELETE FROM chunks WHERE message_id=?', id)
        }
      }
      if (acked) {
        this.sql.exec('DELETE FROM ack_receipts WHERE expires <= ?', t)
        this.sql.exec('DELETE FROM ack_receipts WHERE receipt_order <= (SELECT max(receipt_order) FROM ack_receipts) - ?', MAX_ACK_RECEIPTS)
      }
    })
    // More than one page waits, or something came in meanwhile: ring again rather than have the connector ask.
    if (acked && this.rows('SELECT 1 FROM messages WHERE to_device=? LIMIT 1', device).length) this.ring(device)
    return { acked }
  }

  async alarm() {
    const t = now()
    this.ctx.storage.transactionSync(() => {
      const old = this.rows('SELECT id FROM messages WHERE created < ?', t - KEEP_UNACKED).map(r => r.id)
      for (const id of old) {
        this.sql.exec('DELETE FROM messages WHERE id=?', id)
        this.sql.exec('DELETE FROM attachments WHERE message_id=?', id)
        this.sql.exec('DELETE FROM chunks WHERE message_id=?', id)
      }
      this.sql.exec('DELETE FROM invites WHERE expires < ? OR uses_left <= 0', t)
      this.sql.exec('DELETE FROM ack_receipts WHERE expires <= ?', t)
      this.sql.exec('DELETE FROM web WHERE expires < ?', t)
      purgeProbes(this.sql, t)
      this.sql.exec('DELETE FROM handover WHERE created < ?', t - HANDOVER_TTL)
    })
    await this.ctx.storage.setAlarm(Date.now() + 3600 * 1000)
  }

  async fetch(request) {
    const url = new URL(request.url)
    const path = url.pathname.replace(/\/+$/, '')
    const method = request.method
    const ip = request.headers.get('X-Client-IP') || 'local'
    try {
      if (method === 'GET' && path === '/v1/health') return json(200, { ok: true, version: VERSION, platform: 'cloudflare', capabilities: CAPABILITIES })
      if (this.blocked(ip)) throw new Fail(429, 'too many failed attempts from this address; wait 10 minutes')
      if (path.startsWith('/v1/admin/')) return json(200, await this.admin(request, ip, path, url.origin))
      if (method === 'POST' && path === '/v1/join') {
        try {
          return json(200, await this.join(await this.body(request, MAX_JOIN_REQUEST), url.origin))
        } catch (error) {
          if (error instanceof Fail && [400, 403, 409].includes(error.status)) this.failed(ip)
          throw error
        }
      }
      if (method === 'POST' && (path === '/v1/invite-info' || path === '/v1/web/session')) {
        try {
          const data = await this.body(request, MAX_JOIN_REQUEST)
          return json(200, path === '/v1/invite-info' ? await this.inviteInfo(data, url.origin) : await this.webSession(data))
        } catch (error) {
          if (error instanceof Fail && [400, 403].includes(error.status)) this.failed(ip)
          throw error
        }
      }
      let credential
      try {
        credential = await this.auth(request)
      } catch (error) {
        this.failed(ip)
        throw error
      }
      const { device, web } = credential
      // A Durable Object cannot interleave synchronous work: recheck after a body read and before
      // handing control to the synchronous operation. Async operations recheck again before acting.
      this.requireCredential(credential)
      const body = limit => this.body(request, limit)
      const checked = (op, data) => {
        const { role } = this.requireCredential(credential)
        return op(data, role)
      }
      if (method === 'GET' && path === '/v1/me') return json(200, this.me(device))
      if (method === 'PUT' && path === '/v1/me') return json(200, checked(a => this.setDisplayName(device, a), await body(MAX_JOIN_REQUEST)))
      if (method === 'GET' && path === '/v1/directory') return json(200, this.directory())
      if (method === 'POST' && path === '/v1/kick') return json(200, checked(a => this.kick(device, a), await body(MAX_JOIN_REQUEST)))
      if (method === 'POST' && path === '/v1/role') return json(200, checked(a => this.setRole(device, a), await body(MAX_JOIN_REQUEST)))
      if (method === 'POST' && path === '/v1/handover') return json(200, checked(a => this.handover(device, a), await body(MAX_JOIN_REQUEST)))
      if (method === 'POST' && path === '/v1/handover/accept') return json(200, this.acceptHandover(device))
      if (method === 'POST' && path === '/v1/handover/cancel') return json(200, this.cancelHandover(device))
      if (method === 'POST' && path === '/v1/invites') return json(200, await this.createInvite(credential, await body(MAX_JOIN_REQUEST), url.origin))
      if (method === 'GET' && path === '/v1/invites') {
        if (RANK[this.roleOf(device)] < RANK.admin) throw new Fail(403, 'only the master and admins may see invites')
        return json(200, { invites: this.listInvites() })
      }
      if (method === 'POST' && path === '/v1/invites/cancel')
        return json(200, checked((a, role) => this.cancelInvite(device, role, a), await body(MAX_JOIN_REQUEST)))
      if (method === 'POST' && path === '/v1/web/logout') return json(200, this.webLogout(credential))
      if (web) throw new Fail(403, 'a web session can manage the relay, not send or receive; use the connector')
      if (path === PROBE_PATH || path.startsWith(PROBE_PATH + '/')) {
        const data = method === 'POST' ? await body(MAX_JOIN_REQUEST) : null
        this.requireCredential(credential)
        const result = handleProbe(this, credential, method, path, data, now(), Fail)
        if (method === 'POST' && path === PROBE_PATH && result.status === 'queued') this.ring(result.peer.device, 'probe')
        return json(200, result)
      }
      if (method === 'POST' && path === '/v1/web/link') return json(200, await this.webLink(credential, url.origin))
      if (method === 'PUT' && path === '/v1/sessions') return json(200, checked(a => this.putSessions(device, a), await body(MAX_SMALL_REQUEST)))
      if (method === 'POST' && path === '/v1/messages') return json(200, await this.postMessage(credential, await body(MAX_REQUEST)))
      if (method === 'GET' && path === '/v1/socket') return this.openSocket(request, credential)
      if (method === 'GET' && path === '/v1/inbox') {
        const wait = Number(url.searchParams.get('wait') || 0)
        if (!Number.isFinite(wait)) throw new Fail(400, 'wait must be a number of seconds')
        const result = await this.inbox(credential, Math.max(0, wait))
        this.requireCredential(credential)
        const response = json(200, result)
        if (!result.messages.length) response.headers.set(INBOX_EMPTY, '1')
        return response
      }
      if (method === 'POST' && path === '/v1/leave') return json(200, this.leave(device))
      if (method === 'POST' && path === '/v1/ack') return json(200, checked(a => this.ack(device, a), await body(MAX_SMALL_REQUEST)))
      throw new Fail(404, 'no such endpoint')
    } catch (error) {
      if (error instanceof Fail) return json(error.status, { error: error.message })
      console.error('relay error', method, path, String(error && error.stack || error))
      return json(500, { error: 'internal error' })
    }
  }
}
