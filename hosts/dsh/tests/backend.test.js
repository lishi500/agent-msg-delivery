import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { pythonSync } from './python.js'
import { lstatSync, mkdtempSync, readFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { EventEmitter } from 'node:events'
import { after, test } from 'node:test'
import { act, runBridge, bridgeTimeout } from '../lib/core.js'

const STORE_CODE = fileURLToPath(new URL('../../../core', import.meta.url))
const BRIDGE = fileURLToPath(new URL('../bin/inbox_bridge.py', import.meta.url))
const SID = 'dsh-parity-current'
const OTHER = 'codex-parity-other'
const roots = []
after(() => {
  for (const root of roots) {
    // Delete only this suite's tracked, exclusive mkdtemp directories after verifying the absolute target.
    const absolute = resolve(root)
    assert.equal(dirname(absolute), resolve(tmpdir()))
    assert.match(basename(absolute), /^dsh-parity-[A-Za-z0-9]+$/)
    assert.equal(lstatSync(absolute).isSymbolicLink(), false)
    rmSync(absolute, { recursive: true })
  }
})
const world = () => {
  const runtime = mkdtempSync(join(tmpdir(), 'dsh-parity-'))
  roots.push(runtime)
  const config = { storeCode: STORE_CODE, runtime, home: runtime }
  const bridge = args => runBridge(config, args)
  return { config, bridge, run: body => act({}, bridge, () => assert.fail('not delivery'), { session: SID, ...body }) }
}

test('only the first page after the install is told to open the panel', async () => {
  const w = world()
  assert.deepEqual(await w.run({ action: 'introduce' }), { ok: true, first: true })
  assert.equal((await w.run({ action: 'introduce' })).first, false)
})

test('real store parity: summary, targeted share/front desk, clear and no-link DSH identity', async () => {
  const w = world()
  await w.bridge(['snapshot', SID])
  await w.bridge(['snapshot', OTHER])
  assert.equal((await w.run({ action: 'summary', text: 'Designing parity' })).ok, true)
  assert.equal((await w.run({ action: 'share', on: true, target: OTHER })).profile.threadId, OTHER)
  assert.equal((await w.run({ action: 'front-desk', target: OTHER })).ok, true)
  let result = await w.bridge(['team', SID])
  assert.equal(result.ok, true)
  assert.equal(result.team.joined, false)
  assert.deepEqual(result.team.spaces, [])
  const current = result.team.local.find(s => s.threadId === SID)
  assert.equal(current.current, true)
  assert.equal(current.host, 'dsh')
  assert.equal(current.link, null)
  assert.equal(current.summary, 'Designing parity')
  assert.equal(result.team.frontDesk, result.team.local.find(s => s.threadId === OTHER).name)
  assert.equal((await w.run({ action: 'front-desk', target: 'none' })).frontDesk, null)
  assert.equal((await w.run({ action: 'share', on: true })).profile.threadId, SID)
  assert.equal((await w.run({ action: 'front-desk' })).ok, true)
  assert.equal((await w.run({ action: 'summary', text: '' })).profile.summary, '')
  assert.equal((await w.run({ action: 'share', on: false, target: OTHER })).ok, true)
})

test('strict action allowlist refuses bad bodies and parameters before any bridge call', async () => {
  const bridge = () => assert.fail('invalid action reached bridge')
  for (const body of [null, [], 'x', { action: 'constructor', session: SID },
    { action: 'auto-on', session: SID, target: OTHER },
    { action: 'share', session: SID, on: 'off' }, { action: 'share', session: SID, on: true, target: '' },
    { action: 'front-desk', session: SID, target: 'default' },
    { action: 'invite', session: SID, role: 'master' }, { action: 'kick', session: SID, machine: 1 },
    { action: 'role', session: SID, machine: 'mac', role: 'owner' },
    { action: 'cancel-invite', session: SID, id: '' },
    { action: 'summary', session: SID, text: 'x'.repeat(141) },
    { action: 'set-name', session: SID, name: 'x'.repeat(65) },
    { action: 'attachment', session: SID, id: 'id', index: '0' },
    { action: 'deliver', session: SID, id: 'id', mode: 'auto', epoch: '1' },
    { action: 'web', session: SID, space: '../team' },
    { action: 'summary', session: SID, text: '\u0000' }]) {
    assert.equal((await act({}, bridge, () => {}, body)).ok, false, JSON.stringify(body))
  }
})

test('machine display name validates normalized UTF-8 bytes at the action boundary', async () => {
  const calls = []
  const run = name => act({}, async args => { calls.push(args); return { ok: true } }, () => {},
    { action: 'set-name', session: SID, name, space: 'a' })
  for (const name of ['a'.repeat(64), '界'.repeat(21) + 'a', '😀'.repeat(16), '  hello   world  ', '']) {
    assert.equal((await run(name)).ok, true)
  }
  assert.equal(calls[3][1], 'hello world')
  for (const name of ['a'.repeat(65), '界'.repeat(22), '😀'.repeat(16) + 'a']) {
    assert.match((await run(name)).refused, /64 UTF-8 bytes/)
  }
  assert.equal(calls.length, 5, 'oversized names must not reach the bridge')
})

test('relay actions map only to their allowlisted positional arguments', async () => {
  const cases = [
    [{ action: 'invite', role: 'admin' }, ['invite', 'admin', 'a']],
    [{ action: 'cancel-invite', id: 'inv' }, ['cancel-invite', 'inv', 'a']],
    [{ action: 'kick', machine: 'mac' }, ['kick', 'mac', 'a']],
    [{ action: 'role', machine: 'mac', role: 'member' }, ['role', 'mac', 'member', 'a']],
    [{ action: 'set-name', name: '' }, ['set-name', '', 'a']],
    [{ action: 'web' }, ['web', 'a']],
  ]
  for (const [body, expected] of cases) {
    const result = await act({}, async args => ({ ok: true, args }), () => {}, { session: SID, space: 'a', ...body })
    assert.deepEqual(result.args, expected)
  }
  assert.equal(bridgeTimeout(['snapshot']), 15000)
  assert.equal(bridgeTimeout(['team']), 45000)
  assert.equal(bridgeTimeout(['share']), 20000)
})

test('Python multi-space views, partial relay failure, publication and relay dispatch use fake clients only', () => {
  const w = world()
  const script = `
import importlib.util, sys, json, threading
sys.path.insert(0, ${JSON.stringify(STORE_CODE)})
spec = importlib.util.spec_from_file_location('dsh_bridge', ${JSON.stringify(BRIDGE)})
b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
import relay_client
configs = [dict(space='a', url='https://a.invalid', device='mac', token='secret'), dict(space='b', url='https://b.invalid', device='mac', token='secret')]
b.spaces = lambda: configs
calls = []
team_barrier = threading.Barrier(2, timeout=2)
class Fake:
    def __init__(self, cfg): self.cfg = cfg
    def me(self):
        team_barrier.wait()  # proves spaces are fetched concurrently, not merely a larger JS timeout
        if self.cfg['space'] == 'b': raise relay_client.RelayError('offline')
        return dict(device='mac', role='admin', displayName='My Mac')
    def directory(self): return [dict(name='mac', sessions=[], admin=True)]
    def invites(self): return [dict(id='i')]
    def put_sessions(self, sessions):
        calls.append(('publish', self.cfg['space']))
        if self.cfg['space'] == 'b': raise relay_client.RelayError('offline')
    def invite(self, role): return dict(id='i', role=role)
    def cancel_invite(self, id): return dict(cancelled=id)
    def kick(self, machine): return dict(kicked=machine)
    def set_role(self, machine, role): return dict(device=machine, role=role)
    def set_display_name(self, name): return dict(displayName=name)
    def web_link(self): return dict(url='https://a.invalid/once')
b.client_for = lambda cfg: Fake(cfg)
relay_client.pick_space = lambda space: next(c for c in configs if c['space'] == space)
b.main(['snapshot', ${JSON.stringify(SID)}])
team = b.main(['team', ${JSON.stringify(SID)}])['team']
assert [s['space'] for s in team['spaces']] == ['a', 'b']
assert team['spaces'][0]['machines'][0]['me'] is True
assert team['spaces'][1]['relayError'] == 'offline'
assert 'secret' not in json.dumps(team)
assert b.main(['summary', ${JSON.stringify(SID)}, 'work'])['published'] is False
assert sorted(calls) == [('publish', 'a'), ('publish', 'b')]
try: b.main(['share', ${JSON.stringify(SID)}, 'on', 'person'])
except b.Refused as e: assert 'several spaces' in str(e)
else: raise AssertionError('ambiguous share accepted')
assert b.main(['share', ${JSON.stringify(SID)}, 'on', 'person', 'b'])['profile']['threadId'] == ${JSON.stringify(SID)}
assert b.main(['invite', 'admin', 'a'])['invite']['role'] == 'admin'
assert b.main(['cancel-invite', 'i', 'a']) == dict(cancelled='i')
assert b.main(['kick', 'mac', 'a']) == dict(kicked='mac')
assert b.main(['role', 'mac', 'member', 'a'])['role'] == 'member'
assert b.main(['set-name', '', 'a']) == dict(displayName='')
assert b.main(['web', 'a'])['url'] == 'https://a.invalid/once'
for args in ([], ['invite'], ['role', 'mac'], ['invite', 'master']):
    try: b.main(args)
    except b.Refused: pass
    else: raise AssertionError('bad arguments accepted')
print('fake-relay parity passed')
`
  const output = pythonSync(['-c', script], { env: { ...process.env,
    AGENT_INBOX_STORE_CODE: STORE_CODE, AGENT_MSG_DELIVERY_HOME: w.config.home,
    AGENT_INBOX_RUNTIME: w.config.runtime, AGENT_MSG_DELIVERY_RELAY_CONFIG: '', AGENT_MSG_DELIVERY_NO_NOTIFY: '1' } }).toString()
  assert.match(output, /fake-relay parity passed/)
})

test('Manual fences a delayed Auto reservation at the authenticated Web action boundary', async () => {
  const source = readFileSync(new URL('../lib/index.js', import.meta.url), 'utf8')
    .replace("import { createUserMessage } from '@deepseek-ai/dsh-llm'", 'const createUserMessage = x => x')
    .replace("import { mountBand, runInbox } from './commands.js'", 'const mountBand = () => {}; const runInbox = () => {}')
    .replace("import { registerInvitationTool } from './onboarding.js'", 'const registerInvitationTool = () => {}')
    .replace("import { registerLocalSendTool } from './local-send.js'", 'const registerLocalSendTool = () => {}')
    .replace("import { mountSpawnReplies } from './spawn-replies.js'", 'const mountSpawnReplies = () => () => {}')
    .replace("import { resolvePython } from './core.js'", 'const resolvePython = () => {}')
    .replace("import { act, createAutoControl, runBridge } from './core.js'",
      `import { act, createAutoControl } from '${new URL('../lib/core.js', import.meta.url).href}'; const runBridge = (config,args) => config.fakeBridge(args)`)
  const { apply } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'))
  const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r }); return { promise, resolve } }
  for (const phase of ['reserve', 'check-auto']) {
    const entered = deferred(), blocked = deferred(), calls = [], submitted = []
    const routes = new Map()
    const ctx = { get: key => key === 'webServer' ? { register: route => routes.set(route.path, route.handler) }
      : key === 'connection' ? { requestRejection: req => req.denied ? 401 : undefined } : undefined,
    effect: fn => fn(), on: () => {}, inject: () => {},
    sessionController: { resolveAgent: async id => ({ agent: { session: { id }, followup: m => submitted.push(m) } }) },
    sessions: { flush: async () => true } }
    const held = { ok: true, message: { id: '0123456789ab', deliveryText: 'local test only' } }
    apply(ctx, { fakeBridge(args) {
      calls.push(args)
      if (args[0] === phase) { entered.resolve(); return blocked.promise }
      return args[0] === 'reserve' ? held : { ok: true }
    } })
    async function action(body, denied = false) {
      const req = new EventEmitter(); req.method = 'POST'; req.denied = denied
      const res = { writeHead: status => { res.status = status }, end: data => { res.body = JSON.parse(data) } }
      const done = routes.get('/plugins/agent-inbox/action')(req, res)
      req.emit('data', Buffer.from(JSON.stringify({ session: SID, ...body }))); req.emit('end')
      await done
      return res
    }
    const delivery = action({ action: 'deliver', mode: 'auto', epoch: 1, id: held.message.id })
    await entered.promise
    assert.equal((await action({ action: 'auto-off' }, true)).status, 401)
    assert.equal((await action({ action: 'auto-off' })).body.ok, true, 'Manual never waits on the delivery')
    assert.equal((await action({ action: 'auto-on' })).body.ok, true, 'replacement grant does not authorize old work')
    blocked.resolve(phase === 'reserve' ? held : { ok: true })
    assert.deepEqual(submitted, [])
    assert.equal((await delivery).body.status, 'unknown')
    assert.deepEqual(calls.at(-1), ['finish', SID, held.message.id, 'unknown'])
    assert.equal(calls.filter(([verb]) => verb === 'reserve').length, 1)
    assert.deepEqual(submitted, [])
  }
})

test('authenticated team GET route, method checks and malformed POST bodies', async () => {
  // Keep real core/bridge, replace only unavailable DSH framework imports; never load a profile.
  const source = readFileSync(new URL('../lib/index.js', import.meta.url), 'utf8')
    .replace("import { createUserMessage } from '@deepseek-ai/dsh-llm'", 'const createUserMessage = x => x')
    .replace("import { mountBand, runInbox } from './commands.js'", 'const mountBand = () => {}; const runInbox = () => {}')
    .replace("import { registerInvitationTool } from './onboarding.js'", 'const registerInvitationTool = () => {}')
    .replace("import { registerLocalSendTool } from './local-send.js'", 'const registerLocalSendTool = () => {}')
    .replace("import { mountSpawnReplies } from './spawn-replies.js'", 'const mountSpawnReplies = () => () => {}')
    .replace("import { resolvePython } from './core.js'", 'const resolvePython = () => {}')
    .replace("from './core.js'", `from '${new URL('../lib/core.js', import.meta.url).href}'`)
  const { apply } = await import('data:text/javascript;base64,' + Buffer.from(source).toString('base64'))
  const w = world()
  await w.bridge(['snapshot', SID])
  const routes = new Map()
  let rejection
  const ctx = { get: key => key === 'webServer' ? { register: route => routes.set(route.path, route.handler) }
    : key === 'connection' ? { requestRejection: () => rejection } : undefined,
    effect: fn => fn(), on: () => {}, inject: () => {} }
  apply(ctx, w.config)
  const call = async (path, method, body) => {
    const req = new EventEmitter(); req.method = method; req.url = `${path}?session=${SID}`
    const res = { writeHead: status => { res.status = status }, end: text => { res.body = JSON.parse(text) } }
    const result = routes.get(path)(req, res)
    if (body !== undefined) { req.emit('data', Buffer.from(body)); req.emit('end') }
    await result
    return res
  }
  const team = '/plugins/agent-inbox/team'
  assert.equal((await call(team, 'GET')).body.team.local[0].host, 'dsh')
  assert.equal((await call(team, 'POST')).status, 405)
  rejection = 401
  assert.equal((await call(team, 'GET')).status, 401)
  rejection = undefined
  assert.equal((await call('/plugins/agent-inbox/action', 'POST', '{')).status, 400)
  assert.equal((await call('/plugins/agent-inbox/action', 'POST', 'null')).body.ok, false)
})
