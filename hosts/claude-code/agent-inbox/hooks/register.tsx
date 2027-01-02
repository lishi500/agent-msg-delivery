import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register, RenderChildren } from 'claude-code'

import type { By, DeskView, FilePreview, InboxMessage, InviteState, LocalSession, Machine, Problem, Role, Snapshot, SpaceView, Tab, TeamView, Visibility } from '../types'

// BEGIN GENERATED: inbox-i18n
// Source: ui/templates/inbox-i18n.js — regenerate with python3 ui/build.py.
// Shared UI string lookup. This file is a build input, not a runtime dependency.
const InboxI18n = (() => {
  type Dictionary = Record<string, string>
  type LocaleData = { label: string; catalogs: Record<string, Dictionary | undefined> }
  const data: Record<string, LocaleData> = JSON.parse(
    "{" +
    "  \"en\": {" +
    "    \"catalogs\": {" +
    "      \"common\": {" +
    "        \"2–32 lowercase letters, digits or dashes.\": \"2–32 lowercase letters, digits or dashes.\"," +
    "        \"About\": \"About\"," +
    "        \"Agent Msg Inbox\": \"Agent Msg Inbox\"," +
    "        \"Cancel\": \"Cancel\"," +
    "        \"Close\": \"Close\"," +
    "        \"Confirm change\": \"Confirm change\"," +
    "        \"Copied.\": \"Copied.\"," +
    "        \"Copy text\": \"Copy text\"," +
    "        \"Deliver\": \"Deliver\"," +
    "        \"Delivered\": \"Delivered\"," +
    "        \"Delivering…\": \"Delivering…\"," +
    "        \"Display name\": \"Display name\"," +
    "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"Each space sees only sessions shared in it. Change the front desk in Team.\"," +
    "        \"Fold recent\": \"Fold recent\"," +
    "        \"Front desk\": \"Front desk\"," +
    "        \"Ignored · not sent\": \"Ignored · not sent\"," +
    "        \"Inbox\": \"Inbox\"," +
    "        \"Local only\": \"Local only\"," +
    "        \"Machine\": \"Machine\"," +
    "        \"Message delivery and Auto are unavailable in this host.\": \"Message delivery and Auto are unavailable in this host.\"," +
    "        \"Messages wait for Deliver unless Auto is enabled.\": \"Messages wait for Deliver unless Auto is enabled.\"," +
    "        \"Name\": \"Name\"," +
    "        \"No one\": \"No one\"," +
    "        \"No problems so far.\": \"No problems so far.\"," +
    "        \"Not on a relay: only local sessions can message each other.\": \"Not on a relay: only local sessions can message each other.\"," +
    "        \"Nothing shared yet\": \"Nothing shared yet\"," +
    "        \"Older\": \"Older\"," +
    "        \"One line shown next to the session. Empty clears it.\": \"One line shown next to the session. Empty clears it.\"," +
    "        \"Other machine\": \"Other machine\"," +
    "        \"Other machines\": \"Other machines\"," +
    "        \"Problems\": \"Problems\"," +
    "        \"Reading the team…\": \"Reading the team…\"," +
    "        \"Recent\": \"Recent\"," +
    "        \"Refresh\": \"Refresh\"," +
    "        \"Replies only\": \"Replies only\"," +
    "        \"Result unknown · not sent again\": \"Result unknown · not sent again\"," +
    "        \"Save\": \"Save\"," +
    "        \"Saved.\": \"Saved.\"," +
    "        \"Settings\": \"Settings\"," +
    "        \"Shared\": \"Shared\"," +
    "        \"Shared here\": \"Shared here\"," +
    "        \"Show all\": \"Show all\"," +
    "        \"Show less\": \"Show less\"," +
    "        \"Show message\": \"Show message\"," +
    "        \"Space\": \"Space\"," +
    "        \"Team\": \"Team\"," +
    "        \"Team view truncated\": \"Team view truncated\"," +
    "        \"This machine\": \"This machine\"," +
    "        \"This session\": \"This session\"," +
    "        \"Unknown sender\": \"Unknown sender\"," +
    "        \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\": \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\"," +
    "        \"Use machine default\": \"Use machine default\"," +
    "        \"Use this session\": \"Use this session\"," +
    "        \"Waiting\": \"Waiting\"," +
    "        \"What it works on\": \"What it works on\"," +
    "        \"Who can reach it\": \"Who can reach it\"," +
    "        \"admin\": \"admin\"," +
    "        \"delivery.auto\": \"Auto\"," +
    "        \"delivery.manual\": \"Manual\"," +
    "        \"delivery.mode\": \"Delivery mode\"," +
    "        \"delivery.unavailable\": \"Delivery unavailable\"," +
    "        \"master\": \"master\"," +
    "        \"member\": \"member\"," +
    "        \"no one\": \"no one\"," +
    "        \"none\": \"none\"" +
    "      }" +
    "    }," +
    "    \"label\": \"English\"" +
    "  }," +
    "  \"zh-CN\": {" +
    "    \"catalogs\": {" +
    "      \"common\": {" +
    "        \"2–32 lowercase letters, digits or dashes.\": \"2 至 32 个小写字母、数字或连字符。\"," +
    "        \"About\": \"关于\"," +
    "        \"Agent Msg Inbox\": \"鸿雁\"," +
    "        \"Cancel\": \"取消\"," +
    "        \"Close\": \"关闭\"," +
    "        \"Confirm change\": \"确认更换\"," +
    "        \"Copied.\": \"已复制。\"," +
    "        \"Copy text\": \"复制正文\"," +
    "        \"Deliver\": \"投递\"," +
    "        \"Delivered\": \"已投递\"," +
    "        \"Delivering…\": \"正在投递…\"," +
    "        \"Display name\": \"显示名称\"," +
    "        \"Each space sees only sessions shared in it. Change the front desk in Team.\": \"每个空间只能看到在其中共享的会话。可在团队页更改前台。\"," +
    "        \"Fold recent\": \"收起最近记录\"," +
    "        \"Front desk\": \"前台\"," +
    "        \"Ignored · not sent\": \"已忽略，未投递\"," +
    "        \"Inbox\": \"收件箱\"," +
    "        \"Local only\": \"仅本机\"," +
    "        \"Machine\": \"设备\"," +
    "        \"Message delivery and Auto are unavailable in this host.\": \"此宿主不支持手动或自动投递。\"," +
    "        \"Messages wait for Deliver unless Auto is enabled.\": \"未开启自动投递时，消息会等待手动投递。\"," +
    "        \"Name\": \"名称\"," +
    "        \"No one\": \"无人\"," +
    "        \"No problems so far.\": \"暂无问题记录。\"," +
    "        \"Not on a relay: only local sessions can message each other.\": \"尚未连接中继，仅本机会话可通信。\"," +
    "        \"Nothing shared yet\": \"暂无共享会话\"," +
    "        \"Older\": \"更早记录\"," +
    "        \"One line shown next to the session. Empty clears it.\": \"显示在会话旁的一行简介。留空可清除。\"," +
    "        \"Other machine\": \"其他设备\"," +
    "        \"Other machines\": \"其他设备\"," +
    "        \"Problems\": \"问题记录\"," +
    "        \"Reading the team…\": \"正在读取团队…\"," +
    "        \"Recent\": \"最近记录\"," +
    "        \"Refresh\": \"刷新\"," +
    "        \"Replies only\": \"仅回复\"," +
    "        \"Result unknown · not sent again\": \"结果未知，不会重发\"," +
    "        \"Save\": \"保存\"," +
    "        \"Saved.\": \"已保存。\"," +
    "        \"Settings\": \"设置\"," +
    "        \"Shared\": \"已共享\"," +
    "        \"Shared here\": \"在此空间共享\"," +
    "        \"Show all\": \"展开全文\"," +
    "        \"Show less\": \"收起\"," +
    "        \"Show message\": \"展开消息\"," +
    "        \"Space\": \"空间\"," +
    "        \"Team\": \"团队\"," +
    "        \"Team view truncated\": \"团队信息已截断\"," +
    "        \"This machine\": \"本机\"," +
    "        \"This session\": \"当前会话\"," +
    "        \"Unknown sender\": \"未知发件人\"," +
    "        \"Up to 64 UTF-8 bytes. Leave it empty to show only the machine name.\": \"最多 64 个 UTF-8 字节；留空仅显示设备名。\"," +
    "        \"Use machine default\": \"使用本机默认前台\"," +
    "        \"Use this session\": \"使用当前会话\"," +
    "        \"Waiting\": \"待处理\"," +
    "        \"What it works on\": \"正在做什么\"," +
    "        \"Who can reach it\": \"谁可以联系此会话\"," +
    "        \"admin\": \"管理员\"," +
    "        \"delivery.auto\": \"自动\"," +
    "        \"delivery.manual\": \"手动\"," +
    "        \"delivery.mode\": \"投递模式\"," +
    "        \"delivery.unavailable\": \"暂不支持投递\"," +
    "        \"master\": \"所有者\"," +
    "        \"member\": \"成员\"," +
    "        \"no one\": \"无人\"," +
    "        \"none\": \"无\"" +
    "      }" +
    "    }," +
    "    \"label\": \"简体中文\"" +
    "  }" +
    "}"
  )
  const owns = (object: object, key: string) =>
    Object.prototype.hasOwnProperty.call(object, key)
  const locales = () => Object.keys(data).map(id => ({ id, label: data[id].label }))
  const ids = Object.keys(data)
  const canonical = (tag: string) => {
    // baseName removes Unicode extensions without stripping script or region.
    try { return new Intl.Locale(tag).baseName.toLowerCase() }
    catch (_) { return '' }
  }
  const fullTag = (tag: string) => {
    try { return new Intl.Locale(tag).toString().toLowerCase() }
    catch (_) { return '' }
  }
  const tags = new Map(ids.map(id => [fullTag(id), id]as [string, string]))
  const resolve = (requested: unknown) => {
    if (typeof requested !== 'string') return 'en'
    const raw = requested.trim().replace(/_/g, '-').toLowerCase()
    const literal = ids.find(id => id.toLowerCase() === raw)
    if (literal) return literal
    const exact = tags.get(fullTag(raw))
    if (exact !== undefined) return exact
    const tag = canonical(raw)
    if (!tag) return 'en'
    const parts = tag.split('-')
    for (let count = parts.length; count > 0; count--) {
      const match = tags.get(parts.slice(0, count).join('-'))
      if (match !== undefined) return match
    }
    // When the sole supported translation of a language is regional (e.g.
    // zh-CN), allow the language-only preference to find it too. Never choose
    // arbitrarily between multiple supported regional translations.
    const family = ids.filter(id => canonical(id).split('-')[0] === parts[0])
    return family.length === 1 ? family[0] : 'en'
  }
  const read = (locale: string, namespace: string) => {
    if (!owns(data, locale)) return undefined
    const catalogs = data[locale].catalogs
    return owns(catalogs, namespace) ? catalogs[namespace] : undefined
  }
  const t = (locale: unknown, key: string,
    params: Record<string, string | number> | undefined = undefined, namespace = 'common') => {
    const id = resolve(locale)
    const candidates = [read(id, namespace), read(id, 'common'), read('en', namespace), read('en', 'common')]
    const dictionary = candidates.find(entries => entries !== undefined && owns(entries, key))
    const value = dictionary === undefined ? key : dictionary[key]
    if (params == null) return value
    return value.replace(/(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\}(?!\})/g, (match, name) => owns(params, name) ? String(params[name]) : match)
  }
  const catalog = (namespace = 'common') => Object.fromEntries(ids.map(id => [id, {
    ...read('en', 'common'), ...read('en', namespace), ...read(id, 'common'), ...read(id, namespace),
  }]))
  return { locales, resolve, t, catalog }
})()
// END GENERATED: inbox-i18n
const commonText = (key: string) => InboxI18n.t('en',key)
// BEGIN GENERATED: inbox-model
// Source: ui/templates/inbox-model.js — regenerate with python3 ui/build.py.
// Pure view policy shared by Web and Claude. Type annotations marked `@ts` are
// emitted only into the TypeScript target by build.py.
const InboxView = (() => {
  type Source = { device?: string; sender?: string; displayName?: string; space?: string; to?: string }
  type Message = { status?: string; seq?: number; sender?: string; displaySender?: string; origin?: Source | null }
  type Snapshot<T> = { messages?: readonly T[]; unaddressed?: readonly T[] }
  const defaultRecent = 3
  const maxRecent = 30
  const isFinished = (message: Message) =>
    message.status === 'submitted' || message.status === 'unknown' || message.status === 'dismissed'
  const clean = (value: unknown) => typeof value === 'string' ? value.trim() : ''
  const source = (message: Message) => {
    const origin = message.origin
    const device = origin?.device
    return device && device.trim() && device !== 'relay' ? origin : null
  }
  const compact = (value: string, limit: number) => {
    const points = Array.from(value)
    return points.length > limit ? points.slice(0, limit - 1).join('') + '…' : value
  }
  const senderLabel = (message: Message, fallback = 'Unknown sender') => {
    const { origin } = message
    const preferred = [message.displaySender, origin?.displayName, origin?.sender].map(clean).find(Boolean)
    if (preferred) return preferred
    const raw = clean(message.sender), device = clean(source(message)?.device), space = clean(origin?.space)
    // Keep local names intact, including addresses like alice@example.test. Only
    // shorten a legacy qualified address when its structured origin matches.
    if (device) {
      for (const suffix of space ? [`@${device}.${space}`, `@${device}`] : [`@${device}`]) {
        const index = raw.lastIndexOf(suffix)
        if (index <= 0) continue
        const tail = raw.slice(index + suffix.length)
        if (!tail || (tail.startsWith(' (') && tail.endsWith(')'))) return compact(raw.slice(0, index), 36)
      }
    }
    return raw ? compact(raw, 36) : fallback
  }
  const sourceLabel = (origin: Source | null | undefined, translate: (key: string) => string = key => key) => {
    const space = clean(origin?.space)
    return origin ? translate('Other machine') + (space ? ' · ' + compact(space, 16) : '') : ''
  }
  const groups = <T extends Message>(snapshot: Snapshot<T> | null | undefined) => {
    const all = [...(snapshot?.messages || []), ...(snapshot?.unaddressed || [])]
    const ascending = (a: T, b: T) => (a.seq ?? 0) - (b.seq ?? 0)
    return {
      waiting: all.filter(message => !isFinished(message)).sort(ascending),
      recent: all.filter(isFinished).sort((a, b) => ascending(b, a)),
    }
  }
  const visibleRecent = <T,>(recent: readonly T[], showOlder = false) =>
    recent.slice(0, showOlder ? maxRecent : defaultRecent)
  const normalizeDisplayName = (value: string) => value.trim().replace(/\s+/gu, ' ')
  const displayNameBytes = 64
  const validDisplayNameLength = (value: string) =>
    new TextEncoder().encode(normalizeDisplayName(value)).length <= displayNameBytes

  return { defaultRecent, maxRecent, isFinished, source, sourceLabel, senderLabel, groups, visibleRecent,
    displayNameBytes, normalizeDisplayName, validDisplayNameLength }
})()
// END GENERATED: inbox-model

// Agent Msg Inbox for Claude Code. Messages from other agents land in a shared local store (the same one
// Codex sessions use, see bin/inbox_bridge.py). Here they only update a band above the prompt and a pane:
// nothing enters the conversation until the person presses Deliver, or turns on Auto for this session.
//
// The pane has three tabs. Inbox: what waits for this session, and what finished lately. Team: the sessions on
// this machine and the other machines on the relay (with the master's and admins' tools). Settings: names, and a
// log of problems, so errors have one place instead of a stray line.

const PANE = 'agent-inbox'
const PANE_TITLE = 'Agent Msg Inbox'
const POLL_MS = 3000
// Every POLL_MS the mod looks at the inbox file itself, which starts no process. The bridge (a Python process; three
// processes on Windows) runs when something changed, or this long after its last run: often enough for the heartbeat it
// writes every 60 s (HEARTBEAT_WRITE_INTERVAL in inbox_store.py).
const FULL_MS = 20000
const ASK_FRESH_MS = 60000 // as ASK_FRESH in watchdog.py
const TEAM_MS = 30000
const NOTICE_MS = 8000
const MANUAL_WAIT_S = 5 * 60
const PYTHON_PROBE = 'import sys; print("agent-msg-python-ready:" + sys.platform if sys.version_info >= (3, 8) else "unsupported")'
const nodeProcess = (globalThis as typeof globalThis & {process?: {platform?: string; env?: Record<string, string | undefined>}}).process
type Platform = 'macos' | 'windows' | 'linux' | 'unknown'
function platformName(raw?: string): Platform {
  return raw === 'win32' ? 'windows' : raw === 'darwin' ? 'macos' : raw === 'linux' ? 'linux' : 'unknown'
}
let hostPlatform = platformName(nodeProcess?.platform)
type PythonCandidate = { argv: string[]; label: string }
type PythonChoice = { argv: string[]; failed: string[] }
let pythonProbe: Promise<PythonChoice> | undefined

// Report categories, not executable paths, stderr, stdout, environment, or arguments.
function processFailure(error: unknown): string {
  const details = error && typeof error === 'object' ? error as { code?: unknown; name?: unknown; message?: unknown } : null
  const code = details?.code
  const name = details?.name
  const message = typeof details?.message === 'string' ? details.message.slice(0, 512) : typeof error === 'string' ? error.slice(0, 512) : ''
  if (code === 'ENOENT' || /\bENOENT\b/.test(message)) return 'not found'
  if (code === 'EACCES' || code === 'EPERM' || /\b(?:EACCES|EPERM)\b/.test(message)) return 'launch denied'
  if (code === 'ETIMEDOUT' || name === 'TimeoutError' || /timed out/i.test(message)) return 'timed out'
  return 'launch failed'
}

function processExit(exit: number): string {
  return Number.isSafeInteger(exit) && Math.abs(exit) <= 0xffffffff ? `exit ${exit}` : 'unknown exit'
}

function fileManager(): string {
  return hostPlatform === 'macos' ? 'Finder' : hostPlatform === 'windows' ? 'Explorer' : 'the file manager'
}

async function windowsPython($: EngineInterface): Promise<PythonCandidate[]> {
  const candidates: PythonCandidate[] = [{ argv: ['py', '-3'], label: 'Windows PATH launcher' }]
  const seen = new Set<string>()
  let systemRoot: string | undefined, windir: string | undefined
  // Claude's mod checker requires literal environment variable names.
  try { systemRoot = (await $.env.get('SystemRoot')) ?? undefined } catch { /* Host may not expose it. */ }
  try { windir = (await $.env.get('WINDIR')) ?? undefined } catch { /* Host may not expose it. */ }
  for (const value of [systemRoot, nodeProcess?.env?.SystemRoot, windir, nodeProcess?.env?.WINDIR]) {
    const root = value?.replace(/\//g, '\\').replace(/\\+$/, '')
    if (!root || !/^[a-z]:\\/i.test(root) || /[\u0000-\u001f<>:"|?*]/.test(root.slice(2)) || root.split('\\').some(part => part === '.' || part === '..')) continue
    const full = `${root}\\py.exe`
    if (!seen.has(full.toLowerCase())) {
      seen.add(full.toLowerCase())
      candidates.push({ argv: [full, '-3'], label: `Windows system launcher ${seen.size}` })
    }
  }
  candidates.push({ argv: ['python'], label: 'Windows PATH python' })
  return candidates
}

function resolvePython($: EngineInterface): Promise<PythonChoice> {
  if (!pythonProbe) {
    const override = nodeProcess?.env?.AGENT_INBOX_PYTHON
    const unix = [{ argv: ['/usr/bin/python3'], label: 'system python3' }, { argv: ['python3'], label: 'PATH python3' }]
    // Some mod hosts have neither Node globals nor the new session.info RPC.
    // Only this read-only interpreter probe may fall back to another executable.
    const known = platformName(nodeProcess?.platform)
    pythonProbe = (async () => {
      const windows = !override && (known === 'windows' || known === 'unknown') ? await windowsPython($) : []
      const candidates = override ? [{ argv: [override], label: 'configured Python' }] : known === 'windows' ? windows : [...unix, ...windows]
      const failed: string[] = []
      for (const { argv, label } of candidates) {
        try {
          const result = await $.process.run([...argv, '-c', PYTHON_PROBE], { timeoutMs: 2500 })
          const output = result.stdout.trim()
          const match = /^agent-msg-python-ready:(win32|darwin|linux)$/.exec(output)
          if (result.exitCode === 0 && match) {
            hostPlatform = platformName(match[1])
            return { argv, failed }
          }
          const detail = output === 'unsupported' ? 'unsupported Python' : !output ? 'no output' : 'unexpected output'
          failed.push(`${label}: ${processExit(result.exitCode)}, ${detail}`)
        } catch (error) {
          failed.push(`${label}: ${processFailure(error)}`)
        }
      }
      return { argv: [], failed }
    })().then(choice => { if (!choice.argv.length) pythonProbe = undefined; return choice }, error => {
      pythonProbe = undefined
      throw error
    })
  }
  return pythonProbe
}
function hasOverdueManualMessage(snap: Snapshot, nowMs: number): boolean {
  return snap.auto.state !== 'active' && snap.messages.some(m => m.status === 'pending' &&
    Number.isFinite(m.receivedAt) && m.receivedAt > 0 && nowMs / 1000 - m.receivedAt >= MANUAL_WAIT_S)
}

function autoOffReason(snap: Snapshot): string | null {
  const reason = snap.auto.pausedReason
  return snap.auto.state !== 'active' && typeof reason === 'string' && reason.trim()
    ? reason.replace(/[\u0000-\u001f\u007f-\u009f]/g, ' ').trim().slice(0, 240) || null
    : null
}

const VERSION = '0.10.4' // Kept in sync with the plugin manifest by test_inbox_bridge.py.

const snapAtom = atom({ plugin: 'agent-inbox', key: 'snap' } as const, null)
const expandedAtom = atom({ plugin: 'agent-inbox', key: 'expanded' } as const, [])
const confirmAutoAtom = atom({ plugin: 'agent-inbox', key: 'confirmAuto' } as const, false)
const showOlderAtom = atom({ plugin: 'agent-inbox', key: 'showOlder' } as const, false)
const noticeAtom = atom({ plugin: 'agent-inbox', key: 'notice' } as const, null)
const previewAtom = atom({ plugin: 'agent-inbox', key: 'preview' } as const, null)
const tabAtom = atom({ plugin: 'agent-inbox', key: 'tab' } as const, 'inbox')
const teamAtom = atom({ plugin: 'agent-inbox', key: 'team' } as const, null)
const problemsAtom = atom({ plugin: 'agent-inbox', key: 'problems' } as const, [])
const problemsSeenAtom = atom({ plugin: 'agent-inbox', key: 'problemsSeenAt' } as const, 0)
const connAtom = atom({ plugin: 'agent-inbox', key: 'conn' } as const, null)
const confirmKickAtom = atom({ plugin: 'agent-inbox', key: 'confirmKick' } as const, null)
const modeHelpAtom = atom({ plugin: 'agent-inbox', key: 'modeHelp' } as const, false)
const confirmDeskAtom = atom({ plugin: 'agent-inbox', key: 'confirmDesk' } as const, null)
const inviteAtom = atom({ plugin: 'agent-inbox', key: 'invite' } as const, null)
const spaceAtom = atom({ plugin: 'agent-inbox', key: 'space' } as const, null)
const PREVIEW_LINES = 80
const ACTIVE_S = 600 // a local session seen in the last 10 minutes counts as active
const ONLINE_S = 300 // a machine seen by the relay in the last 5 minutes is online

type BridgeReply = { ok: boolean; refused?: string; error?: string; unconfirmed?: boolean; [k: string]: unknown }

type Look = { inbox: string; asks: string }

// Module variables start over on every reload; the atoms above survive it.
const live = {
  sessionId: '',
  polling: false,
  teamBusy: false,
  teamRevision: 0,
  chain: Promise.resolve() as Promise<void>,
  inFlight: new Set<string>(),
  autoRevision: 0,
  autoFenced: false,
  autoChanging: false,
  // Active turns tracked from turn.start / turn.complete / turn.abort (works on Claude Code 2.1.317+ without
  // requiring session.state). Auto hands a message over only while idle: one handed over mid-turn waits in the
  // desktop app as a queued prompt, which a click sends into a side chat, and a turn over an hour expires its lease.
  activeTurns: new Set<string>(),
  anonymousTurns: 0,
  lastAutoSubmit: -Infinity,
  lastPromptSubmit: -Infinity,
  // The Claude desktop app lets a plugin message another of its sessions. Where the call cannot be made, not offered again
  // until this time.
  cannotWakeUntil: -Infinity,
  // How many more looks may try to open the pane by itself (see introduce).
  introduceTries: 0,
  // Where the inbox file and the wake requests are (the bridge says), and how they looked just before its last good run.
  watch: null as { inbox: string; wake: string } | null,
  seen: null as (Look & { at: number }) | null,
  // The last invite message, kept out of $.state: it holds a code that works once.
  invite: null as string | null,
  inviting: false,
}

function bridge($: EngineInterface, ...args: string[]): Promise<BridgeReply> {
  return runBridge($, args)
}

async function runBridge($: EngineInterface, args: string[]): Promise<BridgeReply> {
  let choice: PythonChoice
  try {
    choice = await resolvePython($)
  } catch {
    return { ok: false, unconfirmed: true, error: 'Could not check the Python interpreter for Agent Msg Inbox.' }
  }
  const probes = choice.failed.length ? ` Interpreter checks: ${choice.failed.join('; ')}.` : ''
  if (!choice.argv.length) {
    return { ok: false, error: `Python 3.8+ is unavailable to Claude Code; install it on PATH or set AGENT_INBOX_PYTHON in a Node-based host.${probes}` }
  }
  const failed = (detail: string): BridgeReply => ({ ok: false, unconfirmed: true, error: `${detail}${probes}` })
  try {
    // Once a bridge action starts, never replay it using another interpreter.
    const ran = await $.process.run([...choice.argv, `${$.plugin.root}/bin/inbox_bridge.py`, ...args], { timeoutMs: 20000 })
    const line = ran.stdout.trim().split('\n').at(-1) ?? ''
    if (!line) return failed(`the bridge printed nothing (${processExit(ran.exitCode)}).`)
    try {
      const reply = JSON.parse(line) as BridgeReply
      if (ran.exitCode === 0 && reply && typeof reply.ok === 'boolean') return reply
    } catch { /* Never include a parser error that could quote bridge output. */ }
    return failed(`no confirmed bridge response (${processExit(ran.exitCode)}; invalid response).`)
  } catch (error) {
    return failed(`no confirmed bridge response (${processFailure(error)}).`)
  }
}

function why(reply: BridgeReply): string {
  return reply.refused ?? reply.error ?? 'unknown error'
}

// --- notices and the problems log --------------------------------------------------------------------
async function logProblem($: EngineInterface, kind: Problem['kind'], title: string, detail: string): Promise<void> {
  const at = await $.clock.now()
  await update($, problemsAtom, list => {
    const same = list.findIndex(p => p.kind === kind && p.title === title && p.detail === detail)
    if (same >= 0) {
      const bumped = { ...list[same]!, at, count: list[same]!.count + 1 }
      return [bumped, ...list.filter((_, i) => i !== same)]
    }
    return [{ id: `p${at}-${list.length}`, at, kind, title, detail, count: 1 }, ...list].slice(0, 20)
  })
}

async function ok($: EngineInterface, text: string): Promise<void> {
  const at = await $.clock.now()
  await update($, noticeAtom, () => ({ text, tone: 'ok' as const, at }))
}

async function fail($: EngineInterface, kind: Problem['kind'], title: string, detail: string): Promise<void> {
  const at = await $.clock.now()
  await update($, noticeAtom, () => ({ text: `${title}: ${detail}`, tone: 'bad' as const, at }))
  await logProblem($, kind, title, detail)
}

function openPane($: EngineInterface) {
  return $.ui.open({ id: PANE, title: PANE_TITLE })
}

// Someone who has just installed this does not know where the inbox is, or that there is one: the first session after the
// install opens the pane by itself, once per person. At a session's start no window may be attached yet, so it is tried
// on a few looks; where it cannot be shown (a narrow terminal), the next session tries again.
const INTRODUCED = 'opened-once'
async function introduce($: EngineInterface): Promise<void> {
  if (live.introduceTries <= 0 || (await read($, snapAtom)) === null) return
  live.introduceTries -= 1
  try {
    if (!(await $.store.get(INTRODUCED))) {
      if (!(await openPane($)).isPlaced) return
      await $.store.set(INTRODUCED, true)
    }
    live.introduceTries = 0
  } catch {
    live.introduceTries = 0  // only a convenience: never a reason to report a problem
  }
}

async function goTab($: EngineInterface, tab: Tab): Promise<void> {
  await update($, tabAtom, () => tab)
  if (tab === 'settings') {
    const now = await $.clock.now()
    await update($, problemsSeenAtom, () => now)
  }
  if (tab !== 'inbox') void refreshTeam($)
}

// --- files ---------------------------------------------------------------------------------------------
// Click a file name: show its text under the message (click again to close). The store checks that the
// copy is the one sent (SHA-256) and lives in the inbox before returning anything.
async function previewFile($: EngineInterface, m: InboxMessage, index: number): Promise<void> {
  const key = `${m.id}:${index}`
  const current = await read($, previewAtom)
  if (current?.key === key) {
    await update($, previewAtom, () => null)
    return
  }
  const name = m.attachments?.[index]?.name ?? 'file'
  const reply = await bridge($, 'attachment', live.sessionId, m.id, String(index))
  const file = reply.file as { path: string; text: string; truncated: boolean } | undefined
  const shown: FilePreview = reply.ok && file
    ? { key, name, path: file.path, text: file.text, truncated: file.truncated }
    : { key, name, error: why(reply) }
  await update($, previewAtom, () => shown)
}

// Reveal the checked attachment without running it. Explorer reports exit 1 even after opening.
async function revealFile($: EngineInterface, path: string): Promise<void> {
  const platform = hostPlatform
  try {
    if (!path || /[\0\r\n]/.test(path)) throw new Error('No checked attachment path is available')
    const windowsPath = path.replace(/\//g, '\\')
    if (platform === 'windows' && !/^(?:[A-Za-z]:\\|\\\\)/.test(windowsPath)) throw new Error('Expected an absolute attachment path')
    if (platform !== 'windows' && !path.startsWith('/')) throw new Error('Expected an absolute attachment path')
    const argv = platform === 'windows' ? ['explorer.exe', `/select,${windowsPath}`]
      : platform === 'macos' ? ['/usr/bin/open', '-R', path]
      : platform === 'linux' ? ['xdg-open', path.slice(0, path.lastIndexOf('/')) || '/'] : null
    if (!argv) throw new Error('File-manager integration is unavailable on this platform')
    const ran = await $.process.run(argv, { timeoutMs: 10000 })
    if (ran.exitCode === 0 || (platform === 'windows' && ran.exitCode === 1)) return
    throw new Error('The file manager did not confirm opening the attachment')
  } catch (error) {
    await fail($, 'session', `Could not show the file in ${fileManager()}`, String(error).slice(0, 200))
  }
}

async function openRelayPage($: EngineInterface, url: string): Promise<boolean> {
  const platform = hostPlatform
  // URL syntax and configured relay origin were both checked in the bridge.
  // Never pass the login link through a shell, or include it in error diagnostics.
  const argv = platform === 'windows' ? ['rundll32.exe', 'url.dll,FileProtocolHandler', url]
    : platform === 'macos' ? ['/usr/bin/open', url]
    : platform === 'linux' ? ['xdg-open', url] : null
  if (!argv) return false
  try { return (await $.process.run(argv, { timeoutMs: 10000 })).exitCode === 0 }
  catch { return false }
}

// --- delivery ------------------------------------------------------------------------------------------
// Ignore: the person handled it some other way (or does not want it sent). The store refuses if a
// delivery already started. Undo puts it back as waiting, for a click only (Auto never takes it).
async function setIgnored($: EngineInterface, m: InboxMessage, ignored: boolean): Promise<void> {
  const reply = await bridge($, ignored ? 'dismiss' : 'restore', live.sessionId, m.id)
  if (!reply.ok) await fail($, 'delivery', ignored ? `Not ignored (from ${senderLabel(m)})` : `Not restored (from ${senderLabel(m)})`, why(reply))
  await poll($)
}

// One delivery at a time, in the order asked. reserve (pending -> submitting, exactly once) happens before
// the prompt is submitted; afterwards the message is submitted, or unknown if the submit failed or was dropped.
// Nothing ever goes back to pending, so a message is never submitted twice.
function deliver($: EngineInterface, m: InboxMessage, mode: 'manual' | 'auto', epoch?: number): Promise<void> {
  if (live.inFlight.has(m.id)) return live.chain
  live.inFlight.add(m.id)
  const sessionId = live.sessionId
  const revision = live.autoRevision
  const current = () => live.sessionId === sessionId && (mode === 'manual' || (!live.autoFenced && live.autoRevision === revision))
  live.chain = live.chain.then(() => deliverOne($, m, mode, epoch, sessionId, current))
  return live.chain
}

async function deliverOne($: EngineInterface, m: InboxMessage, mode: 'manual' | 'auto', epoch: number | undefined, sessionId: string, current: () => boolean): Promise<void> {
  try {
    if (!current()) return
    if (mode === 'auto' && !isSessionIdle()) return // still pending; handed over when the session is idle
    const reserved = await bridge($, 'reserve', sessionId, m.id, mode, epoch === undefined ? '' : String(epoch))
    if (!reserved.ok) {
      await fail($, 'delivery', `Not delivered (from ${senderLabel(m)})`, why(reserved))
      return
    }
    let status: 'submitted' | 'unknown' = 'unknown'
    let detail = ''
    try {
      // The shared store builds the text (body plus attached file paths and hashes) so Codex and Claude match.
      const held = reserved.message as InboxMessage | undefined
      const text = held?.deliveryText ?? `Agent Msg Inbox message from ${m.sender} (message id ${m.id}):\n\n${m.body}`
      const checked = current() && mode === 'auto' ? await bridge($, 'check-auto-reservation', sessionId, m.id) : undefined
      if (!current()) detail = 'Delivery mode or session changed before submission.'
      else if (checked && !checked.ok) detail = why(checked)
      else {
        if (mode === 'auto') live.lastAutoSubmit = await $.clock.now()
        const entered = await $.prompt.submit({ text })
        if ('drop' in entered && entered.drop) detail = 'The session did not take it.'
        else status = 'submitted'
      }
    } catch (error) {
      detail = String(error)
    }
    // Retried: a busy Store lock (seen 2026-12-20 on a busy disk) failed the record once, and the delivered message
    // then expired as "result unknown" an hour later. finish is safe to repeat; a refusal is not retried.
    let finished = await bridge($, 'finish', sessionId, m.id, status)
    for (let attempt = 1; !finished.ok && !finished.refused && attempt < FINISH_TRIES; attempt++) {
      await new Promise<void>(resolve => { $.clock.after(FINISH_RETRY_MS * attempt, () => resolve()) })
      finished = await bridge($, 'finish', sessionId, m.id, status)
    }
    if (!finished.ok) detail += ` Could not record the result: ${why(finished)}`
    if (status === 'submitted' && !detail) await ok($, `${mode === 'auto' ? 'Auto delivered' : 'Delivered'} the message from ${senderLabel(m)}.`)
    else if (status === 'submitted') await fail($, 'delivery', `Delivered (from ${senderLabel(m)}), with a problem`, detail.trim())
    else await fail($, 'delivery', `Result unknown (from ${senderLabel(m)}); it will not be sent again`, detail.trim() || 'no reason given')
  } finally {
    live.inFlight.delete(m.id)
    await poll($)
  }
}

// Auto hands over only to an idle session, and not within AUTO_SETTLE_MS of its last hand-over (the turn that one
// started may not have been reported busy yet).
const AUTO_SETTLE_MS = 5000
const FINISH_TRIES = 4
const FINISH_RETRY_MS = 3000
function isSessionIdle(): boolean {
  return live.activeTurns.size === 0 && live.anonymousTurns === 0
}
function noteTurnStart(turnId: unknown): void {
  if (typeof turnId === 'string' && turnId) live.activeTurns.add(turnId)
  else live.anonymousTurns++
}
function noteTurnEnd(turnId: unknown): void {
  if (typeof turnId === 'string' && turnId && live.activeTurns.delete(turnId)) return
  if (live.anonymousTurns > 0) live.anonymousTurns--
  else if (typeof turnId !== 'string' || !turnId) live.activeTurns.clear()
}
function autoMayHandOver(now: number): boolean {
  return isSessionIdle() && now - Math.max(live.lastAutoSubmit, live.lastPromptSubmit) >= AUTO_SETTLE_MS
}

// --- starting a session the app stopped ----------------------------------------------------------------------------------
// The desktop app stops idle sessions, and this plugin with them. A message from another session starts one again without
// changing the page that is open. The connector asks for it through the inbox folder; one running session takes it up.
const WAKE_TEXT = '[Agent Msg Delivery] Wake-up only: messages from other agents wait for this session and follow by themselves. ' +
  'Nothing to do for this one, and no reply is needed.'

async function startSession($: EngineInterface, sessionId: string, wake: { session: string }): Promise<void> {
  let sent = false
  let detail = ''
  try {
    const r = await $.mcp.call('ccd_session_mgmt', 'send_message', { session_id: wake.session, message: WAKE_TEXT })
    sent = !r.isError
    const said = r.content.map(c => ('text' in c && typeof c.text === 'string' ? c.text : '')).join(' ')
    detail = /delivery: [a-z_ -]+/i.exec(said)?.[0] ?? said.slice(0, 160)
  } catch (error) {
    detail = String(error).slice(0, 160)
    live.cannotWakeUntil = (await $.clock.now()) + 600_000
  }
  await bridge($, 'woke', sessionId, wake.session, sent ? 'ok' : 'failed', detail)
}

// --- polling ---------------------------------------------------------------------------------------------
// How the inbox looks now, without a process. Null: cannot tell, so ask the bridge.
async function look($: EngineInterface, now: number): Promise<Look | null> {
  if (!live.watch) return null
  let inbox: string
  try {
    const s = await $.fs.stat(live.watch.inbox)
    inbox = `${s.mtimeMs}/${s.size}/${s.version ?? ''}`
  } catch {
    return null
  }
  let asks = ''
  try {
    asks = (await $.fs.list(live.watch.wake))
      .filter(f => f.name.endsWith('.ask') && now - f.mtimeMs < ASK_FRESH_MS).map(f => f.name).sort().join()
  } catch { /* no such folder until a session has to be started */ }
  return { inbox, asks }
}

// The next message Auto is to hand over, if it may do so now.
function autoDue(snap: Snapshot, now: number): InboxMessage | undefined {
  if (snap.auto.state !== 'active' || live.autoFenced || live.inFlight.size > 0 || !autoMayHandOver(now)) return undefined
  return snap.messages
    .filter(m => m.status === 'pending' && !m.noAuto && m.seq > (snap.auto.cutoff ?? Infinity))
    .sort((a, b) => a.seq - b.seq)[0]
}

async function poll($: EngineInterface): Promise<void> {
  if (live.polling || !live.sessionId) return
  live.polling = true
  const revision = live.autoRevision
  const sessionId = live.sessionId
  try {
    const asked = await $.clock.now()
    const before = await look($, asked) // before the bridge reads: a later change is seen as one
    live.seen = null
    const reply = await runBridge($, asked >= live.cannotWakeUntil ? ['snapshot', sessionId, 'can-wake'] : ['snapshot', sessionId])
    if (reply.ok && reply.wake) void startSession($, sessionId, reply.wake as { session: string })
    if (live.sessionId !== sessionId) return
    const now = await $.clock.now()
    if (!reply.ok) {
      const detail = why(reply)
      const known = await read($, connAtom)
      await update($, connAtom, c => (c ? { ...c, fails: c.fails + 1, detail } : { since: now, fails: 1, detail }))
      if (!known || known.detail !== detail) await logProblem($, 'inbox', "Couldn't read the inbox", detail)
      return
    }
    if ((await read($, connAtom)) !== null) await update($, connAtom, () => null)
    live.watch = (reply.watch as typeof live.watch | undefined) ?? null
    live.seen = before && { ...before, at: asked }
    const snap = reply.snap as Snapshot
    await update($, snapAtom, () => snap)
    const fresh = (reply.fresh as InboxMessage[] | undefined) ?? []
    if (fresh.length > 0) {
      const first = fresh[0]!
      $.ui.toast(
        fresh.length === 1
          ? `New message from ${senderLabel(first)}: ${first.preview.slice(0, 80)}`
          : `${fresh.length} new messages for ${snap.session.name}`,
        { timeoutMs: 8000 },
      )
      void openPane($)
    }
    // One at a time: it starts a turn, and the next waits until the session is idle again.
    const due = live.autoRevision === revision && live.sessionId === sessionId ? autoDue(snap, now) : undefined
    if (due) void deliver($, due, 'auto', snap.auto.epoch)
  } finally {
    live.polling = false
  }
}

// What the pane needs whether or not the inbox changed.
async function freshen($: EngineInterface, now: number): Promise<void> {
  const notice = await read($, noticeAtom)
  // A notice from an older version was a plain string; a success fades after a few seconds.
  if (notice !== null && (typeof notice !== 'object' || (notice.tone === 'ok' && now - notice.at > NOTICE_MS))) {
    await update($, noticeAtom, () => null)
  }
  const tab = await read($, tabAtom)
  const team = await read($, teamAtom)
  if (tab !== 'inbox' && (!team || now - team.fetchedAt > TEAM_MS)) void refreshTeam($)
}

// The Team tab reads the relay with this machine's token (through the bridge): on opening the tab, then every 30 s.
async function refreshTeam($: EngineInterface, changed = false): Promise<void> {
  if (changed) live.teamRevision++
  if (live.teamBusy || !live.sessionId) return
  live.teamBusy = true
  const revision = live.teamRevision
  try {
    const reply = await bridge($, 'team', live.sessionId)
    const now = await $.clock.now()
    if (revision !== live.teamRevision) return
    if (!reply.ok) {
      await logProblem($, 'relay', "Couldn't list the team", why(reply))
      return
    }
    const view = { ...(reply.team as Omit<TeamView, 'fetchedAt'>), fetchedAt: now }
    for (const space of view.spaces ?? []) {
      if (space.relayError) await logProblem($, 'relay', `Couldn't reach ${space.space}`, space.relayError)
    }
    if (!view.spaces?.length && view.relayError) await logProblem($, 'relay', "Couldn't reach the relay", view.relayError)
    await update($, teamAtom, () => view)
  } finally {
    live.teamBusy = false
    if (revision !== live.teamRevision) void refreshTeam($)
  }
}

const mutationDetail = (r: BridgeReply) => r.unconfirmed
  ? `The change may already have taken effect. Check the current state before retrying. ${why(r)}`
  : why(r)
const syncNote = (r: BridgeReply) => r.published === false ? ' Saved locally; relay sync is pending.' : ''

async function relayAction($: EngineInterface, title: string, args: string[], done: string): Promise<BridgeReply> {
  const r = await runBridge($, args)
  if (r.ok) await ok($, done)
  else await fail($, 'relay', r.unconfirmed ? 'Relay change not confirmed' : title, mutationDetail(r))
  await refreshTeam($, true)
  return r
}

// Who other machines can reach, the front desk and summaries live in the shared store; the bridge tells the relay at once.
async function profileAction($: EngineInterface, title: string, args: string[], done: string): Promise<boolean> {
  const r = await runBridge($, args)
  if (r.ok) await ok($, done + syncNote(r))
  else await fail($, 'session', r.unconfirmed ? 'Change not confirmed' : title, mutationDetail(r))
  await poll($)
  await refreshTeam($, true)
  return r.ok
}

async function tick($: EngineInterface): Promise<void> {
  if (!live.sessionId) return
  const now = await $.clock.now()
  await freshen($, now)
  if (live.polling) return
  const seen = live.seen
  const is = seen && now - seen.at < FULL_MS ? await look($, now) : null
  if (!seen || !is || is.inbox !== seen.inbox) return poll($)
  // Each request to start a session is looked into once: where this session cannot take it up, another one does.
  if (is.asks && is.asks !== seen.asks && now >= live.cannotWakeUntil) return poll($)
  seen.asks = is.asks
  const snap = await read($, snapAtom)
  if (!snap || autoDue(snap, now)) return poll($)
}

// --- small formatting helpers ------------------------------------------------------------------------------
const HOSTS: Record<string, string> = { claude: 'Claude Code', codex: 'Codex', cursor: 'Cursor', antigravity: 'Antigravity', dsh: 'dsh' }
const hostName = (h: string) => HOSTS[h] ?? (h || 'unknown app')
const RANK: Record<Role, number> = { member: 1, admin: 2, master: 3 }
const clock = (t: number) => new Date(t * 1000).toTimeString().slice(0, 5)
function ago(seconds: number): string {
  if (seconds < 90) return 'just now'
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`
  return `${Math.round(seconds / 86400)} d ago`
}
const short = (text: string, n = 60) => (text.length > n ? `${text.slice(0, n - 1)}…` : text)
const size = (n: number) => (n < 1024 ? `${n} B` : `${Math.round(n / 1024)} KB`)
const PROBLEM_KIND: Record<Problem['kind'], string> = { inbox: 'Inbox', delivery: 'Delivery', relay: 'Relay', session: 'Session' }
const VIS: Record<Visibility, { label: string; color: string; help: string }> = {
  front: { label: 'Front desk', color: 'claude', help: 'listed; gets messages for the machine itself' },
  shared: { label: 'Shared', color: 'success', help: 'listed for other machines, with its summary' },
  reply: { label: 'Replies only', color: 'suggestion', help: 'not listed; answers to what it sent get through' },
  local: { label: 'Local only', color: 'inactive', help: 'other machines cannot reach it' },
}
const BY_TEXT: Record<By, string> = { person: 'by you', agent: 'by its agent', cli: 'by a command', auto: 'automatically (first session)' }
const { senderLabel, source: remote, sourceLabel, isFinished, groups, visibleRecent,
  displayNameBytes, normalizeDisplayName, validDisplayNameLength } = InboxView

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    // Only sessions a person works in get an inbox: the REPL, a Code tab of the desktop app, or the VS Code / Cursor
    // extension (both run their sessions through the SDK, so isInteractive is false there). A `claude -p` run or
    // another SDK host stays out.
    const entrypoint = await $.env.get('CLAUDE_CODE_ENTRYPOINT')
    if (!e.isInteractive && entrypoint !== 'claude-desktop' && entrypoint !== 'claude-vscode') return started
    live.sessionId = await $.session.id()
    live.activeTurns.clear()
    live.anonymousTurns = 0
    live.lastAutoSubmit = -Infinity
    live.lastPromptSubmit = -Infinity
    await $.command.register({ name: 'inbox', description: 'Open the Agent Msg Inbox pane for this session' })
    // The agent keeps its own one-line summary current. Who can reach the session stays the person's call (the pane).
    await $.tool.register({
      name: 'set_summary',
      description: 'Set the one-line summary other agents see next to this session in Agent Msg Inbox (on this machine and, ' +
        'if the session is shared, on other machines of the relay): what this session works on, for example ' +
        '"Reviews pull requests for the web app". At most 140 characters. Update it when the focus of the work changes. ' +
        'It does not change who can reach the session.',
      inputSchema: { type: 'object', properties: { summary: { type: 'string', maxLength: 140 } }, required: ['summary'] },
    })
    await $.tool.register({
      name: 'inbox_status',
      description: 'This session in Agent Msg Inbox: its name and address (name@machine), who can reach it (local only, ' +
        'replies only, shared, front desk), its summary, and which session is the front desk of this machine; per ' +
        'space when this machine is in several (each space is a separate relay and team).',
    })
    await $.tool.register({
      name: 'claim_front_desk',
      description: 'Make this session the front desk of this machine: it gets messages sent to the machine itself ' +
        '(@machine), relay notices, and messages for sessions that are gone or not shared. Granted when there is no ' +
        'front desk or the current one has been away for a day; otherwise refused with who holds it. Never take it ' +
        'from another session in any other way; tell the user instead. With several spaces, `space` makes it the front ' +
        'desk of that space only (a space that uses the machine\'s front desk counts as free).',
      inputSchema: { type: 'object', properties: { space: { type: 'string', description: 'which space (relay), when this machine is in several; see inbox_status' } } },
    })
    await $.tool.register({
      name: 'release_front_desk',
      description: 'Give up the front desk (for example when this session\'s work is done), or pass it to another ' +
        'session on this machine by name.',
      inputSchema: { type: 'object', properties: { pass_to: { type: 'string', description: 'session name; leave out to just release' }, space: { type: 'string', description: 'which space (relay), when this machine is in several; see inbox_status' } } },
    })
    await $.tool.register({
      name: 'set_sharing',
      description: 'Whether other machines on the relay can reach this session: true lists it for them with its ' +
        'summary, false makes it local only. Only this session; the user is shown that the agent changed it. Share ' +
        'only when the work needs other machines to reach this session. With several spaces, name the `space`: each ' +
        'space (a separate team) only sees what is shared in it.',
      inputSchema: { type: 'object', properties: { shared: { type: 'boolean' }, space: { type: 'string', description: 'which space (relay), when this machine is in several; see inbox_status' } }, required: ['shared'] },
    })
    await $.tool.register({
      name: 'open_inbox',
      description: 'Open the Agent Msg Inbox pane of this session for the user. Use it when the user asks to see or open the ' +
        'inbox, and after setting Agent Msg Delivery up. It delivers nothing; the user decides that in the pane.',
    })
    live.introduceTries = 20
    $.clock.every(POLL_MS, () => { void tick($).then(() => introduce($)) })
    void poll($).then(() => introduce($))
    return started
  })

  // Auto waits for active turns to finish (turn.start / turn.complete / turn.abort, compatible with Claude Code 2.1.317+).
  // Idle again -> look for the next waiting message at once.
  // Subagents raise the same events with an agentId; a background one says nothing about the main conversation.
  on('turn.start', ($, e, next) => {
    if ((e as { agentId?: unknown }).agentId !== undefined) return next(e)
    noteTurnStart((e as { turnId?: unknown }).turnId)
    return next(e)
  })
  on('turn.complete', ($, e, next) => {
    if ((e as { agentId?: unknown }).agentId !== undefined) return next(e)
    noteTurnEnd((e as { turnId?: unknown }).turnId)
    if (isSessionIdle()) void poll($)
    return next(e)
  })
  on('turn.abort', ($, e, next) => {
    noteTurnEnd((e as { turnId?: unknown }).turnId)
    return next(e)
  })
  on('prompt.submit', async ($, e, next) => {
    live.lastPromptSubmit = await $.clock.now()
    return next(e)
  })

  // Answered here, ahead of the permission check: it only changes this session's summary line in the shared inbox.
  on('tool.call', { tool: 'mcp__agent-inbox__set_summary' }, async ($, e) => {
    const summary = typeof e.summary === 'string' ? e.summary : ''
    const r = await bridge($, 'summary', live.sessionId, summary)
    await poll($)
    if (!r.ok) return { deny: `${r.unconfirmed ? 'Summary change not confirmed' : 'Summary not set'}: ${mutationDetail(r)}` }
    return { result: `Summary set: ${summary.trim() || '(cleared)'}.${syncNote(r)}` }
  })

  on('tool.call', { tool: 'mcp__agent-inbox__inbox_status' }, async $ => {
    const r = await bridge($, 'status', live.sessionId)
    if (!r.ok) return { deny: `Agent Msg Inbox status unavailable: ${why(r)}` }
    const st = r.status as {
      name: string; machine: string | null; visibility: Visibility; summary: string; frontDesk: DeskView
      reach?: Record<string, Visibility>; desks?: Record<string, DeskView>; machines?: Record<string, string>; spaces?: string[]
    }
    const desk = st.frontDesk
    if ((st.spaces?.length ?? 0) > 1) {
      return {
        result: [
          `This session: ${st.name}. This machine is in ${st.spaces!.length} spaces (separate relays and teams); each sees only what is shared in it.`,
          `Summary: ${st.summary || '(none; set one with set_summary)'} (shown in the spaces where it is shared)`,
          ...st.spaces!.map(sp => {
            const v = st.reach?.[sp] ?? 'local'
            const d = st.desks?.[sp]
            const at = st.machines?.[sp] ?? 'machine'
            return `- ${sp}: as ${st.name}@${at}: ${VIS[v].label}. Front desk @${at}: ${d?.name ?? 'none'}${d?.source === 'default' ? " (the machine's)" : ''}.`
          }),
          desk.name ? `The machine's front desk (for spaces without their own): ${desk.name}${desk.name === st.name ? ' (this session)' : ''}.` : 'The machine has no default front desk.',
          'Tools that change sharing or the front desk take `space`.',
        ].join('\n'),
      }
    }
    const onlySpace = st.spaces?.[0]
    const ownDesk = onlySpace ? st.desks?.[onlySpace] ?? desk : desk
    const visibility = (onlySpace ? st.reach?.[onlySpace] : undefined) ?? st.visibility
    const holder = ownDesk.name ? `${ownDesk.name}${ownDesk.name === st.name ? ' (this session)' : ''}, ${BY_TEXT[ownDesk.by ?? 'person']}` : 'none'
    return {
      result: [
        `This session: ${st.name}${st.machine ? `@${st.machine}` : ''} (${VIS[visibility].label}: ${VIS[visibility].help}).`,
        `Summary: ${st.summary || '(none; set one with set_summary)'}`,
        onlySpace ? `Front desk of ${onlySpace}: ${holder}${ownDesk.source === 'default' ? ' (machine default)' : ''}. Desk tools take space=${onlySpace} to change this route.`
          : ownDesk.name ? `Front desk of ${st.machine ?? 'this machine'}: ${holder}.`
            : `This machine has no front desk; claim_front_desk would take it.`,
        st.machine ? `Other machines write to this machine's front desk as @${st.machine}.` : 'This machine has not joined a relay.',
      ].join('\n'),
    }
  })

  on('tool.call', { tool: 'mcp__agent-inbox__open_inbox' }, async $ => {
    await poll($)
    const { isPlaced } = await openPane($)
    return { result: isPlaced ? 'The inbox is open beside the conversation.' : 'The inbox could not be shown here (the window may be too narrow). The user can type /inbox.' }
  })

  on('tool.call', { tool: 'mcp__agent-inbox__claim_front_desk' }, async ($, e) => {
    const space = typeof e.space === 'string' ? e.space.trim() : ''
    const r = await runBridge($, ['claim-front-desk', live.sessionId, ...(space ? [space] : [])])
    await poll($)
    if (!r.ok) return { deny: `${r.unconfirmed ? 'Front desk change not confirmed' : 'Not the front desk'}: ${mutationDetail(r)}` }
    $.ui.toast(`This session is now the front desk${space ? ` of ${space}` : ''} (its agent claimed it).`, { timeoutMs: 8000 })
    return { result: `This session is the front desk${space ? ` of ${space}` : ''} now${r.previous ? '; the previous one was told' : ''}.${syncNote(r)}` }
  })

  on('tool.call', { tool: 'mcp__agent-inbox__release_front_desk' }, async ($, e) => {
    const to = typeof e.pass_to === 'string' ? e.pass_to.trim() : ''
    const space = typeof e.space === 'string' ? e.space.trim() : ''
    const r = await runBridge($, ['release-front-desk', live.sessionId, to, ...(space ? [space] : [])])
    await poll($)
    if (!r.ok) return { deny: `${r.unconfirmed ? 'Front desk release not confirmed' : 'Front desk not released'}: ${mutationDetail(r)}` }
    return { result: (r.frontDesk ? `Passed the front desk to ${String(r.frontDesk)}.` : 'Released the front desk; the next session that opens its panel takes it.') + syncNote(r) }
  })

  on('tool.call', { tool: 'mcp__agent-inbox__set_sharing' }, async ($, e) => {
    const shared = e.shared === true
    const space = typeof e.space === 'string' ? e.space.trim() : ''
    const r = await runBridge($, ['share', live.sessionId, shared ? 'on' : 'off', 'agent', ...(space ? [space] : [])])
    await poll($)
    if (!r.ok) return { deny: `${r.unconfirmed ? 'Sharing change not confirmed' : 'Sharing not changed'}: ${mutationDetail(r)}` }
    const where = space ? ` in ${space}` : ''
    if (shared) $.ui.toast(`Other machines${where} can now reach this session: its agent shared it. Settings → Local only undoes it.`, { timeoutMs: 10000 })
    return { result: (shared ? `Shared${where}: other machines${where} can reach this session.` : `Local only${where}: other machines${where} cannot reach this session.`) + syncNote(r) }
  })

  on('command.run', { command: 'inbox' }, async $ => {
    await poll($)
    await openPane($)
    return { text: 'Agent Msg Inbox opened.' }
  })

  // --- band above the prompt -------------------------------------------------------------------------
  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    const snap = await read($, snapAtom)
    if (e.props.hasSurvey || snap === null) return next(e)
    const { Box, Button, Text } = $.ui.resolve(e)
    const conn = await read($, connAtom)
    const waiting = snap.messages.filter(m => m.status === 'pending').length +
      snap.unaddressed.filter(m => m.status === 'pending').length
    const elsewhere = snap.otherSessions.reduce((n, o) => n + o.pending, 0)
    const auto = snap.auto.state === 'active'
    const down = conn !== null
    const reason = !down && autoOffReason(snap)
    const overdue = !down && hasOverdueManualMessage(snap, await $.clock.now())
    return (
      <Box flexDirection="row" gap={1} alignItems="center" flexWrap="wrap">
        <Text color={down || reason || overdue ? 'warning' : waiting > 0 ? 'claude' : 'inactive'} bold={waiting > 0}>{waiting > 0 ? '●' : '○'} Agent Msg Inbox</Text>
        <Text dimColor={waiting === 0 && !down}>
          {snap.session.name} · {waiting === 0 ? 'no messages waiting' : `${waiting} waiting`}
          {down ? '' : auto ? ` · Auto${snap.auto.only ? ` for ${snap.auto.only.join(', ')} only` : ''}` : ' · Manual'}
          {elsewhere > 0 ? ` · ${elsewhere} in other sessions` : ''}
          {down ? ' · ⚠ inbox not readable' : ''}
        </Text>
        {reason ? <Text color="warning" wrap="truncate-end">Auto is off: {reason}</Text> : null}
        {overdue ? <Text color="warning">Message waiting 5+ min in Manual</Text> : null}
        <Button key="band-open" label="Open" variant={waiting > 0 ? 'primary' : 'secondary'} onPress={() => void openPane($)} />
      </Box>
    )
  })

  // --- the pane ----------------------------------------------------------------------------------------
  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const els = $.ui.resolve(e)
    const { Box, Button, Text, Select } = els
    // The mobile app draws no text field yet: names are edited where an Input exists.
    const Input = 'Input' in els ? els.Input : null
    const snap = await read($, snapAtom)
    const conn = await read($, connAtom)
    if (snap === null) {
      return (
        <Box flexDirection="column" gap="sm">
          <Text dimColor>{conn ? "Can't read the inbox yet; retrying every 3 seconds." : 'Connecting to the inbox…'}</Text>
          {conn ? <Text size="footnote" mono dimColor>{conn.detail}</Text> : null}
        </Box>
      )
    }
    const rawNotice = await read($, noticeAtom)
    const notice = rawNotice !== null && typeof rawNotice === 'object' ? rawNotice : null
    const expanded = await read($, expandedAtom)
    const confirmAuto = await read($, confirmAutoAtom)
    const showOlder = await read($, showOlderAtom)
    const preview = await read($, previewAtom)
    const tab = await read($, tabAtom)
    const team = await read($, teamAtom)
    const problems = await read($, problemsAtom)
    const seenAt = await read($, problemsSeenAtom)
    const confirmKick = await read($, confirmKickAtom)
    const modeHelp = await read($, modeHelpAtom)
    const confirmDesk = await read($, confirmDeskAtom)
    const pickedSpace = await read($, spaceAtom)
    const auto = snap.auto
    const autoOn = auto.state === 'active'
    const autoAll = autoOn && !auto.only      // spawn.py switches it on here for the session this one started, and only for that one
    const machine = team?.device ?? null
    const down = conn !== null && conn.fails >= 2
    const manualReason = !conn && autoOffReason(snap)
    const manualOverdue = !conn && hasOverdueManualMessage(snap, await $.clock.now())
    // Always keep the actual space; only the selector is hidden when there is one.
    const spaceViews = team?.spaces ?? []
    const multi = spaceViews.length > 1 || (snap.spaces?.length ?? 0) > 1
    const inSpace = (space: string | undefined) => (multi && space ? [space] : [])
    const keyIn = (base: string, space: string | undefined) => (multi && space ? `${base}@${space}` : base)
    // The Team tab shows one space at a time: the one picked, else the space where this session is most reachable
    // (front desk, shared, replies only), else the first.
    const REACH_RANK: Record<Visibility, number> = { front: 3, shared: 2, reply: 1, local: 0 }
    const myReach = snap.session.reach ?? {}
    const ownSpace = [...spaceViews].sort((a, b) => REACH_RANK[myReach[b.space] ?? 'local'] - REACH_RANK[myReach[a.space] ?? 'local'])[0]?.space ?? null
    const sel = multi && pickedSpace && spaceViews.some(sv => sv.space === pickedSpace) ? pickedSpace : ownSpace
    const selView = sel ? spaceViews.find(sv => sv.space === sel) : undefined
    const onlySpace = !multi ? selView?.space ?? snap.spaces?.[0] : undefined
    const myVis = (onlySpace ? myReach[onlySpace] : undefined) ?? snap.session.visibility ?? null
    const headVis = selView ? myReach[selView.space] ?? (!multi ? myVis : 'local') : myVis
    const headMachine = selView?.device ?? machine

    // Translucent fills read on light and dark themes; terminals keep none (a raw color would not follow the theme).
    const painted = e.surface !== 'terminal'
    const CARD_BG = painted ? '#8080800d' : undefined
    const ROW_BG = painted ? '#80808014' : undefined

    const toggle = (id: string) => update($, expandedAtom, list => (list.includes(id) ? list.filter(x => x !== id) : [...list, id]))
    const files = (m: InboxMessage) => m.attachments ?? []
    const STATUS: Record<InboxMessage['status'], { label: string; color: string }> = {
      pending: { label: 'Waiting', color: 'claude' },
      submitting: { label: 'Delivering…', color: 'claude' },
      submitted: { label: 'Delivered', color: 'success' },
      unknown: { label: 'Result unknown · not sent again', color: 'warning' },
      dismissed: { label: 'Ignored · not sent', color: 'inactive' },
    }
    const label = (text: string) => <Text size="caption" weight="semibold" dimColor>{text.toUpperCase()}</Text>
    const section = (key: string, title: string, children: RenderChildren, right?: RenderChildren) => (
      <Box key={key} flexDirection="column" gap="xs">
        <Box flexDirection="row" justifyContent="space-between" alignItems="center" gap="sm">
          {label(title)}
          {right ?? null}
        </Box>
        {children}
      </Box>
    )

    // --- inbox: message cards -------------------------------------------------------------------------
    const sourceMark = (m: InboxMessage, prefix: string) => {
      const origin = remote(m)
      if (!origin) return null
      return <Text key={`${prefix}-source-${m.id}`} size="caption" color="suggestion" wrap="truncate-end">{sourceLabel(origin)}</Text>
    }
    const filePreview = (m: InboxMessage, prefix: string) =>
      preview && preview.key.startsWith(`${m.id}:`) ? (
        <Box key={`${prefix}-preview-${m.id}`} flexDirection="column" gap="xs" borderStyle="round" borderColor="subtle" paddingX="sm" paddingY="xs">
          {preview.error ? (
            <Text size="footnote" color="warning">{preview.name}: {preview.error}</Text>
          ) : (
            <Box flexDirection="column" gap="xs">
              <Box flexDirection="row" gap="sm" alignItems="center">
                <Text weight="semibold">{preview.name}</Text>
                <Button key={`${prefix}-reveal-${m.id}`} label={`Show in ${fileManager()}`} plain onPress={() => void revealFile($, preview.path ?? '')} />
                <Button key={`${prefix}-close-${m.id}`} label="Close" plain dimColor onPress={() => void update($, previewAtom, () => null)} />
              </Box>
              <Text mono size="footnote">{(preview.text ?? '').split('\n').slice(0, PREVIEW_LINES).join('\n')}</Text>
              {((preview.text ?? '').split('\n').length > PREVIEW_LINES || preview.truncated) && (
                <Text size="caption" dimColor>Preview cut short; Show in {fileManager()} to see the whole file.</Text>
              )}
            </Box>
          )}
        </Box>
      ) : null

    // A full card: waiting messages, and finished ones someone opened from Recent.
    const card = (m: InboxMessage, prefix: string) => {
      const open = expanded.includes(m.id)
      const finished = isFinished(m)
      const frontDeskTo = remote(m)?.to
      const st = STATUS[m.status]
      const longer = m.body.trim() !== m.preview.trim()
      const when = finished && m.attempt?.at ? `received ${clock(m.receivedAt)} · ${m.status === 'dismissed' ? 'ignored' : 'delivered'} ${clock(m.attempt.at)}` : clock(m.receivedAt)
      return (
        <Box key={`${prefix}-${m.id}`} flexDirection="column" gap="xs" borderStyle="round"
          borderColor={m.status === 'pending' ? 'claude' : 'subtle'} paddingX="md" paddingY="sm" backgroundColor={CARD_BG}>
          <Box flexDirection="row" justifyContent="space-between" alignItems="center" gap="xs" flexWrap="wrap">
            <Box flexGrow={1} flexShrink={1}>
              <Text key={`${prefix}-sender-${m.id}`} weight="semibold" wrap="truncate-end">{senderLabel(m)}</Text>
            </Box>
            <Text size="caption" dimColor tabular wrap="truncate-end">{when}</Text>
          </Box>
          {sourceMark(m, prefix)}
          {frontDeskTo?.startsWith('@') ? <Text size="caption" dimColor wrap="truncate-end">Sent to this machine ({frontDeskTo}); you are its front desk</Text> : null}
          {m.status !== 'pending' && <Text size="caption" color={st.color}>{st.label}</Text>}
          {prefix === 'un' && m.status === 'pending' && (
            <Text size="caption" color="warning">Not addressed to a session · deliver it from whichever session should get it</Text>
          )}
          {open || finished || !longer ? <Text>{m.body}</Text> : <Text dimColor>{m.preview}</Text>}
          {files(m).length > 0 && (
            <Box flexDirection="row" gap="xs" flexWrap="wrap">
              {files(m).map((a, i) => (
                <Button key={`${prefix}-file-${m.id}-${i}`} label={`📎 ${a.name} · ${size(a.size)}`} onPress={() => void previewFile($, m, i)} />
              ))}
            </Box>
          )}
          {filePreview(m, prefix)}
          <Box flexDirection="row" gap="sm" alignItems="center">
            {m.status === 'pending' && (
              <Button key={`${prefix}-deliver-${m.id}`} label="Deliver" variant="primary" onPress={() => void deliver($, m, 'manual')} />
            )}
            {m.status === 'pending' && m.to === live.sessionId && (
              <Button key={`${prefix}-ignore-${m.id}`} label="Ignore" onPress={() => void setIgnored($, m, true)} />
            )}
            {m.status === 'dismissed' && <Button key={`${prefix}-undo-${m.id}`} label="Undo" onPress={() => void setIgnored($, m, false)} />}
            {finished && (
              <Button key={`${prefix}-copy-${m.id}`} label="Copy text" plain onPress={async press => {
                const r = await $.ui.copy({ text: m.body, surface: press.surface })
                if (r.isCopied) await ok($, `Copied the message from ${senderLabel(m)}.`)
                else await fail($, 'session', 'Not copied', r.reason ?? 'the surface refused')
              }} />
            )}
            {(finished || longer) && (
              <Button key={`${prefix}-show-${m.id}`} label={finished ? 'Close' : open ? 'Show less' : 'Show all'} plain dimColor onPress={() => void toggle(m.id)} />
            )}
          </Box>
        </Box>
      )
    }

    // A compact Recent row. Only its summary button opens the full card, not the source marker.
    const line = (m: InboxMessage, prefix: string) => {
      if (expanded.includes(m.id)) return card(m, prefix)
      const st = STATUS[m.status]
      const sender = senderLabel(m)
      return (
        <Box key={`${prefix}-${m.id}`} flexDirection="column" gap="xs" paddingX="sm" paddingY="xs" backgroundColor={ROW_BG}>
          <Box flexDirection="row" gap="xs" alignItems="center" flexWrap="wrap">
            <Box flexDirection="row" flexGrow={1} flexShrink={1}>
              <Button key={`${prefix}-show-${m.id}`} label={`Open the message from ${sender}`} plain onPress={() => void toggle(m.id)}>
                <Text key={`${prefix}-sender-${m.id}`} size="footnote" weight="semibold" wrap="truncate-end">{sender}</Text>
                <Text size="caption" dimColor>{' · '}</Text>
                <Text size="caption" color={st.color} wrap="truncate-end">{st.label}</Text>
                <Text size="footnote" dimColor wrap="truncate-end">
                  {` · ${clock(m.receivedAt)} · ${short(m.preview)}${files(m).length > 0 ? ` · 📎${files(m).length}` : ''}  ›`}
                </Text>
              </Button>
            </Box>
            {m.status === 'dismissed' && <Button key={`${prefix}-undo-${m.id}`} label="Undo" plain onPress={() => void setIgnored($, m, false)} />}
          </Box>
          {sourceMark(m, prefix)}
        </Box>
      )
    }

    const setAuto = async (on_: boolean) => {
      if (live.autoChanging) return
      const sessionId = live.sessionId
      live.autoRevision++
      live.autoFenced = true
      live.autoChanging = true
      let r: BridgeReply
      try {
        r = await bridge($, on_ ? 'auto-on' : 'auto-off', sessionId)
      } finally {
        live.autoChanging = false
      }
      if (live.sessionId !== sessionId) return
      // Require a confirmed enable before admitting Auto, even if a stale snapshot
      // still reports an active epoch after an unconfirmed switch to Manual.
      if (on_ && r.ok) live.autoFenced = false
      await update($, confirmAutoAtom, () => false)
      if (r.ok) await ok($, on_ ? 'Auto is on for this session.' : 'Back to Manual.')
      else await fail($, 'session', on_ ? 'Auto not turned on' : 'Could not switch to Manual', why(r))
      await poll($)
    }

    // --- shared top: title, tabs, problems banner, last result ---------------------------------------------
    const { waiting, recent } = groups(snap)
    const unaddressed = new Set(snap.unaddressed.map(m => m.id))
    const prefixOf = (m: InboxMessage) => unaddressed.has(m.id) ? 'un' : 'mine'
    const shownRecent = visibleRecent(recent, showOlder)
    const olderCount = visibleRecent(recent, true).length - visibleRecent(recent, false).length
    const finishedIds = new Set(recent.map(m => m.id))
    const recentOpen = showOlder || expanded.some(id => finishedIds.has(id))
    const unseen = problems.filter(p => p.at > seenAt).length
    const elsewhere = snap.otherSessions.reduce((n, o) => n + o.pending, 0)

    const tabButton = (id: Tab, text: string) => (
      <Button key={`tab-${id}`} label={text} variant={tab === id ? 'primary' : 'secondary'} onPress={() => void goTab($, id)} />
    )
    const header = (
      <Box key="header" flexDirection="column" gap="sm">
        <Box flexDirection="row" justifyContent="space-between" alignItems="center" gap="sm">
          <Text size="heading" weight="semibold">Agent Msg Inbox</Text>
          <Box flexDirection="row" gap="sm" alignItems="center" flexShrink={1}>
            <Text size="footnote" mono dimColor wrap="truncate-end">{snap.session.name}{headMachine ? `@${headMachine}` : ''}{multi && selView ? <Text dimColor>.{selView.space}</Text> : ''}</Text>
            {headVis ? <Text size="caption" color={VIS[headVis].color}>{VIS[headVis].label}</Text> : null}
          </Box>
        </Box>
        <Box flexDirection="row" gap="xs">
          {tabButton('inbox', waiting.length > 0 ? `Inbox · ${waiting.length}` : 'Inbox')}
          {tabButton('team', 'Team')}
          {tabButton('settings', unseen > 0 || down ? 'Settings ⚠' : 'Settings')}
        </Box>
      </Box>
    )

    // Problems get one place: a banner while the inbox can't be read, the last failed action, and the full
    // log in Settings. A success shows as one green line that fades.
    const banner = (key: string, title: string, detail: string, buttons: RenderChildren) => (
      <Box key={key} flexDirection="column" gap="xs" borderStyle="round" borderColor="warning" paddingX="md" paddingY="sm" backgroundColor={CARD_BG}>
        <Text weight="semibold" color="warning">⚠ {title}</Text>
        <Text size="footnote" mono dimColor>{short(detail, 240)}</Text>
        <Box flexDirection="row" gap="sm">{buttons}</Box>
      </Box>
    )
    const status = (
      <Box key="status" flexDirection="column" gap="sm">
        {down && banner('conn-banner', "Can't read the inbox: nothing is delivered until it reads again",
          `${conn!.detail} (since ${clock(conn!.since / 1000)}, retrying every 3 s)`,
          tab !== 'settings' ? <Button key="conn-details" label="All problems" plain dimColor onPress={() => void goTab($, 'settings')} /> : null)}
        {manualReason && banner('auto-off-reason', 'Auto is off', manualReason,
          tab !== 'inbox' ? <Button key="auto-off-inbox" label="Open Inbox" plain onPress={() => void goTab($, 'inbox')} /> : null)}
        {manualOverdue && banner('manual-overdue', 'Message waiting 5+ min in Manual',
          'Messages for this session stay in the inbox until you deliver or ignore them.',
          tab !== 'inbox' ? <Button key="manual-overdue-inbox" label="Open Inbox" plain onPress={() => void goTab($, 'inbox')} /> : null)}
        {notice?.tone === 'bad' && banner('notice-banner', notice.text.split(': ')[0]!, notice.text.split(': ').slice(1).join(': '), [
          <Button key="notice-close" label="Dismiss" plain dimColor onPress={() => void update($, noticeAtom, () => null)} />,
          tab !== 'settings' ? <Button key="notice-details" label="All problems" plain dimColor onPress={() => void goTab($, 'settings')} /> : null,
        ])}
        {notice?.tone === 'ok' && (
          <Box key="notice-ok" flexDirection="row" gap="sm" alignItems="center" justifyContent="space-between">
            <Text size="footnote" color="success">✓ {notice.text}</Text>
            <Button key="notice-close" label="Dismiss" plain dimColor onPress={() => void update($, noticeAtom, () => null)} />
          </Box>
        )}
      </Box>
    )

    // --- Inbox tab ------------------------------------------------------------------------------------------
    const radio = (
      <Box key="mode" flexDirection="column" gap="xs">
        <Box flexDirection="row" gap="sm" alignItems="center">
          <Text size="footnote" dimColor>Delivery</Text>
          <Button key="auto-off" label={`${autoOn ? '○' : '◉'} Manual`} plain dimColor={autoOn} onPress={() => { if (autoOn) void setAuto(false) }} />
          <Button key="auto-ask" label={`${autoAll ? '◉' : '○'} Auto`} plain dimColor={!autoAll} onPress={() => { if (!autoAll) void update($, confirmAutoAtom, () => true) }} />
          <Button key="mode-help" label={modeHelp ? '? Hide' : '?'} plain dimColor onPress={() => void update($, modeHelpAtom, v => !v)} />
        </Box>
        {/* One fixed line for the current mode; the details open on a click, never on hover, so nothing jumps. */}
        <Text size="caption" dimColor>
          {autoOn && auto.only ? `Auto only for ${auto.only.join(', ')}, which this session started: every other message waits for your Deliver.` : autoOn ? `Auto since ${clock(auto.enabledAt ?? 0)}: messages go in as they arrive.` : 'Manual: each message waits for your Deliver.'}
        </Text>
        {modeHelp && (
          <Box key="mode-help-text" flexDirection="column" gap="xs" borderStyle="round" borderColor="subtle" paddingX="md" paddingY="sm">
            <Text size="footnote"><Text weight="semibold">Manual</Text>: messages wait here until you press Deliver (or Ignore them).</Text>
            <Text size="footnote"><Text weight="semibold">Auto</Text>: every message for this session goes into the conversation as it arrives, without a click. Messages you restored after Ignore still wait for a click.</Text>
          </Box>
        )}
        {confirmAuto && !autoAll && (
          <Box flexDirection="column" gap="xs" borderStyle="round" borderColor="claude" paddingX="md" paddingY="sm">
            <Text size="footnote">
              Auto delivers every message for this session without a click, including the ones waiting now. If the
              session is closed they go in when it opens again. It stays on until you switch back to Manual.
            </Text>
            <Box flexDirection="row" gap="sm">
              <Button key="auto-confirm" label="Turn on Auto" variant="primary" onPress={() => void setAuto(true)} />
              <Button key="auto-cancel" label="Cancel" plain dimColor onPress={() => void update($, confirmAutoAtom, () => false)} />
            </Box>
          </Box>
        )}
      </Box>
    )

    const inboxTab = (
      <Box key="tab-body-inbox" flexDirection="column" gap="md">
        {radio}
        {section('waiting', `${commonText('Waiting')}${waiting.length ? ` · ${waiting.length}` : ''}`,
          waiting.length === 0 ? (
            <Box flexDirection="column" alignItems="center" gap="xs" paddingY="md" borderStyle="round" borderColor="subtle">
              <Text dimColor>No messages waiting</Text>
              <Text size="caption" dimColor>Messages for {snap.session.name} show up here.</Text>
              <Text size="caption" dimColor>To try it, tell another session: send "hello" to {snap.session.name} with ~/.agent-msg-delivery/core/send.py</Text>
            </Box>
          ) : (
            <Box flexDirection="column" gap="sm">{waiting.slice(0, 30).map(m => card(m, prefixOf(m)))}</Box>
          ))}
        {elsewhere > 0 && (
          <Box key="elsewhere" flexDirection="row" gap="sm" alignItems="center">
            <Text size="footnote" dimColor>
              {elsewhere} more waiting for other sessions on this machine
            </Text>
            <Button key="elsewhere-team" label="See Team" plain onPress={() => void goTab($, 'team')} />
          </Box>
        )}
        {recent.length > 0 && (
          <Box key="recent" flexDirection="column" gap="xs">
            {/* The triangle sits beside the title, so it stays in reach however much is open below it. ▼ shows the
                older ones; ▲ folds everything back: older lines and any finished message opened from its line. */}
            <Box flexDirection="row" gap="sm" alignItems="center">
              {label(`${commonText('Recent')} · ${recent.length}`)}
              {recentOpen ? (
                <Button key="older-toggle" label="▲" plain dimColor onPress={async () => {
                  await update($, showOlderAtom, () => false)
                  await update($, expandedAtom, list => list.filter(id => !finishedIds.has(id)))
                }} />
              ) : olderCount > 0 ? (
                <Button key="older-toggle" label="▼" plain dimColor onPress={() => void update($, showOlderAtom, () => true)} />
              ) : null}
              {!recentOpen && olderCount > 0 ? <Text size="caption" dimColor>{olderCount} older</Text> : null}
            </Box>
            {shownRecent.map(m => line(m, prefixOf(m)))}
          </Box>
        )}
      </Box>
    )

    // --- Team tab -------------------------------------------------------------------------------------------
    // Only what a person needs: which space, who answers @machine, what this machine shares, who else is there and
    // what can be reached on it, and an invite. The rest (sharing other sessions, desk hand-overs, roles) is the
    // agents' job through the tools and connector.py; the master's tools sit folded under Manage.
    const role = team?.me?.role ?? 'member'
    const roleTag = (r: Role) => (r === 'member' ? null : <Text size="caption" weight="semibold" color={r === 'master' ? 'claude' : 'suggestion'}>{r.toUpperCase()}</Text>)

    // Making one asks the relay, which can take seconds. What happens is shown right below the button, not at the top.
    const inviteState = await read($, inviteAtom)
    const showInvite = (space: string | undefined, r: 'member' | 'admin', phase: InviteState['phase'], detail?: string) =>
      update($, inviteAtom, () => ({ space: space ?? '', role: r, phase, ...(detail ? { detail } : {}) }))
    const copyInvite = async (r: 'member' | 'admin', surface: typeof e.surface, space?: string) => {
      if (live.invite === null) return
      const copied = await $.ui.copy({ text: live.invite, surface })
      await showInvite(space, r, copied.isCopied ? 'copied' : 'shown')
    }
    const invite = async (r: 'member' | 'admin', surface: typeof e.surface, space?: string) => {
      if (live.inviting) return // each press would make one more code
      live.inviting = true
      live.invite = null
      try {
        await showInvite(space, r, 'making')
        const reply = await runBridge($, ['invite', r, ...inSpace(space)])
        if (!reply.ok) {
          await showInvite(space, r, 'failed', why(reply))
          await logProblem($, 'relay', 'No invite made', why(reply))
          return
        }
        live.invite = (reply.invite as { message: string }).message
        await copyInvite(r, surface, space)
      } finally {
        live.inviting = false
      }
      await refreshTeam($)
    }
    const inviteCard = (space?: string) => {
      const s = inviteState
      // After a reload of the plugin nothing is being made any more, and the message is gone.
      if (!s || s.space !== (space ?? '') || (s.phase === 'making' && !live.inviting) || (s.phase === 'shown' && live.invite === null)) return null
      const what = s.role === 'admin' ? 'Admin invite' : 'Invite'
      return (
        <Box key={keyIn('invite-card', space)} flexDirection="column" gap="xs" borderStyle="round" borderColor="subtle" paddingX="sm" paddingY="xs">
          {s.phase === 'making' ? <Text>Making an invite…</Text>
            : s.phase === 'failed' ? <Text color="error">⚠ No invite made: {s.detail}</Text>
              : s.phase === 'copied' ? <Text color="success" weight="semibold">✓ {what} copied</Text>
                : <Text size="footnote">Copying did not work here; copy the invite by hand:</Text>}
          {s.phase === 'shown' ? <Text mono size="footnote">{live.invite}</Text> : null}
          {s.phase === 'copied' || s.phase === 'shown'
            ? <Text size="footnote" dimColor>Send it privately to the other computer or teammate; they paste it to their coding agent. Works once, for 24 hours.</Text> : null}
          {s.phase === 'making' ? null : (
            <Box flexDirection="row" gap="sm">
              {live.invite !== null && s.phase !== 'failed'
                ? <Button key={keyIn('invite-copy', space)} label="Copy again" plain onPress={press => void copyInvite(s.role, press.surface, space)} /> : null}
              <Button key={keyIn('invite-done', space)} label="Done" plain dimColor onPress={() => { live.invite = null; void update($, inviteAtom, () => null) }} />
            </Box>
          )}
        </Box>
      )
    }
    const openWeb = async (space?: string) => {
      const r = await runBridge($, ['web', ...inSpace(space)])
      if (!r.ok) return fail($, 'relay', 'The web page did not open', why(r))
      if (typeof r.url !== 'string' || !await openRelayPage($, r.url)) {
        return fail($, 'relay', 'The web page did not open', 'The host did not confirm opening the trusted relay link. Request a new link if needed.')
      }
      return ok($, `Opened the relay's page in your browser, signed in as ${machine ?? 'this machine'} for an hour.`)
    }

    const localSorted = [...(team?.local ?? [])].sort((a, b) =>
      Number(b.current) - Number(a.current) || b.pending - a.pending || (b.lastSeen ?? 0) - (a.lastSeen ?? 0))
    const isActive = (s: LocalSession) => s.current || s.pending > 0 || (team ? team.now - (s.lastSeen ?? 0) < ACTIVE_S : false)
    // The space shown: with several, the switch picks it; with one, it stands for the relay.
    const cur: SpaceView | undefined = selView ?? (team?.joined && !multi
      ? { space: '', relay: team.relay ?? '', device: machine ?? '', me: team.me, machines: team.machines, invites: team.invites, relayError: team.relayError } as SpaceView
      : undefined)
    const space = selView?.space ?? onlySpace
    const reachHere = (s: LocalSession): Visibility => space ? s.reach?.[space] ?? (!multi ? s.visibility : 'local') : s.visibility ?? 'local'

    const desk = snap.desk ?? team?.desk ?? null
    const deskName = desk ? desk.name : team?.frontDesk ?? null
    const deskThread = desk?.threadId ?? (deskName ? localSorted.find(s => s.name === deskName)?.threadId : undefined) ?? ''
    const hereDesk = space ? snap.desks?.[space] ?? team?.desks?.[space] : undefined
    const hereDeskName = hereDesk ? hereDesk.name : deskName
    const hereDeskThread = space
      ? hereDesk?.source === 'space' ? hereDesk.threadId ?? '' : hereDesk?.source === 'none' ? '' : 'default'
      : deskThread
    const targetAction = (value: string, name: string) => value === 'default'
      ? `This space now inherits the machine's front desk.`
      : value ? (multi ? `${name} answers @${cur?.device} in ${space}.` : `${name} is the front desk: @${cur?.device ?? machine} lands there.`)
        : space ? `No one answers @${cur?.device} in ${space}.` : 'No front desk now; no session takes it by itself.'
    const setDesk = (value: string, name: string) => profileAction($, 'Front desk not changed',
      ['front-desk', value || 'none', ...(space ? [space] : [])], targetAction(value, name))
    const pickDesk = async (value: string, name: string) => {
      const nextHolder = value === 'default' ? deskName : name || null
      if (hereDeskName && hereDeskName !== nextHolder)
        await update($, confirmDeskAtom, () => ({ threadId: value, label: name, space, previous: hereDeskName }))
      else await setDesk(value, name)
    }
    const confirmHere = confirmDesk && confirmDesk.space === space && confirmDesk.previous === hereDeskName ? confirmDesk : null
    const deskConfirmBox = confirmHere ? (
      <Box key="desk-confirm" flexDirection="column" gap="xs" borderStyle="round" borderColor="warning" paddingX="md" paddingY="sm">
        <Text size="footnote">
          {hereDeskName} is the front desk now. {confirmHere.threadId === 'default' ? 'Use the machine default for this space?' : confirmHere.label ? `Replace it with ${confirmHere.label}?` : `Leave this ${space ? 'space' : 'machine'} without a front desk?`}
        </Text>
        <Box flexDirection="row" gap="sm">
          <Button key="desk-confirm-yes" label={confirmHere.threadId === 'default' ? 'Use default' : confirmHere.label ? 'Replace' : 'No front desk'} variant="primary" onPress={async () => {
            await update($, confirmDeskAtom, () => null)
            await setDesk(confirmHere.threadId, confirmHere.label)
          }} />
          <Button key="desk-confirm-no" label="Cancel" plain dimColor onPress={() => void update($, confirmDeskAtom, () => null)} />
        </Box>
      </Box>
    ) : null

    const hereDeskSummary = hereDeskName ? (team?.local ?? []).find(s => s.name === hereDeskName)?.summary ?? '' : ''
    const changing = expanded.includes(`desk:${space ?? ''}`)
    const deskChoices = localSorted.filter(s => isActive(s) || reachHere(s) === 'front' || reachHere(s) === 'shared')
    const sharedHere = localSorted.filter(s => reachHere(s) === 'shared')

    const deskRow = cur ? (
      <Box key={keyIn('desk', space)} flexDirection="column" gap="xs">
        <Box flexDirection="row" gap="sm" alignItems="center">
          <Text mono>@{cur.device}</Text>
          <Text dimColor>→</Text>
          <Box flexGrow={1} flexShrink={1}>
            <Text wrap="truncate-end">
              {hereDeskName ? <Text mono>{hereDeskName}</Text> : <Text dimColor>no one</Text>}
              {space && (!hereDesk || hereDesk.source === 'default') ? <Text dimColor> · machine default</Text> : null}
              {hereDeskSummary ? <Text dimColor>  {short(hereDeskSummary, 60)}</Text> : null}
            </Text>
          </Box>
          <Button key={keyIn('desk-change', space)} label={changing ? 'Done' : 'Change'} plain dimColor onPress={() => void toggle(`desk:${space ?? ''}`)} />
        </Box>
        {changing && (
          <Select key={keyIn('front-desk-select', space)} value={hereDeskThread} options={[
            { value: '', label: 'No one (such messages show in every session)' },
            ...(space ? [{ value: 'default', label: 'Use the machine default' }] : []),
            ...deskChoices.map(s => ({ value: s.threadId, label: `${s.name} · ${hostName(s.host)}${s.summary ? ` · ${short(s.summary, 40)}` : ''}` })),
          ]} onSelect={(value: string) => {
            if (value === hereDeskThread) return
            const name = value && value !== 'default' ? localSorted.find(s => s.threadId === value)?.name ?? 'that session' : ''
            if (!multi) return void pickDesk(value, name)
            void setDesk(value, name)
          }} />
        )}
        {changing && !multi ? deskConfirmBox : null}
      </Box>
    ) : null

    const machineCard = (m: Machine) => {
      const seen = team && m.lastSeen ? team.now - m.lastSeen : Infinity
      const online = seen < ONLINE_S
      const id = keyIn(m.name, space)  // the same machine name can be in two spaces
      const allShown = expanded.includes(`machine:${id}`)
      const sessions = allShown ? m.sessions : m.sessions.slice(0, 4)
      return (
        <Box key={`machine-${id}`} flexDirection="column" gap="xs" paddingX="sm" paddingY="xs" backgroundColor={ROW_BG}>
          <Box flexDirection="row" gap="sm" alignItems="center">
            <Text weight="semibold">{m.name}</Text>
            {m.displayName ? <Text dimColor>“{m.displayName}”</Text> : null}
            <Box flexGrow={1} />
            <Text size="caption" color={online ? 'success' : 'inactive'}>{online ? '● online' : `○ seen ${seen === Infinity ? 'never' : ago(seen)}`}</Text>
          </Box>
          {m.sessions.length === 0 ? <Text size="footnote" dimColor>Nothing shared yet</Text> : sessions.map(s => (
            <Text key={`ms-${id}-${s.name}`} size="footnote" wrap="truncate-end">
              <Text mono>{s.name}</Text>
              {s.front ? <Text color="claude"> front desk</Text> : null}
              {s.summary ? <Text dimColor> · {s.summary}</Text> : null}
            </Text>
          ))}
          {m.sessions.length > 4 && (
            <Button key={`machine-more-${id}`} label={allShown ? 'Show fewer' : `Show all ${m.sessions.length}`} plain dimColor
              onPress={() => void toggle(`machine:${id}`)} />
          )}
        </Box>
      )
    }

    // Manage (master or admin), folded: invite an admin, the web page, open invites, roles and removing machines.
    const manageBox = (sv: SpaceView) => {
      const myRole = sv.me?.role ?? role
      const svOthers = (sv.machines ?? []).filter(m => !m.me)
      return (
        <Box key={keyIn('manage-body', space)} flexDirection="column" gap="sm" borderStyle="round" borderColor="subtle" paddingX="md" paddingY="sm" backgroundColor={CARD_BG}>
          <Box flexDirection="row" gap="sm" flexWrap="wrap">
            {myRole === 'master' && <Button key={keyIn('invite-admin', space)} label="Invite an admin" plain onPress={press => void invite('admin', press.surface, space)} />}
            <Button key={keyIn('open-web', space)} label="Open the web page" plain onPress={() => void openWeb(space)} />
          </Box>
          {(sv.invites ?? []).map(i => (
            <Box key={keyIn(`inv-${i.id}`, space)} flexDirection="row" gap="sm" alignItems="center">
              <Box flexGrow={1} flexShrink={1}>
                <Text size="footnote" wrap="truncate-end">Invite · {i.role} · until {clock(i.expires)}{i.note ? ` · ${i.note}` : ''}</Text>
              </Box>
              <Button key={keyIn(`inv-cancel-${i.id}`, space)} label="Cancel" plain dimColor
                onPress={() => void relayAction($, 'Invite not cancelled', ['cancel-invite', i.id, ...inSpace(space)], 'Invite cancelled; its code no longer works.')} />
            </Box>
          ))}
          {svOthers.map(m => {
            const id = keyIn(m.name, space)
            const canKick = RANK[myRole] >= 2 && RANK[myRole] > RANK[m.role]
            const canRole = myRole === 'master' && m.role !== 'master'
            if (!canKick && !canRole) return null
            return confirmKick === id ? (
              <Box key={`manage-${id}`} flexDirection="column" gap="xs">
                <Text size="footnote" color="warning">Remove {m.name} from the relay? It needs a new invite to come back.</Text>
                <Box flexDirection="row" gap="sm">
                  <Button key={`kick-confirm-${id}`} label={`Remove ${m.name}`} variant="primary" onPress={async () => {
                    await update($, confirmKickAtom, () => null)
                    await relayAction($, `${m.name} not removed`, ['kick', m.name, ...inSpace(space)], `${m.name} was removed from ${space ?? 'the relay'}.`)
                  }} />
                  <Button key={`kick-cancel-${id}`} label="Cancel" plain dimColor onPress={() => void update($, confirmKickAtom, () => null)} />
                </Box>
              </Box>
            ) : (
              <Box key={`manage-${id}`} flexDirection="row" gap="sm" alignItems="center">
                <Box flexGrow={1}><Text size="footnote">{m.name}</Text></Box>
                {roleTag(m.role)}
                {canRole && (
                  <Button key={`role-${id}`} label={m.role === 'admin' ? 'Make member' : 'Make admin'} plain dimColor
                    onPress={() => void relayAction($, `Role of ${m.name} not changed`, ['role', m.name, m.role === 'admin' ? 'member' : 'admin', ...inSpace(space)],
                      `${m.name} is now ${m.role === 'admin' ? 'a member' : 'an admin'}.`)} />
                )}
                {canKick && <Button key={`kick-${id}`} label="Remove…" plain dimColor onPress={() => void update($, confirmKickAtom, () => id)} />}
              </Box>
            )
          })}
        </Box>
      )
    }

    const teamTab = team === null ? (
      <Text key="tab-body-team" dimColor>Reading the team…</Text>
    ) : !cur ? (
      <Box key="tab-body-team" flexDirection="column" gap="xs">
        <Text dimColor>Not on a relay: only this machine's sessions can message each other.</Text>
        <Text size="footnote" dimColor>To join a team, paste an invite to your coding agent.</Text>
      </Box>
    ) : (() => {
      const svOthers = (cur.machines ?? []).filter(m => !m.me)
      const myRole = cur.me?.role ?? 'member'
      const manageOpen = expanded.includes(`manage:${space ?? ''}`)
      return (
        <Box key="tab-body-team" flexDirection="column" gap="md">
          {multi ? (
            <Box key="space-switch" flexDirection="row" gap="xs" alignItems="center" flexWrap="wrap">
              <Text size="caption" dimColor>Space</Text>
              {spaceViews.map(sv => (
                <Button key={`space-${sv.space}`} label={sv.space} variant={sel === sv.space ? 'primary' : 'secondary'}
                  onPress={() => void update($, spaceAtom, () => sv.space)} />
              ))}
            </Box>
          ) : null}
          {section('this-machine', `This machine · ${cur.device}`,
            <Box flexDirection="column" gap="xs">
              {deskRow}
              <Text size="footnote" wrap="truncate-end">
                <Text dimColor>Shared here: </Text>{sharedHere.length ? <Text mono>{sharedHere.map(s => s.name).join(' · ')}</Text> : <Text dimColor>none</Text>}
              </Text>
            </Box>,
            roleTag(myRole))}
          {section(keyIn('relay', space), `Other machines · ${svOthers.length}`,
            <Box flexDirection="column" gap="xs">
              {inviteCard(space)}
              {cur.relayError ? banner(keyIn('relay-banner', space), "Couldn't reach the relay", cur.relayError, null) : null}
              {svOthers.length === 0 && !cur.relayError ? <Text dimColor>No one has joined yet.</Text> : svOthers.map(m => machineCard(m))}
              {RANK[myRole] >= 2 && manageOpen ? manageBox(cur) : null}
            </Box>,
            RANK[myRole] >= 2 ? (
              <Box key={keyIn('team-actions', space)} flexDirection="row" gap="sm" alignItems="center">
                <Button key={keyIn('invite-member', space)} label="Invite" variant="primary" onPress={press => void invite('member', press.surface, space)} />
                <Button key={keyIn('manage-toggle', space)} label={manageOpen ? 'Manage ▾' : 'Manage ▸'} plain dimColor onPress={() => void toggle(`manage:${space ?? ''}`)} />
              </Box>
            ) : null)}
        </Box>
      )
    })()

    // --- Settings tab ---------------------------------------------------------------------------------------
    const field = (key: string, title: string, value: string, help: string, submit: (v: string) => Promise<void>) => (
      <Box key={key} flexDirection="column" gap="xs">
        <Text weight="medium">{title}</Text>
        {Input ? <Input key={`${key}-input`} value={value} submitLabel="Save" onSubmit={(v: string) => void submit(v)} /> : <Text mono>{value || '—'}</Text>}
        <Text size="caption" dimColor>{help}</Text>
      </Box>
    )
    const displayNameHelp = `Up to ${displayNameBytes} UTF-8 bytes. Leave it empty to show only the machine name.`
    const setDisplayName = async (value: string, device: string | undefined, space?: string) => {
      const name = normalizeDisplayName(value)
      if (!validDisplayNameLength(value)) {
        await fail($, 'relay', 'Display name not changed', `Display names can be at most ${displayNameBytes} UTF-8 bytes; some characters use more than one byte.`)
        return
      }
      const saved = space ? `${space} now sees ${device} as “${name}”.` : `Others now see ${device} as “${name}”.`
      await relayAction($, 'Display name not changed', ['set-name', name, ...(space ? [space] : [])], name ? saved : 'Display name cleared.')
    }
    const settingsTab = (
      <Box key="tab-body-settings" flexDirection="column" gap="md">
        {section('names', 'This session',
          <Box flexDirection="column" gap="md" borderStyle="round" borderColor="subtle" paddingX="md" paddingY="sm" backgroundColor={CARD_BG}>
            {field('rename', 'Name', snap.session.name,
              `Other agents send to it as ${snap.session.name}@${machine ?? 'this-machine'}. 2 to 32 lowercase letters, digits or dashes; press Enter to save.`,
              async value => {
                const r = await bridge($, 'rename', live.sessionId, value)
                if (r.ok) await ok($, `This session is now ${value.trim().toLowerCase()}.`)
                else await fail($, 'session', 'Not renamed', why(r))
                await poll($)
              })}
            {field('summary', 'What it works on', snap.session.summary ?? '',
              'One line other agents see next to its name, here and (if shared) on other machines. The agent in this session can set it too. Empty clears it.',
              async value => { await profileAction($, 'Summary not saved', ['summary', live.sessionId, value], value.trim() ? 'Summary saved.' : 'Summary cleared.') })}
            {team?.joined && multi && (
              <Box key="reach" flexDirection="column" gap="xs">
                <Text weight="medium">Who can reach it</Text>
                {spaceViews.map(sv => {
                  const v = snap.session.reach?.[sv.space] ?? 'local'
                  const isOn = v === 'shared' || v === 'front'
                  return (
                    <Box key={`reach-${sv.space}`} flexDirection="row" gap="sm" alignItems="center" flexWrap="wrap">
                      <Text size="footnote" weight="medium">{sv.space}</Text>
                      <Button key={`vis-local@${sv.space}`} label={`${isOn ? '○' : '◉'} Local only`} plain dimColor={isOn}
                        onPress={() => { if (isOn) void profileAction($, 'Still shared', ['share', live.sessionId, 'off', 'person', sv.space], `Local only in ${sv.space} now.`) }} />
                      <Button key={`vis-shared@${sv.space}`} label={`${isOn ? '◉' : '○'} Shared`} plain dimColor={!isOn}
                        onPress={() => { if (!isOn) void profileAction($, 'Not shared', ['share', live.sessionId, 'on', 'person', sv.space], `Shared in ${sv.space}: machines there see it as ${snap.session.name}@${sv.device}.`) }} />
                      <Text size="caption" color={VIS[v].color}>{VIS[v].label}{v === 'front' ? ` of @${sv.device}` : ''}</Text>
                    </Box>
                  )
                })}
                <Text size="caption" dimColor>Each space only sees the sessions shared in it. The summary goes to the spaces where it is shared. Front desks per space: Team tab.</Text>
              </Box>
            )}
            {team?.joined && !multi && myVis && (
              <Box key="reach" flexDirection="column" gap="xs">
                <Text weight="medium">Who can reach it</Text>
                <Box flexDirection="row" gap="sm" alignItems="center" flexWrap="wrap">
                  <Button key="vis-local" label={`${myVis === 'local' || myVis === 'reply' ? '◉' : '○'} Local only`} plain dimColor={!(myVis === 'local' || myVis === 'reply')}
                    onPress={() => { if (myVis === 'shared' || myVis === 'front') void profileAction($, 'Still shared', ['share', live.sessionId, 'off'], 'This session is local only now.') }} />
                  <Button key="vis-shared" label={`${myVis === 'shared' || myVis === 'front' ? '◉' : '○'} Shared`} plain dimColor={!(myVis === 'shared' || myVis === 'front')}
                    onPress={() => { if (myVis === 'local' || myVis === 'reply') void profileAction($, 'Not shared', ['share', live.sessionId, 'on'], `Shared: other machines see it as ${snap.session.name}@${machine}.`) }} />
                  {myVis === 'front'
                    ? <Text size="caption" color="claude">Front desk of {machine}</Text>
                    : <Button key="make-front" label="Make it the front desk" plain onPress={() => void pickDesk(live.sessionId, snap.session.name)} />}
                </Box>
                {tab === 'settings' ? deskConfirmBox : null}
                {snap.session.sharedBy === 'agent' && (myVis === 'shared') ? <Text size="caption" color="suggestion">Shared by its agent.</Text> : null}
                <Text size="caption" dimColor>{VIS[myVis].label}: {VIS[myVis].help}.</Text>
              </Box>
            )}
          </Box>)}

        {team?.joined && section('machine', 'This machine',
          <Box flexDirection="column" gap="md" borderStyle="round" borderColor="subtle" paddingX="md" paddingY="sm" backgroundColor={CARD_BG}>
            {!multi && field('display', 'Display name', team.me?.displayName ?? '',
              `Shown to others next to ${machine}. ${displayNameHelp}`,
              value => setDisplayName(value, machine ?? undefined))}
            {multi && spaceViews.map(sv => field(`display@${sv.space}`, `Display name in ${sv.space}`, sv.me?.displayName ?? '',
              `Shown to machines in ${sv.space} next to ${sv.device}. ${displayNameHelp}`,
              value => setDisplayName(value, sv.device, sv.space)))}
          </Box>)}

        {section('problems', `Problems${problems.length ? ` · ${problems.length}` : ''}`,
          problems.length === 0 ? (
            <Text dimColor>No problems so far.</Text>
          ) : (
            <Box flexDirection="column" gap="xs">
              {problems.map(p => (
                <Box key={`problem-${p.id}`} flexDirection="column" gap="xs" paddingX="sm" paddingY="xs" backgroundColor={ROW_BG}>
                  <Box flexDirection="row" gap="sm" alignItems="center">
                    <Text size="caption" weight="semibold" color={p.kind === 'inbox' || p.kind === 'relay' ? 'warning' : 'error'}>{PROBLEM_KIND[p.kind].toUpperCase()}</Text>
                    <Box flexGrow={1} flexShrink={1}><Text size="footnote" weight="medium">{p.title}</Text></Box>
                    <Text size="caption" dimColor tabular>{clock(p.at / 1000)}{p.count > 1 ? ` · ×${p.count}` : ''}</Text>
                  </Box>
                  <Text size="footnote" mono dimColor>{short(p.detail, 400)}</Text>
                </Box>
              ))}
            </Box>
          ),
          problems.length > 0 ? <Button key="problems-clear" label="Clear" plain dimColor onPress={() => void update($, problemsAtom, () => [])} /> : null)}

        {section('about', 'About',
          <Box flexDirection="column">
            <Text size="footnote" dimColor>Agent Msg Delivery {VERSION} · checks for messages every 3 seconds</Text>
            {team?.joined && !multi ? <Text size="footnote" dimColor wrap="truncate-end">Relay: {team.relay} · this machine is {team.device} ({role})</Text> : null}
            {multi ? spaceViews.map(sv => <Text key={`about-${sv.space}`} size="footnote" dimColor wrap="truncate-end">Space {sv.space}: {sv.relay} · as {sv.device} ({sv.me?.role ?? '?'})</Text>) : null}
            {!team?.joined ? <Text size="footnote" dimColor>Not on a relay: messages only between sessions on this machine.</Text> : null}
          </Box>)}
      </Box>
    )

    return (
      <Box flexDirection="column" gap="md">
        {header}
        {status}
        {tab === 'team' ? teamTab : tab === 'settings' ? settingsTab : inboxTab}
      </Box>
    )
  })
}
