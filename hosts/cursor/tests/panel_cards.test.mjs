// Run with node --test. Stub only the DOM and Cursor's native MCP host.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';

const chat = '2f0c8d1e-55aa-4b1c-9d0e-0123456789ab';
const message = (fields, status, seq) => ({id: String(seq), seq, status, sender: 'raw@machine', to: chat,
  receivedAt: 1, preview: 'note', body: 'note', ...fields});
const cases = [
  [{displaySender: '友好署名', origin: {displayName: 'older name', sender: 'older sender', device: 'win', space: 'team'}}, '友好署名', /Machine: win · Space: team$/],
  [{displaySender: ' ', origin: {displayName: '旧设备名', sender: 'older sender', device: 'win'}}, '旧设备名', /Machine: win$/],
  [{origin: {sender: 'legacy short name', device: 'win', space: 'legacy'}}, 'legacy short name', /Machine: win · Space: legacy$/],
];

class Element {
  constructor(tag) { this.tagName = tag.toUpperCase(); }
  children = [];
  listeners = {};
  className = '';
  title = '';
  value = '';
  set textContent(v) { this.children = v ? [String(v)] : []; }
  get textContent() { return this.children.map(child => child instanceof Element ? child.textContent : String(child)).join(''); }
  addEventListener(kind, fn) { this.listeners[kind] = fn; }
  setAttribute(k, v) { this[k] = v; }
  append(...kids) { this.children.push(...kids); }
  replaceChildren(...kids) { this.children = kids; }
  contains(node) { return node === this || this.children.some(child => child instanceof Element && child.contains(node)); }
  click() { if (!this.disabled) return this.onclick?.() ?? this.listeners.click?.(); }
}
const find = (root, pred) => root instanceof Element ? [root, ...root.children.flatMap(child => find(child, pred))].filter(pred) : [];
const withClass = (root, name) => find(root, node => node.className.split(' ').includes(name));

async function launch(_host, messages, {snapshotFields = {}, fetchResult, unaddressed = [], nativeMessage = () => ({}), standalone = false, sideKey, side = false, theme, clipboard} = {}) {
  const html = readFileSync(new URL('../panel.html', import.meta.url), 'utf8');
  const script = html.match(/<script>([\s\S]+?)<\/script>/)[1];
  const root = new Element('div');
  const calls = [], intervals = [], deadlines = new Map(), listeners = new Map();
  let lastDeadline = 0;
  const document = {createElement: tag => new Element(tag), getElementById: () => root, body: new Element('body'), documentElement: new Element('html')};
  const window = {addEventListener(kind, fn) { listeners.set(kind, fn); }};
  const space = {space: 'team', device: 'my-machine', me: {role: 'member'}, machines: []};
  const snapshot = {messages, otherSessions: [], unaddressed, auto: {state: 'off'}, spaces: ['team'], session: {threadId: chat, name: 'test chat', visibility: 'local'}, ...snapshotFields};
  const resultFor = (name, args) => {
    calls.push({name, args});
    const data = {inbox_list: snapshot, inbox_team: {team: {spaces: [space]}}, inbox_reserve: {message:messages[0]}}[name] || {};
    return fetchResult?.(name, args) ?? data;
  };
  const post = data => listeners.get('message')({source:window.parent, data:{jsonrpc:'2.0', ...data}});
  window.parent = standalone ? window : {postMessage(msg) {
    calls.push({name:msg.method, args:msg.params});
    if (!msg.id) return;
    if (msg.method === 'ui/message') {
      const result = nativeMessage(msg.params);
      if (result) queueMicrotask(() => post({id:msg.id, result}));
    } else if (msg.method === 'ui/initialize') queueMicrotask(() => post({id:msg.id,result:{hostContext:{theme}}}));
    else Promise.resolve(resultFor(msg.params.name,msg.params.arguments)).then(result =>
      post({id:msg.id, result:result.isError ? result : {structuredContent:result}}));
  }};
  if (sideKey !== undefined) window.location = {pathname:'/inbox', hash:'#'+sideKey, search:'?chat='+chat};
  const fetch = async (url, {headers, body}) => {
    assert.match(sideKey || '', /^[0-9a-f]{64}$/, 'No standalone data channel');
    assert.equal(url, '/rpc');
    assert.equal(headers['X-Inbox-Key'], sideKey);
    const {name, arguments: args} = JSON.parse(body);
    const result = await resultFor(name, args);
    return {ok:true, status:200, json: async () => result.isError ? result : {structuredContent:result}};
  };
  runInNewContext(script, {window, document, navigator: {clipboard}, fetch, AbortController, URLSearchParams, TextEncoder,
    setInterval(fn) { intervals.push(fn); }, clearInterval() {},
    setTimeout(fn) { deadlines.set(++lastDeadline, fn); return lastDeadline; }, clearTimeout(id) { deadlines.delete(id); }});
  const settle = () => new Promise(resolve => setImmediate(resolve));
  await settle();
  if (!standalone) {
    post({method:'ui/notifications/tool-result',params:{structuredContent:{chat, side}}});
    await settle();
  }
  return {root, document, calls, html, post, settle, intervals, deadlines, listeners, snapshot};
}

test('Cursor uses human-readable senders and passive badges in waiting and recent', async () => {
  const fixtures = [...cases, [{sender: '😀'.repeat(40), origin: {device: 'relay'}}, '😀'.repeat(35) + '…', null]];
  const {root, html} = await launch('cursor', fixtures.flatMap(([fields], i) => [message(fields, 'pending', i), message(fields, 'submitted', i+4)]));
  find(root, el => el.tagName === 'BUTTON' && el.textContent === '▼')[0].click();
  const rendered = withClass(root, 'message-sender');
  const sources = withClass(root, 'message-source');
  for (const [, expected, badge] of fixtures) {
    assert.equal(rendered.filter(el => el.textContent === expected).length, 2);
    if (badge) assert.equal(sources.filter(el => badge.test(el.textContent)).length, 2);
  }
  assert.equal(sources.length, 6);
  assert.ok(sources.every(el => el.tagName === 'SPAN' && !el.onclick && !el.listeners.click));
  assert.doesNotMatch(root.textContent, /raw@machine|↗|older name|older sender/);
  assert.match(html, /\.message-sender\{[^}]*max-width:100%[^}]*text-overflow:ellipsis/);
});

test('Cursor validates the UTF-8 byte budget before calling the relay', async () => {
  const {root, calls} = await launch('cursor', []);
  find(root, el => el.tagName === 'BUTTON' && el.textContent === 'Settings')[0].click();
  const field = () => find(root, el => el.tagName === 'DIV' && el.children[0]?.textContent === 'Display name' && el.children.length === 3)[0];
  const save = name => {
    const [input] = find(field(), el => el.tagName === 'INPUT');
    input.value = name;
    return find(field(), el => el.tagName === 'BUTTON')[0].click();
  };
  save('机'.repeat(22));
  assert.match(root.textContent, /at most 64 UTF-8 bytes/);
  assert.ok(!calls.some(call => call.name === 'inbox_relay'));
  await save('机'.repeat(21) + 'a');
  assert.deepEqual(calls.filter(call => call.name === 'inbox_relay').map(call => call.args.args[0]), ['机'.repeat(21) + 'a']);
});

const byButton = (root, title) => find(root, el => el.tagName === 'BUTTON' && el.textContent === title)[0];

test('Invite says below the button that it is working, then that the invite was copied', async () => {
  let release, asked = 0, works = true;
  const copies = [];
  const gate = new Promise(resolve => { release = resolve; });
  const team = {spaces: [{space: 'team', device: 'my-machine', me: {role: 'master'}, machines: []}]};
  const {root, settle} = await launch('cursor', [], {fetchResult: (name, args) => {
    if (name === 'inbox_team') return {team};
    if (name !== 'inbox_relay') return undefined;
    asked++;
    return gate.then(() => ({invite: {message: 'SECRET-' + args.args[0]}}));
  }, clipboard: {writeText: async text => { if (!works) throw new Error('not allowed'); copies.push(text); }}});
  byButton(root, 'Team').click(); await settle();
  byButton(root, 'Invite').click(); await settle();
  assert.match(root.textContent, /Making an invite…/);
  byButton(root, 'Invite').click(); await settle();                      // an impatient second press
  release(); await settle(); await settle();
  assert.equal(asked, 1);
  const card = () => find(root, el => el.role === 'status')[0];
  assert.match(card().textContent, /✓ Invite copied.*Works once, for 24 hours/);
  assert.doesNotMatch(root.textContent, /SECRET/);
  works = false;
  byButton(root, 'Copy again').click(); await settle();                  // the same invite, not another one
  assert.match(card().textContent, /copy the invite by hand:SECRET-member/);
  assert.deepEqual([copies, asked], [['SECRET-member'], 1]);
  byButton(root, 'Done').click();
  assert.equal(card(), undefined);
});

test('Cursor standalone panel fails closed without fetching or opening a listener', async () => {
  const {root, calls, intervals} = await launch('cursor', [], {standalone: true});
  assert.match(root.textContent, /Standalone access is unavailable/);
  assert.equal(calls.length, 0);
  assert.equal(intervals.length, 0);
});

test('A later tool result cannot rebind an open Cursor panel', async () => {
  const {root, post, settle, intervals, calls} = await launch('cursor', []);
  post({method:'ui/notifications/tool-result', params:{structuredContent:{chat:'another-chat'}}});
  intervals[0](); await settle();
  assert.ok(calls.filter(call => call.name === 'inbox_list').length > 1);
  assert.ok(calls.filter(call => call.name === 'inbox_list').every(call => call.args.chat === chat));
  assert.match(root.textContent, /test chat/);
});

test('Cursor keeps Auto on when a reservation fails: nothing was sent, the message still waits', async () => {
  const {root, calls} = await launch('cursor', [message({}, 'pending', 1)], {
    snapshotFields:{auto:{state:'active', cutoff:0, epoch:12}},
    fetchResult(name) { if (name === 'inbox_reserve') return {isError:true, content:[{type:'text', text:'Host request timed out'}]}; },
  });
  assert.equal(calls.filter(call => call.name === 'inbox_reserve').length, 1, 'one try per read, not a loop');
  assert.ok(!calls.some(call => ['ui/message', 'auto_disable', 'inbox_finish'].includes(call.name)));
  assert.match(root.textContent, /It still waits here/);
});

for (const phase of ['reserve', 'check_auto_handoff']) {
  test(`Cursor never sends when Manual is confirmed while Auto awaits ${phase}`, async () => {
    const msg = message({}, 'pending', 1);
    let release;
    const grant = {state:'active', cutoff:0, epoch:12}, off = {state:'off'};
    let mode = grant;
    const {root, calls, settle} = await launch('cursor', [msg], {
      snapshotFields:{auto:grant},
      fetchResult(name) {
        if (name === 'inbox_list') return {...snapshotData(), auto:mode};
        if (name === 'inbox_'+phase) return new Promise(resolve => {release=resolve;});
        if (name === 'auto_disable') { mode=off; return {auto:off}; }
      },
    });
    function snapshotData() {
      return {messages:[msg], otherSessions:[], unaddressed:[], spaces:['team'], session:{threadId:chat,name:'test chat',visibility:'local'}};
    }
    assert.equal(typeof release, 'function');
    await byButton(root, '○ Manual').click(); await settle();
    assert.ok(byButton(root, '◉ Manual'));
    release(phase === 'reserve' ? {message:msg} : {checked:true}); await settle(); await settle();
    assert.ok(!calls.some(call => call.name === 'ui/message'));
    assert.deepEqual(calls.filter(call => call.name==='inbox_finish').map(call => call.args.status), ['unknown']);
    assert.equal(calls.filter(call => call.name==='auto_disable').length, 1);
    assert.ok(byButton(root, '◉ Manual'));
  });
}

for (const [label, result] of [['rejects structured host refusal', {isError:true}], ['times out if the host drops the reply', null], ['accepts the MCP result object', {}]]) {
  test(`Cursor ${label} without resending`, async () => {
    const {root, calls, deadlines, settle} = await launch('cursor', [message({}, 'pending', 1)], {nativeMessage: () => result});
    const sent = byButton(root,'Deliver').click();
    await settle();
    if (!result) for (const expire of deadlines.values()) expire();
    await sent;
    await settle();
    assert.equal(calls.filter(call => call.name === 'ui/message').length, 1);
    assert.deepEqual(calls.filter(call => call.name === 'inbox_finish').map(call => call.args.status), [result && !result.isError ? 'submitted' : 'unknown']);
  });
}

const sideKey = 'ab'.repeat(32);

test('Beside the chat the page shows the full inbox and Deliver only approves', async () => {
  const views = {panel:true, side:true};
  const {root, calls, document} = await launch('cursor', [message({}, 'pending', 1)], {standalone:true, sideKey, snapshotFields:{views, theme:'dark', auto:{state:'active', cutoff:0, epoch:3}}});
  assert.ok(byButton(root, 'Team'));
  assert.ok(!byButton(root, 'Show less'));
  assert.equal(document.documentElement['data-theme'], 'dark');
  await byButton(root, 'Deliver').click();
  assert.deepEqual(calls.filter(call => call.name === 'inbox_approve').map(call => call.args), [{id:'1', chat}]);
  assert.ok(!calls.some(call => /reserve|ui\/message/.test(call.name)));
  assert.match(root.textContent, /Going into the chat now/);
});

test('The page says when nothing can wake the chat, and stays closed without a key', async () => {
  const {root} = await launch('cursor', [], {standalone:true, sideKey, snapshotFields:{views:{panel:false, side:true}}});
  assert.match(root.textContent, /Nothing can wake this chat now/);
  const closed = await launch('cursor', [], {standalone:true, sideKey:'nonsense'});
  assert.match(closed.root.textContent, /Standalone access is unavailable/);
  assert.equal(closed.calls.length, 0);
});

test('With a page beside the chat only a bar stays in it; it delivers and passes on the theme', async () => {
  const msg = message({approvedBy:chat}, 'pending', 1);
  const {root, calls, document} = await launch('cursor', [msg], {side:true, theme:'dark', snapshotFields:{views:{panel:true, side:false}}});
  assert.ok(byButton(root, 'Show here'));
  assert.ok(!byButton(root, 'Team'));
  assert.equal(document.documentElement['data-theme'], 'dark');
  assert.ok(calls.filter(call => call.name === 'inbox_list').every(call => call.args.theme === 'dark'));
  assert.equal(calls.filter(call => call.name === 'ui/message').length, 1);
});

test('A failed read warns, and the warning goes away when the inbox reads again', async () => {
  let down = false;
  const ui = await launch('cursor', [message({}, 'pending', 1)], {
    fetchResult: name => down && name === 'inbox_list' ? {isError:true, content:[{text:'bridge down'}]} : undefined});
  const poll = async () => { for (const fn of ui.intervals) fn(); await ui.settle(); };
  down = true; await poll(); await poll();
  assert.match(ui.root.textContent, /Can't read the inbox/);
  down = false; await poll();
  assert.doesNotMatch(ui.root.textContent, /Can't read the inbox/);
  assert.match(ui.root.textContent, /note/);
});
