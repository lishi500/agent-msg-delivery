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
    db.exec(`CREATE TABLE devices (name TEXT, display_name TEXT, last_seen REAL, role TEXT, revoked INTEGER);
      CREATE TABLE sessions (device TEXT, name TEXT, host TEXT, updated REAL NOT NULL,
        summary TEXT, state TEXT, front INTEGER, listed INTEGER, seen REAL);
      INSERT INTO devices VALUES ('device', 'Device', ${observedAt - 600}, 'member', 0);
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
