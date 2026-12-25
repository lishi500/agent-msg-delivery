/**
 * dsh-agent-inbox host logic with no dsh imports, so it can be tested outside dsh.
 * `makeMessage` is dsh-llm's createUserMessage in production.
 */
import { execFile, spawn } from 'node:child_process'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)))
const BRIDGE_TIMEOUT_MS = 15000
const NETWORK_COMMANDS = new Set(['rename', 'summary', 'share', 'front-desk', 'claim-front-desk', 'release-front-desk',
  'invite', 'cancel-invite', 'kick', 'role', 'set-name', 'web'])

/** Spaces run concurrently; team makes at most three sequential 10s requests per space. */
export function bridgeTimeout(args) {
  return args[0] === 'team' ? 45000 : NETWORK_COMMANDS.has(args[0]) ? 20000 : BRIDGE_TIMEOUT_MS
}

export function pythonCandidates(platform = process.platform) {
  return platform === 'win32' ? [['py', '-3'], ['python'], ['python3']] : [['/usr/bin/python3'], ['python3']]
}

let pythonProbe
export function resolvePython(config) {
  const override = config.python || process.env.AGENT_INBOX_PYTHON
  if (override) return Promise.resolve([override])
  if (!pythonProbe) {
    pythonProbe = (async () => {
      for (const [command, ...args] of pythonCandidates()) {
        // Retry discovery only, never an actual bridge action (which can mutate the inbox).
        const valid = await new Promise(resolve => {
          execFile(command, [...args, '-c', 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)'],
            { timeout: 2500, windowsHide: true }, error => resolve(!error))
        })
        if (valid) return [command, ...args]
      }
      throw new Error('Python 3.8+ is unavailable; install it on PATH or set the plugin python executable')
    })().catch(error => { pythonProbe = undefined; throw error })
  }
  return pythonProbe
}

/** Run one bridge command; always resolves to {ok, ...} and never throws. */
export async function runBridge(config, args) {
  let python
  try { python = await resolvePython(config) } catch (error) { return { ok: false, error: String(error.message) } }
  return new Promise(resolve => {
    const env = { ...process.env, AGENT_INBOX_HOST: 'dsh', PYTHONIOENCODING: 'utf-8' }
    if (config.storeCode) env.AGENT_INBOX_STORE_CODE = config.storeCode
    if (config.runtime) {
      env.POC_RUNTIME_DIR = config.runtime
      env.AGENT_INBOX_RUNTIME = config.runtime
    }
    // Explicit overrides also let tests use a throwaway home without reading/migrating live relay settings.
    if (config.home) { env.AGENT_MSG_DELIVERY_HOME = config.home; delete env.AGENT_MSG_DELIVERY_RELAY_CONFIG }
    if (config.relayConfig) env.AGENT_MSG_DELIVERY_RELAY_CONFIG = config.relayConfig
    let out = ''
    let err = ''
    let done = false
    const finish = value => { if (!done) { done = true; resolve(value) } }
    let child
    try {
      child = spawn(python[0], [...python.slice(1), join(ROOT, 'bin', 'inbox_bridge.py'), ...args.map(String)], { env, windowsHide: true })
    } catch (error) {
      finish({ ok: false, error: `bridge failed to start: ${error}` })
      return
    }
    const timer = setTimeout(() => { child.kill(); finish({ ok: false, error: 'bridge timed out' }) }, bridgeTimeout(args))
    child.stdout.setEncoding('utf8')
    child.stderr.setEncoding('utf8')
    child.stdout.on('data', chunk => { out += chunk })
    child.stderr.on('data', chunk => { err += chunk })
    child.on('error', error => { clearTimeout(timer); finish({ ok: false, error: `bridge failed: ${error.message}` }) })
    child.on('close', code => {
      clearTimeout(timer)
      const line = out.trim().split('\n').at(-1) ?? ''
      if (!line) return finish({ ok: false, error: `bridge printed nothing (exit ${code}) ${err.slice(0, 200)}` })
      try { finish(JSON.parse(line)) } catch { finish({ ok: false, error: `bridge printed non-JSON: ${line.slice(0, 200)}` }) }
    })
  })
}

/**
 * The live agent to deliver into. `opts.agent` (the agent a command was typed in) wins. `opts.liveOnly` looks
 * only at agents already running and never resumes one, so it cannot start a second agent for a session a
 * front end (the TUI) owns. Otherwise the session controller resolves or resumes the session. Never throws.
 */
async function target(ctx, sessionId, opts) {
  if (opts.agent !== undefined) return { agent: opts.agent }
  try {
    if (opts.liveOnly) {
      const agent = ctx.get?.('agents')?.get(sessionId)
      return agent === undefined ? { refused: 'session is not running in this dsh process' } : { agent }
    }
    const resolved = await ctx.sessionController.resolveAgent(sessionId)
    if (resolved === undefined || 'error' in resolved) {
      return { refused: `session is not available: ${resolved?.error?.message ?? 'unknown session'}` }
    }
    return { agent: resolved.agent }
  } catch (error) {
    return { refused: `session is not available: ${String(error?.message ?? error)}` }
  }
}

/**
 * Deliver one message into one session. The session is found before the store is touched, so a missing
 * session leaves the message pending. After the reservation, any failure is recorded as unknown, not retried.
 */
export async function deliver(ctx, bridge, makeMessage, sessionId, messageId, mode, epoch, opts = {}) {
  const inactive = () => opts.isCurrent?.() === false
  const inactiveReason = opts.inactiveReason ?? 'the TUI session is no longer active'
  if (inactive()) return { ok: false, refused: inactiveReason }
  const found = await target(ctx, sessionId, opts)
  if (inactive()) return { ok: false, refused: inactiveReason }
  if (found.agent === undefined) return { ok: false, refused: found.refused }
  if (String(found.agent.session?.id) !== sessionId) return { ok: false, refused: 'agent belongs to another session' }
  const reserved = await bridge(['reserve', sessionId, messageId, mode, epoch ?? ''])
  if (!reserved.ok) return reserved
  const held = reserved.message
  const text = held.deliveryText ?? `Message from ${held.sender} via Agent Msg Inbox (message id ${held.id}):\n\n${held.body}`
  let status = 'unknown'
  let detail
  try {
    const message = makeMessage({ content: [{ type: 'text', text }], source: { kind: 'user' } })
    if (mode === 'auto') {
      if (inactive()) throw new Error(inactiveReason)
      const checked = await bridge(['check-auto', sessionId, messageId, epoch])
      if (!checked.ok) throw new Error(checked.refused ?? checked.error ?? 'Auto authorization could not be confirmed')
    }
    if (inactive()) throw new Error(inactiveReason)
    if (String(found.agent.session?.id) !== sessionId) throw new Error('agent belongs to another session')
    // No await from the final cancellation/target checks to invoking the SDK handoff.
    found.agent.followup(message)
    if (!await ctx.sessions.flush(found.agent.session)) throw new Error('the session did not confirm it saved the message')
    status = 'submitted'
  } catch (error) {
    detail = String(error?.message ?? error)
  }
  const finished = await bridge(['finish', sessionId, messageId, status])
  return { ok: status === 'submitted', status, detail, recorded: finished.ok }
}

/** The command that shows a file in Finder or Explorer without opening it. */
export function revealCommand(path, platform = process.platform) {
  if (platform === 'win32') {
    if (path.includes('"')) throw new Error('unexpected attachment path')
    // Explorer reads its own command line: the quotes belong around the path only.
    return ['explorer.exe', [`/select,"${path.replaceAll('/', '\\')}"`], { windowsVerbatimArguments: true }]
  }
  return platform === 'darwin' ? ['/usr/bin/open', ['-R', path], {}] : ['xdg-open', [dirname(path)], {}]
}

/** Show one checked attachment copy in Finder or Explorer (the store verifies session, location and SHA-256 first). */
export async function reveal(bridge, sessionId, messageId, index) {
  const checked = await bridge(['attachment', sessionId, messageId, index])
  if (!checked.ok) return checked
  return new Promise(resolve => {
    const [command, args, options] = revealCommand(checked.file.path)
    const child = spawn(command, args, options)
    child.on('error', error => resolve({ ok: false, error: String(error.message) }))
    // Explorer exits 1 even when it worked.
    child.on('close', code => resolve(code === 0 || (process.platform === 'win32' && code === 1) ? { ok: true }
      : { ok: false, error: `${command} exited ${code}` }))
  })
}

/**
 * Dispatch one action. Unknown actions are refused. `body` may come from the browser; `opts` (delivery target,
 * see `target`) only ever comes from in-process callers.
 */
const ACTION_FIELDS = {
  deliver: ['id', 'mode', 'epoch'], dismiss: ['id'], restore: ['id'], rename: ['name'],
  'auto-on': [], 'auto-off': [], attachment: ['id', 'index'], reveal: ['id', 'index'],
  summary: ['text'], share: ['on', 'target', 'space'], 'front-desk': ['target', 'space'],
  invite: ['role', 'space'], 'cancel-invite': ['id', 'space'], kick: ['machine', 'space'],
  introduce: [], role: ['machine', 'role', 'space'], 'set-name': ['name', 'space'], web: ['space'],
}
const text = (value, max = 256, empty = false) => typeof value === 'string' && (empty || value.length > 0)
  && value.length <= max && !/[\u0000-\u001f\u007f]/.test(value)

/** Fence Auto handoffs on admission of a mode change, not after its bridge response.
 * Serialize mode writes only with each other; Manual must not wait behind deliveries.
 */
export function createAutoControl(enqueue = (_session, task) => task()) {
  const sessions = new Map()
  const local = session => {
    if (!sessions.has(session)) sessions.set(session, { generation: 0, changes: 0, deliveries: 0 })
    return sessions.get(session)
  }
  const release = (session, state) => {
    if (!state.changes && !state.deliveries) sessions.delete(session)
  }
  return {
    async deliver(session, mode, opts, task) {
      if (mode !== 'auto') return enqueue(session, () => task(opts))
      const state = local(session)
      if (state.changes) return { ok: false, refused: 'Auto settings are changing; not sending' }
      const generation = state.generation
      state.deliveries++
      const isCurrent = () => state.generation === generation && !state.changes && opts.isCurrent?.() !== false
      try {
        return await enqueue(session, () => task({ ...opts, isCurrent, inactiveReason: 'Auto settings or the active session changed; not sending' }))
      } finally {
        state.deliveries--
        release(session, state)
      }
    },
    async change(session, task) {
      const state = local(session)
      state.generation++
      state.changes++
      const next = state.tail ? state.tail.then(task, task) : Promise.resolve().then(task)
      state.tail = next
      try {
        return await next
      } finally {
        state.changes--
        release(session, state)
      }
    },
  }
}

export async function act(ctx, bridge, makeMessage, body, opts = {}) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) return { ok: false, refused: 'invalid action body' }
  if (typeof body.action !== 'string' || !Object.hasOwn(ACTION_FIELDS, body.action))
    return { ok: false, refused: 'unknown action' }
  const allowed = new Set(['action', 'session', ...ACTION_FIELDS[body.action]])
  if (Object.keys(body).some(key => !allowed.has(key))) return { ok: false, refused: 'unknown action field' }
  const session = text(body.session) ? body.session : ''
  if (!session) return { ok: false, refused: 'missing session' }
  const id = text(body.id) ? body.id : ''
  if (['deliver', 'dismiss', 'restore', 'attachment', 'reveal', 'cancel-invite'].includes(body.action) && !id)
    return { ok: false, refused: 'missing message or invite id' }
  if (body.space !== undefined && (!text(body.space, 32) || !/^[a-z0-9][a-z0-9-]*$/.test(body.space)))
    return { ok: false, refused: 'invalid space' }
  if (body.target !== undefined && !text(body.target)) return { ok: false, refused: 'invalid target session' }
  const selected = body.target ?? session
  const space = body.space ?? ''
  switch (body.action) {
    case 'deliver':
      if (body.mode !== 'manual' && body.mode !== 'auto') return { ok: false, refused: 'unknown mode' }
      if ((body.mode === 'auto' || body.epoch !== undefined) && (!Number.isSafeInteger(body.epoch) || body.epoch < 0))
        return { ok: false, refused: 'invalid auto epoch' }
      if (opts.autoControl) return opts.autoControl.deliver(session, body.mode, opts,
        scope => deliver(ctx, bridge, makeMessage, session, id, body.mode, body.mode === 'auto' ? body.epoch : undefined, scope))
      return deliver(ctx, bridge, makeMessage, session, id, body.mode, body.mode === 'auto' ? body.epoch : undefined, opts)
    case 'dismiss':
    case 'restore':
      return bridge([body.action, session, id])
    case 'rename':
      if (!text(body.name, 256, true) || !/^[a-z0-9][a-z0-9-]{1,31}$/.test(body.name.trim().toLowerCase()))
        return { ok: false, refused: 'invalid name' }
      return bridge(['rename', session, body.name])
    case 'set-name': {
      if (typeof body.name !== 'string' || /[@\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(body.name))
        return { ok: false, refused: 'invalid name' }
      const name = body.name.trim().replace(/\s+/gu, ' ')
      if (/\p{C}/u.test(name)) return { ok: false, refused: 'invalid name' }
      if (Buffer.byteLength(name, 'utf8') > 64) return { ok: false, refused: 'display name must be at most 64 UTF-8 bytes' }
      return bridge(['set-name', name, space])
    }
    case 'summary':
      if (!text(body.text, 140, true)) return { ok: false, refused: 'invalid summary' }
      return bridge(['summary', session, body.text])
    case 'share':
      if (typeof body.on !== 'boolean') return { ok: false, refused: 'share on must be boolean' }
      if (selected === 'none' || selected === 'default') return { ok: false, refused: 'invalid target session' }
      return bridge(['share', selected, body.on ? 'on' : 'off', 'person', space])
    case 'front-desk':
      if (selected === 'default' && !space) return { ok: false, refused: 'default front desk requires space' }
      return bridge(['front-desk', selected, space])
    case 'invite':
    case 'role':
      if (body.role !== 'member' && body.role !== 'admin') return { ok: false, refused: 'unknown role' }
      if (body.action === 'invite') return bridge(['invite', body.role, space])
      if (!text(body.machine)) return { ok: false, refused: 'invalid machine' }
      return bridge(['role', body.machine, body.role, space])
    case 'kick':
      if (!text(body.machine)) return { ok: false, refused: 'invalid machine' }
      return bridge(['kick', body.machine, space])
    case 'cancel-invite':
      return bridge(['cancel-invite', id, space])
    case 'introduce':
      return bridge(['introduce', session])
    case 'web':
      return bridge(['web', space])
    case 'auto-on':
    case 'auto-off':
      return opts.autoControl ? opts.autoControl.change(session, () => bridge([body.action, session])) : bridge([body.action, session])
    case 'attachment':
    case 'reveal':
      if (!Number.isSafeInteger(body.index) || body.index < 0) return { ok: false, refused: 'invalid attachment index' }
      return body.action === 'reveal' ? reveal(bridge, session, id, body.index) : bridge(['attachment', session, id, body.index])
    default:
      return { ok: false, refused: 'unknown action' }
  }
}

