// Device-to-device readiness receipts. No chat messages, user text or execution hooks.
const TTL = 15 * 60
const MAX_DEVICE_PROBES = 128
const MAX_PROBES = 4096
const PAGE = 32
export const PROBE_PATH = '/v1/onboarding/probes'

export function initProbes(sql) {
  sql.exec(`CREATE TABLE IF NOT EXISTS onboarding_probes (
    id TEXT PRIMARY KEY, sender TEXT NOT NULL, sender_generation TEXT NOT NULL,
    sender_session TEXT NOT NULL, target TEXT NOT NULL, target_generation TEXT NOT NULL,
    target_session TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, delivered REAL);
    CREATE INDEX IF NOT EXISTS onboarding_probes_expires ON onboarding_probes (expires);
    CREATE INDEX IF NOT EXISTS onboarding_probes_sender ON onboarding_probes (sender, sender_generation);
    CREATE INDEX IF NOT EXISTS onboarding_probes_target ON onboarding_probes (target, target_generation, delivered, created);
    CREATE TABLE IF NOT EXISTS onboarding_probe_scope (
      invitee TEXT PRIMARY KEY, invitee_generation TEXT NOT NULL,
      peer_device TEXT NOT NULL, peer_session TEXT NOT NULL, peer_generation TEXT NOT NULL);`)
}

// Called only inside the authorized scoped-join transaction, not from HTTP data.
export function bindProbePeer(sql, device, generation, peerDevice, peerSession, peerGeneration) {
  sql.exec(`INSERT OR REPLACE INTO onboarding_probe_scope
    (invitee, invitee_generation, peer_device, peer_session, peer_generation) VALUES (?,?,?,?,?)`,
    device, generation, peerDevice, peerSession, peerGeneration)
}

export function purgeProbes(sql, now) {
  sql.exec('DELETE FROM onboarding_probes WHERE expires <= ?', now)
  sql.exec(`DELETE FROM onboarding_probe_scope WHERE NOT EXISTS (
    SELECT 1 FROM devices WHERE name=invitee AND token_hash=invitee_generation AND revoked=0)`)
}

const validName = (s, length) => typeof s === 'string' && s.length >= 2 && s.length <= length &&
  /^[a-z0-9]/.test(s) && !/[^a-z0-9-]/.test(s)
const validId = s => typeof s === 'string' && s.length >= 12 && s.length <= 32 && !/[^a-f0-9]/.test(s)
const hasFields = (o, fields) => o && typeof o === 'object' && !Array.isArray(o) &&
  Object.keys(o).length === fields.length && fields.every(key => Object.hasOwn(o, key))
const receipt = row => ({
  status: row.delivered == null ? 'queued' : 'delivered',
  peer: { device: row.target, session: row.target_session },
})

// The caller has authenticated a device (not a browser grant) and rechecked
// its credential after any request body reads. No awaits inside a transaction.
export function handleProbe(relay, credential, method, path, data, now, Fail) {
  const { device, generation } = credential
  const { sql } = relay
  const rows = (...args) => relay.rows(...args)
  const published = (name, session, listed = false) => rows(
    'SELECT 1 FROM sessions WHERE device=? AND name=?' + (listed ? ' AND listed=1' : ''), name, session).length > 0
  const liveRows = (id) => rows('SELECT * FROM onboarding_probes WHERE id=? AND expires>?', id, now)
  const active = (name, token) => rows('SELECT 1 FROM devices WHERE name=? AND token_hash=? AND revoked=0', name, token).length > 0
  const publishedRoute = p => published(p.sender, p.sender_session, true) && published(p.target, p.target_session, true)
  const visible = p => active(p.target, p.target_generation) && (p.delivered != null || publishedRoute(p))

  if (method === 'POST' && path === PROBE_PATH) {
    if (!hasFields(data, ['id', 'peer', 'session']) || !validId(data.id) || !validName(data.session, 64) ||
        !hasFields(data.peer, ['device', 'session']) || !validName(data.peer.device, 32) || !validName(data.peer.session, 64) ||
        data.peer.device === device) throw new Fail(400, 'invalid onboarding probe')
    const { id, peer, session } = data
    return relay.ctx.storage.transactionSync(() => {
      const [existing] = liveRows(id)
      if (existing) {
        if (existing.sender !== device || existing.sender_generation !== generation || existing.sender_session !== session ||
            existing.target !== peer.device || existing.target_session !== peer.session)
          throw new Fail(409, 'probe id already used')
        if (!visible(existing)) throw new Fail(404, 'probe peer is unavailable')
        return receipt(existing)
      }
      if (!published(device, session, true)) throw new Fail(409, 'publish the sending session before requesting a probe')
      const [target] = rows('SELECT token_hash FROM devices WHERE name=? AND revoked=0', peer.device)
      if (!target || !published(peer.device, peer.session, true)) throw new Fail(404, 'probe peer is not published')
      purgeProbes(sql, now)
      if (rows('SELECT count(*) AS n FROM onboarding_probes WHERE sender=? AND sender_generation=?', device, generation)[0].n >= MAX_DEVICE_PROBES ||
          rows('SELECT count(*) AS n FROM onboarding_probes WHERE target=? AND target_generation=?', peer.device, target.token_hash)[0].n >= MAX_DEVICE_PROBES ||
          rows('SELECT count(*) AS n FROM onboarding_probes')[0].n >= MAX_PROBES)
        throw new Fail(429, 'onboarding probe limit reached; wait for probes to expire')
      sql.exec(`INSERT INTO onboarding_probes (id, sender, sender_generation, sender_session,
        target, target_generation, target_session, created, expires) VALUES (?,?,?,?,?,?,?,?,?)`,
        id, device, generation, session, peer.device, target.token_hash, peer.session, now, now + TTL)
      return { status: 'queued', peer }
    })
  }

  if (method === 'GET' && path === PROBE_PATH + '/inbox') {
    return { probes: rows(`SELECT p.id, p.target_session AS session FROM onboarding_probes p
      JOIN sessions s ON s.device=p.target AND s.name=p.target_session AND s.listed=1
      JOIN sessions ss ON ss.device=p.sender AND ss.name=p.sender_session AND ss.listed=1
      JOIN devices d ON d.name=p.sender AND d.token_hash=p.sender_generation AND d.revoked=0
      WHERE p.target=? AND p.target_generation=? AND p.delivered IS NULL AND p.expires>?
      ORDER BY p.created, p.id LIMIT ?`, device, generation, now, PAGE) }
  }

  if (method === 'POST' && path === PROBE_PATH + '/ack') {
    if (!hasFields(data, ['id', 'session']) || !validId(data.id) || !validName(data.session, 64))
      throw new Fail(400, 'invalid onboarding acknowledgement')
    return relay.ctx.storage.transactionSync(() => {
      const [p] = liveRows(data.id)
      if (!p || p.target !== device || p.target_generation !== generation || p.target_session !== data.session)
        throw new Fail(404, 'probe not found')
      if (p.delivered == null) {
        if (!publishedRoute(p) || !active(p.sender, p.sender_generation))
          throw new Fail(404, 'probe not found')
        sql.exec('UPDATE onboarding_probes SET delivered=? WHERE id=?', now, data.id)
        p.delivered = now
      }
      return receipt(p)
    })
  }

  if (method === 'GET' && path.startsWith(PROBE_PATH + '/')) {
    const id = path.slice(PROBE_PATH.length + 1)
    if (validId(id)) {
      const [p] = liveRows(id)
      if (p && p.sender === device && p.sender_generation === generation && visible(p)) return receipt(p)
    }
  }
  throw new Fail(404, 'probe not found')
}
