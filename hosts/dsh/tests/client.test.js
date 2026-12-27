// Pure controller regressions: no React rendering, DOM, network, relay or profile access.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import vm from 'node:vm'
import { test } from 'node:test'

const source = readFileSync(new URL('../lib/client.js', import.meta.url), 'utf8')
const settle = async () => { for (let i = 0; i < 30; i++) await Promise.resolve() }
const message = (id, seq, extra = {}) => ({ id, seq, status: 'pending', to: 'A', ...extra })
const snapshot = (sid = 'A', messages = [], auto = { state: 'off' }, extra = {}) => ({
  session: { threadId: sid, name: sid, reach: {} }, messages, unaddressed: [], auto, ...extra,
})

function harness(t) {
  const calls = [], intervals = new Map()
  let factory, nextTimer = 0, now = 100000
  class Clock extends Date { static now() { return now } }
  const context = vm.createContext({
    window: { __ModuleLoader__: { load: module => { factory = module.factory } } },
    Date: Clock, URL, TextEncoder, console,
    fetch: (url, options) => new Promise((resolve, reject) => {
      const call = { url, options, body: options.body ? JSON.parse(options.body) : undefined, completed: false }
      call.respond = (body, status = 200) => {
        assert.equal(call.completed, false, 'request responded twice'); call.completed = true
        resolve({ ok: status >= 200 && status < 300, status, json: async () => body })
      }
      call.fail = error => { assert.equal(call.completed, false); call.completed = true; reject(error) }
      calls.push(call)
    }),
    setInterval: (fn, ms) => { const id = ++nextTimer; intervals.set(id, { fn, ms }); return id },
    clearInterval: id => intervals.delete(id),
  })
  vm.runInContext(source, context, { filename: 'client.js' })
  assert.equal(typeof factory, 'function')
  const module = factory(name => {
    assert.equal(name, 'react')
    return { createContext: () => ({}), createElement: () => assert.fail('must not render React') }
  })
  const inbox = module.createInbox()
  const requests = path => calls.filter(c => c.url.includes('/' + path))
  const next = path => {
    const call = requests(path).find(c => !c.completed)
    assert.ok(call, `missing pending ${path} request`)
    return call
  }
  const tick = async (elapsed = 3000) => {
    now += elapsed
    for (const { fn, ms } of [...intervals.values()]) { assert.equal(ms, 3000); fn() }
    await settle()
  }
  t.after(async () => {
    inbox.stop()
    // Complete outstanding fake fetches after stop; stale callbacks must not launch more requests.
    for (const call of calls) if (!call.completed) call.respond({ ok: false, refused: 'test cleanup' })
    await settle()
  })
  return { ...module, inbox, calls, requests, next, tick, intervals }
}

test('the panel opens by itself once, when the machine has not seen it yet', async t => {
  for (const [first, opens] of [[true, 1], [false, 0]]) {
    const h = harness(t), opened = []
    let session, changed
    const native = { effect: fn => fn(), slots: { inject: (_, fn) => fn(), register: () => {} },
      sidebarRightTabs: { register: () => {} },
      sidebarRight: { mounted: { getSnapshot: () => session, subscribe: fn => { changed = fn; return () => {} } }, openTab: kind => opened.push(kind) } }
    h.apply({ effect: fn => fn(), slots: { inject: () => {} }, inject: (names, fn) => { if (names.includes('sidebarRight')) fn(native) } })
    await settle()
    assert.equal(h.requests('action').length, 0)  // no session on screen yet
    session = 'A'; changed(); await settle()
    assert.deepEqual({ ...h.next('action').body }, { action: 'introduce', session: 'A' })
    h.next('action').respond({ ok: true, first }); await settle()
    changed(); await settle()
    assert.equal(h.requests('action').length, 1)
    assert.deepEqual(opened, Array(opens).fill('agent-inbox'))
  }
})

async function ready(h, snap = snapshot()) {
  h.inbox.start(); h.inbox.setSession(snap.session.threadId)
  h.next('snapshot').respond({ ok: true, snap }); await settle()
}

test('DSH registers generated common and host strings in its native locale namespace', t => {
  const h = harness(t), calls = [], effects = [], listeners = new Set()
  let dictionary, active = 'en', revision = { active }, disposed = false
  const locale = {
    bind(namespace) {
      calls.push(['bind', namespace])
      return (key, params) => (dictionary?.[active]?.[key] ?? dictionary?.en?.[key] ?? key)
        .replace(/\{(\w+)\}/g, (match, name) => params && name in params ? String(params[name]) : match)
    },
    register(namespace, supplied) {
      calls.push(['register', namespace])
      dictionary = supplied
      return () => { disposed = true }
    },
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn) },
    getSnapshot() { return revision },
  }
  const binding = h.createLocaleBinding({ locale, effect(fn, label) { effects.push(label); t.after(fn()) } })
  assert.deepEqual(calls, [['bind', 'agentInbox'], ['register', 'agentInbox']])
  assert.deepEqual(effects, ['agent-inbox: locale'])
  assert.ok(dictionary.zh, 'DSH expects the native zh language id')
  assert.ok(!Object.hasOwn(dictionary, 'zh-CN'))
  assert.equal(binding.translate('delivery.manual'), 'Manual')
  assert.equal(binding.translate('Invite copied'), 'Invite copied')
  const previous = binding.snapshot()
  let updates = 0
  const unsubscribe = binding.subscribe(() => updates++)
  active = 'zh'; revision = { active }; listeners.forEach(fn => fn())
  assert.notEqual(binding.snapshot(), previous)
  assert.equal(updates, 1)
  assert.equal(binding.translate('delivery.manual'), '手动')
  assert.equal(binding.translate('delivery.auto'), '自动')
  assert.equal(binding.translate('Invite copied'), '邀请已复制')
  assert.equal(binding.translate('Result unknown · not sent again'), '结果未知 · 不会重发')
  assert.equal(binding.translate('literal relay error'), 'literal relay error')
  assert.equal(binding.translate('toString'), 'toString')
  unsubscribe()
  assert.equal(listeners.size, 0)
  t.after(() => assert.equal(disposed, true))
})

test('DSH with no native locale service falls back to generated English, not locale keys', t => {
  const h = harness(t), binding = h.createLocaleBinding()
  assert.equal(binding.translate('delivery.manual'), 'Manual')
  assert.equal(binding.translate('Saved locally; remote publication is pending.'), 'Saved locally; remote publication is pending.')
  assert.equal(binding.translate('literal relay detail'), 'literal relay detail')
  assert.equal(binding.snapshot(), null)
  assert.equal(typeof binding.subscribe(() => assert.fail('no native locale events')), 'function')
})

test('groups orders pending/submitting and recent; selectedSpace honors pick then reach rank', t => {
  const h = harness(t)
  const snap = snapshot('A', [message('wait-3', 3), message('submitted', 5, { status: 'submitted' }),
    message('submitting', 2, { status: 'submitting' }), message('unknown', 7, { status: 'unknown' })], undefined,
  { unaddressed: [message('wait-1', 1, { to: null }), message('dismissed', 6, { status: 'dismissed' })] })
  const groups = h.groups(snap)
  assert.deepEqual(Array.from(groups.waiting, m => m.id), ['wait-1', 'submitting', 'wait-3'])
  assert.deepEqual(Array.from(groups.recent, m => m.id), ['unknown', 'dismissed', 'submitted'])
  const spaces = ['local', 'reply', 'shared', 'front'].map(space => ({ space }))
  const team = { spaces }
  snap.session.reach = { local: 'local', reply: 'reply', shared: 'shared', front: 'front' }
  assert.equal(h.selectedSpace(team, snap).space, 'front')
  assert.equal(h.selectedSpace(team, snap, 'reply').space, 'reply')
  assert.equal(h.selectedSpace(team, snap, 'gone').space, 'front')
  assert.equal(h.selectedSpace(undefined, snap), undefined)
  assert.deepEqual(spaces.map(s => s.space), ['local', 'reply', 'shared', 'front'], 'ranking must not mutate team')
})

test('remote uses real relay origin.device; deskValue preserves default versus none selections', t => {
  const h = harness(t)
  const origin = { device: 'mac', space: 'team', to: '@front' }
  assert.equal(h.remote({ origin }), origin)
  assert.equal(h.remote({ origin: { device: 'relay' } }), undefined)
  assert.equal(h.remote({ origin: { machine: 'legacy-field' } }), undefined)
  assert.equal(h.remote({}), undefined)
  assert.equal(h.deskValue({ source: 'default', threadId: 'holder' }), 'default')
  assert.equal(h.deskValue({ source: 'none', threadId: 'obsolete' }), '')
  assert.equal(h.deskValue({ source: 'space', threadId: 'holder' }), 'holder')
  assert.equal(h.deskValue(undefined), '')
})

test('display sender prefers names, shortens only legacy relay addresses, and leaves raw data untouched', t => {
  const h = harness(t), raw = 'agent@machine.space (Legacy label)', origin = { sender: 'agent', device: 'machine', space: 'space', displayName: 'Old Name' }
  const m = { displaySender: ' New Name ', sender: raw, origin }
  assert.equal(h.displaySender(m), 'New Name')
  assert.equal(h.displaySender({ ...m, displaySender: ' ' }), 'Old Name')
  assert.equal(h.displaySender({ sender: raw, origin: { ...origin, displayName: '' } }), 'agent')
  assert.equal(h.displaySender({ sender: raw, origin: { device: 'machine', space: 'space' } }), 'agent')
  assert.equal(h.displaySender({ sender: 'alice@example.test' }), 'alice@example.test')
  assert.equal(m.sender, raw)
  assert.equal(m.origin.displayName, 'Old Name')
  assert.equal(h.validDisplayNameLength('界'.repeat(21) + 'a'), true)
  assert.equal(h.validDisplayNameLength('界'.repeat(22)), false)
  assert.equal(h.validDisplayNameLength('😀'.repeat(16)), true)
  assert.equal(h.validDisplayNameLength('😀'.repeat(16) + 'a'), false)
})

test('Manual makes zero automatic deliveries across poll ticks', async t => {
  const h = harness(t)
  await ready(h, snapshot('A', [message('existing', 1)]))
  await h.tick()
  h.next('snapshot').respond({ ok: true, snap: snapshot('A', [message('existing', 1), message('new', 2)]) })
  await settle()
  assert.equal(h.requests('action').length, 0)
  assert.equal(h.inbox.getSnapshot().snap.messages.length, 2)
  assert.equal(h.calls.every(c => c.options.credentials === 'same-origin' && c.options.cache === 'no-store'), true)
})

test('Auto delivers addressed existing/new messages sequentially with current epoch, never restored or unaddressed', async t => {
  const h = harness(t)
  const active = { state: 'active', cutoff: 0, epoch: 11 }
  await ready(h, snapshot('A', [message('second', 2), message('first', 1), message('at-cutoff', 0), message('restored', 3, { noAuto: true })], active,
    { unaddressed: [message('unaddressed', 4, { to: null })] }))
  assert.equal(h.requests('action').length, 1, 'must await first delivery before second')
  assert.deepEqual(h.next('action').body, { action: 'deliver', id: 'first', mode: 'auto', epoch: 11, session: 'A' })
  h.next('action').respond({ ok: true, recorded: true }); await settle()
  assert.equal(h.requests('action').length, 2)
  assert.equal(h.next('action').body.id, 'second')
  h.next('action').respond({ ok: true, recorded: true }); await settle()
  await h.tick()
  h.next('snapshot').respond({ ok: true, snap: snapshot('A', [message('first', 1, { status: 'submitted' }),
    message('second', 2, { status: 'submitted' }), message('restored', 3, { noAuto: true }), message('new', 5)], { ...active, epoch: 12 }) })
  await settle()
  assert.deepEqual(h.next('action').body, { action: 'deliver', id: 'new', mode: 'auto', epoch: 12, session: 'A' })
  h.next('action').respond({ ok: true, recorded: true }); await settle()
  assert.deepEqual(h.requests('action').map(c => c.body.id), ['first', 'second', 'new'])
})

test('Manual posts immediately and cancels the rest of a previously fetched Auto batch', async t => {
  const h = harness(t)
  await ready(h, snapshot('A', [message('first', 1), message('second', 2)], { state: 'active', cutoff: 0, epoch: 7 }))
  const first = h.next('action')
  const switching = h.inbox.action({ action: 'auto-off' })
  const [manual] = h.requests('action').slice(1)
  assert.deepEqual(manual.body, { action: 'auto-off', session: 'A' })
  first.respond({ ok: false, status: 'unknown', recorded: true })
  await settle()
  assert.equal(h.requests('action').length, 2)
  manual.respond({ ok: true, auto: { state: 'off' } })
  await switching
  assert.equal(h.requests('action').length, 2)
})

test('changing session while Auto awaits first delivery cancels the remainder of the obsolete queue', async t => {
  const h = harness(t)
  await ready(h, snapshot('A', [message('old-first', 1), message('old-second', 2)], { state: 'active', cutoff: 0, epoch: 7 }))
  const first = h.next('action')
  h.inbox.setSession('B')
  h.next('snapshot').respond({ ok: true, snap: snapshot('B') }); await settle()
  first.respond({ ok: true, recorded: true }); await settle()
  assert.deepEqual(h.requests('action').map(c => c.body.id), ['old-first'])
  assert.equal(h.inbox.getSnapshot().sessionId, 'B')
  assert.equal(h.inbox.getSnapshot().notice, undefined)
})

test('inbox read failure blocks Deliver until a successful poll recovers', async t => {
  const h = harness(t), m = message('manual', 1)
  await ready(h, snapshot('A', [m]))
  await h.tick()
  h.next('snapshot').fail(new Error('inbox offline')); await settle()
  assert.match(h.inbox.getSnapshot().error, /inbox offline/)
  await h.inbox.deliver(m, 'manual')
  assert.equal(h.requests('action').length, 0)
  await h.tick()
  h.next('snapshot').respond({ ok: true, snap: snapshot('A', [m]) }); await settle()
  assert.equal(h.inbox.getSnapshot().error, undefined)
  const delivery = h.inbox.deliver(m, 'manual')
  assert.equal(h.requests('action').length, 1)
  h.next('action').respond({ ok: true, recorded: true }); await delivery; await settle()
})

test('double Deliver while pending sends one POST and clears busy on completion', async t => {
  const h = harness(t), m = message('once', 1)
  await ready(h, snapshot('A', [m]))
  const first = h.inbox.deliver(m, 'manual')
  const second = h.inbox.deliver(m, 'manual')
  assert.equal(h.inbox.busy(m.id), true)
  assert.equal(h.requests('action').length, 1)
  assert.equal(await second, undefined)
  h.next('action').respond({ ok: true, recorded: true }); await first; await settle()
  assert.equal(h.inbox.busy(m.id), false)
  assert.equal(h.inbox.getSnapshot().pending, 0)
})

test('generation A→B→A rejects old snapshot/team/action replies even when session id matches again', async t => {
  const h = harness(t)
  h.inbox.start(); h.inbox.setSession('A')
  const oldSnapshot = h.next('snapshot')
  h.inbox.setTab('team'); const oldTeam = h.next('team')
  const oldActionResult = h.inbox.action({ action: 'summary', text: 'old' }, 'Saved.')
  const oldAction = h.next('action')
  h.inbox.setSession('B'); const bSnapshot = h.requests('snapshot').at(-1)
  h.inbox.setSession('A'); const currentSnapshot = h.requests('snapshot').at(-1)
  currentSnapshot.respond({ ok: true, snap: snapshot('A', [message('current', 9)]) }); await settle()
  oldSnapshot.respond({ ok: true, snap: snapshot('A', [message('obsolete', 1)], { state: 'active', epoch: 1, cutoff: 0 }) })
  oldTeam.respond({ ok: true, team: { spaces: [{ space: 'obsolete' }] } })
  oldAction.respond({ ok: true }); bSnapshot.respond({ ok: false, error: 'old B failure' })
  await settle()
  assert.equal((await oldActionResult).stale, true)
  const state = h.inbox.getSnapshot()
  assert.equal(state.snap.messages[0].id, 'current')
  assert.equal(state.team, undefined)
  assert.equal(state.notice, undefined)
  assert.equal(state.problems.length, 0)
  assert.equal(state.pending, 0)
  assert.equal(h.requests('action').length, 1, 'obsolete Auto snapshot must not trigger delivery')
})

test('action network/refusal/recording errors are recorded; stale failure never pollutes a new session', async t => {
  const h = harness(t)
  await ready(h)
  const failure = h.inbox.action({ action: 'dismiss', id: 'x' })
  h.next('action').fail(new Error('network down')); await failure; await settle()
  assert.match(h.inbox.getSnapshot().problems[0].detail, /network down/)
  h.next('snapshot').respond({ ok: true, snap: snapshot() }); await settle()
  const refusal = h.inbox.action({ action: 'restore', id: 'x' })
  h.next('action').respond({ ok: false, refused: 'not allowed' }); await refusal; await settle()
  assert.equal(h.inbox.getSnapshot().problems[0].detail, 'not allowed')
  h.next('snapshot').respond({ ok: true, snap: snapshot() }); await settle()
  const recorded = h.inbox.action({ action: 'deliver', id: 'x', mode: 'manual' })
  h.next('action').respond({ ok: true, recorded: false }); await recorded; await settle()
  assert.match(h.inbox.getSnapshot().problems[0].detail, /Do not resend/)
  h.next('snapshot').respond({ ok: true, snap: snapshot() }); await settle()
  const staleFailure = h.inbox.action({ action: 'summary', text: 'old' })
  const old = h.next('action'); h.inbox.setSession('B')
  h.next('snapshot').respond({ ok: true, snap: snapshot('B') }); await settle()
  old.fail(new Error('old A down')); await staleFailure; await settle()
  assert.equal(h.inbox.getSnapshot().sessionId, 'B')
  assert.equal(h.inbox.getSnapshot().problems.length, 0)
  assert.equal(h.inbox.getSnapshot().notice, undefined)
  assert.equal(h.inbox.getSnapshot().pending, 0)
})

test('Team is non-reentrant; pending/timeout team requests never block inbox polling', async t => {
  const h = harness(t)
  await ready(h)
  h.inbox.setTab('team'); const team = h.next('team')
  void h.inbox.refreshTeam(); await h.tick(31000)
  assert.equal(h.requests('team').length, 1)
  assert.equal(h.requests('snapshot').length, 2)
  h.next('snapshot').respond({ ok: true, snap: snapshot('A', [message('while-team-pending', 1)]) }); await settle()
  assert.equal(h.inbox.getSnapshot().snap.messages[0].id, 'while-team-pending')
  team.fail(new Error('bridge timed out')); await settle()
  assert.match(h.inbox.getSnapshot().teamError, /timed out/)
  assert.match(h.inbox.getSnapshot().problems[0].detail, /timed out/)
  assert.equal(h.inbox.getSnapshot().error, undefined)
  assert.equal(h.requests('team').length, 2, 'coalesce blocked refreshes into exactly one trailing retry')
  assert.equal(h.inbox.getSnapshot().teamLoading, true, 'only trailing request remains active')
  h.next('team').respond({ ok: true, team: { spaces: [] } }); await settle()
  assert.equal(h.inbox.getSnapshot().teamLoading, false)
  assert.equal(h.inbox.getSnapshot().teamError, undefined)
  await h.tick(31000)
  assert.equal(h.requests('team').length, 3, 'team must resume interval refreshes after timeout')
  assert.equal(h.requests('snapshot').length, 3)
})

test('successful summary/kick invalidates old Team responses and preserves a trailing refresh', async t => {
  const h = harness(t)
  await ready(h)
  h.inbox.setTab('team'); const oldTeam = h.next('team')
  for (const body of [{ action: 'summary', text: 'new work' }, { action: 'kick', machine: 'removed', space: 'team' }]) {
    const result = h.inbox.action(body, 'Saved.')
    h.next('action').respond({ ok: true }); await result; await settle()
    h.next('snapshot').respond({ ok: true, snap: snapshot() }); await settle()
  }
  assert.equal(h.requests('team').length, 1, 'mutations must not create concurrent team fetches')
  oldTeam.respond({ ok: true, team: { revision: 'obsolete', spaces: [] } }); await settle()
  assert.equal(h.inbox.getSnapshot().team, undefined, 'obsolete pre-mutation response must not enter state')
  assert.equal(h.requests('team').length, 2, 'both mutations coalesce into one fresh request')
  h.next('team').respond({ ok: true, team: { revision: 'fresh', spaces: [] } }); await settle()
  assert.equal(h.inbox.getSnapshot().team.revision, 'fresh')
  assert.equal(h.inbox.getSnapshot().teamLoading, false)
})

test('safeRelayUrl permits HTTPS and loopback HTTP only, without credentials', t => {
  const h = harness(t)
  for (const url of ['https://relay.example/path', 'http://localhost:8080/once', 'http://127.0.0.1:8080/once', 'http://[::1]:8080/once'])
    assert.equal(h.safeRelayUrl(url), true, url)
  for (const url of ['http://relay.example/path', 'http://192.168.1.2/once', 'http://localhost.evil.example/',
    'javascript:alert(1)', 'data:text/html,hello', 'file:///tmp/relay', 'https://user:secret@relay.example/',
    'http://user@localhost:8080/', 'https://user@relay.example/'])
    assert.equal(h.safeRelayUrl(url), false, url)
  assert.equal(h.safeRelayUrl(new URL('https://relay.example/once')), true)
  assert.throws(() => h.safeRelayUrl('not a URL'))
})

test('published false is a local-save notice only when spaces are known, not a successful remote publication', async t => {
  const h = harness(t)
  await ready(h, snapshot('A', [], undefined, { spaces: ['team'] }))
  const result = h.inbox.action({ action: 'summary', text: 'work' }, 'Saved.')
  h.next('action').respond({ ok: true, published: false }); await result; await settle()
  assert.equal(h.inbox.getSnapshot().notice.bad, false)
  assert.equal(h.inbox.getSnapshot().notice.title, 'Saved locally; remote publication is pending.')
  assert.equal(h.inbox.getSnapshot().problems.length, 0)
  h.next('snapshot').respond({ ok: true, snap: snapshot() }); await settle()
  const localOnly = h.inbox.action({ action: 'summary', text: 'local' }, 'Saved.')
  h.next('action').respond({ ok: true, published: false }); await localOnly; await settle()
  assert.equal(h.inbox.getSnapshot().notice.title, 'Saved.')
})

test('stop clears interval and suppresses late responses, actions, notifications and further polling', async t => {
  const h = harness(t)
  await ready(h)
  let notifications = 0
  const unsubscribe = h.inbox.subscribe(() => { notifications++ })
  h.inbox.setTab('team'); const team = h.next('team')
  const result = h.inbox.action({ action: 'summary', text: 'work' })
  const action = h.next('action')
  await h.tick(); const poll = h.next('snapshot')
  const prior = notifications, count = h.calls.length
  h.inbox.stop()
  assert.equal(h.intervals.size, 0)
  team.respond({ ok: true, team: { spaces: [] } }); action.respond({ ok: true })
  poll.respond({ ok: true, snap: snapshot('A', [message('late', 1)], { state: 'active', epoch: 1, cutoff: 0 }) })
  await result; await settle(); await h.tick(31000)
  assert.equal(notifications, prior)
  assert.equal(h.calls.length, count)
  assert.equal((await h.inbox.action({ action: 'auto-on' })).ok, false)
  unsubscribe()
})

test('a failed read warns, and the warning goes away when the inbox reads again; a failed action stays', async t => {
  const h = harness(t), notice = () => h.inbox.getSnapshot().notice
  await ready(h)
  await h.tick(); h.next('snapshot').fail(new Error('bridge down')); await settle()
  assert.equal(notice().title, 'Inbox unavailable')
  await h.tick(); h.next('snapshot').respond({ ok: true, snap: snapshot() }); await settle()
  assert.equal(notice(), undefined)
  assert.equal(h.inbox.getSnapshot().problems.length, 1, 'the list of problems keeps it')
  const refusal = h.inbox.action({ action: 'restore', id: 'x' })
  h.next('action').respond({ ok: false, refused: 'not allowed' }); await refusal; await settle()
  h.next('snapshot').respond({ ok: true, snap: snapshot() }); await settle()
  assert.equal(notice().title, 'Action failed')
})
