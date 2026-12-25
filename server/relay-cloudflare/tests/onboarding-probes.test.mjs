import assert from 'node:assert/strict'
import { DatabaseSync } from 'node:sqlite'
import { test } from 'node:test'
import { handleProbe, initProbes, PROBE_PATH, purgeProbes } from '../src/onboarding-probes.js'

class Failure extends Error {
  constructor(status, message) { super(message); this.status = status }
}

function fixture() {
  const db = new DatabaseSync(':memory:')
  db.exec(`CREATE TABLE devices (name TEXT PRIMARY KEY, token_hash TEXT, revoked INTEGER);
    CREATE TABLE sessions (device TEXT, name TEXT, listed INTEGER, PRIMARY KEY (device, name));
    INSERT INTO devices VALUES ('sender', 'synthetic-sender-generation', 0), ('receiver', 'synthetic-receiver-generation', 0);
    INSERT INTO sessions VALUES ('sender', 'sender-session', 1), ('receiver', 'receiver-session', 1);`)
  const sql = { exec: (query, ...args) => { if (args.length) db.prepare(query).run(...args); else db.exec(query) } }
  initProbes(sql)
  const relay = {
    sql,
    rows: (query, ...args) => db.prepare(query).all(...args),
    ctx: { storage: { transactionSync(fn) {
      db.exec('BEGIN')
      try { const result = fn(); db.exec('COMMIT'); return result }
      catch (error) { db.exec('ROLLBACK'); throw error }
    } } },
  }
  const call = (method, suffix = '', data = null, device = 'sender', now = 1) =>
    handleProbe(relay, { device, generation: `synthetic-${device}-generation` }, method, PROBE_PATH + suffix, data, now, Failure)
  const probe = number => ({ id: number.toString(16).padStart(12, '0'), session: 'sender-session', peer: { device: 'receiver', session: 'receiver-session' } })
  return { db, sql, call, probe }
}

test('bounded per-device retention and 32-item queued pages', () => {
  const { db, call, probe } = fixture()
  try {
    for (let i = 0; i < 128; i++) assert.equal(call('POST', '', probe(i)).status, 'queued')
    assert.throws(() => call('POST', '', probe(128)), { status: 429 })
    // A retry is independent of capacity, and an ACK advances the page without erasing idempotency.
    assert.equal(call('POST', '', probe(0)).status, 'queued')
    const first = call('GET', '/inbox', null, 'receiver').probes
    assert.equal(first.length, 32)
    assert.equal(first[0].id, probe(0).id)
    assert.equal(call('POST', '/ack', first[0], 'receiver').status, 'delivered')
    assert.equal(call('GET', '/inbox', null, 'receiver').probes[0].id, probe(1).id)
    assert.equal(call('POST', '', probe(0)).status, 'delivered')
    // Receipts count toward the limit until they expire.
    assert.throws(() => call('POST', '', probe(128)), { status: 429 })
  } finally { db.close() }
})

test('expires at the TTL boundary and purges receipts without affecting normal messages', () => {
  const { db, sql, call, probe } = fixture()
  try {
    db.exec("CREATE TABLE messages (id TEXT PRIMARY KEY); INSERT INTO messages VALUES ('ordinary-inbox-message');")
    const data = probe(1)
    call('POST', '', data)
    assert.equal(call('GET', '/' + data.id, null, 'sender', 900).status, 'queued')
    assert.throws(() => call('GET', '/' + data.id, null, 'sender', 901), { status: 404 })
    assert.equal(call('GET', '/inbox', null, 'receiver', 901).probes.length, 0)
    assert.throws(() => call('POST', '/ack', { id: data.id, session: 'receiver-session' }, 'receiver', 901), { status: 404 })
    purgeProbes(sql, 901)
    assert.equal(db.prepare('SELECT count(*) n FROM onboarding_probes').get().n, 0)
    assert.equal(db.prepare('SELECT id FROM messages').get().id, 'ordinary-inbox-message')
    assert.equal(call('POST', '', data, 'sender', 901).status, 'queued')
  } finally { db.close() }
})
