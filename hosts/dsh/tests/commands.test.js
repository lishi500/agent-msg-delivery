// /inbox command and the TUI band against the real store on a temporary inbox.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { pythonSync } from './python.js'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test, after } from 'node:test'
import { mountBand, runInbox } from '../lib/commands.js'
import { act, runBridge } from '../lib/core.js'

const STORE_CODE = process.env.AGENT_INBOX_STORE_CODE ?? fileURLToPath(new URL('../../../core', import.meta.url))
const SID = 'dsh-session-0002'
const owned = []
after(() => { for (const dir of owned) { assert.ok(dir.startsWith(join(tmpdir(), 'dsh-inbox-cmd-'))); rmSync(dir, {recursive:true, force:true}) } })

function world() {
  const runtime = mkdtempSync(join(tmpdir(), 'dsh-inbox-cmd-'))
  owned.push(runtime)
  const bridge = args => runBridge({ storeCode: STORE_CODE, runtime, home: runtime }, args)
  const followups = []
  const ctx = {
    sessionController: { resolveAgent: async id => ({ agent: { session: { id }, followup: m => followups.push(m) } }) },
    sessions: { flush: async () => true },
  }
  const makeMessage = input => ({ ...input, id: 'm', role: 'user' })
  const send = body => pythonSync(['-c', `import sys; sys.path.insert(0, ${JSON.stringify(STORE_CODE)})
from inbox_store import Store
print(Store(${JSON.stringify(runtime)}).add('codex-frontend', ${JSON.stringify(body)}, to=${JSON.stringify(SID)})['id'])`], {env:{...process.env,AGENT_MSG_DELIVERY_HOME:runtime,AGENT_MSG_DELIVERY_NO_NOTIFY:'1'}}).toString().trim()
  const inbox = raw => runInbox(ctx, bridge, makeMessage, SID, raw)
  return { bridge, ctx, makeMessage, followups, send, inbox }
}

test('/inbox lists waiting messages first with numbers, then safely acts on an immutable message ID', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  const first = w.send('first message')
  const second = w.send('second message')
  const list = await w.inbox('')
  assert.equal(list.kind, 'success')
  assert.match(list.text, /2 waiting · Manual/)
  assert.match(list.text, /^1\. \[waiting\] codex-frontend .* — first message$/m)
  assert.match(list.text, /^2\. \[waiting\] .* — second message$/m)

  const delivered = await w.inbox(`deliver ${first.slice(0, 6)}`)
  assert.equal(delivered.kind, 'success')
  assert.equal(w.followups.length, 1)
  assert.match(w.followups[0].content[0].text, /first message$/)

  // The first message moved to Recent. Its old number now points at another message.
  for (const verb of ['deliver', 'ignore', 'undo']) {
    const refused = await w.inbox(`${verb} 1`)
    assert.equal(refused.kind, 'error')
    assert.match(refused.text, /message ID.*not its row number/)
  }
  const ignored = await w.inbox(`ignore ${second.slice(0, 6)}`)
  assert.equal(ignored.kind, 'success')
  const after = await w.inbox('')
  assert.match(after.text, /0 waiting/)
  assert.match(after.text, /\[ignored\] .* — second message/)
  assert.match(after.text, /\[delivered\] .* — first message/)
  assert.equal(w.followups.length, 1)
})

test('/inbox lists the display name but show and agent delivery preserve the raw address', async () => {
  const w = world(), sender = 'agent@machine.space (Friendly Name)'
  const m = { id:'message-id', seq:1, status:'pending', sender, displaySender:'Friendly Name', preview:'Preview', body:'Body', receivedAt:1 }
  const bridge = async args => {
    if (args[0] === 'snapshot') return {ok:true,snap:{messages:[m],session:{name:'local'},auto:{state:'off'}}}
    if (args[0] === 'reserve') return {ok:true,message:m}
    assert.equal(args[0],'finish'); return {ok:true}
  }
  const inbox = command => runInbox(w.ctx,bridge,w.makeMessage,SID,command)
  const list = await inbox('')
  assert.match(list.text,/\[waiting\] Friendly Name/)
  assert.ok(!list.text.includes(sender))
  const show = await inbox('show 1')
  assert.ok(show.text.includes('Original sender: '+sender))
  const delivery = await inbox('deliver message-id')
  assert.match(delivery.text,/from Friendly Name/)
  assert.ok(w.followups[0].content[0].text.includes('Message from '+sender))
})

test('/inbox never throws: a broken store becomes an error result', async () => {
  const w = world()
  const broken = async () => { throw new Error('disk on fire') }
  const r = await runInbox(w.ctx, broken, w.makeMessage, SID, '')
  assert.equal(r.kind, 'error')
  assert.match(r.text, /disk on fire/)
})

test('/inbox explains unknown verbs and missing message IDs', async () => {
  const w = world()
  assert.equal((await w.inbox('frobnicate')).kind, 'error')
  assert.match((await w.inbox('deliver abcd12')).text, /No unique message matches abcd12/)
  assert.match((await w.inbox('auto maybe')).text, /Usage: \/inbox auto on\|off/)
  assert.match((await w.inbox('help')).text, /\/inbox deliver/)
})

test('/inbox auto on delivers waiting and later messages through the band poll, not restored ones', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  const early = w.send('ignored then restored')
  await act(w.ctx, w.bridge, w.makeMessage, { action: 'dismiss', session: SID, id: early })
  await act(w.ctx, w.bridge, w.makeMessage, { action: 'restore', session: SID, id: early })
  w.send('waiting before auto')
  assert.match((await w.inbox('auto on')).text, /Auto is on/)
  w.send('after auto')

  // A stand-in for the TUI's tuiBands registry.
  let band
  let refreshes = 0
  const bands = { register: b => { band = b; return () => { band = undefined } }, refresh: () => { refreshes++ } }
  const dispose = mountBand(bands, w.bridge, (session, id, epoch) =>
    act(w.ctx, w.bridge, w.makeMessage, { action: 'deliver', session, id, mode: 'auto', epoch }))
  try {
    assert.equal(band.render({ width: 80, sessionId: SID }), undefined) // first frame starts the poll
    const line = () => band.render({ width: 80, sessionId: SID })
    for (let i = 0; i < 300 && (w.followups.length < 2 || !/1 waiting/.test(line() ?? '')); i++) await new Promise(r => setTimeout(r, 100))
    assert.equal(w.followups.length, 2)
    assert.match(w.followups[0].content[0].text, /waiting before auto$/)
    assert.match(w.followups[1].content[0].text, /after auto$/)
    assert.ok(refreshes > 0)
    assert.match(line(), /^📥 Agent Msg Inbox · dsh-\w+ · 1 waiting · Auto · \/inbox$/)
    const list = await w.inbox('')
    assert.match(list.text, new RegExp(`\\[waiting\\] .* ${early.slice(0, 6)} — ignored then restored`))
  } finally {
    dispose()
  }
  assert.equal(band, undefined)
})


test('TUI command distinguishes an accepted delivery from a failed status write', async () => {
  const w = world()
  const m = { id: 'abcdef123456', status: 'pending', sender: 'test', body: 'hello' }
  const bridge = async ([verb]) => verb === 'snapshot' ? {ok:true,snap:{messages:[m]}}
    : verb === 'reserve' ? {ok:true,message:m} : {ok:false,error:'disk full'}
  const result = await runInbox(w.ctx, bridge, w.makeMessage, SID, 'deliver abcdef')
  assert.equal(result.kind, 'error')
  assert.match(result.text, /queued but its inbox status could not be recorded\. Do not resend/)
  assert.equal(w.followups.length, 1)
})

const snapshot = name => ({ok:true,snap:{session:{name},auto:{state:'active',cutoff:0,epoch:1},
  messages:[{id:`${name}-1`,seq:1,status:'pending'},{id:`${name}-2`,seq:2,status:'pending'}]}})
const tick = () => new Promise(resolve => setImmediate(resolve))
function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return {promise,resolve}
}

test('TUI band ignores deferred snapshots after switch, including switch away and back', async () => {
  const first = deferred()
  let render, count = 0
  const applied = []
  const bands = {register: b => {render = b.render; return () => {}},refresh() {}}
  const dispose = mountBand(bands, async ([, name]) => {
    if (name === 'A' && count++ === 0) return first.promise
    return {ok:true,snap:{...snapshot(name).snap,messages:[]}}
  }, async (...args) => { applied.push(args) })
  try {
    render({sessionId:'A'})
    render({sessionId:'B'})
    render({sessionId:'A'})
    first.resolve(snapshot('A'))
    await tick()
    assert.deepEqual(applied, [])
  } finally { dispose() }
})

test('TUI band stops a batch after disposal and flags the in-flight generation inactive', async () => {
  const blocked = deferred()
  let render, refreshes = 0
  const applied = []
  const bands = {register: b => {render = b.render; return () => {}},refresh() {refreshes++}}
  const dispose = mountBand(bands, async ([, name]) => snapshot(name), async (...args) => {
    applied.push(args)
    return blocked.promise
  })
  render({sessionId:'A'})
  await tick()
  assert.equal(applied.length, 1)
  assert.equal(applied[0][3](), true)
  dispose()
  assert.equal(applied[0][3](), false)
  const previous = refreshes
  blocked.resolve({ok:true,recorded:false})
  await tick()
  assert.equal(applied.length, 1)
  assert.equal(refreshes, previous)
  assert.equal(render({sessionId:'A'}), undefined)
})

test('TUI band reports a failed Auto status write even after refreshing the count', async () => {
  let render
  const bands = {register: b => {render = b.render; return () => {}},refresh() {}}
  const warn = {ok:true,recorded:false}
  const dispose = mountBand(bands, async ([, name]) => snapshot(name), async (_,id) => id === 'A-1' ? warn : {ok:true,recorded:true})
  try {
    render({sessionId:'A'})
    await tick()
    assert.match(render({sessionId:'A'}), /A-1: The message was queued.*could not be recorded.*Do not resend/)
  } finally { dispose() }
})

test('TUI delivery cancelled while reserving records unknown and never submits', async () => {
  const w = world()
  const blocked = deferred()
  let current = true
  const calls = []
  w.ctx.get = key => key === 'agents' ? new Map([[SID, {session:{id:SID},followup: m => w.followups.push(m)}]]) : undefined
  const bridge = args => { calls.push(args); return args[0] === 'reserve' ? blocked.promise : {ok:true} }
  const result = act(w.ctx, bridge, w.makeMessage, {action:'deliver',session:SID,id:'abcdef123456',mode:'auto',epoch:1}, {liveOnly:true,isCurrent:() => current})
  await tick()
  current = false
  blocked.resolve({ok:true,message:{id:'abcdef123456',sender:'test',body:'hello'}})
  assert.equal((await result).status, 'unknown')
  assert.deepEqual(calls.at(-1), ['finish',SID,'abcdef123456','unknown'])
  assert.deepEqual(w.followups, [])
})
