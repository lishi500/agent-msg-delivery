/**
 * Text surfaces for dsh-agent-inbox, used where there is no browser panel (the dsh TUI) and available in
 * every profile that mounts the command registry:
 *
 * - `/inbox` slash command: list this session's messages and act on them by immutable id or unique id prefix.
 * - A `tuiBands` band (only when the TUI provides that service): `📥 Agent Msg Inbox · N waiting · /inbox` for the
 *   session on screen. With no browser panel to run Auto, this band's poll also runs Auto for that session:
 *   every message addressed to that session that was never ignored, each at most once.
 */
import { act } from './core.js'

const POLL_MS = 3000
const LIST_LIMIT = 12
const USAGE = [
  'Usage:',
  '  /inbox                     list this session\'s messages',
  '  /inbox show <n|id>         full message and attached files',
  '  /inbox deliver <id>        enter it into this session as your next message',
  '  /inbox ignore <id>         do not send it (undo with /inbox undo <id>)',
  '  /inbox auto on|off         deliver every message for this session automatically',
  '  /inbox rename <name>       this session\'s inbox name (the address senders use)',
].join('\n')

const STATUS = { pending: 'waiting', submitting: 'delivering', submitted: 'delivered', unknown: 'outcome unknown', dismissed: 'ignored' }
const time = t => new Date(t * 1000).toLocaleTimeString()
const why = r => r.refused || r.error || r.detail || 'unknown error'
const displaySender = m => [m.displaySender, m.origin?.displayName, m.origin?.sender, m.sender]
  .map(name => typeof name === 'string' ? name.trim() : '').find(Boolean) || 'Unknown sender'
const shortSender = m => {
  const chars = Array.from(displaySender(m))
  return chars.length > 32 ? chars.slice(0, 31).join('') + '…' : chars.join('')
}

/** Messages in the order /inbox numbers them: waiting first (oldest first), then the most recent others. */
export function ordered(snap) {
  const waiting = snap.messages.filter(m => m.status === 'pending').sort((a, b) => a.seq - b.seq)
  const rest = snap.messages.filter(m => m.status !== 'pending').sort((a, b) => b.seq - a.seq)
  return [...waiting, ...rest].slice(0, LIST_LIMIT)
}

/** Resolve `2` (list number) or `7146` (message id prefix) against the numbered list. */
export function pick(list, token) {
  if (!token) return undefined
  if (/^\d{1,2}$/.test(token)) return list[Number(token) - 1]
  const exact = list.find(m => m.id === token)
  if (exact) return exact
  const matches = list.filter(m => m.id.startsWith(token))
  return matches.length === 1 ? matches[0] : undefined
}

// Resolve prefixes against all messages in this session, not just the visible page.
function idLabel(m, messages) {
  const short = m.id.slice(0, 6)
  return messages.some(other => other.id !== m.id && other.id.startsWith(short)) ? m.id : short
}

export function formatList(snap) {
  const list = ordered(snap)
  const waiting = snap.messages.filter(m => m.status === 'pending').length
  const auto = snap.auto && snap.auto.state === 'active'
  const lines = [`Agent Msg Inbox · ${snap.session.name} · ${waiting} waiting · ${auto ? 'Auto' : 'Manual'}`]
  if (list.length === 0) lines.push('No messages for this session yet.')
  list.forEach((m, i) => {
    const files = (m.attachments || []).length ? ` · 📎${m.attachments.length}` : ''
    lines.push(`${i + 1}. [${STATUS[m.status] || m.status}] ${shortSender(m)} · ${time(m.receivedAt)} · ${idLabel(m, snap.messages)}${files} — ${m.preview.slice(0, 80)}`)
  })
  if (snap.auto && snap.auto.pausedReason) lines.push(snap.auto.pausedReason)
  if (waiting) {
    const id = idLabel(list[0], snap.messages)
    lines.push(`Deliver: /inbox deliver ${id} · Ignore: /inbox ignore ${id} · Show: /inbox show 1`)
  }
  return lines.join('\n')
}

function formatShow(m) {
  const name = displaySender(m)
  const lines = [`${name} · ${time(m.receivedAt)} · ${STATUS[m.status] || m.status} · id ${m.id}`]
  if (m.sender && m.sender !== name) lines.push(`Original sender: ${m.sender}`)
  lines.push('', m.body)
  for (const a of m.attachments || []) lines.push('', `📎 ${a.name} (${a.size} bytes): ${a.path}`)
  return lines.join('\n')
}

/** Run one /inbox invocation for `sessionId`. Returns a dsh CommandResult ({kind, text}). */
export async function runInbox(ctx, bridge, makeMessage, sessionId, rawInput, agent, opts = {}) {
  try {
    return await inbox(ctx, bridge, makeMessage, sessionId, rawInput, agent, opts)
  } catch (error) {
    return { kind: 'error', text: `Agent Msg Inbox failed: ${String(error?.message ?? error)}. Check the conversation and /inbox before retrying.` }
  }
}

async function inbox(ctx, bridge, makeMessage, sessionId, rawInput, agent, opts) {
  const [verb = '', ...rest] = rawInput.trim().split(/\s+/).filter(Boolean)
  const arg = rest.join(' ')
  if (verb === 'auto') {
    if (arg !== 'on' && arg !== 'off') return { kind: 'error', text: 'Usage: /inbox auto on|off' }
    const r = await act(ctx, bridge, makeMessage, { action: arg === 'on' ? 'auto-on' : 'auto-off', session: sessionId }, opts)
    if (!r.ok) return { kind: 'error', text: `Auto not changed: ${why(r)}` }
    return { kind: 'success', text: arg === 'on'
      ? 'Auto is on for this session: every message for it is delivered without a click, including the ones waiting now. It stays on until /inbox auto off.'
      : 'Manual: messages wait until you deliver them.' }
  }
  const snapReply = await bridge(['snapshot', sessionId])
  if (!snapReply.ok) return { kind: 'error', text: `Inbox unavailable: ${why(snapReply)}. Nothing is delivered while this lasts.` }
  const snap = snapReply.snap
  if (verb === '' || verb === 'list') return { kind: 'success', text: formatList(snap) }
  if (verb === 'help') return { kind: 'success', text: USAGE }
  if (verb === 'rename') {
    const r = await act(ctx, bridge, makeMessage, { action: 'rename', session: sessionId, name: arg })
    return r.ok ? { kind: 'success', text: `This session is now "${r.session.name}" in the inbox.` } : { kind: 'error', text: `Not renamed: ${why(r)}` }
  }
  if (!['show', 'deliver', 'ignore', 'undo'].includes(verb)) return { kind: 'error', text: USAGE }
  const token = rest[0]
  if (verb !== 'show' && (!token || token.length < 6)) {
    return { kind: 'error', text: 'Use the message ID shown by /inbox (at least 6 characters), not its row number.' }
  }
  const m = /^\d{1,2}$/.test(token ?? '') ? pick(ordered(snap), token) : pick(snap.messages, token)
  if (m === undefined) return { kind: 'error', text: `No unique message matches ${token ?? ''}. Run /inbox to see the IDs.` }
  if (verb === 'show') return { kind: 'success', text: formatShow(m) }
  if (verb === 'deliver') {
    const r = await act(ctx, bridge, makeMessage, { action: 'deliver', session: sessionId, id: m.id, mode: 'manual' }, { ...opts, agent })
    if (r.recorded === false) return { kind: 'error', text: `Message ${m.id}: ${recordingWarning(r)} Do not resend.` }
    if (r.ok) return { kind: 'success', text: `Delivered ${m.id.slice(0, 6)} from ${shortSender(m)}; it is queued as your next message.` }
    return { kind: 'error', text: `Not delivered: ${why(r)}${r.status === 'unknown' ? ' (marked unknown, not sent again)' : ''}` }
  }
  const r = await act(ctx, bridge, makeMessage, { action: verb === 'ignore' ? 'dismiss' : 'restore', session: sessionId, id: m.id })
  if (!r.ok) return { kind: 'error', text: `${verb === 'ignore' ? 'Not ignored' : 'Not restored'}: ${why(r)}` }
  return { kind: 'success', text: verb === 'ignore'
    ? `Ignored ${m.id.slice(0, 6)}; it will not be sent. Undo: /inbox undo ${idLabel(m, snap.messages)}`
    : `Restored ${m.id.slice(0, 6)}; deliver it with /inbox deliver ${idLabel(m, snap.messages)} (Auto will not send it).` }
}

function recordingWarning(result) {
  return result.ok ? 'The message was queued but its inbox status could not be recorded.'
    : 'Delivery outcome is uncertain and its inbox status could not be recorded.'
}

/** The `tuiBands` band plus the Auto runner for the session on screen. Returns a disposer. */
export function mountBand(bands, bridge, deliverAuto) {
  const views = new Map()
  const warnings = new Map()
  const inFlight = new Set()
  let current
  let generation = 0
  let disposed = false
  let pollingGeneration
  const show = async (sessionId, isCurrent) => {
    const r = await bridge(['snapshot', sessionId])
    if (!isCurrent()) return undefined
    if (!r.ok) { views.set(sessionId, { error: why(r) }); bands.refresh(); return undefined }
    const snap = r.snap
    const auto = snap.auto && snap.auto.state === 'active' ? snap.auto : undefined
    views.set(sessionId, { name: snap.session.name, waiting: snap.messages.filter(m => m.status === 'pending').length, auto: !!auto })
    bands.refresh()
    return { snap, auto }
  }
  const poll = async (sessionId, token) => {
    const isCurrent = () => !disposed && current === sessionId && generation === token
    if (!isCurrent() || pollingGeneration === token) return
    pollingGeneration = token
    try {
      const seen = await show(sessionId, isCurrent)
      if (!isCurrent() || !seen?.auto) return
      let attempted = false
      for (const m of seen.snap.messages) {
        if (!isCurrent()) return
        if (m.status !== 'pending' || m.noAuto || m.seq <= seen.auto.cutoff || inFlight.has(m.id)) continue
        inFlight.add(m.id)
        try {
          const result = await deliverAuto(sessionId, m.id, seen.auto.epoch, isCurrent)
          if (!disposed && result?.recorded === false) {
            warnings.set(sessionId, `${m.id}: ${recordingWarning(result)} Do not resend.`)
            if (isCurrent()) bands.refresh()
          }
          attempted = true
        } finally { inFlight.delete(m.id) }
      }
      if (attempted && isCurrent()) await show(sessionId, isCurrent)
    } catch (error) {
      if (isCurrent()) {
        views.set(sessionId, { error: String(error?.message ?? error) })
        bands.refresh()
      }
    } finally {
      if (pollingGeneration === token) pollingGeneration = undefined
    }
  }
  const unregister = bands.register({
    id: 'dsh-agent-inbox',
    tone: 'accent',
    render: ({ sessionId }) => {
      if (disposed) return undefined
      if (sessionId !== current) {
        current = sessionId
        generation++
        if (sessionId) void poll(sessionId, generation)
      }
      const warning = warnings.get(sessionId)
      if (warning) return `📥 Agent Msg Inbox: ${warning}`
      const view = sessionId ? views.get(sessionId) : undefined
      if (!view) return undefined
      if (view.error) return `📥 Agent Msg Inbox unavailable: ${view.error}`
      if (!view.waiting && !view.auto) return undefined
      return `📥 Agent Msg Inbox · ${view.name} · ${view.waiting} waiting${view.auto ? ' · Auto' : ''} · /inbox`
    },
  })
  const timer = setInterval(() => { if (current) void poll(current, generation) }, POLL_MS)
  timer.unref?.() // the poll never keeps dsh (or a test) alive on its own
  return () => { disposed = true; generation++; clearInterval(timer); unregister() }
}
