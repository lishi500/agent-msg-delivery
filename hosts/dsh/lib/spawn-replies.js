import { stat } from 'node:fs/promises'
import { act } from './core.js'

const CHECK_MS = 3000
const FULL_CHECK_MS = 30000

async function fingerprint(paths) {
  if (!paths.length) return ''
  return (await Promise.all(paths.map(async path => {
    try {
      const info = await stat(path)
      return `${info.ino}:${info.size}:${info.mtimeMs}`
    } catch { return '-' }
  }))).join('|')
}

/** A narrow background consumer for paired spawn replies, not general Inbox Auto. */
export function createSpawnReplyPump(ctx, bridge, makeMessage, autoControl, now = Date.now) {
  let busy = false, disposed = false, watch = [], seen = '', last = -Infinity
  return {
    async tick() {
      if (disposed || busy) return
      busy = true
      try {
        const live = ctx.get?.('agents')
        if (!live?.list || !live?.get) return
        const agents = new Map(live.list().map(agent => [String(agent.session?.id ?? ''), agent]).filter(([id]) => id))
        const ids = [...agents.keys()].sort()
        if (!ids.length) return
        const before = JSON.stringify(ids) + await fingerprint(watch)
        if (before === seen && now() - last < FULL_CHECK_MS) return
        seen = before
        last = now()
        for (let i = 0; i < ids.length && !disposed; i += 128) {
          const found = await bridge(['spawn-replies', ...ids.slice(i, i + 128)])
          if (!found.ok) continue
          if (Array.isArray(found.watch) && found.watch.every(path => typeof path === 'string')) watch = found.watch
          for (const row of found.ready ?? []) {
            const agent = agents.get(row.session)
            const isCurrent = () => !disposed && !!agent && ctx.get?.('agents')?.get(row.session) === agent
            if (!isCurrent()) continue
            await act(ctx, bridge, makeMessage, { action: 'deliver', ...row, mode: 'auto' }, { agent, isCurrent, autoControl })
          }
        }
      } finally {
        busy = false
      }
    },
    dispose() { disposed = true },
  }
}

export function mountSpawnReplies(ctx, bridge, makeMessage, autoControl) {
  const pump = createSpawnReplyPump(ctx, bridge, makeMessage, autoControl)
  const tick = () => {
    const live = ctx.get?.('agents')
    return live?.withoutInitiator ? live.withoutInitiator(() => pump.tick()) : pump.tick()
  }
  const timer = setInterval(() => { void Promise.resolve().then(tick).catch(() => {}) }, CHECK_MS)
  timer.unref?.()
  return () => { pump.dispose(); clearInterval(timer) }
}
