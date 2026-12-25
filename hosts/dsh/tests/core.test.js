// Host logic against the real Python store on a temporary inbox, with a fake dsh session controller.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { pythonSync } from './python.js'
import { lstatSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { after, test } from 'node:test'
import { act, revealCommand, runBridge } from '../lib/core.js'

const STORE_CODE = process.env.AGENT_INBOX_STORE_CODE ?? fileURLToPath(new URL('../../../core', import.meta.url))
const SID = 'dsh-session-0001'
const roots = []
after(() => {
  for (const root of roots) {
    const absolute = resolve(root)
    assert.equal(dirname(absolute), resolve(tmpdir()))
    assert.match(basename(absolute), /^dsh-inbox-[A-Za-z0-9]+$/)
    assert.equal(lstatSync(absolute).isSymbolicLink(), false)
    rmSync(absolute, { recursive: true })
  }
})

function world({ followupThrows = false, flushOk = true, missingSession = false } = {}) {
  const runtime = mkdtempSync(join(tmpdir(), 'dsh-inbox-'))
  roots.push(runtime)
  const config = { storeCode: STORE_CODE, runtime, home: runtime }
  const bridge = args => runBridge(config, args)
  const followups = []
  const ctx = {
    sessionController: {
      resolveAgent: async id => missingSession || id !== SID ? { error: new Error('no such session') } : {
        agent: {
          session: { id },
          followup: message => { if (followupThrows) throw new Error('socket closed'); followups.push(message) },
        },
      },
    },
    sessions: { flush: async () => flushOk },
  }
  const makeMessage = input => ({ ...input, id: 'msg-' + followups.length, role: 'user' })
  const send = (body, files = []) => {
    const py = `import sys; sys.path.insert(0, ${JSON.stringify(STORE_CODE)})
from inbox_store import Store
m = Store(${JSON.stringify(runtime)}).add('codex-frontend', ${JSON.stringify(body)}, to=${JSON.stringify(SID)}, files=${JSON.stringify(files)})
print(m['id'])`
    return pythonSync(['-c', py]).toString().trim()
  }
  return { runtime, bridge, ctx, makeMessage, followups, send, run: body => act(ctx, bridge, makeMessage, body) }
}

test('snapshot registers the session as a dsh session with no link', async () => {
  const w = world()
  const r = await w.bridge(['snapshot', SID])
  assert.equal(r.ok, true)
  assert.equal(r.snap.session.host, 'dsh')
  assert.match(r.snap.session.name, /^dsh-/)
})

test('Deliver enters the store text as a user turn once; a second Deliver is refused', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  const id = w.send('hello from codex')
  const first = await w.run({ action: 'deliver', session: SID, id, mode: 'manual' })
  assert.equal(first.ok, true)
  assert.equal(first.status, 'submitted')
  assert.equal(w.followups.length, 1)
  assert.equal(w.followups[0].source.kind, 'user')
  assert.match(w.followups[0].content[0].text, /^Message from codex-frontend via Agent Msg Inbox \(message id .+\):\n\nhello from codex$/)
  const again = await w.run({ action: 'deliver', session: SID, id, mode: 'manual' })
  assert.equal(again.ok, false)
  assert.match(again.refused, /already submitted/)
  assert.equal(w.followups.length, 1)
})

test('finish accepts only the session that owns the reservation', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  const id = w.send('handoff')
  assert.equal((await w.bridge(['reserve', SID, id, 'manual'])).ok, true)
  const refused = await w.bridge(['finish', 'other-session', id, 'submitted'])
  assert.match(refused.refused, /another session/)
  assert.equal((await w.bridge(['finish', SID, id, 'submitted'])).message.status, 'submitted')
})

test('attached files are listed with path and hash in the delivered text', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  const file = join(w.runtime, 'plan.md')
  writeFileSync(file, '# plan\n')
  const id = w.send('see file', [file])
  await w.run({ action: 'deliver', session: SID, id, mode: 'manual' })
  const text = w.followups[0].content[0].text
  assert.match(text, /Attached files/)
  assert.match(text, /attachments[\\/].+[\\/]plan\.md {2}sha256 [0-9a-f]{64}/)
  const preview = await w.run({ action: 'attachment', session: SID, id, index: 0 })
  assert.equal(preview.file.text, '# plan\n')
})

test('an attachment is shown in the platform file manager, never opened', () => {
  assert.deepEqual(revealCommand('C:/a b/note, 1.md', 'win32'), ['explorer.exe', ['/select,"C:\\a b\\note, 1.md"'], { windowsVerbatimArguments: true }])
  assert.throws(() => revealCommand('C:/a" /root,"b', 'win32'))
  assert.deepEqual(revealCommand('/a b/note.md', 'darwin'), ['/usr/bin/open', ['-R', '/a b/note.md'], {}])
})

test('a session that cannot be resolved leaves the message waiting', async () => {
  const w = world({ missingSession: true })
  await w.bridge(['snapshot', SID])
  const id = w.send('x')
  const r = await w.run({ action: 'deliver', session: SID, id, mode: 'manual' })
  assert.equal(r.ok, false)
  assert.match(r.refused, /session is not available/)
  const snap = await w.bridge(['snapshot', SID])
  assert.equal(snap.snap.messages[0].status, 'pending')
})

test('a failure after reserving is recorded as unknown and never retried', async () => {
  const w = world({ followupThrows: true })
  await w.bridge(['snapshot', SID])
  const id = w.send('x')
  const r = await w.run({ action: 'deliver', session: SID, id, mode: 'manual' })
  assert.equal(r.status, 'unknown')
  assert.match(r.detail, /socket closed/)
  const snap = await w.bridge(['snapshot', SID])
  assert.equal(snap.snap.messages[0].status, 'unknown')
})

test('Auto takes messages already waiting and new ones; Ignore and Undo work', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  const before = w.send('before auto')
  const on = await w.run({ action: 'auto-on', session: SID })
  assert.equal(on.ok, true)
  const after = w.send('after auto')
  assert.equal((await w.run({ action: 'deliver', session: SID, id: after, mode: 'auto', epoch: on.auto.epoch })).ok, true)
  assert.equal((await w.run({ action: 'dismiss', session: SID, id: before })).message.status, 'dismissed')
  assert.equal((await w.run({ action: 'restore', session: SID, id: before })).message.noAuto, true)
  assert.equal(w.followups.length, 1)
})

test('final store check refuses a grant replaced by another process after reservation', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  const id = w.send('old grant')
  const on = await w.bridge(['auto-on', SID])
  let newest
  const bridge = async args => {
    const result = await w.bridge(args)
    if (args[0] === 'reserve' && result.ok) {
      await w.bridge(['auto-off', SID])
      newest = await w.bridge(['auto-on', SID])
    }
    return result
  }
  const result = await act(w.ctx, bridge, w.makeMessage, { action: 'deliver', session: SID, id, mode: 'auto', epoch: on.auto.epoch })
  assert.equal(result.status, 'unknown')
  assert.equal(result.recorded, true)
  assert.match(result.detail, /Auto settings changed/)
  assert.deepEqual(w.followups, [])
  const r = await w.bridge(['snapshot', SID])
  assert.equal(r.snap.messages.find(m => m.id === id).status, 'unknown')
  assert.equal(r.snap.auto.epoch, newest.auto.epoch)
  assert.equal(r.snap.auto.state, 'active')
})

test('unknown actions and a missing session are refused', async () => {
  const w = world()
  assert.match((await w.run({ action: 'drop-table', session: SID })).refused, /unknown action/)
  assert.match((await w.run({ action: 'deliver', id: 'x', mode: 'manual' })).refused, /missing session/)
  assert.match((await w.run({ action: 'deliver', session: SID, id: 'x', mode: 'approved' })).refused, /unknown mode/)
})

const statusOf = async (w, id) => (await w.bridge(['snapshot', SID])).snap.messages.find(m => m.id === id).status

test('a resolver that throws (a TUI session not on disk yet) is refused and leaves the message waiting', async () => {
  const w = world()
  w.ctx.sessionController.resolveAgent = async () => { throw new Error('missing Session') }
  await w.bridge(['snapshot', SID])
  const id = w.send('hello')
  const r = await w.run({ action: 'deliver', session: SID, id, mode: 'manual' })
  assert.equal(r.ok, false)
  assert.match(r.refused, /missing Session/)
  assert.equal(await statusOf(w, id), 'pending')
})

test('the agent a command was typed in is used as is; one from another session is refused', async () => {
  const w = world({ missingSession: true })
  await w.bridge(['snapshot', SID])
  const id = w.send('typed here')
  const typed = []
  const agent = { session: { id: SID }, followup: m => typed.push(m) }
  const other = { session: { id: 'someone-else' }, followup: () => assert.fail('must not deliver') }
  const refused = await act(w.ctx, w.bridge, w.makeMessage, { action: 'deliver', session: SID, id, mode: 'manual' }, { agent: other })
  assert.match(refused.refused, /another session/)
  assert.equal(await statusOf(w, id), 'pending')
  const r = await act(w.ctx, w.bridge, w.makeMessage, { action: 'deliver', session: SID, id, mode: 'manual' }, { agent })
  assert.equal(r.ok, true)
  assert.equal(typed.length, 1)
})

test('live-only delivery never resumes: no running agent means the message waits', async () => {
  const w = world()
  w.ctx.sessionController.resolveAgent = async () => assert.fail('live-only must not resolve or resume')
  const live = new Map()
  w.ctx.get = key => key === 'agents' ? { get: sid => live.get(sid) } : undefined
  await w.bridge(['snapshot', SID])
  const id = w.send('auto please')
  const opts = { liveOnly: true }
  const r1 = await act(w.ctx, w.bridge, w.makeMessage, { action: 'deliver', session: SID, id, mode: 'manual' }, opts)
  assert.match(r1.refused, /not running/)
  assert.equal(await statusOf(w, id), 'pending')
  const got = []
  live.set(SID, { session: { id: SID }, followup: m => got.push(m) })
  const r2 = await act(w.ctx, w.bridge, w.makeMessage, { action: 'deliver', session: SID, id, mode: 'manual' }, opts)
  assert.equal(r2.ok, true)
  assert.equal(got.length, 1)
})
