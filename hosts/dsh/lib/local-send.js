/** Optional local send. Identity and approval both come from the invoking DSH host. */
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { resolvePython } from './core.js'

const TOOL = 'agent_msg_send_local'
const ID = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}$/
const MAX_BODY = 12_000
const MAX_OUTPUT = 4096
const BRIDGE_TIMEOUT_MS = 15_000
const BRIDGE = fileURLToPath(new URL('../bin/inbox_bridge.py', import.meta.url))
const denied = status => ({ ok: false, status })
const unknown = () => denied('send_unconfirmed')
const responseSchema = {
  type: 'object', required: ['ok', 'status'], additionalProperties: false,
  properties: {
    ok: { type: 'boolean' }, status: { type: 'string', enum: ['queued', 'invalid_arguments', 'caller_unavailable', 'approval_required', 'already_attempted', 'not_queued', 'send_unconfirmed'] },
    id: { type: 'string' }, sender: { type: 'string' }, senderSessionId: { type: 'string' },
    senderHost: { type: 'string', const: 'dsh' }, to: { type: 'string' }, toName: { type: 'string' },
  },
}

function valid(args) {
  return !!args && typeof args === 'object' && !Array.isArray(args) &&
    Object.keys(args).length === 2 && Object.hasOwn(args, 'to') && Object.hasOwn(args, 'body') &&
    typeof args.to === 'string' && ID.test(args.to) && typeof args.body === 'string' && !!args.body.trim() &&
    // Catch lone surrogates before UTF-8 conversion can silently replace them.
    !/[\uD800-\uDFFF]/u.test(args.body) && !args.body.includes('\0') && [...args.body].length <= MAX_BODY
}

function resultFor(raw, source) {
  if (raw && raw.ok === false && raw.status === 'not_queued') return denied('not_queued')
  if (!raw || raw.ok !== true || raw.status !== 'queued' || raw.senderHost !== 'dsh' ||
      raw.senderSessionId !== source || typeof raw.id !== 'string' || !/^[0-9a-f]{12,32}$/.test(raw.id) ||
      typeof raw.to !== 'string' || !ID.test(raw.to) || typeof raw.toName !== 'string' || !ID.test(raw.toName) ||
      typeof raw.sender !== 'string' || !ID.test(raw.sender)) return unknown()
  return { ok: true, status: 'queued', id: raw.id, sender: raw.sender, senderSessionId: source, senderHost: 'dsh', to: raw.to, toName: raw.toName }
}

/** No shell, no message in argv, no output excerpts, and no retry after dispatch. */
export function invokeLocalSend(config, python, source, { to, body }, signal, isCurrent) {
  if (!isCurrent()) return Promise.resolve(denied('caller_unavailable'))
  const env = { ...process.env, AGENT_INBOX_HOST: 'dsh', PYTHONIOENCODING: 'utf-8' }
  if (config.storeCode) env.AGENT_INBOX_STORE_CODE = config.storeCode
  if (config.runtime) { env.POC_RUNTIME_DIR = config.runtime; env.AGENT_INBOX_RUNTIME = config.runtime }
  if (config.home) { env.AGENT_MSG_DELIVERY_HOME = config.home; delete env.AGENT_MSG_DELIVERY_RELAY_CONFIG }
  if (config.relayConfig) env.AGENT_MSG_DELIVERY_RELAY_CONFIG = config.relayConfig
  return new Promise(resolve => {
    let child
    try {
      child = spawn(python[0], [...python.slice(1), BRIDGE, 'send-local', source, to], {
        env, shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
      })
    } catch { return resolve(unknown()) }
    let stopped = false, forced
    const stop = () => {
      if (stopped) return
      stopped = true
      child.stdin.destroy()
      child.kill()
      forced = setTimeout(() => child.kill('SIGKILL'), 1000)
      forced.unref()
    }
    const timer = setTimeout(stop, BRIDGE_TIMEOUT_MS)
    signal.addEventListener('abort', stop, { once: true })
    let size = 0
    const chunks = []
    child.stdout.on('data', chunk => {
      size += chunk.length
      if (size > MAX_OUTPUT) stop()
      else if (!stopped) chunks.push(chunk)
    })
    child.on('error', stop)
    child.stdin.on('error', stop)
    child.on('close', code => {
      clearTimeout(timer)
      clearTimeout(forced)
      signal.removeEventListener('abort', stop)
      if (stopped || code !== 0 || !isCurrent()) return resolve(unknown())
      try {
        resolve(resultFor(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(Buffer.concat(chunks))), source))
      } catch { resolve(unknown()) }
    })
    if (signal.aborted || !isCurrent()) stop()
    if (!stopped) child.stdin.end(Buffer.from(body, 'utf8'))
  })
}

export function registerLocalSendTool(ctx, config, getPython = resolvePython, send = invokeLocalSend) {
  if (config.enableLocalSend !== true) return
  const attempted = new WeakSet()
  return ctx.inject(['tools', 'agents', 'approval'], scope => scope.tools.register({
    name: TOOL,
    description: 'Queue a text message from this DSH session to an exact local Agent Msg Delivery inbox. Requires user approval for this call. Does not contact a relay, deliver into a conversation, or confirm that the recipient read it.',
    parameters: { type: 'object', required: ['to', 'body'], additionalProperties: false, properties: {
      to: { type: 'string', minLength: 1, maxLength: 256, description: 'Exact local session name or ID. Relay addresses are not supported.' },
      body: { type: 'string', minLength: 1, maxLength: MAX_BODY, description: 'Message text to queue.' },
    } },
    output: { schema: responseSchema, render: (_args, value) => [{ type: 'text', text: JSON.stringify(value) }] },
    async execute(args, exec) {
      if (!valid(args)) return denied('invalid_arguments')
      const { agent, signal, callId } = exec
      const session = agent?.session, source = session?.id
      const isCurrent = () => signal?.aborted === false && agent?.status === 'running' && agent.session === session &&
        typeof source === 'string' && ID.test(source) && session.id === source && !!session.header && session.header.origin !== 'subagent' &&
        scope.agents.get(source) === agent && ctx.sessions.get(source) === session
      if (!isCurrent() || typeof callId !== 'string' || !callId) return denied('caller_unavailable')
      if (attempted.has(exec)) return denied('already_attempted')
      attempted.add(exec)
      const message = Object.freeze({ to: args.to, body: args.body })
      // The normal tool pipeline already passed deployment policies before this
      // body. Require an affirmative, per-call user answer as an additional gate;
      // this is not a fallback for calls refused by that pipeline.
      try {
        const approval = scope.approval
        if (typeof approval?.request !== 'function' || await approval.request({
          agent, toolName: TOOL, callId, signal, reason: `Queue the message in this tool call to local Agent Msg Inbox ${message.to}.`,
        }) !== 'allowed-once') return denied('approval_required')
      } catch { return denied('approval_required') }
      if (!isCurrent()) return denied('caller_unavailable')
      let python
      try { python = await getPython(config) } catch { return denied('not_queued') }
      if (!isCurrent()) return denied('caller_unavailable')
      try { return resultFor(await send(config, python, source, message, signal, isCurrent), source) }
      catch { return unknown() }
    },
  }))
}
