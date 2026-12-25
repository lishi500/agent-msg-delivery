import assert from 'node:assert/strict'
import { mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { createRequire } from 'node:module'
import { test } from 'node:test'
import { invokeOnboarding, registerInvitationTool } from '../lib/onboarding.js'
import { pythonSync } from './python.js'

const name = 'agent_msg_join_invitation'
const invitation = 'Agent Msg Delivery invitation\r\n中文示例；no model arguments\r\nAgent-Msg-Delivery-Invite: ABC123syntheticOnly\r\nEnd Agent Msg Delivery invitation'
const owner = { kind: 'user', rpcId: 'owner-rpc-41' }
const message = (text = invitation, source = owner) => ({ role: 'user', content: [{ type: 'text', text }], source })
const signal = new AbortController().signal

function world({ registry, getPython = async () => ['fake-python'], invoke, ...config } = {}) {
  const listeners = new Map(), definitions = new Map(), agents = new Map(), sessions = new Map(), calls = []
  const ctx = {
    sessions: { get: id => sessions.get(id) },
    on: (event, run) => listeners.set(event, run),
    inject: (services, run) => {
      assert.deepEqual(services, ['tools', 'agents'])
      return run({ agents: { get: id => agents.get(id) }, tools: { register: tool => {
        definitions.set(tool.name, tool)
        registry?.register(tool)
      } } })
    },
  }
  function session(id = 'sdk-session', origin) {
    const session = { id, header: { origin }, surface: { contentGeneration: 0 }, firstLiveSeq: 10, isOwnSeq: n => n >= 3 }
    const agent = { session, inbox: { nextTurn: [], nextStep: [] }, status: 'running' }
    agents.set(id, agent); sessions.set(id, session)
    return agent
  }
  registerInvitationTool(ctx, config, getPython, invoke || (async (...args) => {
    calls.push(args)
    return { ok: false, status: 'join_unconfirmed' }
  }))
  const event = (agent, type, data, fields = {}) => listeners.get('session/event')(agent.session, { type, data, seq: 20, ...fields })
  const turn = agent => event(agent, 'turn/start', { turn: 1 })
  const paste = (agent, input = message(), fields = {}) => event(agent, 'user/message', input, { surfaceOp: 'append', ...fields })
  const execute = (agent, args = {}, extra = {}) => definitions.get(name).execute(args, { agent, signal, ...extra })
  return { session, event, turn, paste, execute, calls, definitions, agents, sessions }
}

test('only the current direct owner paste authorizes, and unknown is never retried', async () => {
  const w = world(); const agent = w.session()
  assert.deepEqual(w.definitions.get(name).parameters, { type: 'object', properties: {}, additionalProperties: false })
  w.turn(agent); w.paste(agent)
  w.paste(agent, message('host context', { kind: 'runtime-context' }))
  assert.equal((await w.execute(agent, { session: 'forged', invitation })).status, 'invalid_arguments')
  assert.equal((await w.execute(agent)).status, 'join_unconfirmed')
  assert.equal((await w.execute(agent)).status, 'already_attempted')
  assert.equal(w.calls.length, 1)
  assert.deepEqual(w.calls[0].slice(1, 5), [['fake-python'], 'join', 'sdk-session', invitation])
  w.event(agent, 'turn/end', { turn: 1 }); w.turn(agent)
  assert.equal((await w.execute(agent)).status, 'no_current_invitation')
})

test('reject relay/tool output, non-owner RPC, stale or derived history, subagents and non-enrollment instructions', async () => {
  const w = world()
  for (const [input, fields] of [
    [message(invitation, { kind: 'user' }), {}],
    [message(invitation, { kind: 'tool', rpcId: owner.rpcId }), {}],
    [{ ...message(), role: 'assistant' }, {}],
    [message(invitation, { ...owner, principal: { kind: 'delegated' } }), {}],
    [message(), { seq: 3 }],
    [message(), { seq: 1 }],
    [message(), { surfaceOp: { op: 'replace', startSeq: 0, endSeq: 0 } }],
    [message(), { sourceEventSeqs: [0] }],
    [message(`Please review only. Do not join.\n${invitation}`), {}],
    [message(`${invitation}\nDo not join.`), {}],
  ]) {
    const a = w.session(); w.turn(a); w.paste(a, input, fields)
    assert.equal((await w.execute(a)).status, 'no_current_invitation')
  }
  const a = w.session('parent'); const b = w.session('child', 'subagent')
  w.turn(a); w.paste(a); w.turn(b); w.paste(b)
  assert.equal((await w.execute(b)).status, 'no_current_invitation')
  assert.equal((await w.execute(undefined)).status, 'no_current_invitation')
  a.inbox.nextTurn.push(message('Cancel joining, please.'))
  assert.equal((await w.execute(a)).status, 'no_current_invitation')
  a.inbox.nextTurn.length = 0; w.paste(a, message('Different latest prompt'))
  assert.equal((await w.execute(a)).status, 'no_current_invitation')
  assert.equal(w.calls.length, 0)
})

test('same-ID replacement, new prompt or abort during interpreter discovery never starts the operation', async () => {
  for (const stale of ['session', 'prompt', 'abort']) {
    let resume
    const controller = new AbortController()
    const w = world({ getPython: () => new Promise(resolve => { resume = resolve }) }); const a = w.session()
    w.turn(a); w.paste(a)
    const accepting = w.execute(a, {}, { signal: controller.signal })
    if (stale === 'session') w.session()
    if (stale === 'prompt') w.paste(a, message('Do not enroll'))
    if (stale === 'abort') controller.abort()
    resume(['fake-python'])
    assert.equal((await accepting).status, 'no_current_invitation')
    assert.equal(w.calls.length, 0)
  }
})

test('child receives full UTF-8 invitation only on stdin; unrecognized subprocess output is not disclosed', async () => {
  const base = realpathSync(tmpdir()); const temp = mkdtempSync(join(base, 'ac-onboarding-tool-'))
  try {
    const python = pythonSync(['-c', 'import sys; print(sys.executable)']).toString().trim()
    const fixture = join(temp, 'onboarding.py')
    writeFileSync(fixture, `import json, sys\nfrom pathlib import Path\nassert sys.argv[1:] == ['join', '--session', 'sdk-session']\nbody = sys.stdin.buffer.read()\nPath(__file__).with_suffix('.stdin').write_bytes(body)\nsys.stderr.buffer.write(body)\nprint(json.dumps({'ok': True, 'status': 'pending_ack', 'ack': 'pending', 'space': 'synthetic', 'secret': body.decode('utf8'), 'reason': body.decode('utf8')}))\n`)
    const call = () => invokeOnboarding({ storeCode: temp, home: temp, runtime: temp }, [python], 'join', 'sdk-session', invitation, signal, () => true)
    assert.deepEqual(await call(), { ok: true, status: 'pending_ack', ack: 'pending', space: 'synthetic' })
    assert.deepEqual(readFileSync(join(temp, 'onboarding.stdin')), Buffer.from(invitation))
    writeFileSync(fixture, `import sys\nprint(sys.stdin.read())\n`)
    assert.deepEqual(await call(), { ok: false, status: 'join_unconfirmed' })
  } finally {
    assert.equal(dirname(temp), base); assert.match(basename(temp), /^ac-onboarding-tool-[A-Za-z0-9]+$/)
    rmSync(temp, { recursive: true })
  }
})

test('installed DSH registry dispatch and policy with simulated calls (no active profile)', { skip: !process.env.AGENT_MSG_DELIVERY_TEST_DSH_INSTALL_DIR }, async () => {
  const require = createRequire(join(process.env.AGENT_MSG_DELIVERY_TEST_DSH_INSTALL_DIR, 'package.json'))
  const { Context } = require('@deepseek-ai/cordis')
  const { ToolsService } = require('@deepseek-ai/dsh-tools')
  const { ToolExecutionPipeline } = require('@deepseek-ai/dsh-tools/pipeline')
  const ctx = new Context()
  ctx.provide('systemPrompt', { tools: () => {} })
  await ctx.plugin(ToolsService)
  const e2eHome = process.env.AGENT_MSG_DELIVERY_TEST_INVITEE_HOME
  const w = e2eHome ? world({ registry: ctx.tools, home: e2eHome, runtime: join(e2eHome, 'inbox'),
    storeCode: process.env.AGENT_MSG_DELIVERY_TEST_ONBOARDING_SHIM,
    getPython: async () => [process.env.AGENT_MSG_DELIVERY_TEST_ONBOARDING_PYTHON], invoke: invokeOnboarding }) : world({ registry: ctx.tools })
  const a = w.session(e2eHome ? 'current-dsh-session' : 'sdk-session')
  w.turn(a); w.paste(a, e2eHome ? message(readFileSync(process.env.AGENT_MSG_DELIVERY_TEST_ONBOARDING_ENVELOPE, 'utf8')) : message())
  const pipeline = new ToolExecutionPipeline(ctx, { get: (tool, scope) => ctx.tools.executable(tool, scope) })
  let policySawEmpty = false
  ctx.on('tools/pre-execute', (exec, next) => {
    policySawEmpty = Object.keys(exec.arguments).length === 0
    return next()
  })
  const prepared = await pipeline.prepare({ callId: 'synthetic-native', name, arguments: {}, agent: a, signal })
  const dispatched = await pipeline.dispatch(prepared.exec)
  const completed = await pipeline.complete(prepared.exec, dispatched)
  assert.equal(completed.isError, false, JSON.stringify(completed.content))
  const outcome = JSON.parse(completed.content[0].text)
  if (e2eHome) {
    assert.equal(outcome.status, 'complete', outcome.status)
    assert.equal(outcome.ack, 'delivered')
    assert.equal(outcome.space, 'demo-space-test')
    writeFileSync(process.env.AGENT_MSG_DELIVERY_TEST_ONBOARDING_OUTCOME, JSON.stringify(outcome), { flag: 'wx' })
  } else {
    assert.deepEqual(outcome, { ok: false, status: 'join_unconfirmed' })
    assert.equal(w.calls.length, 1)
  }
  assert.equal(policySawEmpty, true)
})
