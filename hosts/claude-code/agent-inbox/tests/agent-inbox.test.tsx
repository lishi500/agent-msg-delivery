import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'
import type { InboxMessage } from '../types'

// The bridge script is answered by an in-memory model of the shared store, so these tests cover the mod:
// what it draws on each surface, when it delivers, and that a message is never submitted twice.

const SID = '3c9e2a10-5b7d-4f21-9a64-0d1e2f4a6b8c'
const PANE = {
  plugin: 'agent-inbox',
  component: 'Pane',
  requestId: 'agent-inbox',
  props: { title: 'Agent Msg Inbox', isFocused: false, bodyColumns: 60, placement: 'dock', scroll: { offset: 0, bodyRows: 40 }, view: {} },
} as const
const BAND = { plugin: 'agent-inbox', component: 'AbovePrompt', props: { hasSurvey: false } } as const

type Msg = InboxMessage & { notifiedAt?: number }

type Files = { inbox: number; asks: string[]; statFails?: boolean }

function world(on: On, options: { notPlaced?: number; auto?: { cutoff: number; epoch: number }; submitThrows?: boolean; bridgeDown?: boolean; entrypoint?: string; role?: 'master' | 'admin' | 'member'; spaces?: boolean; singleSpace?: boolean; lostReply?: string; lostExitCode?: number; platform?: 'macos' | 'windows' | 'linux'; missingPython?: string; systemRoot?: string; windir?: string; storeStub?: boolean; wake?: { session: string }; reserveGate?: Promise<void>; finishBusy?: { left: number }; files?: Files; inviteGate?: Promise<void>; inviteRefused?: string; copyFails?: boolean } = {}) {
  const probes: string[][] = [], bridgePythons: string[][] = []
  const msgs: Msg[] = []
  const calls: string[][] = []
  const submitted: string[] = []
  const opened: string[] = []
  const toasts: string[] = []
  const fileOpens: string[][] = []
  const copies: string[] = []
  const state = {
    down: !!options.bridgeDown, name: 'claude-4a6b8c', machines: ['win', 'win2'], summary: '', pausedReason: null as string | null,
    vis: { [SID]: 'local', 'codex-thread': 'shared', 'dsh-old': 'local' } as Record<string, string>, front: null as string | null,
    sharedBy: null as string | null,
    // With options.spaces: this machine is in two spaces, "proj" (as mac, master) and "client" (as alex-mac, member).
    reach: { [SID]: { proj: 'local', client: 'local' }, 'codex-thread': { proj: 'shared', client: 'local' },
             'dsh-old': { proj: 'local', client: 'local' } } as Record<string, Record<string, string>>,
    desks: { proj: null, client: null } as Record<string, string | null>,
  }
  const spaceNames = options.spaces ? ['proj', 'client'] : options.singleSpace ? ['proj'] : []
  const spaced = (t: string) => (spaceNames.length ? { reach: state.reach[t] } : {})
  const viewDesk = (sp: string) => {
    const override = state.desks[sp]
    const t = override === null ? options.singleSpace ? state.front : SID : override === 'none' ? null : override
    return { name: t ? nameOf[t] ?? state.name : null, threadId: t,
      source: override === null ? 'default' : override === 'none' ? 'none' : 'space',
      since: null, by: 'person', seen: 1000, log: [] }
  }
  const spaceDesks = () => Object.fromEntries(spaceNames.map(sp => [sp, viewDesk(sp)]))
  const visOf = (t: string) => (state.front === t ? 'front' : state.vis[t]!)
  const nameOf: Record<string, string> = { 'codex-thread': 'frontend', 'dsh-old': 'dsh-1a2b3c' }
  let auto = options.auto ? { state: 'active', enabledAt: 1, heartbeat: 1, ...options.auto } : null
  const add = (sender: string, body: string, to: string | null = SID) => {
    const m: Msg = { id: `m${msgs.length + 1}`, seq: msgs.length + 1, sender, to, toName: to ? 'claude-4a6b8c' : null, preview: body.split('\n')[0]!, body, receivedAt: 1730700000, status: 'pending' }
    msgs.push(m)
    return m
  }
  const reply = (args: string[]): object => {
    if (state.down) return { ok: false, error: 'inbox.json is unreadable; deliveries disabled' }
    const [cmd, a, b, c, d] = args
    const role = options.role ?? 'master'
    if (cmd === 'team') {
      const machine = (name: string, r: string, lastSeen: number, sessions: string[]) =>
        ({ name, displayName: name === 'win' ? 'DeskPC' : '', role: r, lastSeen, me: false, frontDesk: name === 'win' ? 'win-claude' : null,
           sessions: sessions.map(n => ({ name: n, host: 'claude', state: name === 'win' ? 'online' : 'away', front: n === 'win-claude', summary: n === 'win-claude' ? 'Front desk of the desk PC' : '' })) })
      return {
        ok: true,
        team: {
          joined: true, now: 1000, relay: 'https://relay.test', device: 'mac',
          me: { device: 'mac', displayName: 'AlexMac', role, handover: null },
          local: [
            { threadId: SID, name: state.name, host: 'claude', link: null, pending: 0, lastSeen: 1000, auto: 'off', current: true, summary: state.summary, visibility: visOf(SID), ...spaced(SID) },
            { threadId: 'codex-thread', name: 'frontend', host: 'codex', link: 'codex://threads/codex-thread', pending: 2, lastSeen: 100, auto: 'off', current: false, summary: 'Builds the web UI', visibility: visOf('codex-thread'), ...spaced('codex-thread') },
            { threadId: 'dsh-old', name: 'dsh-1a2b3c', host: 'dsh', link: null, pending: 0, lastSeen: 1, auto: 'off', current: false, summary: '', visibility: visOf('dsh-old'), ...spaced('dsh-old') },
          ],
          ...(options.spaces ? {
            spaces: [
              { space: 'proj', relay: 'https://proj.test', device: 'mac', me: { device: 'mac', displayName: 'AlexMac', role: 'master', handover: null },
                machines: [{ ...machine('win', 'member', 990, ['win-claude']) }], invites: [] },
              { space: 'client', relay: 'https://client.test', device: 'alex-mac', me: { device: 'alex-mac', displayName: '', role: 'member', handover: null },
                machines: [{ ...machine('win', 'admin', 995, ['ext-agent']) }] },
            ],
            desks: Object.fromEntries(Object.entries(state.desks).map(([sp, t]) => [sp, t === null
              ? { name: 'claude-4a6b8c', threadId: SID, source: 'default', since: null, by: 'auto', seen: 1000, log: [] }
              : { name: nameOf[t] ?? state.name, threadId: t, source: 'space', since: 1, by: 'person', seen: 1000, log: [] }])),
          } : {}),
          frontDesk: state.front === null ? null : state.front === SID ? state.name : nameOf[state.front],
          machines: [
            { ...machine('mac', 'master', 1000, [state.name]), me: true },
            ...state.machines.map(n => (n === 'win' ? machine('win', 'member', 990, ['win-claude']) : machine('win2', 'admin', 10, ['win2-claude', 'win2-codex']))),
          ],
          ...(role === 'member' ? {} : { invites: [{ id: 'inv123', role: 'member', createdBy: 'mac', expires: 2000, note: 'for alex' }] }),
        },
      }
    }
    if (cmd === 'claim-front-desk') {
      if (state.front && state.front !== a) return { ok: false, refused: `the front desk is ${nameOf[state.front] ?? state.name} (online)` }
      state.front = a!
      return { ok: true, frontDesk: state.name, previous: null, published: true }
    }
    if (cmd === 'release-front-desk') {
      if (state.front !== a) return { ok: false, refused: 'this session is not the front desk' }
      state.front = b ? Object.keys(nameOf).find(t => nameOf[t] === b) ?? null : null
      return { ok: true, frontDesk: state.front ? nameOf[state.front] : null, published: true }
    }
    if (cmd === 'status') {
      return { ok: true, status: { name: state.name, machine: 'mac', visibility: visOf(SID), summary: state.summary,
        ...(spaceNames.length ? { spaces: spaceNames, desks: spaceDesks(), ...spaced(SID) } : {}),
        frontDesk: { name: state.front === SID ? state.name : state.front ? nameOf[state.front] : null, by: 'auto', since: 1, log: [] } } }
    }
    if (cmd === 'share') {
      if (c === 'agent') state.sharedBy = 'agent'
      if (options.spaces) {
        if (!d) return { ok: false, refused: 'this machine is in several spaces (proj, client): say which one' }
        state.reach[a!]![d] = b === 'on' ? 'shared' : 'local'
        return { ok: true, profile: { reach: state.reach[a!] }, published: true }
      }
      state.vis[a!] = b === 'on' ? 'shared' : 'local'
      if (b === 'off' && state.front === a) state.front = null
      return { ok: true, profile: { visibility: visOf(a!) }, published: true }
    }
    if (cmd === 'front-desk') {
      if (spaceNames.length && b) {
        state.desks[b] = a === 'default' ? null : a!
        return { ok: true, frontDesk: a, published: true }
      }
      state.front = a === 'none' ? null : a!
      return { ok: true, frontDesk: a, published: true }
    }
    if (cmd === 'set-name') return { ok: true, displayName: a }
    if (cmd === 'summary') {
      if (b!.length > 140) return { ok: false, refused: 'the summary is at most 140 characters' }
      state.summary = b!.trim()
      return { ok: true, profile: { summary: state.summary }, published: false }
    }
    if (cmd === 'invite' && options.inviteRefused) return { ok: false, refused: options.inviteRefused }
    if (cmd === 'invite') return { ok: true, invite: { message: `Join my relay with code SECRET-${a}`, url: 'https://relay.test/join' } }
    if (cmd === 'kick') {
      state.machines = state.machines.filter(n => n !== a)
      return { ok: true, kicked: a }
    }
    if (cmd === 'rename') {
      if (!/^[a-z0-9-]{2,32}$/.test(b!.trim().toLowerCase())) return { ok: false, refused: 'names use 2-32 lowercase letters, digits or dashes' }
      state.name = b!.trim().toLowerCase()
      return { ok: true, session: { name: state.name } }
    }
    if (cmd === 'snapshot') {
      const fresh = auto ? [] : msgs.filter(m => m.to === SID && m.status === 'pending' && !m.notifiedAt)
      for (const m of fresh) m.notifiedAt = 1
      const wake = b === 'can-wake' ? options.wake : undefined
      if (wake) options.wake = undefined
      return {
        ok: true,
        fresh,
        wake: wake ?? null,
        snap: {
          session: { threadId: SID, name: state.name, host: 'claude', summary: state.summary, visibility: visOf(SID), sharedBy: state.sharedBy, ...spaced(SID) },
          ...(spaceNames.length ? { spaces: spaceNames, desks: spaceDesks() } : {}),
          frontDesk: state.front === SID ? state.name : null,
          messages: msgs.filter(m => m.to === SID),
          unaddressed: msgs.filter(m => !m.to),
          otherSessions: [{ threadId: 'codex-thread', name: 'frontend', pending: 2, host: 'codex', link: 'codex://threads/codex-thread' }],
          auto: auto ?? { state: 'off', epoch: 0, pausedReason: state.pausedReason },
        },
      }
    }
    if (cmd === 'reserve') {
      const m = msgs.find(x => x.id === b)
      if (!m) return { ok: false, refused: 'unknown message id' }
      if (m.status !== 'pending') return { ok: false, refused: `message is already ${m.status}; no retry` }
      if (m.to && m.to !== a) return { ok: false, refused: 'message is addressed to another session' }
      if (c === 'auto' && (!m.to || m.noAuto || !auto || Number(d) !== auto.epoch || m.seq <= auto.cutoff)) return { ok: false, refused: 'not allowed in auto' }
      m.status = 'submitting'
      // Like the real store: the reserved copy carries the text to enter, including attached file paths.
      return { ok: true, message: m.attachments ? { ...m, deliveryText: `Message from ${m.sender} via Agent Msg Inbox (message id ${m.id}):\n\n${m.body}\n\nAttached files:\n- ${m.attachments[0]!.path}` } : m }
    }
    if (cmd === 'check-auto-reservation') {
      const m = msgs.find(x => x.id === b)
      return { ok: a === SID && m?.status === 'submitting' && !!auto }
    }
    if (cmd === 'finish') {
      if (a !== SID) return { ok: false, refused: 'delivery belongs to another session' }
      if (options.finishBusy && options.finishBusy.left > 0) {
        options.finishBusy.left--
        return { ok: false, error: 'inbox file lock is busy; try again' }
      }
      const m = msgs.find(x => x.id === b)!
      m.status = c as Msg['status']
      return { ok: true, message: m }
    }
    if (cmd === 'dismiss' || cmd === 'restore') {
      const m = msgs.find(x => x.id === b)
      if (!m || m.to !== a) return { ok: false, refused: 'only the session a message is addressed to can ignore it' }
      if (cmd === 'dismiss' && m.status !== 'pending') return { ok: false, refused: `message is already ${m.status}` }
      if (cmd === 'restore' && m.status !== 'dismissed') return { ok: false, refused: `message is ${m.status}, not ignored` }
      m.status = cmd === 'dismiss' ? 'dismissed' : 'pending'
      if (cmd === 'restore') m.noAuto = true
      return { ok: true, message: m }
    }
    if (cmd === 'attachment') {
      const m = msgs.find(x => x.id === b)
      const f = m?.attachments?.[Number(c)]
      if (!m || !f) return { ok: false, refused: 'no such attached file' }
      if (f.name === 'gone.md') return { ok: false, refused: 'attached file gone.md is missing' }
      return { ok: true, file: { ...f, text: `# ${f.name}\nfirst line of the file`, truncated: false } }
    }
    if (cmd === 'auto-off') {
      auto = null
      return { ok: true, auto: { state: 'off' } }
    }
    if (cmd === 'auto-on') {
      auto = { state: 'active', enabledAt: 2, heartbeat: 2, cutoff: 0, epoch: 1 }
      return { ok: true, auto }
    }
    return { ok: false, refused: `unexpected ${cmd}` }
  }
  mock.env(on, { CLAUDE_CODE_ENTRYPOINT: options.entrypoint ?? 'cli', SystemRoot: options.systemRoot ?? '', WINDIR: options.windir ?? '' })
  on('session.id', () => ({ value: SID }))
  on('fs.stat', () => {
    if (!options.files || options.files.statFails) throw new Error('ENOENT')
    return { value: { kind: 'file' as const, size: 1, mtimeMs: options.files.inbox, isLink: false } }
  })
  on('fs.list', () => ({
    value: (options.files?.asks ?? []).map(name => ({ name, kind: 'file' as const, size: 1, mtimeMs: 1e15, isLink: false })),
  }))
  on('command.register', () => ({ value: { command: 'inbox' } }))
  on('tool.register', () => ({ value: { tool: 'mcp__agent-inbox__set_summary' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('ui.open', (_, e) => {
    opened.push(e.id)
    if (options.notPlaced && opened.length <= options.notPlaced) return { value: { isPlaced: false, reason: 'no surface' } }
    return { value: { isPlaced: true } }
  })
  on('ui.copy', (_, e) => {
    if (options.copyFails) return { value: { isCopied: false } }
    copies.push(e.text)
    return { value: { isCopied: true } }
  })
  on('ui.toast', (_, e) => {
    toasts.push(e.text)
    return { value: undefined }
  })
  on('process.run', async (_, e) => {
    if (e.argv.at(-2) === '-c' && e.argv.at(-1)?.includes('agent-msg-python-ready')) {
      probes.push(e.argv.slice(0, -2))
      if (options.storeStub && e.argv[0] === 'python') return { value: { exitCode: 49, stdout: '', stderr: '' } }
      const launcher = /^[a-z]:\\.*\\py\.exe$/i.test(e.argv[0] ?? '')
      if (e.argv[0] === options.missingPython || (options.platform === 'windows' && e.argv[0] !== 'python' && e.argv[0] !== 'py' && !launcher)) throw new Error(`spawn ${e.argv[0]} ENOENT`)
      const platform = options.platform === 'windows' ? 'win32' : options.platform === 'linux' ? 'linux' : 'darwin'
      return { value: { exitCode: 0, stdout: `agent-msg-python-ready:${platform}\n`, stderr: '' } }
    }
    if (e.argv[0] === '/usr/bin/open') {
      fileOpens.push(e.argv.slice(1))
      return { value: { exitCode: 0, stdout: '', stderr: '' } }
    }
    if (e.argv[0] === 'explorer.exe' || e.argv[0] === 'rundll32.exe') {
      fileOpens.push([...e.argv])
      return { value: { exitCode: e.argv[0] === 'explorer.exe' ? 1 : 0, stdout: '', stderr: '' } }
    }
    const script = e.argv.findIndex(value => value.endsWith('/bin/inbox_bridge.py'))
    expect(script).toBeGreaterThan(0)
    bridgePythons.push(e.argv.slice(0, script))
    const args = e.argv.slice(script + 1)
    calls.push(args)
    const answer = reply(args)
    const response = options.files && args[0] === 'snapshot' ? { ...answer, watch: { inbox: '/i/inbox.json', wake: '/i/wake' } } : answer
    if (args[0] === 'reserve' && args[3] === 'auto' && options.reserveGate) await options.reserveGate
    if (args[0] === 'invite' && options.inviteGate) await options.inviteGate
    if (args[0] === options.lostReply) return { value: { exitCode: options.lostExitCode ?? 124, stdout: '', stderr: 'synthetic-stderr-secret' } }
    return { value: { exitCode: 0, stdout: JSON.stringify(response) + '\n', stderr: '' } }
  })
  on('prompt.submit', (_, e) => {
    if (options.submitThrows) throw new Error('socket closed')
    submitted.push(e.text)
    return { text: e.text }
  })
  return { msgs, calls, submitted, opened, toasts, add, fileOpens, copies, state, probes, bridgePythons }
}

async function start($: Parameters<Parameters<typeof test>[1]>[0], clock: ReturnType<typeof mock.clock>) {
  await $.session.start({ cwd: '/', surface: 'desktop', isInteractive: true })
  await clock.settle()
}

test('a desktop Code tab session (SDK, not interactive) gets an inbox; a -p run does not', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { entrypoint: 'claude-desktop' })
  await $.session.start({ cwd: '/', surface: null, isInteractive: false })
  await clock.settle()
  expect(w.calls.some(c => c[0] === 'snapshot')).toBe(true)
})

test('a VS Code or Cursor extension session (SDK, not interactive) gets an inbox', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { entrypoint: 'claude-vscode' })
  await $.session.start({ cwd: '/', surface: null, isInteractive: false })
  await clock.settle()
  expect(w.calls.some(c => c[0] === 'snapshot')).toBe(true)
})

test('starts a session the app stopped by a message through the app, once, and says how it went', async ($, on) => {
  const clock = mock.clock(on)
  const sent: unknown[] = []
  on('mcp.call', (_, e) => {
    sent.push(e)
    return { value: { isError: false, content: [{ type: 'text', text: 'Sent. (delivery: delivered; message_id: x1)' }] } }
  })
  const w = world(on, { wake: { session: 'local_dead' } })
  await start($, clock)
  await clock.advance(9000)
  expect(sent.length).toBe(1)
  expect(JSON.stringify(sent[0])).toContain('local_dead')
  expect(JSON.stringify(sent[0])).toContain('Wake-up only')
  expect(w.calls.filter(c => c[0] === 'woke')).toEqual([['woke', SID, 'local_dead', 'ok', 'delivery: delivered']])
  expect(w.submitted).toEqual([])
})

test('where the app has no such tool, says so and does not offer again', async ($, on) => {
  const clock = mock.clock(on)
  on('mcp.call', () => { throw new Error('$.mcp.call: no connected MCP tool "send_message" on a server named "ccd_session_mgmt"') })
  const w = world(on, { wake: { session: 'local_dead' } })
  await start($, clock)
  await clock.advance(9000)
  expect(w.calls.filter(c => c[0] === 'woke').map(c => c[3])).toEqual(['failed'])
  expect(w.calls.filter(c => c[0] === 'snapshot').at(-1)).toEqual(['snapshot', SID])
})

test('the first session after the install opens the inbox by itself, once', async ($, on) => {
  const clock = mock.clock(on)
  const kept: Record<string, unknown> = {}
  on('store.get', (_, e) => ({ value: kept[e.key] }))
  on('store.set', (_, e) => { kept[e.key] = e.value; return { value: undefined } })
  const w = world(on, { notPlaced: 2 })
  await start($, clock)
  await clock.advance(9000)
  expect(w.opened.length).toBe(3)  // no window was attached at the first two looks
  expect(kept['opened-once']).toBe(true)
  await clock.advance(30000)
  await start($, clock)
  await clock.advance(9000)
  expect(w.opened.length).toBe(3)
})

test('the agent can open the inbox for the user', async ($, on) => {
  const clock = mock.clock(on)
  on('store.get', () => ({ value: true }))
  const w = world(on)
  await start($, clock)
  expect(w.opened).toEqual([])
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__agent-inbox__open_inbox' }))).toContain('is open')
  expect(w.opened).toEqual(['agent-inbox'])
})

test('a -p run registers nothing and polls nothing', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { entrypoint: 'sdk-cli' })
  await $.session.start({ cwd: '/', surface: null, isInteractive: false })
  await clock.advance(9000)
  expect(w.calls).toEqual([])
})

test('a new message shows in the band, raises a toast and opens the pane, on terminal and desktop', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  w.add('codex-frontend', 'Please review PR 12\nsecond line')
  await start($, clock)
  expect(w.toasts[0]).toContain('codex-frontend')
  expect(w.opened).toContain('agent-inbox')
  expect(w.submitted).toEqual([])
  for (const surface of ['terminal', 'desktop'] as const) {
    const band = await $.ui.mount({ ...BAND, surface })
    expect((await band.find({ type: 'Text', text: /1 waiting/ }))?.text).toContain('2 in other sessions')
    await band.unmount()
    const pane = await $.ui.mount({ ...PANE, surface })
    expect(await pane.find({ type: 'Text', text: /Please review PR 12$/ })).toBeDefined()
    expect(await pane.find({ type: 'Text', text: /second line/ })).toBeUndefined()
    await pane.press({ key: 'mine-show-m1' })
    expect(await pane.find({ type: 'Text', text: /second line/ })).toBeDefined()
    await pane.press({ key: 'mine-show-m1' })
    await pane.unmount()
  }
  // The same message is announced once, not on every poll.
  await clock.advance(3000)
  expect(w.toasts.length).toBe(1)
})

test('Deliver submits once, even when pressed twice', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  w.add('codex-frontend', 'hello from codex')
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  // Two presses at once on the same drawn button: the second finds the delivery in flight.
  const presses = await Promise.allSettled([pane.press({ key: 'mine-deliver-m1' }), pane.press({ key: 'mine-deliver-m1' })])
  expect(presses.filter(p => p.status === 'fulfilled').length).toBeGreaterThan(0)
  expect(await pane.find({ key: 'mine-deliver-m1' })).toBeUndefined()
  await clock.settle()
  // A stale press after delivery reaches the store, which refuses it.
  await clock.advance(3000)
  expect(w.submitted.length).toBe(1)
  expect(w.submitted[0]).toContain('Agent Msg Inbox message from codex-frontend')
  expect(w.submitted[0]).toContain('hello from codex')
  expect(w.msgs[0]!.status).toBe('submitted')
  expect(w.calls.filter(c => c[0] === 'reserve').length).toBe(1)
  expect(await pane.find({ type: 'Text', text: /^Delivered$/ })).toBeDefined()
  await pane.unmount()
})

test('attached files are listed on the card and their paths go into the delivered text', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  const m = w.add('codex-frontend', 'please review the plan')
  m.attachments = [{ name: 'plan.md', size: 2048, sha256: 'ab'.repeat(32), path: '/inbox/attachments/m1/plan.md' }]
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ key: 'mine-file-m1-0' })).toBeDefined()
  await pane.press({ key: 'mine-deliver-m1' })
  await clock.settle()
  expect(w.submitted.length).toBe(1)
  expect(w.submitted[0]).toContain('/inbox/attachments/m1/plan.md')
  expect(w.submitted[0]).toContain('please review the plan')
  await pane.unmount()
})

test('Windows falls back only during interpreter probes and reveals the checked copy in Explorer', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { platform: 'windows', missingPython: 'py' })
  const m = w.add('codex-frontend', 'one file')
  m.attachments = [{ name: 'plan.md', size: 30, sha256: 'ab'.repeat(32), path: 'C:/Users/me/Agent Msg Inbox/attachments/m1/plan.md' }]
  await start($, clock)
  expect(w.probes.slice(-2)).toEqual([['py', '-3'], ['python']])
  const probeCount = w.probes.length
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'mine-file-m1-0' })
  await clock.settle()
  expect(await pane.find({ type: 'Button', label: 'Show in Explorer' })).toBeDefined()
  await pane.press({ key: 'mine-reveal-m1' })
  await clock.settle()
  expect(w.fileOpens).toEqual([['explorer.exe', '/select,C:\\Users\\me\\Agent Msg Inbox\\attachments\\m1\\plan.md']])
  expect(await pane.find({ type: 'Text', text: /Could not show/ })).toBeUndefined()
  expect(w.probes).toHaveLength(probeCount)
  expect(w.bridgePythons.length).toBeGreaterThan(1)
  expect(w.bridgePythons.every(argv => argv.length === 1 && argv[0] === 'python')).toBe(true)
  await pane.unmount()
})

test('Windows probes the SystemRoot launcher without PATH and never retries a mutation on exit 49', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { platform: 'windows', missingPython: 'py', systemRoot: 'D:/Windows/', windir: 'D:\\WINDOWS', lostReply: 'summary', lostExitCode: 49 })
  await start($, clock)
  expect(w.probes.slice(-2)).toEqual([['py', '-3'], ['D:\\Windows\\py.exe', '-3']])
  const count = w.probes.length
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  await pane.input({ key: 'summary-input', text: 'Saved once' })
  await clock.settle()
  expect(w.state.summary).toBe('Saved once')
  expect(w.calls.filter(args => args[0] === 'summary')).toHaveLength(1)
  expect(w.probes).toHaveLength(count)
  expect(await pane.find({ type: 'Text', text: /change may already have taken effect.*exit 49.*Windows PATH launcher: (?:not found|launch failed)/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /synthetic-stderr-secret|D:\\Windows/ })).toBeUndefined()
  await pane.unmount()
})

test('Windows ignores a relative SystemRoot and tries WINDIR before the Store alias', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { platform: 'windows', missingPython: 'py', systemRoot: 'relative\\Windows', windir: 'E:\\Windows', storeStub: true })
  await start($, clock)
  expect(w.probes.slice(-2)).toEqual([['py', '-3'], ['E:\\Windows\\py.exe', '-3']])
  expect(w.bridgePythons[0]).toEqual(['E:\\Windows\\py.exe', '-3'])
})

test('Windows Store alias with no successful probe never gets a bridge operation', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { platform: 'windows', missingPython: 'py', storeStub: true })
  await start($, clock)
  expect(w.probes.slice(-2)).toEqual([['py', '-3'], ['python']])
  expect(w.calls).toHaveLength(0)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ type: 'Text', text: /Windows PATH launcher: (?:not found|launch failed); Windows PATH python: exit 49, no output/ })).toBeDefined()
  await pane.unmount()
})

test('Manual reason and backlog are visible before opening Inbox, without enabling Auto', async ($, on) => {
  const clock = mock.clock(on, { now: 1730700300000 })
  const w = world(on)
  w.state.pausedReason = 'Auto was turned off after state recovery.'
  const old = w.add('frontend', 'waiting exactly five minutes')
  await start($, clock)
  const band = await $.ui.mount({ ...BAND, surface: 'desktop' })
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await band.find({ type: 'Text', text: /Auto is off: Auto was turned off after state recovery/ })).toBeDefined()
  expect(await band.find({ type: 'Text', text: /Message waiting 5\+ min in Manual/ })).toBeDefined()
  expect(await pane.find({ key: 'auto-off-reason' })).toBeDefined()
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  expect(await pane.find({ key: 'manual-overdue' })).toBeDefined()
  old.status = 'dismissed'
  w.add('frontend', 'unaddressed', null)
  const recent = w.add('frontend', 'not overdue')
  recent.receivedAt = old.receivedAt + 10
  await clock.advance(3000)
  expect(await pane.find({ key: 'manual-overdue' })).toBeUndefined()
  expect(w.calls.some(args => args[0] === 'auto-on' || args[0] === 'reserve')).toBe(false)
  expect(w.submitted).toHaveLength(0)
  await pane.unmount()
  await band.unmount()
})

test('clicking an attached file previews it in the pane; Show in Finder reveals the checked copy', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  const m = w.add('codex-frontend', 'two files')
  m.attachments = [
    { name: 'plan.md', size: 30, sha256: 'ab'.repeat(32), path: '/inbox/attachments/m1/plan.md' },
    { name: 'gone.md', size: 3, sha256: 'cd'.repeat(32), path: '/inbox/attachments/m1/gone.md' },
  ]
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'mine-file-m1-0' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /first line of the file/ })).toBeDefined()
  await pane.press({ key: 'mine-reveal-m1' })
  await clock.settle()
  expect(w.fileOpens).toEqual([['-R', '/inbox/attachments/m1/plan.md']])
  // Clicking the same file again closes the preview.
  await pane.press({ key: 'mine-file-m1-0' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /first line of the file/ })).toBeUndefined()
  // A copy the store refuses shows why, and offers no Show in Finder.
  await pane.press({ key: 'mine-file-m1-1' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /gone\.md is missing/ })).toBeDefined()
  expect(await pane.find({ key: 'mine-reveal-m1' })).toBeUndefined()
  // Previewing never delivers anything.
  expect(w.submitted).toEqual([])
  await pane.unmount()
})

test('Ignore folds a waiting message to one line without sending it; Undo brings it back', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  w.add('codex-frontend', 'already told it in chat')
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'mine-ignore-m1' })
  await clock.settle()
  expect(w.msgs[0]!.status).toBe('dismissed')
  expect(await pane.find({ type: 'Text', text: /^Ignored · not sent$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /already told it in chat/ })).toBeDefined()
  expect(await pane.find({ key: 'mine-deliver-m1' })).toBeUndefined()
  await pane.press({ key: 'mine-undo-m1' })
  await clock.settle()
  expect(w.msgs[0]!.status).toBe('pending')
  expect(await pane.find({ key: 'mine-deliver-m1' })).toBeDefined()
  expect(w.submitted).toEqual([])
  await pane.unmount()
})

test('Auto never sends a restored message', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { auto: { cutoff: 0, epoch: 1 } })
  const m = w.add('codex-frontend', 'restored one')
  m.noAuto = true
  await start($, clock)
  await clock.advance(6000)
  expect(w.submitted).toEqual([])
  expect(w.calls.filter(c => c[0] === 'reserve')).toEqual([])
})

test('delivered messages fold to one line; Show opens the full card', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  w.add('codex-frontend', 'a long first line that keeps going well past sixty characters for the fold')
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'mine-deliver-m1' })
  await clock.settle()
  expect(w.msgs[0]!.status).toBe('submitted')
  expect(await pane.find({ type: 'Text', text: /^Delivered$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /a long first line.*…/ })).toBeDefined()
  expect(await pane.find({ key: 'mine-ignore-m1' })).toBeUndefined()
  await pane.press({ key: 'mine-show-m1' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /past sixty characters for the fold$/ })).toBeDefined()
  await pane.unmount()
})

test('a failed submit is recorded as unknown and never retried', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { submitThrows: true })
  w.add('codex-frontend', 'hello')
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'mine-deliver-m1' })
  await clock.settle()
  expect(w.msgs[0]!.status).toBe('unknown')
  expect(await pane.find({ key: 'mine-deliver-m1' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /not sent again/ })).toBeDefined()
  await clock.advance(6000)
  expect(w.calls.filter(c => c[0] === 'reserve').length).toBe(1)
  await pane.unmount()
})

test('Auto delivers existing and later addressed messages, but not restored or unaddressed messages', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  const old = w.add('codex-frontend', 'old message')
  const restored = w.add('codex-frontend', 'restored message')
  restored.noAuto = true
  const unaddressed = w.add('codex-frontend', 'unaddressed message', null)
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'auto-ask' })
  expect(w.calls.some(c => c[0] === 'auto-on')).toBe(false)
  await pane.press({ key: 'auto-confirm' })
  await clock.advance(3000)
  expect(w.submitted.length).toBe(1)
  expect(w.submitted[0]).toContain('old message')
  const fresh = w.add('codex-frontend', 'new message')
  await clock.advance(3000)
  await clock.settle()
  expect(w.submitted.length).toBe(2)
  expect(w.submitted[1]).toContain('new message')
  expect(old.status).toBe('submitted')
  expect(fresh.status).toBe('submitted')
  expect(restored.status).toBe('pending')
  expect(unaddressed.status).toBe('pending')
  await pane.unmount()
})

test('Auto hands nothing over while the session is busy, then one message per idle turn', async ($, on) => {
  // A message handed over mid-turn waits in the desktop app as a queued prompt; a click sends it into a side chat.
  const clock = mock.clock(on)
  const w = world(on, { auto: { cutoff: 0, epoch: 1 } })
  on('turn.start', (_, e) => ({ turnId: (e as { turnId: string }).turnId }))
  on('turn.complete', () => ({ text: 'done' }))
  await start($, clock)
  await $.turn.start({ turnId: 'turn-1' } as never)
  const first = w.add('codex-frontend', 'first while busy')
  const second = w.add('codex-frontend', 'second while busy')
  await clock.advance(30000)
  await clock.settle()
  expect(w.submitted.length).toBe(0)
  expect(first.status).toBe('pending')
  expect(w.calls.some(c => c[0] === 'reserve')).toBe(false)
  await $.turn.complete({ turnId: 'turn-1', answer: 'done' } as never)
  await clock.settle()
  expect(w.submitted.length).toBe(1)
  expect(w.submitted[0]).toContain('first while busy')
  expect(second.status).toBe('pending')
  await $.turn.start({ turnId: 'turn-2' } as never)
  await clock.advance(30000)
  await clock.settle()
  expect(w.submitted.length).toBe(1)
  await $.turn.complete({ turnId: 'turn-2', answer: 'done' } as never)
  await clock.advance(6000)
  await clock.settle()
  expect(w.submitted.length).toBe(2)
  expect(w.submitted[1]).toContain('second while busy')
})

test('a background subagent at work does not hold Auto back', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { auto: { cutoff: 0, epoch: 1 } })
  on('turn.start', (_, e) => ({ turnId: (e as { turnId: string }).turnId }))
  on('turn.complete', () => ({ text: 'done' }))
  await start($, clock)
  await $.turn.start({ turnId: 'sub-1', agentId: 'agent-1', text: '' } as never)
  w.add('codex-frontend', 'arrives while a subagent runs')
  await clock.advance(9000)
  await clock.settle()
  expect(w.submitted.length).toBe(1)
  await $.turn.start({ turnId: 'main-1', text: 'work' } as never)
  await $.turn.complete({ turnId: 'sub-1', agentId: 'agent-1', answer: 'done' } as never)
  w.add('codex-frontend', 'arrives while the conversation works')
  await clock.advance(30000)
  await clock.settle()
  expect(w.submitted.length).toBe(1)
})

test('user prompt submission delays Auto briefly until the new turn registers', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { auto: { cutoff: 0, epoch: 1 } })
  await start($, clock)
  await $.prompt.submit({ text: 'manual user prompt' })
  const waiting = w.add('codex-frontend', 'arrives right after user prompt')
  await clock.advance(3000)
  await clock.settle()
  expect(w.submitted.length).toBe(1)
  expect(waiting.status).toBe('pending')
  await clock.advance(3000)
  await clock.settle()
  expect(w.submitted.length).toBe(2)
  expect(w.submitted[1]).toContain('arrives right after user prompt')
})

test('a busy Store lock while recording the result is retried, so a delivered message is not left unknown', async ($, on) => {
  const clock = mock.clock(on)
  const busy = { left: 2 }
  const w = world(on, { auto: { cutoff: 0, epoch: 1 }, finishBusy: busy })
  const m = w.add('codex-frontend', 'arrives while the lock is busy')
  await start($, clock)
  await clock.advance(3000)
  await clock.settle()
  expect(w.submitted.length).toBe(1)
  for (let i = 0; i < 4; i++) { await clock.advance(10000); await clock.settle() }
  expect(busy.left).toBe(0)
  expect(m.status).toBe('submitted')
  expect(w.calls.filter(c => c[0] === 'finish').length).toBe(3)
  expect(w.submitted.length).toBe(1)
})

test('confirmed Manual fences a delayed Auto reservation before prompt submission', async ($, on) => {
  const clock = mock.clock(on)
  let release!: () => void
  const gate = new Promise<void>(resolve => { release = resolve })
  const w = world(on, { auto: { cutoff: 0, epoch: 1 }, reserveGate: gate })
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  const first = w.add('sender', 'held automatic delivery')
  const queued = w.add('sender', 'queued automatic delivery')
  await clock.advance(3000)
  expect(first.status).toBe('submitting')
  expect(w.submitted).toEqual([])
  await pane.press({ key: 'auto-off' })
  await clock.settle()
  expect(w.calls.some(c => c[0] === 'auto-off')).toBe(true)
  release()
  await clock.settle()
  expect(w.submitted).toEqual([])
  expect(first.status).toBe('unknown')
  expect(queued.status).toBe('pending')
  expect(w.calls.filter(c => c[0] === 'reserve').map(c => c[2])).toEqual([first.id])
  await pane.unmount()
})

test('Recent keeps the 3 newest finished messages; older ones fold behind a button', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  for (let i = 1; i <= 5; i++) w.add('codex-frontend', `finished number ${i}`).status = 'submitted'
  w.add('codex-frontend', 'still waiting')
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  for (const n of [5, 4, 3]) expect(await pane.find({ type: 'Text', text: new RegExp(`finished number ${n}`) })).toBeDefined()
  for (const n of [2, 1]) expect(await pane.find({ type: 'Text', text: new RegExp(`finished number ${n}`) })).toBeUndefined()
  expect((await pane.find({ key: 'older-toggle' }))?.props.label).toBe('▼')
  expect(await pane.find({ type: 'Text', text: /^2 older$/ })).toBeDefined()
  expect(await pane.find({ key: 'mine-deliver-m6' })).toBeDefined()  // the waiting one is a full card
  await pane.press({ key: 'older-toggle' })
  for (const n of [2, 1]) expect(await pane.find({ type: 'Text', text: new RegExp(`finished number ${n}`) })).toBeDefined()
  expect((await pane.find({ key: 'older-toggle' }))?.props.label).toBe('▲')
  // Open two finished messages, then ▲ folds everything: the older lines and both opened cards.
  await pane.press({ key: 'mine-show-m5' })
  await pane.press({ key: 'mine-show-m1' })
  expect(await pane.find({ key: 'mine-copy-m5' })).toBeDefined()
  await pane.press({ key: 'older-toggle' })
  expect(await pane.find({ key: 'mine-copy-m5' })).toBeUndefined()
  for (const n of [2, 1]) expect(await pane.find({ type: 'Text', text: new RegExp(`finished number ${n}`) })).toBeUndefined()
  expect((await pane.find({ key: 'older-toggle' }))?.props.label).toBe('▼')
  // With no older ones, opening a single message still offers ▲ to fold it.
  await pane.press({ key: 'mine-show-m4' })
  expect((await pane.find({ key: 'older-toggle' }))?.props.label).toBe('▲')
  await pane.unmount()
})

test('native panes use sequence ordering across addressed and unaddressed messages and cap expanded Recent', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  const late = w.add('local', 'later waiting')
  late.seq = 90
  const early = w.add('relay', 'earlier waiting', null)
  early.seq = 1
  early.status = 'submitting'
  for (let seq = 2; seq <= 34; seq++) {
    const m = w.add('local', `history ${seq}`, seq % 2 ? SID : null)
    m.seq = seq
    m.status = seq % 2 ? 'submitted' : 'unknown'
  }
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  const rows = await pane.findAll({ type: 'Text', text: /^(later|earlier) waiting$/ })
  expect(rows.map(row => row.text)).toEqual(['earlier waiting', 'later waiting'])
  expect(await pane.find({ key: 'un-deliver-m2' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /^27 older$/ })).toBeDefined()
  expect(await pane.find({ key: 'un-show-m35' })).toBeDefined()
  expect(await pane.find({ key: 'mine-show-m6' })).toBeUndefined()
  await pane.press({ key: 'older-toggle' })
  expect(await pane.find({ key: 'mine-show-m6' })).toBeDefined() // seq 5: the oldest of 30 visible results
  expect(await pane.find({ key: 'un-show-m5' })).toBeUndefined() // seq 4: outside the shared cap
  await pane.unmount()
})

test('a message for no session waits with the others, marked, and any session can deliver it', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  w.add('relay', 'win3 joined this relay as member', null)
  await start($, clock)
  const band = await $.ui.mount({ ...BAND, surface: 'desktop' })
  expect(await band.find({ type: 'Text', text: /1 waiting/ })).toBeDefined()
  await band.unmount()
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ type: 'Text', text: /^Not addressed to a session/ })).toBeDefined()
  expect(await pane.find({ key: 'un-ignore-m1' })).toBeUndefined()  // only the addressed session may ignore
  await pane.press({ key: 'un-deliver-m1' })
  await clock.settle()
  expect(w.submitted[0]).toContain('win3 joined this relay')
  await pane.unmount()
})

test('a broken store shows a warning and delivers nothing', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { bridgeDown: true })
  await start($, clock)
  await clock.advance(6000)
  expect(w.submitted).toEqual([])
  expect(w.calls.every(c => c[0] === 'snapshot')).toBe(true)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ type: 'Text', text: /Can't read the inbox yet/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /inbox\.json is unreadable/ })).toBeDefined()
  await pane.unmount()
})

test('inbox trouble: a banner after two failed reads, one entry in the Settings log, gone once it reads again', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  w.state.down = true
  await clock.advance(3000)
  expect(await pane.find({ key: 'conn-banner' })).toBeUndefined()  // one failed read is not shown yet
  await clock.advance(6000)
  expect(await pane.find({ key: 'conn-banner' })).toBeDefined()
  expect((await pane.find({ key: 'tab-settings' }))?.props.label).toBe('Settings ⚠')
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /^Couldn't read the inbox$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^INBOX$/ })).toBeDefined()
  w.state.down = false
  await clock.advance(3000)
  await clock.settle()
  expect(await pane.find({ key: 'conn-banner' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /^Couldn't read the inbox$/ })).toBeDefined()  // the log keeps it
  await pane.press({ key: 'problems-clear' })
  expect(await pane.find({ type: 'Text', text: /No problems so far/ })).toBeDefined()
  await pane.unmount()
})

test('a finished message opens from its Recent line with the full text, and Copy text copies it', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  const m = w.add('codex-frontend', 'short first line\nand the rest of what was delivered')
  m.status = 'submitted'
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ type: 'Text', text: /and the rest of what was delivered/ })).toBeUndefined()
  await pane.press({ key: 'mine-show-m1' })  // the whole line is this button
  expect(await pane.find({ type: 'Text', text: /and the rest of what was delivered/ })).toBeDefined()
  await pane.press({ key: 'mine-copy-m1' })
  await clock.settle()
  expect(w.copies).toEqual(['short first line\nand the rest of what was delivered'])
  expect(w.submitted).toEqual([])  // opening or copying never delivers again
  await pane.press({ key: 'mine-show-m1' })
  expect(await pane.find({ type: 'Text', text: /and the rest of what was delivered/ })).toBeUndefined()
  await pane.unmount()
})

test('Delivery is a radio row with one fixed line; the details open on a click, not on hover', async ($, on) => {
  const clock = mock.clock(on)
  world(on)
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await pane.find({ key: 'auto-off' }))?.props.label).toBe('◉ Manual')
  expect((await pane.find({ key: 'auto-ask' }))?.props.label).toBe('○ Auto')
  expect(await pane.find({ type: 'Text', text: /^Manual: each message waits for your Deliver\.$/ })).toBeDefined()
  expect(await pane.find({ key: 'mode-help-text' })).toBeUndefined()
  await pane.press({ key: 'mode-help' })
  expect(await pane.find({ key: 'mode-help-text' })).toBeDefined()
  await pane.press({ key: 'mode-help' })
  expect(await pane.find({ key: 'mode-help-text' })).toBeUndefined()
  await pane.unmount()
})

test('Team keeps this machine apart from other machines; a member gets no admin tools', async ($, on) => {
  const clock = mock.clock(on)
  world(on, { role: 'member' })
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /^THIS MACHINE · MAC$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^OTHER MACHINES · 2$/ })).toBeDefined()
  // This machine is two lines: who answers @mac, and what is shared. Its local sessions are not listed.
  expect(await pane.find({ type: 'Text', text: /^@mac$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^no one$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^frontend$/ })).toBeDefined()  // Shared here
  expect(await pane.find({ key: 'local-codex-thread' })).toBeUndefined()
  expect(await pane.find({ key: 'space-switch' })).toBeUndefined()            // one space: no switch
  expect(await pane.find({ type: 'Text', text: /● online/ })).toBeDefined()        // win, seen 10 s ago
  expect(await pane.find({ type: 'Text', text: /seen 17 min ago/ })).toBeDefined()  // win2
  expect(await pane.find({ type: 'Text', text: /^ · Front desk of the desk PC$/ })).toBeDefined()
  expect(await pane.find({ key: 'invite-member' })).toBeUndefined()
  expect(await pane.find({ key: 'manage-toggle' })).toBeUndefined()
  expect(await pane.find({ key: 'kick-win' })).toBeUndefined()
  await pane.unmount()
})

test('the master invites (the message goes to the clipboard) and removing a machine takes a second click', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { role: 'master' })
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  await pane.press({ key: 'invite-member' })
  await clock.settle()
  expect(w.copies).toEqual(['Join my relay with code SECRET-member'])
  expect(await pane.find({ type: 'Text', text: /SECRET/ })).toBeUndefined()  // copied, not drawn
  // The rest is folded under Manage.
  expect(await pane.find({ key: 'invite-admin' })).toBeUndefined()
  expect(await pane.find({ key: 'kick-win' })).toBeUndefined()
  await pane.press({ key: 'manage-toggle' })
  await pane.press({ key: 'invite-admin' })
  await clock.settle()
  expect(w.copies).toEqual(['Join my relay with code SECRET-member', 'Join my relay with code SECRET-admin'])
  expect(await pane.find({ key: 'inv-cancel-inv123' })).toBeDefined()
  expect(await pane.find({ key: 'role-win' })).toBeDefined()
  await pane.press({ key: 'kick-win' })
  expect(w.calls.some(c => c[0] === 'kick')).toBe(false)
  expect(await pane.find({ type: 'Text', text: /Remove win from the relay\?/ })).toBeDefined()
  await pane.press({ key: 'kick-confirm-win' })
  await clock.settle()
  expect(w.calls.filter(c => c[0] === 'kick')).toEqual([['kick', 'win']])
  expect(await pane.find({ key: 'machine-win' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /^OTHER MACHINES · 1$/ })).toBeDefined()
  await pane.unmount()
})

test('Invite says below the button that it is working, then that the invite was copied', async ($, on) => {
  const clock = mock.clock(on)
  let release = () => {}
  const options = { role: 'master' as const, inviteGate: new Promise<void>(resolve => { release = resolve }), inviteRefused: undefined as string | undefined, copyFails: false }
  const w = world(on, options)
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  expect(await pane.find({ key: 'invite-card' })).toBeUndefined()
  await pane.press({ key: 'invite-member' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /^Making an invite…$/ })).toBeDefined()
  await pane.press({ key: 'invite-member' })                                // an impatient second press
  await clock.settle()
  release()
  await clock.settle()
  expect(w.calls.filter(c => c[0] === 'invite')).toEqual([['invite', 'member']])
  expect(await pane.find({ type: 'Text', text: /^✓ Invite copied$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^Send it privately/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /SECRET/ })).toBeUndefined()
  await pane.press({ key: 'invite-copy' })                                  // the same invite, not another one
  await clock.settle()
  expect(w.copies).toEqual(['Join my relay with code SECRET-member', 'Join my relay with code SECRET-member'])
  expect(w.calls.filter(c => c[0] === 'invite').length).toBe(1)
  await pane.press({ key: 'invite-done' })
  await clock.settle()
  expect(await pane.find({ key: 'invite-card' })).toBeUndefined()
  options.copyFails = true
  await pane.press({ key: 'invite-member' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /SECRET-member/ })).toBeDefined()
  options.inviteRefused = 'the relay is away'
  await pane.press({ key: 'invite-member' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /No invite made: the relay is away/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /SECRET/ })).toBeUndefined()
  await pane.unmount()
})

test('Settings renames the session; a refused name is explained', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  await pane.input({ key: 'rename-input', text: 'Review Bot' })
  await clock.settle()
  expect(await pane.find({ key: 'notice-banner' })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /lowercase letters, digits or dashes$/ })).toBeDefined()
  await pane.input({ key: 'rename-input', text: 'review-bot' })
  await clock.settle()
  expect(w.state.name).toBe('review-bot')
  expect(await pane.find({ type: 'Text', text: /review-bot@mac/ })).toBeDefined()
  await pane.unmount()
})

test('Team: who answers @machine is one line; Change picks another session or no one', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { role: 'member' })
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  expect(await pane.find({ key: 'front-desk-select' })).toBeUndefined()  // folded until Change
  await pane.press({ key: 'desk-change' })
  await pane.select({ key: 'front-desk-select', value: 'codex-thread' })
  await clock.settle()
  expect(w.calls).toContainEqual(['front-desk', 'codex-thread'])
  expect(await pane.find({ type: 'Text', text: /frontend is the front desk/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^  Builds the web UI$/ })).toBeDefined()  // the desk's summary
  // Taking the desk away from a holder asks first.
  await pane.select({ key: 'front-desk-select', value: '' })
  await clock.settle()
  expect(w.calls).not.toContainEqual(['front-desk', 'none'])
  expect(await pane.find({ type: 'Text', text: /frontend is the front desk now\. Leave this machine without a front desk\?/ })).toBeDefined()
  await pane.press({ key: 'desk-confirm-yes' })
  await clock.settle()
  expect(w.calls).toContainEqual(['front-desk', 'none'])
  await pane.press({ key: 'desk-change' })
  expect(await pane.find({ key: 'front-desk-select' })).toBeUndefined()
  await pane.unmount()
})

test('Settings: the summary, Local only or Shared, and making this session the front desk', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  await pane.input({ key: 'summary-input', text: 'Reviews pull requests' })
  await clock.settle()
  expect(w.state.summary).toBe('Reviews pull requests')
  expect(await pane.find({ type: 'Text', text: /Summary saved\. Saved locally; relay sync is pending\./ })).toBeDefined()
  expect((await pane.find({ key: 'vis-local' }))?.props.label).toBe('◉ Local only')
  await pane.press({ key: 'vis-shared' })
  await clock.settle()
  expect(w.calls).toContainEqual(['share', SID, 'on'])
  expect((await pane.find({ key: 'vis-shared' }))?.props.label).toBe('◉ Shared')
  await pane.press({ key: 'make-front' })
  await clock.settle()
  expect(w.calls).toContainEqual(['front-desk', SID])
  expect(await pane.find({ key: 'make-front' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /^Front desk of mac$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^Front desk$/ })).toBeDefined()  // the header shows it too
  await pane.unmount()
})

test('a message from another machine is marked; one sent to the machine says it came to the front desk', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  w.add('codex@win2 (AlexPC)', 'who reviews here?').origin = { device: 'win2', sender: 'codex', to: '@mac' }
  w.add('codex-frontend', 'a local one')
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect((await pane.findAll({ type: 'Text', text: /^Other machine$/ })).length).toBe(1)
  expect(await pane.find({ type: 'Text', text: /^Sent to this machine \(@mac\); you are its front desk$/ })).toBeDefined()
  await pane.unmount()
})

test('narrow Waiting and Recent prefer the human label and keep Other machine outside the open button', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { spaces: true })
  const raw = 'codex-agent@remote-device.with-a-very-long-space (Fallback name)'
  const m = w.add(raw, 'hello this is a remote message')
  m.displaySender = ' Friendly machine '
  m.origin = { device: 'remote-device', sender: 'other-agent', displayName: 'Fallback name', to: 'my-session@mac', space: 'a-very-long-space-for-a-narrow-pane' }
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, props: { ...PANE.props, bodyColumns: 24 }, surface: 'desktop' })
  const marker = 'Other machine · a-very-long-spa…'
  expect(await pane.find({ type: 'Text', text: /^Friendly machine$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /remote-device|Fallback name|other-agent/ })).toBeUndefined()
  expect((await pane.find({ type: 'Text', text: marker }))?.props).toMatchObject({ color: 'suggestion', wrap: 'truncate-end' })
  await pane.press({ key: 'mine-deliver-m1' })
  await clock.settle()
  expect(w.submitted).toEqual([`Agent Msg Inbox message from ${raw} (message id m1):\n\nhello this is a remote message`])
  expect((await pane.find({ key: 'mine-show-m1' }))?.props.label).toBe('Open the message from Friendly machine')
  expect(await pane.find({ type: 'Text', text: /^Friendly machine$/ })).toBeDefined()
  expect((await pane.find({ type: 'Text', text: marker }))?.props).toMatchObject({ color: 'suggestion', wrap: 'truncate-end' })
  expect(await pane.find({ type: 'Button', text: /Other machine/ })).toBeUndefined()
  await pane.press({ key: 'mine-show-m1' })
  expect(await pane.find({ type: 'Text', text: /^Friendly machine$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: marker })).toBeDefined()
  await pane.unmount()
})

test('old inbox data uses machine display name, compact origin sender, and preserves local labels', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  w.add('agent-a@remote-machine (Stored name)', 'one').origin = { device: 'remote-machine', sender: 'agent-a', displayName: 'Display name', to: 'local@mac' }
  w.add('agent-b@remote-machine', 'two').origin = { device: 'remote-machine', sender: 'agent-b', to: 'local@mac' }
  w.add('worker@example.test', 'three')
  w.add('relay (client)', 'four').origin = { device: 'relay', sender: 'relay', to: 'mac' }
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  for (const label of [/^Display name$/, /^agent-b$/, /^worker@example\.test$/, /^relay$/]) {
    expect(await pane.find({ type: 'Text', text: label })).toBeDefined()
  }
  expect((await pane.findAll({ type: 'Text', text: /^Other machine$/ })).length).toBe(2)
  expect(await pane.find({ type: 'Text', text: /@remote-machine/ })).toBeUndefined()
  await pane.unmount()
})

test('machine display-name input checks 64 UTF-8 bytes before sending set-name', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { spaces: true })
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /Up to 64 UTF-8 bytes/ })).toBeDefined()
  await pane.input({ key: 'display@client-input', text: '机'.repeat(22) })
  await clock.settle()
  expect(w.calls.some(c => c[0] === 'set-name')).toBe(false)
  expect(await pane.find({ type: 'Text', text: /at most 64 UTF-8 bytes/ })).toBeDefined()
  const accepted = '机'.repeat(20) + ' abc'
  await pane.input({ key: 'display@client-input', text: ` ${accepted.replace(' ', ' '.repeat(20))} ` })
  await clock.settle()
  expect(w.calls).toContainEqual(['set-name', accepted, 'client'])
  await pane.unmount()
})

test('the agent sets its own summary with the set_summary tool', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  await start($, clock)
  const out = await $.tool.call({ tool: 'mcp__agent-inbox__set_summary', summary: 'Ports the relay to EC2' })
  expect(JSON.stringify(out)).toContain('Summary set: Ports the relay to EC2')
  expect(w.state.summary).toBe('Ports the relay to EC2')
  const refused = await $.tool.call({ tool: 'mcp__agent-inbox__set_summary', summary: 'x'.repeat(141) })
  expect(JSON.stringify(refused)).toContain('at most 140 characters')
})

test('the agent claims the front desk only when it is free, releases or passes it on, and can share itself', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on)
  await start($, clock)
  w.state.front = 'codex-thread'
  const held = await $.tool.call({ tool: 'mcp__agent-inbox__claim_front_desk' })
  expect(JSON.stringify(held)).toContain('the front desk is frontend (online)')
  expect(w.state.front).toBe('codex-thread')
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__agent-inbox__inbox_status' }))).toContain('Front desk of mac: frontend')
  w.state.front = null
  const got = await $.tool.call({ tool: 'mcp__agent-inbox__claim_front_desk' })
  expect(JSON.stringify(got)).toContain('This session is the front desk now')
  expect(w.state.front).toBe(SID)
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__agent-inbox__inbox_status' }))).toContain('(this session)')
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__agent-inbox__release_front_desk', pass_to: 'frontend' }))).toContain('Passed the front desk to frontend')
  expect(w.state.front).toBe('codex-thread')
  // Sharing itself: the person is told, and Settings says the agent did it.
  await $.tool.call({ tool: 'mcp__agent-inbox__set_sharing', shared: true })
  expect(w.calls).toContainEqual(['share', SID, 'on', 'agent'])
  expect(w.toasts.some(t => /its agent shared it/.test(t))).toBe(true)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /^Shared by its agent\.$/ })).toBeDefined()
  // Making this session the front desk from Settings asks first while another session holds it.
  await pane.press({ key: 'make-front' })
  await clock.settle()
  expect(w.state.front).toBe('codex-thread')
  expect(await pane.find({ type: 'Text', text: /frontend is the front desk now\. Replace it with claude-4a6b8c\?/ })).toBeDefined()
  await pane.press({ key: 'desk-confirm-yes' })
  await clock.settle()
  expect(w.state.front).toBe(SID)
  await pane.unmount()
})

test('two spaces: the Team tab shows one space at a time; front desks are per space', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { spaces: true })
  w.add('ext-agent@win.client', 'from the client').origin = { device: 'win', sender: 'ext-agent', to: 'claude-4a6b8c@alex-mac.client', space: 'client' } as Msg['origin']
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  expect(await pane.find({ type: 'Text', text: /Other machine · client/ })).toBeDefined()
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  // This session is local in both, so the first (proj) shows, with only what proj can reach.
  expect((await pane.find({ key: 'space-proj' }))?.props.variant).toBe('primary')
  expect(await pane.find({ key: 'space-all' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /^THIS MACHINE · MAC$/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: /^frontend$/ })).toBeDefined()  // shared in proj
  expect(await pane.find({ key: 'machine-win@proj' })).toBeDefined()
  expect(await pane.find({ key: 'machine-win@client' })).toBeUndefined()
  expect(await pane.find({ key: 'invite-member@proj' })).toBeDefined()     // master in proj
  // proj uses the machine's front desk: it shows as the one name that answers.
  expect(await pane.find({ type: 'Text', text: /^claude-4a6b8c$/ })).toBeDefined()
  // client: another machine name, nothing shared, a member (no invite).
  await pane.press({ key: 'space-client' })
  await clock.settle()
  expect(await pane.find({ type: 'Text', text: /^THIS MACHINE · ALEX-MAC$/ })).toBeDefined()
  expect(await pane.find({ key: 'machine-win@client' })).toBeDefined()
  expect(await pane.find({ key: 'machine-win@proj' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /^frontend$/ })).toBeUndefined()
  expect(await pane.find({ key: 'invite-member@client' })).toBeUndefined()
  expect(await pane.find({ type: 'Text', text: /ext-agent@win\.client/ })).toBeUndefined()  // inbox only
  // client gets its own front desk, then no one.
  await pane.press({ key: 'desk-change@client' })
  await pane.select({ key: 'front-desk-select@client', value: 'codex-thread' })
  await clock.settle()
  expect(w.calls).toContainEqual(['front-desk', 'codex-thread', 'client'])
  await pane.select({ key: 'front-desk-select@client', value: '' })
  await clock.settle()
  expect(w.calls).toContainEqual(['front-desk', 'none', 'client'])
  // Settings: this session, per space.
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  await pane.press({ key: 'vis-shared@proj' })
  await clock.settle()
  expect(w.calls).toContainEqual(['share', SID, 'on', 'person', 'proj'])
  expect((await pane.find({ key: 'vis-shared@proj' }))?.props.label).toBe('◉ Shared')
  expect((await pane.find({ key: 'vis-shared@client' }))?.props.label).toBe('○ Shared')
  expect(await pane.find({ key: 'display@client-input' })).toBeDefined()
  await pane.unmount()
  // The agent names the space; without one it is told to.
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__agent-inbox__set_sharing', shared: true }))).toContain('say which one')
  await $.tool.call({ tool: 'mcp__agent-inbox__set_sharing', shared: true, space: 'client' })
  expect(w.calls).toContainEqual(['share', SID, 'on', 'agent', 'client'])
})

test('two spaces: the Team tab follows the space this session is shared in until one is picked', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { spaces: true })
  await start($, clock)
  await $.tool.call({ tool: 'mcp__agent-inbox__set_sharing', shared: true, space: 'client' })
  expect(w.calls).toContainEqual(['share', SID, 'on', 'agent', 'client'])
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await clock.settle()
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  expect((await pane.find({ key: 'space-client' }))?.props.variant).toBe('primary')
  expect(await pane.find({ key: 'machine-win@client' })).toBeDefined()
  expect(await pane.find({ key: 'machine-win@proj' })).toBeUndefined()
  await pane.unmount()
})


test('a single Space edits its override and keeps inherit distinct from explicit none', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { singleSpace: true })
  w.state.front = SID
  w.state.desks.proj = 'codex-thread'
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-team' })
  await clock.settle()
  expect(await pane.find({ key: 'space-proj' })).toBeUndefined()
  await pane.press({ key: 'desk-change' })
  expect((await pane.find({ key: 'front-desk-select' }))?.props.value).toBe('codex-thread')
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__agent-inbox__inbox_status' }))).toContain('Front desk of proj: frontend')
  await pane.select({ key: 'front-desk-select', value: '' })
  await pane.press({ key: 'desk-confirm-yes' })
  await clock.settle()
  expect(w.calls).toContainEqual(['front-desk', 'none', 'proj'])
  expect(w.state.front).toBe(SID)
  expect((await pane.find({ key: 'front-desk-select' }))?.props.value).toBe('')
  expect(JSON.stringify(await $.tool.call({ tool: 'mcp__agent-inbox__inbox_status' }))).toContain('Front desk of proj: none')
  await pane.select({ key: 'front-desk-select', value: 'default' })
  await clock.settle()
  expect(w.calls).toContainEqual(['front-desk', 'default', 'proj'])
  expect(w.state.front).toBe(SID)
  expect((await pane.find({ key: 'front-desk-select' }))?.props.value).toBe('default')
  await pane.unmount()
})

test('a lost mutation response does not falsely report that a local save failed', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { lostReply: 'summary' })
  await start($, clock)
  const pane = await $.ui.mount({ ...PANE, surface: 'desktop' })
  await pane.press({ key: 'tab-settings' })
  await clock.settle()
  await pane.input({ key: 'summary-input', text: 'Saved before timeout' })
  await clock.settle()
  expect(w.state.summary).toBe('Saved before timeout')
  expect(w.calls.filter(args => args[0] === 'summary')).toHaveLength(1)
  expect(w.probes).toHaveLength(1)
  expect(await pane.find({ type: 'Text', text: /change may already have taken effect.*before retrying/ })).toBeDefined()
  expect(await pane.find({ type: 'Text', text: 'Summary not saved' })).toBeUndefined()
  await pane.unmount()
})

const snapshots = (w: { calls: string[][] }) => w.calls.filter(c => c[0] === 'snapshot').length

test('a quiet inbox starts the bridge every 21 s, not every 3 s', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { files: { inbox: 1, asks: [] } })
  await start($, clock)
  for (let i = 0; i < 2; i++) { await clock.advance(3000); await clock.settle() }
  const before = snapshots(w)
  for (let i = 0; i < 70; i++) { await clock.advance(3000); await clock.settle() }
  expect(snapshots(w) - before).toBe(10) // 210 s; it was 70
})

test('a changed inbox file is read at the next look, and Auto hands the message over', async ($, on) => {
  const clock = mock.clock(on)
  const files: Files = { inbox: 1, asks: [] }
  const w = world(on, { files, auto: { cutoff: 0, epoch: 1 } })
  await start($, clock)
  for (let i = 0; i < 3; i++) { await clock.advance(3000); await clock.settle() }
  const before = snapshots(w)
  w.add('codex', 'hello')
  files.inbox = 2
  await clock.advance(3000)
  await clock.settle()
  expect(snapshots(w)).toBeGreaterThan(before)
  expect(w.submitted.length).toBe(1)
})

test('a message that waited for a busy session goes in once it is idle, with no further change to the file', async ($, on) => {
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  const clock = mock.clock(on)
  const files: Files = { inbox: 1, asks: [] }
  const w = world(on, { files, auto: { cutoff: 0, epoch: 1 } })
  await start($, clock)
  for (let i = 0; i < 2; i++) { await clock.advance(3000); await clock.settle() }
  await $.prompt.submit({ text: 'typed by the person' })
  w.add('codex', 'hello')
  files.inbox = 2
  await clock.advance(3000)
  await clock.settle()
  expect(w.submitted.length).toBe(1) // the person's own; Auto settles first
  await clock.advance(3000)
  await clock.settle()
  expect(w.submitted.length).toBe(2)
})

test('a request to start a stopped session is looked into once, at the next look', async ($, on) => {
  const clock = mock.clock(on)
  const files: Files = { inbox: 1, asks: [] }
  const w = world(on, { files })
  await start($, clock)
  for (let i = 0; i < 2; i++) { await clock.advance(3000); await clock.settle() }
  const before = snapshots(w)
  files.asks = ['local_dead.ask']
  for (let i = 0; i < 3; i++) { await clock.advance(3000); await clock.settle() }
  expect(snapshots(w)).toBe(before + 1)
})

test('where the inbox file cannot be looked at, the bridge is asked every 3 s as before', async ($, on) => {
  const clock = mock.clock(on)
  const w = world(on, { files: { inbox: 1, asks: [], statFails: true } })
  await start($, clock)
  const before = snapshots(w)
  for (let i = 0; i < 5; i++) { await clock.advance(3000); await clock.settle() }
  expect(snapshots(w)).toBe(before + 5)
})
