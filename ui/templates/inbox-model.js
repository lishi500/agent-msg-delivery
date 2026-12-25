// Pure view policy shared by Web and Claude. Type annotations marked `@ts` are
// emitted only into the TypeScript target by build.py.
const InboxView = (() => {
  /* @ts type Source = { device?: string; sender?: string; displayName?: string; space?: string; to?: string } */
  /* @ts type Message = { status?: string; seq?: number; sender?: string; displaySender?: string; origin?: Source | null } */
  /* @ts type Snapshot<T> = { messages?: readonly T[]; unaddressed?: readonly T[] } */
  const defaultRecent = 3
  const maxRecent = 30
  const isFinished = (message/* @ts : Message */) =>
    message.status === 'submitted' || message.status === 'unknown' || message.status === 'dismissed'
  const clean = (value/* @ts : unknown */) => typeof value === 'string' ? value.trim() : ''
  const source = (message/* @ts : Message */) => {
    const origin = message.origin
    const device = origin?.device
    return device && device.trim() && device !== 'relay' ? origin : null
  }
  const compact = (value/* @ts : string */, limit/* @ts : number */) => {
    const points = Array.from(value)
    return points.length > limit ? points.slice(0, limit - 1).join('') + '…' : value
  }
  const senderLabel = (message/* @ts : Message */, fallback = 'Unknown sender') => {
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
  const sourceLabel = (origin/* @ts : Source | null | undefined */, translate/* @ts : (key: string) => string */ = key => key) => {
    const space = clean(origin?.space)
    return origin ? translate('Other machine') + (space ? ' · ' + compact(space, 16) : '') : ''
  }
  const groups = /* @ts <T extends Message> */(snapshot/* @ts : Snapshot<T> | null | undefined */) => {
    const all = [...(snapshot?.messages || []), ...(snapshot?.unaddressed || [])]
    const ascending = (a/* @ts : T */, b/* @ts : T */) => (a.seq ?? 0) - (b.seq ?? 0)
    return {
      waiting: all.filter(message => !isFinished(message)).sort(ascending),
      recent: all.filter(isFinished).sort((a, b) => ascending(b, a)),
    }
  }
  const visibleRecent = /* @ts <T,> */(recent/* @ts : readonly T[] */, showOlder = false) =>
    recent.slice(0, showOlder ? maxRecent : defaultRecent)
  const normalizeDisplayName = (value/* @ts : string */) => value.trim().replace(/\s+/gu, ' ')
  const displayNameBytes = 64
  const validDisplayNameLength = (value/* @ts : string */) =>
    new TextEncoder().encode(normalizeDisplayName(value)).length <= displayNameBytes

  return { defaultRecent, maxRecent, isFinished, source, sourceLabel, senderLabel, groups, visibleRecent,
    displayNameBytes, normalizeDisplayName, validDisplayNameLength }
})()
