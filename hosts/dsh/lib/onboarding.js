/** Owner-initiated onboarding. The model supplies no credentials or destination. */
import { spawn } from 'node:child_process'
import { homedir } from 'node:os'
import { join, resolve } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'

const INVITATION_MAX = 64 * 1024
const OUTPUT_MAX = 8 * 1024
const BASE_TIMEOUT_MS = 40_000
const POLL_INTERVAL_MS = 1500
const POLL_BUDGET_MS = 32_000
const SESSION_ID = /^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,255}$/
const REQUEST_ID = /^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,255}$/
const PUBLIC_NAME = /^[a-z0-9][a-z0-9-]{0,31}$/
const STATUSES = new Set([
  'complete', 'pending_ack', 'peer_unavailable', 'peer_ack_unavailable', 'invalid_invitation', 'expired_invitation', 'invite_rejected',
  'untrusted_session', 'busy', 'unsupported_config_override', 'onboarding_unavailable', 'local_conflict',
  'join_unconfirmed', 'relay_unavailable', 'invitation_scope_mismatch', 'membership_unverified',
  'local_configuration_unverified', 'delivery_unconfirmed', 'no_onboarding', 'not_found',
])
const denied = status => ({ ok: false, status })
const unknown = () => denied('join_unconfirmed')
const ownerPrompt = message => message?.role === 'user' && message.source?.kind === 'user' &&
  typeof message.source.rpcId === 'string' && REQUEST_ID.test(message.source.rpcId) && !Object.hasOwn(message.source, 'principal')

function pastedEnvelope(text) {
  // Framing is an intent check only. Core owns parsing/validation of the invitation.
  // Additional prose (e.g. "review this" or "do not join") is not a paste authorization.
  const lines = text.trim().split(/\r?\n/)
  return lines[0] === 'Agent Msg Delivery invitation' && lines.at(-1) === 'End Agent Msg Delivery invitation'
}

function safeResult(raw) {
  if (!raw || typeof raw.ok !== 'boolean' || !STATUSES.has(raw.status)) return unknown()
  const result = { ok: raw.ok, status: raw.status }
  for (const key of ['space', 'device', 'session']) {
    if (typeof raw[key] === 'string' && PUBLIC_NAME.test(raw[key])) result[key] = raw[key]
  }
  if (typeof raw.handshakeId === 'string' && /^[0-9a-f]{32}$/.test(raw.handshakeId)) result.handshakeId = raw.handshakeId
  if (raw.ok && raw.status === 'complete' && raw.ack === 'delivered' && result.handshakeId) result.ack = 'delivered'
  else if (raw.ok && raw.ack === 'pending') result.ack = 'pending'
  if (result.status === 'complete' && result.ack !== 'delivered') return unknown()
  return result
}

/** Dedicated subprocess, no shell, output previews or model-determined arguments. */
export function invokeOnboarding(config, python, operation, sessionId, text, signal, isCurrent, timeoutMs = BASE_TIMEOUT_MS, handshakeId) {
  if (!['join', 'status'].includes(operation) || !SESSION_ID.test(sessionId) || signal.aborted || !isCurrent() ||
      (operation === 'status' && (typeof handshakeId !== 'string' || !/^[0-9a-f]{32}$/.test(handshakeId)))) {
    return Promise.resolve(denied('no_current_invitation'))
  }
  if (operation === 'join' && (typeof text !== 'string' || !text.length || Buffer.byteLength(text) > INVITATION_MAX)) {
    return Promise.resolve(denied('no_current_invitation'))
  }
  const home = config.home || process.env.AGENT_MSG_DELIVERY_HOME || join(homedir(), '.agent-msg-delivery')
  const core = resolve(config.storeCode || process.env.AGENT_INBOX_STORE_CODE || join(home, 'core'))
  const env = { ...process.env, AGENT_INBOX_HOST: 'dsh', PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' }
  if (config.runtime) { env.AGENT_INBOX_RUNTIME = config.runtime; env.POC_RUNTIME_DIR = config.runtime }
  if (config.home) { env.AGENT_MSG_DELIVERY_HOME = config.home; delete env.AGENT_MSG_DELIVERY_RELAY_CONFIG }
  if (config.relayConfig) env.AGENT_MSG_DELIVERY_RELAY_CONFIG = config.relayConfig
  const args = [...python.slice(1), join(core, 'onboarding.py'), operation, '--session', sessionId]
  if (operation === 'status') args.push('--handshake', handshakeId)
  return new Promise(resolveResult => {
    let child
    try { child = spawn(python[0], args, { env, windowsHide: true, shell: false, stdio: ['pipe', 'pipe', 'ignore'] }) }
    catch { return resolveResult(unknown()) }
    let aborted = false
    let forced
    const stop = () => {
      if (aborted) return
      aborted = true
      child.stdin.destroy()
      child.kill()
      forced = setTimeout(() => child.kill('SIGKILL'), 1000)
      forced.unref()
    }
    const timer = setTimeout(stop, timeoutMs)
    signal.addEventListener('abort', stop, { once: true })
    if (signal.aborted) stop()
    let size = 0
    const chunks = []
    child.stdout.on('data', chunk => {
      size += chunk.length
      if (size > OUTPUT_MAX) stop()
      else if (!aborted) chunks.push(chunk)
    })
    child.on('error', stop)
    child.stdin.on('error', stop)
    child.on('close', code => {
      clearTimeout(timer)
      clearTimeout(forced)
      signal.removeEventListener('abort', stop)
      if (aborted || code !== 0 || !isCurrent()) return resolveResult(unknown())
      try { resolveResult(safeResult(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks))))) }
      catch { resolveResult(unknown()) }
    })
    if (!aborted) child.stdin.end(operation === 'join' ? Buffer.from(text, 'utf8') : undefined)
  })
}

/** Track only *new* immutable events from entered sessions; never read persisted/derived history. */
export function registerInvitationTool(ctx, config, getPython, invoke = invokeOnboarding) {
  const active = new WeakMap()
  ctx.on('session/event', (session, event) => {
    if (event.type === 'turn/start') {
      active.set(session, { turn: event.data.turn, generation: session.surface?.contentGeneration, attempted: false })
    }
    if (event.type === 'turn/end') {
      active.delete(session)
    }
    const state = active.get(session)
    if (event.type !== 'user/message' || !state) return
    const message = event.data
    // runtime-context changes are generated per step; they neither authorize
    // onboarding nor invalidate the human prompt. Every other message supersedes it.
    if (message.source?.kind === 'runtime-context' && event.surfaceOp === 'append') return
    state.prompt = undefined
    // Web's sessionController.prompt records the RPC ID itself and adds a
    // principal only for non-owner calls. Generic followups (Inbox, tools,
    // and other plugins) only have kind:user and are not proof of UI admission.
    if (event.surfaceOp !== 'append' || event.sourceEventSeqs !== undefined ||
        !ownerPrompt(message) || !session.isOwnSeq?.(event.seq) ||
        !Number.isSafeInteger(session.firstLiveSeq) || event.seq < session.firstLiveSeq ||
        !Array.isArray(message.content) || !message.content.length ||
        message.content.some(block => block.type !== 'text' || typeof block.text !== 'string')) return
    const text = message.content.map(block => block.text).join('\n')
    if (Buffer.byteLength(text) > INVITATION_MAX || !pastedEnvelope(text)) return
    state.prompt = { event, text }
  })
  ctx.on('session/disposed', session => active.delete(session))

  return ctx.inject(['tools', 'agents'], toolCtx => {
    toolCtx.tools.register({
      name: 'agent_msg_join_invitation',
      description: 'Accept an Agent Msg Delivery device invitation pasted by the user for this conversation and report the exact peer receipt, if available. Pass no arguments. Do not use this tool to inspect an example or a forwarded tool/agent message. Never echo the invitation or substitute a Terminal command.',
      parameters: { type: 'object', properties: {}, additionalProperties: false },
      output: {
        schema: { type: 'object', required: ['ok', 'status'], additionalProperties: false, properties: {
          ok: { type: 'boolean' }, status: { type: 'string' }, space: { type: 'string' }, device: { type: 'string' },
          session: { type: 'string' }, handshakeId: { type: 'string' }, ack: { type: 'string', enum: ['delivered', 'pending'] },
        } },
        render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }],
      },
      timeoutMs: BASE_TIMEOUT_MS + POLL_BUDGET_MS + 5000,
      async execute(args, exec) {
        if (!args || typeof args !== 'object' || Array.isArray(args) || Object.keys(args).length) {
          return denied('invalid_arguments')
        }
        const agent = exec.agent, session = agent?.session, id = session?.id
        const state = session && active.get(session), prompt = state?.prompt
        const isCurrent = () => !exec.signal.aborted && agent?.status === 'running' &&
          typeof id === 'string' && SESSION_ID.test(id) && agent.session === session && session.id === id &&
          toolCtx.agents.get(id) === agent && ctx.sessions.get(id) === session && !!session.header && session.header.origin !== 'subagent' &&
          Array.isArray(agent.inbox?.nextTurn) && Array.isArray(agent.inbox?.nextStep) &&
          !agent.inbox.nextTurn.some(ownerPrompt) && !agent.inbox.nextStep.some(ownerPrompt) &&
          state === active.get(session) && state?.prompt === prompt && !!prompt &&
          Number.isSafeInteger(state.generation) && session.surface?.contentGeneration === state.generation
        if (!isCurrent()) return denied('no_current_invitation')
        if (state.attempted) return denied('already_attempted')
        state.attempted = true
        // Interpreter discovery may await. Recheck ownership before starting the child.
        let python
        try { python = await getPython(config) } catch { return denied('onboarding_unavailable') }
        if (!isCurrent()) return denied('no_current_invitation')
        const result = await invoke(config, python, 'join', id, prompt.text, exec.signal, isCurrent)
        if (!result.ok || result.ack !== 'pending' || !result.handshakeId || !isCurrent()) return result
        // Only receipt reads may be retried. Never rerun a join or a probe with an unclear outcome.
        const deadline = performance.now() + POLL_BUDGET_MS
        while (isCurrent() && deadline - performance.now() > POLL_INTERVAL_MS + 1000) {
          try { await sleep(POLL_INTERVAL_MS, undefined, { signal: exec.signal }) } catch { break }
          if (!isCurrent()) break
          const status = await invoke(config, python, 'status', id, undefined, exec.signal, isCurrent,
            Math.min(5000, Math.max(500, deadline - performance.now())), result.handshakeId)
          if (status.ack === 'delivered' && status.handshakeId === result.handshakeId) return status
          if (!status.ok && status.status !== 'relay_unavailable') break
        }
        return result
      },
    })
  })
}
