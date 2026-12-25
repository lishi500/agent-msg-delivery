import assert from 'node:assert/strict'
import { DatabaseSync } from 'node:sqlite'
import { test } from 'node:test'
import { Relay } from '../src/index.js'

test('directory expires a published online sample without a new publication or device heartbeat', () => {
  const db = new DatabaseSync(':memory:')
  const observedAt = 1_800_000_000
  const dateNow = Date.now
  let at = observedAt
  Date.now = () => at * 1000
  try {
    db.exec(`CREATE TABLE devices (name TEXT, display_name TEXT, last_seen REAL, role TEXT, revoked INTEGER, observed TEXT);
      CREATE TABLE sessions (device TEXT, name TEXT, host TEXT, updated REAL NOT NULL,
        summary TEXT, state TEXT, front INTEGER, listed INTEGER, seen REAL);
      INSERT INTO devices VALUES ('device', 'Device', ${observedAt - 600}, 'member', 0, NULL);
      INSERT INTO sessions VALUES ('device', 'live-session', 'dsh', ${observedAt}, '', 'online', 1, 1, ${observedAt});
      INSERT INTO sessions VALUES ('device', 'bad-legacy-clock', 'dsh', ${observedAt - 3600}, '', 'online', 0, 1, ${observedAt});`)
    const relay = { rows: sql => db.prepare(sql).all() }
    const directory = () => Relay.prototype.directory.call(relay).devices[0]
    const live = () => directory().sessions.find(s => s.name === 'live-session')
    assert.equal(live().state, 'online')
    at += 119
    assert.equal(live().state, 'online')
    at += 1
    assert.equal(live().state, 'away')
    assert.equal(live().seen, observedAt)
    assert.equal(directory().frontDesk, 'live-session')
    assert.equal(directory().lastSeen, observedAt - 600)
    const bad = directory().sessions.find(s => s.name === 'bad-legacy-clock')
    assert.equal(bad.state, 'unknown')
    assert.equal(bad.seen, null)
  } finally {
    Date.now = dateNow
    db.close()
  }
})

test('a publication without news writes one row, whatever the number of sessions', () => {
  const db = new DatabaseSync(':memory:')
  const dateNow = Date.now
  let at = 1_800_000_000
  Date.now = () => at * 1000
  try {
    db.exec(`CREATE TABLE devices (name TEXT PRIMARY KEY, display_name TEXT, last_seen REAL, role TEXT, revoked INTEGER, observed TEXT);
      CREATE TABLE sessions (device TEXT, name TEXT, host TEXT, updated REAL NOT NULL,
        summary TEXT, state TEXT, front INTEGER, listed INTEGER, seen REAL, PRIMARY KEY (device, name));
      INSERT INTO devices VALUES ('device', 'Device', 0, 'member', 0, NULL), ('other', 'Other', 0, 'member', 0, NULL);
      INSERT INTO sessions VALUES ('other', 's0', 'x', 1, '', '', 0, 1, 1);`)
    let written = 0
    const relay = {
      rows: (sql, ...args) => db.prepare(sql).all(...args),
      sql: { exec: (sql, ...args) => { written += Number(db.prepare(sql).run(...args).changes) } },
      ctx: { storage: { transactionSync: work => work() } },
    }
    const sessions = Array.from({ length: 11 }, (_, i) => ({ name: `s${i}`, host: 'claude', summary: `job ${i}`, front: i === 0 }))
    const publish = items => {
      written = 0
      assert.equal(Relay.prototype.putSessions.call(relay, 'device', { sessions: items.map(s => ({ ...s, seen: at })) }).count, items.length)
      return written
    }
    const device = () => Relay.prototype.directory.call(relay).devices.find(d => d.name === 'device')
    assert.equal(publish(sessions), 12)
    for (let minute = 0; minute < 5; minute++) {
      at += 60
      assert.equal(publish(sessions), 1)
    }
    at += 100
    assert.equal(device().sessions.length, 11)
    assert.ok(device().sessions.every(s => s.state === 'online' && s.seen === at - 100))
    assert.equal(device().lastSeen, at - 100)
    at += 20
    assert.ok(device().sessions.every(s => s.state === 'away'))

    // One new summary, the front desk moved to another session, one session gone.
    const changed = sessions.slice(0, 10).map((s, i) => ({ ...s, front: i === 1, summary: i === 2 ? 'new job' : s.summary }))
    assert.equal(publish(changed), 5)
    assert.equal(device().frontDesk, 's1')
    assert.equal(device().sessions.find(s => s.name === 's2').summary, 'new job')
    assert.equal(device().sessions.length, 10)
    assert.equal(publish([]), 11)
    assert.deepEqual(device().sessions, [])
    assert.equal(db.prepare("SELECT count(*) n FROM sessions WHERE device='other'").get().n, 1)
  } finally {
    Date.now = dateNow
    db.close()
  }
})
