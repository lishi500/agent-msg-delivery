// The relay's two web pages. Static HTML; their scripts call the /v1 API. Everything from the relay is put on the
// page as text (textContent), never as HTML. The Worker serves them with a CSP that allows only this nonce.

const STYLE = `
:root { --bg: #f7f7f5; --card: #fff; --text: #1d1d1b; --muted: #6b6b66; --line: #e3e2dc; --accent: #2f5bd3;
  --accent-text: #fff; --danger: #b3261e; --ok: #1e7a3c; --badge: #eef0f6; color-scheme: light; }
@media (prefers-color-scheme: dark) { :root { --bg: #161615; --card: #1f1f1d; --text: #ecebe6; --muted: #a09f98;
  --line: #34332f; --accent: #7d9bff; --accent-text: #111; --danger: #ff8a80; --ok: #6fd391; --badge: #2a2c35;
  color-scheme: dark; } }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font: 15px/1.5 -apple-system, BlinkMacSystemFont,
  "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
main { max-width: 920px; margin: 0 auto; padding: 24px 16px 64px; }
h1 { font-size: 22px; margin: 0 0 4px; } h2 { font-size: 17px; margin: 0 0 12px; }
.sub { color: var(--muted); margin: 0 0 20px; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 16px; margin: 0 0 16px; }
.row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
table { width: 100%; border-collapse: collapse; }
th, td { text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { font-weight: 600; color: var(--muted); font-size: 13px; }
.scroll { overflow-x: auto; }
button { font: inherit; border: 1px solid var(--line); background: var(--card); color: var(--text); border-radius: 7px;
  padding: 5px 11px; cursor: pointer; }
button.primary { background: var(--accent); color: var(--accent-text); border-color: var(--accent); }
button.danger { color: var(--danger); }
button:disabled { opacity: .5; cursor: default; }
input, select, textarea { font: inherit; color: var(--text); background: var(--bg); border: 1px solid var(--line);
  border-radius: 7px; padding: 6px 9px; }
textarea { width: 100%; min-height: 220px; font: 12.5px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.badge { display: inline-block; font-size: 12px; padding: 1px 8px; border-radius: 99px; background: var(--badge); }
.badge.master { background: var(--accent); color: var(--accent-text); }
.muted { color: var(--muted); } .small { font-size: 13px; }
.msg { padding: 10px 12px; border-radius: 8px; margin: 0 0 16px; border: 1px solid var(--line); background: var(--card); }
.msg.error { border-color: var(--danger); color: var(--danger); } .msg.ok { border-color: var(--ok); color: var(--ok); }
code { font: 13px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; background: var(--badge); padding: 1px 5px;
  border-radius: 4px; }
ol { padding-left: 20px; } li { margin: 4px 0; }
.hidden { display: none; }
.between { justify-content: space-between; } .mb8 { margin: 0 0 8px; } .mt12 { margin-top: 12px; }
.mt20 { margin-top: 20px; } .wide { min-width: 240px; }
`

const COMMON = `
const $ = sel => document.querySelector(sel)
function el(tag, attrs, ...kids) {
  const node = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'onclick' || k === 'onchange') node.addEventListener(k.slice(2), v)
    else if (k === 'class') node.className = v
    else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? '' : v)
  }
  for (const kid of kids.flat()) if (kid !== null && kid !== undefined && kid !== false)
    node.append(kid instanceof Node ? kid : document.createTextNode(String(kid)))
  return node
}
function say(text, kind) {
  const box = $('#say')
  box.className = 'msg ' + (kind || '')
  box.textContent = text
  box.classList.toggle('hidden', !text)
  if (text) window.scrollTo({ top: 0, behavior: 'smooth' })
}
const when = t => t ? new Date(t * 1000).toLocaleString() : '-'
async function copy(text) {
  try { await navigator.clipboard.writeText(text); return true } catch { return false }
}
`

export function joinPage(nonce) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer">
<title>Agent Msg Delivery invite</title><style nonce="${nonce}">${STYLE}</style></head><body><main>
<h1>Agent Msg Delivery invitation</h1>
<p class="sub" id="lead">Checking the invite…</p>
<div id="say" class="msg hidden"></div>
<section class="card hidden" id="ok">
  <h2>What to do</h2>
  <ol>
    <li>Copy the message below.</li>
    <li>Paste it to your coding agent (Claude Code, Codex, Cursor…) on the machine that should join.
      It sets everything up and asks you for a machine name and a display name.</li>
  </ol>
  <p class="small muted">把下面整段复制给你电脑上的 coding agent，它会自己完成配置，并问你机器名和显示名。</p>
  <div class="row mb8"><button class="primary" id="copy">Copy message</button>
    <span class="small muted" id="copied"></span></div>
  <textarea id="text" readonly></textarea>
  <p class="small muted">The invite works once. Keep it private: whoever uses it first joins.</p>
</section>
</main><script nonce="${nonce}">${COMMON}
(async () => {
  const code = location.hash.slice(1)
  if (!/^[0-9a-f]{32}$/.test(code)) {
    $('#lead').textContent = ''
    return say('This link has no invite in it. Ask whoever invited you for the whole link.', 'error')
  }
  const res = await fetch('/v1/invite-info', { method: 'POST', redirect: 'error', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ invite: code }) })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    $('#lead').textContent = ''
    return say(res.status === 429 ? data.error : 'This invite is unknown, already used or expired. Ask for a new one.', 'error')
  }
  $('#lead').textContent = 'From ' + data.fromLabel + ', to join as ' + data.role + '. Expires ' + when(data.expires) + '.'
  $('#text').value = data.message
  $('#ok').classList.remove('hidden')
  $('#text').addEventListener('focus', e => e.target.select())
  $('#copy').addEventListener('click', async () => {
    $('#copied').textContent = (await copy(data.message)) ? 'Copied.' : 'Select the text below and copy it.'
  })
})()
</script></body></html>`
}

export function adminPage(nonce, maxDisplayNameBytes) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer">
<title>Agent Msg Delivery relay</title><style nonce="${nonce}">${STYLE}</style></head><body><main>
<div class="row between"><h1>Agent Msg Delivery relay</h1>
  <button id="logout" class="hidden">Sign out</button></div>
<p class="sub" id="lead"></p>
<div id="say" class="msg hidden"></div>
<div id="app"></div>
</main><script nonce="${nonce}">${COMMON}
const KEY = 'agent-msg-web'
let session = null
try { session = JSON.parse(sessionStorage.getItem(KEY) || 'null') } catch {}

async function api(method, path, body) {
  const current = session
  if (!current) throw new Error('signed out')
  const res = await fetch(path, { method, redirect: 'error', headers: { 'Content-Type': 'application/json',
    Authorization: 'Bearer ' + current.token }, body: body ? JSON.stringify(body) : undefined })
  const data = await res.json().catch(() => ({}))
  if (session !== current) throw new Error('signed out')
  if (res.status === 401) { signOut('Your web session ended. Run connector.py web again for a new link.'); throw new Error('signed out') }
  if (!res.ok) throw new Error(data.error || res.statusText)
  return data
}

function signOut(text, pending = false) {
  try { sessionStorage.removeItem(KEY) } catch {}
  session = null
  $('#app').replaceChildren()
  $('#logout').classList.add('hidden')
  $('#lead').textContent = ''
  say(text || (pending ? 'Signing out of the relay…' : 'Signed out.'), text ? 'error' : 'ok')
  showLoginHelp()
}

function showLoginHelp() {
  $('#app').replaceChildren(el('section', { class: 'card' },
    el('h2', {}, 'Sign in'),
    el('p', {}, 'On a machine in this relay, run this and open the link it prints (it works once, for 5 minutes):'),
    el('p', {}, el('code', {}, 'python3 ~/.agent-msg-delivery/core/connector.py web')),
    el('p', { class: 'small muted' }, 'Windows: python %USERPROFILE%\\\\.agent-msg-delivery\\\\core\\\\connector.py web. ' +
      'The page then manages the relay as that machine, with its role, for one hour.')))
}

async function act(text, fn) {
  if (text && !confirm(text)) return
  try { const out = await fn(); await render(); return out } catch (error) { if (error.message !== 'signed out') say(error.message, 'error') }
}

function roleBadge(role) { return el('span', { class: 'badge ' + role }, role) }

async function render() {
  const current = session
  const [me, dir] = await Promise.all([api('GET', '/v1/me'), api('GET', '/v1/directory')])
  if (session !== current) return
  const rank = { member: 1, admin: 2, master: 3 }
  const mine = rank[me.role]
  const label = d => d.displayName ? d.name + ' (' + d.displayName + ')' : d.name
  $('#lead').textContent = 'Signed in as ' + (me.displayName ? me.device + ' (' + me.displayName + ')' : me.device) + ', ' +
    me.role + '. ' + location.host + ' · session ends ' + when(session.expires)
  const parts = []

  if (me.handover) {
    const h = me.handover
    parts.push(el('section', { class: 'card' }, h.to === me.device
      ? el('div', { class: 'row' }, el('span', {}, h.from + ' offers to hand master over to this machine, until ' + when(h.expires) + '. '),
          el('button', { class: 'primary', onclick: () => act('Become master of this relay?', () => api('POST', '/v1/handover/accept')) }, 'Accept'))
      : el('div', { class: 'row' }, el('span', {}, 'You offered master to ' + h.to + ', until ' + when(h.expires) + '. '),
          el('button', { onclick: () => act(null, () => api('POST', '/v1/handover/cancel')) }, 'Cancel offer'))))
  }

  const nameInput = el('input', { value: me.displayName || '', placeholder: 'e.g. Alex\\'s laptop',
    'aria-label': 'Display name', 'aria-describedby': 'display-name-limit' })
  const nameLimit = el('span', { id: 'display-name-limit', class: 'small muted' },
    'Up to ${maxDisplayNameBytes} UTF-8 bytes after whitespace normalization. Leave blank to clear.')
  const saveName = () => act(null, async () => {
    const name = nameInput.value.split(/\\s+/u).filter(Boolean).join(' ')
    if (new TextEncoder().encode(name).length > ${maxDisplayNameBytes})
      throw new Error('Display name must be at most ${maxDisplayNameBytes} UTF-8 bytes')
    await api('PUT', '/v1/me', { displayName: name })
    say('Display name saved.', 'ok')
  })
  parts.push(el('section', { class: 'card' }, el('h2', {}, 'This machine'),
    el('div', { class: 'row' }, el('span', {}, me.device + ' '), roleBadge(me.role), el('span', { class: 'muted' }, ' display name:'), nameInput,
      el('button', { onclick: saveName }, 'Save')),
    nameLimit))

  const rows = dir.devices.map(d => {
    const actions = []
    const theirs = rank[d.role]
    if (d.name !== me.device) {
      if (me.role === 'master' && d.role !== 'master') {
        actions.push(d.role === 'member'
          ? el('button', { onclick: () => act('Make ' + label(d) + ' an admin? Admins invite and kick members.', () => api('POST', '/v1/role', { device: d.name, role: 'admin' })) }, 'Make admin')
          : el('button', { onclick: () => act('Make ' + label(d) + ' a member again?', () => api('POST', '/v1/role', { device: d.name, role: 'member' })) }, 'Make member'))
        actions.push(el('button', { onclick: () => act('Offer master to ' + label(d) + '? It must accept. You become an admin. The relay keeps running on the Cloudflare account that deployed it.', () => api('POST', '/v1/handover', { device: d.name })) }, 'Hand over master'))
      }
      if (mine >= rank.admin && theirs < mine)
        actions.push(el('button', { class: 'danger', onclick: () => act('Remove ' + label(d) + ' from the relay? Its name stays taken; it needs a new invite under another name to come back.', () => api('POST', '/v1/kick', { device: d.name })) }, 'Remove'))
    }
    return el('tr', {}, el('td', {}, el('strong', {}, d.name), d.name === me.device ? el('span', { class: 'muted' }, ' (this machine)') : null),
      el('td', {}, d.displayName || el('span', { class: 'muted' }, '-')), el('td', {}, roleBadge(d.role)),
      el('td', { class: 'small' }, when(d.lastSeen)), el('td', { class: 'small' }, String(d.sessions.length)),
      el('td', {}, el('div', { class: 'row' }, actions)))
  })
  parts.push(el('section', { class: 'card' }, el('h2', {}, 'Machines'),
    el('div', { class: 'scroll' }, el('table', {}, el('thead', {}, el('tr', {}, ['Name', 'Display name', 'Role', 'Last seen', 'Sessions', ''].map(h => el('th', {}, h)))),
      el('tbody', {}, rows))),
    el('p', { class: 'small muted' }, 'The master removes admins and members; admins remove members. Anyone can leave with connector.py leave.')))

  if (mine >= rank.admin) parts.push(await invitesCard(me))
  if (session === current) $('#app').replaceChildren(...parts)
}

async function invitesCard(me) {
  const { invites } = await api('GET', '/v1/invites')
  const role = el('select', {}, el('option', { value: 'member' }, 'member'), me.role === 'master' ? el('option', { value: 'admin' }, 'admin') : null)
  const hours = el('select', {}, [[1, '1 hour'], [24, '1 day'], [72, '3 days'], [168, '7 days']].map(([h, t]) => el('option', { value: h, selected: h === 24 }, t)))
  const note = el('input', { placeholder: 'their email or a note (optional)', maxlength: 200, class: 'wide' })
  const out = el('div', {})
  const create = el('button', { class: 'primary', onclick: async () => {
    try {
      const inv = await api('POST', '/v1/invites', { role: role.value, hours: Number(hours.value), note: note.value })
      out.replaceChildren(sendPanel(inv, note.value.trim()))
      note.value = ''
      list.replaceChildren(...inviteRows((await api('GET', '/v1/invites')).invites, me))
    } catch (error) { if (error.message !== 'signed out') say(error.message, 'error') }
  } }, 'Create invite')
  const list = el('tbody', {}, inviteRows(invites, me))
  return el('section', { class: 'card' }, el('h2', {}, 'Invite a machine'),
    el('div', { class: 'row' }, el('span', {}, 'Join as'), role, el('span', {}, 'valid for'), hours, note, create), out,
    el('h2', { class: 'mt20' }, 'Open invites'),
    el('div', { class: 'scroll' }, el('table', {}, el('thead', {}, el('tr', {}, ['Invite', 'Role', 'Note', 'From', 'Expires', ''].map(h => el('th', {}, h)))), list)))
}

function inviteRows(invites, me) {
  if (!invites.length) return [el('tr', {}, el('td', { colspan: 6, class: 'muted' }, 'None.'))]
  return invites.map(i => el('tr', {}, el('td', {}, el('code', {}, i.id)), el('td', {}, i.role), el('td', {}, i.note || '-'),
    el('td', {}, i.createdBy), el('td', { class: 'small' }, when(i.expires)),
    el('td', {}, me.role === 'master' || i.createdBy === me.device
      ? el('button', { class: 'danger', onclick: () => act('Cancel invite ' + i.id + '? Its code stops working.', () => api('POST', '/v1/invites/cancel', { id: i.id })) }, 'Cancel')
      : null)))
}

// Ways to send the invite, best first; the text box at the bottom always works.
function sendPanel(inv, note) {
  const email = /^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$/.test(note) ? note : ''
  const subject = 'Agent Msg Delivery invitation'
  const body = inv.message + '\\n\\nOr open this page for the same text: ' + inv.url
  const status = el('span', { class: 'small muted' })
  const ways = []
  if (navigator.share) ways.push(el('button', { onclick: async () => {
    try { await navigator.share({ title: subject, text: body }); status.textContent = 'Shared.' } catch {}
  } }, 'Share…'))
  ways.push(el('button', { onclick: () => { location.href = 'mailto:' + encodeURIComponent(email) + '?subject=' + encodeURIComponent(subject) + '&body=' + encodeURIComponent(body); status.textContent = 'Your email app should open with the invite.' } }, email ? 'Email ' + email : 'Email…'))
  ways.push(el('button', { onclick: async () => { status.textContent = (await copy(body)) ? 'Copied. Paste it anywhere private (chat, email).' : 'Copying is blocked here; select the text below.' } }, 'Copy message'))
  ways.push(el('button', { onclick: async () => { status.textContent = (await copy(inv.url)) ? 'Link copied. It opens a page with the same message.' : 'Copying is blocked here; select the link below.' } }, 'Copy link only'))
  const text = el('textarea', { readonly: true })
  text.value = body
  text.addEventListener('focus', () => text.select())
  return el('div', { class: 'card mt12' },
    el('p', {}, 'Invite ', el('code', {}, inv.id), ' for a ' + inv.role + ', until ' + when(inv.expires) + '. Send it privately; whoever receives it pastes the whole message to their coding agent, which does the rest.'),
    el('div', { class: 'row' }, ways, status),
    el('p', { class: 'small muted' }, 'Or copy it by hand:'), text)
}

$('#logout').addEventListener('click', async () => {
  const current = session
  if (!current) return
  // Clear sensitive UI/storage immediately; send only this Web session's credential to the same origin.
  signOut(null, true)
  const controller = new AbortController()
  const deadline = setTimeout(() => controller.abort(), 10000)
  try {
    const res = await fetch('/v1/web/logout', { method: 'POST', redirect: 'error', signal: controller.signal,
      headers: { Authorization: 'Bearer ' + current.token } })
    if (!res.ok && res.status !== 401) throw new Error('sign-out not confirmed')
    if (!session) say('Signed out.', 'ok')
  } catch {
    if (!session) say('Signed out locally. Relay sign-out could not be confirmed; the web grant may remain valid until it expires.', 'error')
  } finally { clearTimeout(deadline) }
})
;(async () => {
  const m = location.hash.match(/^#login=([A-Za-z0-9_-]{20,})$/)
  if (m) {
    history.replaceState(null, '', location.pathname)
    const res = await fetch('/v1/web/session', { method: 'POST', redirect: 'error', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ link: m[1] }) })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) { say(data.error || 'This login link does not work.', 'error'); return showLoginHelp() }
    session = data
    try { sessionStorage.setItem(KEY, JSON.stringify(data)) } catch {}
  }
  if (!session || session.expires * 1000 < Date.now()) return showLoginHelp()
  $('#logout').classList.remove('hidden')
  try { await render() } catch (error) { if (error.message !== 'signed out') say(error.message, 'error') }
})()
</script></body></html>`
}
