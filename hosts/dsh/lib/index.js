/**
 * dsh-agent-inbox, host half.
 *
 * Messages from other agents (Codex, Claude Code, other dsh sessions, or `send.py`) land in a shared local
 * store guarded by a file lock. This half exposes that store to the browser half through a few authenticated
 * routes, and performs the one step only the host can do: entering a message into a session as a new user
 * turn. Nothing enters a conversation unless the person clicks Deliver, or turned on Auto for that session.
 *
 * Delivery is exactly once: the store moves the message pending -> submitting before anything is sent, and
 * records submitted (or unknown, never retried) afterwards. `agent.followup` queues its own turn, so a
 * delivery never interrupts a running turn.
 */
import { createUserMessage } from '@deepseek-ai/dsh-llm'
import { mountBand, runInbox } from './commands.js'
import { act, createAutoControl, runBridge } from './core.js'
import { resolvePython } from './core.js'
import { registerInvitationTool } from './onboarding.js'
import { registerLocalSendTool } from './local-send.js'
import { mountSpawnReplies } from './spawn-replies.js'

export const name = 'dsh-agent-inbox'
export const inject = ['sessionController', 'sessions']

const BASE = '/plugins/agent-inbox'
const WEB_SERVER_KEYS = ['webServer', 'httpServer']
const MAX_BODY = 64 * 1024

function sendJson(res, status, value) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' })
  res.end(JSON.stringify(value))
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let size = 0
    const chunks = []
    req.on('data', chunk => {
      size += chunk.length
      if (size > MAX_BODY) { reject(new Error('request body is too large')); req.destroy(); return }
      chunks.push(chunk)
    })
    req.on('end', () => {
      try { resolve(JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')) } catch { reject(new Error('invalid JSON')) }
    })
    req.on('error', reject)
  })
}

export function apply(ctx, config = {}) {
  registerInvitationTool(ctx, config, resolvePython)
  registerLocalSendTool(ctx, config)
  const bridge = args => runBridge(config, args)
  // One delivery at a time per session, in the order asked.
  const chains = new Map()
  const serial = (session, task) => {
    const next = (chains.get(session) ?? Promise.resolve()).then(task, task)
    const tail = next.catch(() => undefined)
    chains.set(session, tail)
    void tail.then(() => { if (chains.get(session) === tail) chains.delete(session) })
    return next
  }
  const autoControl = createAutoControl(serial)

  let registered = false
  const register = () => {
    if (registered) return
    const server = ctx.get(WEB_SERVER_KEYS[0]) ?? ctx.get(WEB_SERVER_KEYS[1])
    if (server === undefined) return
    registered = true
    ctx.effect(() => mountSpawnReplies(ctx, bridge, createUserMessage, autoControl), 'agent-inbox: paired replies')
    // Raw web routes do not inherit the connection's authentication; apply it here. No connection means no access.
    const guarded = handler => async (req, res) => {
      const connection = ctx.get('connection')
      const rejection = connection === undefined ? 503 : connection.requestRejection(req)
      if (rejection !== undefined) return sendJson(res, rejection, { ok: false, error: 'not authorized' })
      try { await handler(req, res) } catch (error) { sendJson(res, 500, { ok: false, error: String(error?.message ?? error) }) }
    }
    ctx.effect(() => server.register({
      kind: 'exact',
      path: `${BASE}/snapshot`,
      handler: guarded(async (req, res) => {
        if (req.method !== 'GET') return sendJson(res, 405, { ok: false, error: 'GET only' })
        const session = new URL(req.url ?? '/', 'http://x').searchParams.get('session') ?? ''
        if (!session) return sendJson(res, 400, { ok: false, refused: 'missing session' })
        sendJson(res, 200, await bridge(['snapshot', session]))
      }),
    }), 'agent-inbox: snapshot route')
    ctx.effect(() => server.register({
      kind: 'exact',
      path: `${BASE}/team`,
      handler: guarded(async (req, res) => {
        if (req.method !== 'GET') return sendJson(res, 405, { ok: false, error: 'GET only' })
        const session = new URL(req.url ?? '/', 'http://x').searchParams.get('session') ?? ''
        if (!session || session.length > 256 || /[\u0000-\u001f\u007f]/.test(session))
          return sendJson(res, 400, { ok: false, refused: 'missing or invalid session' })
        sendJson(res, 200, await bridge(['team', session]))
      }),
    }), 'agent-inbox: team route')
    ctx.effect(() => server.register({
      kind: 'exact',
      path: `${BASE}/action`,
      handler: guarded(async (req, res) => {
        if (req.method !== 'POST') return sendJson(res, 405, { ok: false, error: 'POST only' })
        let body
        try { body = await readBody(req) } catch (error) {
          return sendJson(res, 400, { ok: false, refused: String(error?.message ?? error) })
        }
        const result = await act(ctx, bridge, createUserMessage, body, { autoControl })
        sendJson(res, 200, result)
      }),
    }), 'agent-inbox: action route')
  }
  register()
  ctx.on('internal/service', key => { if (WEB_SERVER_KEYS.includes(key)) register() })

  // `/inbox` slash command: acts on the session it is typed in.
  ctx.inject(['commands'], commandCtx => {
    commandCtx.effect(() => commandCtx.commands.register({
      name: 'inbox',
      description: 'Agent Msg Inbox: list, show, deliver or ignore messages from other agents',
      // Deliver into the exact agent the command was typed in (the TUI's agent is not resumable by id).
      handler: invocation => runInbox(ctx, bridge, createUserMessage, String(invocation.agent.session.id),
        invocation.rawInput ?? '', invocation.agent, { autoControl }),
    }), 'agent-inbox: /inbox command')
  })

  // TUI band (only where the dsh-cc TUI provides `tuiBands`); it also runs Auto there, as no browser panel does.
  ctx.inject(['tuiBands'], bandCtx => {
    bandCtx.effect(() => mountBand(bandCtx.tuiBands, bridge, (session, id, epoch, isCurrent) =>
      // Only a live agent: never resume a second agent for a session the TUI owns.
      act(ctx, bridge, createUserMessage, { action: 'deliver', session, id, mode: 'auto', epoch }, { liveOnly: true, isCurrent, autoControl })),
    'agent-inbox: TUI band')
  })
}
