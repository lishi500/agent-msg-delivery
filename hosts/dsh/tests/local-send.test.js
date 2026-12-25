import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, realpathSync, rmSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { invokeLocalSend, registerLocalSendTool } from '../lib/local-send.js'
import { pythonSync } from './python.js'

const TOOL = 'agent_msg_send_local'
const SOURCE = 'sdk-session-abc123'
const TO = 'test-recipient'
const body = '本机消息 🐱'
const message = { to: TO, body }
const callback = () => ({ ok: true, status: 'queued', id: 'a'.repeat(16), sender: 'sdk-source', senderSessionId: SOURCE,
  senderHost: 'dsh', to: 'sdk-recipient-abc123', toName: TO, body, unrelated: 'private' })
const wait = () => { let release; const promise = new Promise(resolve => { release = resolve }); return { promise, release } }

function fixture({ enabled = true, approval, getPython = async () => ['python'], bridge = callback, registry } = {}) {
  let tool
  const s = { id: SOURCE, header: {} }, a = { session: s, status: 'running' }
  let currentAgent = a, currentSession = s
  const asked = [], sent = []
  const ctx = { sessions: { get: () => currentSession },
    inject: (keys, install) => {
      assert.deepEqual(keys, ['tools', 'agents', 'approval'])
      return install({ agents: { get: () => currentAgent }, tools: { register: definition => {
        assert.equal(definition.name, TOOL)
        tool = definition
        registry?.register(definition)
      } }, approval: approval === false ? undefined : { request: async request => {
        asked.push(request)
        return approval ? approval(request) : 'allowed-once'
      } } })
    } }
  registerLocalSendTool(ctx, { enableLocalSend: enabled }, getPython, async (cfg, py, source, args, ...rest) => {
    sent.push({ cfg, py, source, args })
    return bridge(cfg, py, source, args, ...rest)
  })
  return { a, s, tool, asked, sent, replaceAgent: x => { currentAgent = x }, replaceSession: x => { currentSession = x } }
}
const execution = (w, extra = {}) => ({ agent: w.a, signal: new AbortController().signal, callId: 'synthetic-tool-call', ...extra })

test('disabled by default; model arguments cannot alter source, host, scope or authorization', async () => {
  for (const enabled of [false, null, 'true']) assert.equal(fixture({ enabled }).tool, undefined)
  const w = fixture()
  for (const payload of [{ ...message, sender: SOURCE }, { ...message, host: 'claude' }, { ...message, approved: true },
    { ...message, to: 'receiver@machine' }, { ...message, to: '' }, { ...message, body: '  ' }, { ...message, body: '\ud800' },
    { ...message, body: 'a'.repeat(12001) }]) {
    assert.deepEqual(await w.tool.execute(payload, execution(w)), { ok: false, status: 'invalid_arguments' })
  }
  assert.equal(w.asked.length, 0); assert.equal(w.sent.length, 0)
  assert.deepEqual(await w.tool.execute(message, execution(w, { agent: undefined })), { ok: false, status: 'caller_unavailable' })
  w.s.header.origin = 'subagent'
  assert.deepEqual(await w.tool.execute(message, execution(w)), { ok: false, status: 'caller_unavailable' })
})

test('requires exact one-call host approval; only safe receipt fields are returned; never replays execution', async () => {
  for (const approval of [false, () => 'rejected', () => 'cancelled', () => 'unavailable', () => { throw Error('host rejection') }]) {
    const w = fixture({ approval })
    const exec = execution(w)
    assert.deepEqual(await w.tool.execute(message, exec), { ok: false, status: 'approval_required' })
    assert.deepEqual(await w.tool.execute(message, exec), { ok: false, status: 'already_attempted' })
    assert.equal(w.sent.length, 0)
  }
  const w = fixture(), exec = execution(w)
  const result = await w.tool.execute(message, exec)
  assert.deepEqual(result, { ok: true, status: 'queued', id: 'a'.repeat(16), sender: 'sdk-source', senderSessionId: SOURCE,
    senderHost: 'dsh', to: 'sdk-recipient-abc123', toName: TO })
  assert.equal(w.asked[0].agent, w.a); assert.equal(w.asked[0].callId, exec.callId)
  assert.deepEqual(await w.tool.execute(message, exec), { ok: false, status: 'already_attempted' })
  assert.equal(w.sent.length, 1); assert.equal(w.sent[0].source, SOURCE)
})

test('rejects replaced same-ID caller or cancellation while waiting for approval or Python', async () => {
  for (const waitOn of ['approval', 'python']) {
    const entered = wait(), pending = wait()
    const deferred = () => { entered.release(); return pending.promise }
    const w = fixture(waitOn === 'approval' ? { approval: deferred } : { getPython: deferred })
    const abort = new AbortController()
    const result = w.tool.execute(message, execution(w, { signal: abort.signal }))
    await entered.promise
    if (waitOn === 'approval') w.replaceAgent({ ...w.a })
    else abort.abort()
    pending.release(waitOn === 'approval' ? 'allowed-once' : ['python'])
    assert.deepEqual(await result, { ok: false, status: 'caller_unavailable' }); assert.equal(w.sent.length, 0)
  }
})

test('real temporary Store queues Unicode only for exact registered DSH source and local destination', async () => {
  const base = realpathSync(tmpdir()), temp = mkdtempSync(join(base, 'ac-local-send-'))
  try {
    const core = fileURLToPath(new URL('../../../core/', import.meta.url))
    const python = pythonSync(['-c', 'import sys; print(sys.executable)']).toString().trim()
    const env = { ...process.env, PYTHONPATH: core, AGENT_INBOX_RUNTIME: temp, AGENT_MSG_DELIVERY_HOME: temp, AGENT_MSG_DELIVERY_RELAY_CONFIG: '', AGENT_MSG_DELIVERY_NO_NOTIFY: '1' }
    pythonSync(['-c', `from inbox_store import Store,default_runtime
s=Store(default_runtime())
s.snapshot('${SOURCE}', host='dsh')
s.snapshot('sdk-claude-abc123', host='claude')
s.register_named('${TO}')
`], { env })
    const config = { storeCode: core, home: temp, runtime: temp }
    const send = (sourceId, args) => invokeLocalSend(config, [python], sourceId, args, new AbortController().signal, () => true)
    for (const sourceId of ['sdk-missing-abc123', 'sdk-claude-abc123']) assert.deepEqual(await send(sourceId, message), { ok: false, status: 'not_queued' })
    assert.deepEqual(await send(SOURCE, { ...message, to: 'remote@machine' }), { ok: false, status: 'not_queued' })
    const result = await send(SOURCE, message)
    assert.equal(result.status, 'queued'); assert.equal(result.senderSessionId, SOURCE); assert.equal(result.senderHost, 'dsh')
    const rows = JSON.parse(readFileSync(join(temp, 'inbox.json'), 'utf8'))
    assert.equal(rows.length, 1); assert.equal(rows[0].body, body); assert.equal(rows[0].toName, TO)
    assert.equal(rows[0].senderSessionId, SOURCE)
  } finally {
    assert.equal(dirname(temp), base); assert.match(basename(temp), /^ac-local-send-[A-Za-z0-9]+$/)
    rmSync(temp, { recursive: true })
  }
})

test('installed DSH pipeline refuses the normal policy denial before user approval or queue', { skip: !process.env.AGENT_MSG_DELIVERY_TEST_DSH_INSTALL_DIR }, async () => {
  const require = createRequire(join(process.env.AGENT_MSG_DELIVERY_TEST_DSH_INSTALL_DIR, 'package.json'))
  const { Context } = require('@deepseek-ai/cordis')
  const { ToolsService } = require('@deepseek-ai/dsh-tools')
  const { ToolExecutionPipeline } = require('@deepseek-ai/dsh-tools/pipeline')
  const ctx = new Context()
  ctx.provide('systemPrompt', { tools: () => {} })
  await ctx.plugin(ToolsService)
  const w = fixture({ registry: ctx.tools })
  let deny = true
  ctx.on('tools/pre-execute', (exec, next) => {
    assert.deepEqual(exec.arguments, message); assert.equal(exec.agent, w.a)
    return deny ? Promise.resolve({ kind: 'deny', reason: 'synthetic deployment denied' }) : next()
  })
  const pipeline = new ToolExecutionPipeline(ctx, { get: (name, scope) => ctx.tools.executable(name, scope) })
  const prepare = id => pipeline.prepare({ callId: id, name: TOOL, arguments: message, agent: w.a, signal: new AbortController().signal })
  const blocked = await prepare('local-send-denied')
  assert.equal(blocked.kind, 'post-result'); assert.equal(blocked.result.isError, true)
  assert.equal(w.asked.length, 0); assert.equal(w.sent.length, 0)
  deny = false
  const admitted = await prepare('local-send-allowed'); assert.equal(admitted.kind, 'dispatch')
  const result = await pipeline.complete(admitted.exec, await pipeline.dispatch(admitted.exec))
  assert.equal(result.isError, false); assert.equal(JSON.parse(result.content[0].text).status, 'queued')
  assert.equal(w.asked.length, 1); assert.equal(w.sent.length, 1)
})
