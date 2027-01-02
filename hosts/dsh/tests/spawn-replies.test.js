import assert from 'node:assert/strict'
import { mkdtempSync, rmSync, writeFileSync, readFileSync, lstatSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { createAutoControl, runBridge } from '../lib/core.js'
import { createSpawnReplyPump } from '../lib/spawn-replies.js'
import { pythonSync } from './python.js'

const CORE = fileURLToPath(new URL('../../../core', import.meta.url))
const SID = 'dsh-spawn-receiver-test'
const CHILD = 'codex-spawn-sender-test'

function world(t) {
  const runtime = mkdtempSync(join(tmpdir(), 'dsh-spawn-replies-'))
  t.after(() => {
    assert.equal(dirname(resolve(runtime)), resolve(tmpdir()))
    assert.match(basename(runtime), /^dsh-spawn-replies-[A-Za-z0-9]+$/)
    assert.equal(lstatSync(runtime).isSymbolicLink(), false)
    rmSync(runtime, { recursive: true })
  })
  const cfg = { home: runtime, runtime, storeCode: CORE }
  const bridge = args => runBridge(cfg, args)
  const seed = () => JSON.parse(pythonSync(['-c', `import sys,json
sys.path.insert(0,${JSON.stringify(CORE)})
from inbox_store import Store
s=Store(${JSON.stringify(runtime)})
parent=${JSON.stringify(SID)}
child=${JSON.stringify(CHILD)}
name=s.snapshot(parent,host='dsh')['session']['name']
s.pair_spawned(child,parent,host='codex',facts={'spawnReply':'codex-final'})
req=s.add(name,'task',to=child)
s.reserve(req['id'],child,'headless',epoch=s.snapshot(child)['auto']['epoch'])
s.finish(req['id'],'submitted')
reply=s.add_spawn_reply(child,req['id'],'desktop final ack',adapter='codex-final')
other=s.add('unrelated','ordinary payload',to=parent)
print(json.dumps([reply['id'],other['id']]))`]).toString())
  return { runtime, bridge, seed }
}

const makeMessage = input => ({ ...input, id: 'test-message', role: 'user' })

test('background pump returns a paired reply once, and does not deliver an unrelated or closed session', async t => {
  const w = world(t), [reply, ordinary] = w.seed(), calls = []
  let active = false
  const agent = { session: { id: SID }, followup: message => calls.push(message) }
  const agents = { list: () => active ? [agent] : [], get: id => active && id === SID ? agent : undefined }
  const ctx = { get: key => key === 'agents' ? agents : undefined, sessions: { flush: async () => true } }
  const pump = createSpawnReplyPump(ctx, w.bridge, makeMessage, createAutoControl())
  await pump.tick()
  assert.equal(calls.length, 0)
  active = true
  await pump.tick()
  await pump.tick()
  assert.equal(calls.length, 1)
  assert.match(calls[0].content[0].text, /desktop final ack/)
  const { snap } = await w.bridge(['snapshot', SID])
  assert.equal(snap.messages.find(m => m.id === reply).status, 'submitted')
  assert.equal(snap.messages.find(m => m.id === ordinary).status, 'pending')
  pump.dispose()
})

test('a Manual switch or a replaced live agent prevents background followup', async t => {
  const w = world(t)
  w.seed()
  let delivered = 0
  const a = { session: { id: SID }, followup: () => delivered++ }
  const b = { ...a }
  let live = a
  const agents = { list: () => [live], get: () => live }
  const ctx = { get: () => agents, sessions: { flush: async () => true } }
  const auto = createAutoControl()
  await w.bridge(['auto-off', SID])
  const one = createSpawnReplyPump(ctx, w.bridge, makeMessage, auto)
  await one.tick()
  assert.equal(delivered, 0)
  await w.bridge(['auto-on', SID])
  const bridge = async args => {
    const result = await w.bridge(args)
    if (args[0] === 'check-auto') live = b
    return result
  }
  const two = createSpawnReplyPump(ctx, bridge, makeMessage, auto)
  await two.tick()
  assert.equal(delivered, 0)
  one.dispose()
  two.dispose()
})

test('state-only heartbeat churn does not scan the Inbox, and the full check sees Auto changes', async t => {
  const w = world(t), [reply, ordinary] = w.seed()
  await w.bridge(['dismiss', SID, ordinary])
  await w.bridge(['auto-off', SID])
  let now = 0, scans = 0, delivered = 0
  const agent = { session: { id: SID }, followup: () => delivered++ }
  const agents = { list: () => [agent], get: id => id === SID ? agent : undefined }
  const ctx = { get: () => agents, sessions: { flush: async () => true } }
  const bridge = async args => {
    const result = await w.bridge(args)
    if (args[0] === 'spawn-replies') {
      scans++
      assert.equal(result.watch.length, 1)
      assert.equal(basename(result.watch[0]), 'inbox.json')
    }
    return result
  }
  const pump = createSpawnReplyPump(ctx, bridge, makeMessage, createAutoControl(), () => now)
  try {
    await pump.tick()
    await pump.tick() // first fingerprint after the bridge has supplied the file path
    const warm = scans
    const state = join(w.runtime, 'state.json')
    for (now = 3000; now < 15000; now += 3000) {
      writeFileSync(state, readFileSync(state, 'utf8') + '\n')
      await pump.tick()
    }
    assert.equal(scans, warm)
    await w.bridge(['auto-on', SID])
    await pump.tick()
    assert.equal(delivered, 0)
    now = 30000
    await pump.tick()
    assert.equal(scans, warm + 1)
    assert.equal(delivered, 1)
    assert.equal((await w.bridge(['snapshot', SID])).snap.messages.find(m => m.id === reply).status, 'submitted')
  } finally { pump.dispose() }
})

// Mount the installed driver and SessionStore without opening a GUI or using a network model.
test('paired reply is durably admitted by the installed DSH agent driver without a browser',
  { skip: !process.env.DSH_INSTALL_DIR }, async t => {
    const w = world(t), [reply] = w.seed()
    const runtime = createRequire(join(process.env.DSH_INSTALL_DIR, 'package.json'))
    const { Context } = runtime('@deepseek-ai/cordis')
    const { createUserMessage } = runtime('@deepseek-ai/dsh-llm')
    const ctx = new Context()
    for (const pkg of ['dsh-session', 'dsh-session-projection', 'dsh-agent', 'dsh-llm', 'dsh-system-prompt', 'dsh-tools', 'dsh-agent-loop']) {
      await ctx.plugin(runtime('@deepseek-ai/' + pkg).default)
    }
    const events = [], log = join(w.runtime, 'native-session-events.json')
    ctx.on('session/event', (session, event) => { if (session.id === SID) events.push(event) })
    ctx.on('session/flush', session => { if (session.id === SID) writeFileSync(log, JSON.stringify(events)) })
    const host = await ctx.agents.create({ sessionId: SID, agentOptions: { provider: 'offline-test-stub', model: 'qa' } })
    const pump = createSpawnReplyPump(ctx, w.bridge, createUserMessage, createAutoControl())
    try {
      await pump.tick()
      await pump.tick()
      const text = JSON.parse(readFileSync(log, 'utf8')).filter(event => event.type === 'agent/inbox/spliced')
        .flatMap(event => event.data.inserted).flatMap(message => message.content).filter(content => content.type === 'text')
      assert.equal(text.filter(message => message.text.includes(reply) && message.text.includes('desktop final ack')).length, 1)
      assert.equal((await w.bridge(['snapshot', SID])).snap.messages.find(message => message.id === reply).status, 'submitted')
    } finally { pump.dispose(); await host.dispose() }
  })
