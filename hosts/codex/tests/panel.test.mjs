// MCP Apps bridge checks in a small DOM fixture. These tests do not emulate Codex's native tabs or pinning.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';
import { test } from 'node:test';

const html = readFileSync(new URL('../plugins/agent-inbox/panel.html', import.meta.url), 'utf8');
const js = html.match(/<script>([\s\S]*?)<\/script>/)[1];

function fixture(mode, toolResult, { hostContext = {}, hostCapabilities = {message:{text:{}}}, messageResult = {}, clock } = {}) {
  let listener;
  class Element {
    children = [];
    dataset = {};
    style = {};
    attributes = new Map();
    events = new Map();
    classList = { add() {}, remove() {}, toggle() {} };
    set textContent(text) { this.children = text === '' ? [] : [String(text)]; }
    get textContent() { return this.children.map(child => child instanceof Element ? child.textContent : String(child)).join(''); }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    setAttribute(name, value) { this.attributes.set(name, value); }
    removeAttribute(name) { this.attributes.delete(name); }
    addEventListener(name, fn) { this.events.set(name, fn); }
    querySelectorAll() { return []; }
    contains(node) { return this === node || this.children.some(child => child instanceof Element && child.contains(node)); }
    focus() {}
  }
  const nodes = new Map([...html.matchAll(/\bid="([^\"]+)"/g)].map(([, id]) => [id, new Element()]));
  const calls = [], timers = [];
  const parent = { postMessage(message) {
    calls.push(message);
    if (message.id === undefined) return;
    const respond = async () => {
      let result;
      if (message.method === 'ui/initialize') result = {hostContext,hostCapabilities};
      else if (message.method === 'tools/call') result = await toolResult?.(message.params.name, message.params.arguments);
      else if (message.method === 'ui/message') result = messageResult;
      else result = {};
      listener({source: parent, data:{jsonrpc:'2.0', id:message.id, result}});
    };
    queueMicrotask(respond);
  } };
  const lifecycle=new Map();
  const window = {parent, addEventListener(name, fn) { if (name === 'message') listener = fn; else lifecycle.set(name,fn); }};
  const document = {visibilityState:'visible',getElementById:id => nodes.get(id), createElement:() => new Element(), querySelectorAll:() => [], documentElement:new Element()};
  const realSetTimeout = setTimeout;
  runInNewContext(js.replace("/* AGENT_INBOX_SURFACE */ 'unknown'", JSON.stringify(mode)), {
    window, document, console, URL, TextEncoder, navigator:{}, setInterval:fn => timers.push(fn), clearInterval:() => {},
    setTimeout:(fn, delay) => realSetTimeout(fn, delay).unref(), clearTimeout, ...clock,
  });
  return {calls, nodes, timers, hide:()=>{document.visibilityState='hidden';lifecycle.get('visibilitychange')?.();},
    show:()=>{document.visibilityState='visible';lifecycle.get('visibilitychange')?.();}, close:()=>lifecycle.get('pagehide')?.(),
    tick:() => new Promise(resolve => setImmediate(resolve))};
}

const toolNames = calls => calls.filter(call => call.method === 'tools/call').map(call => call.params.name);
const button = (node, label) => node?.onclick && node.textContent === label ? node :
  node?.children?.map(child => button(child, label)).find(Boolean);
const elements = (node, match) => node && typeof node === 'object' ? [
  ...(match(node) ? [node] : []), ...node.children.flatMap(child => elements(child, match)),
] : [];
const cssClass = (node, name) => node.className?.split(' ').includes(name);
const waiting = { id:'one', seq:1, status:'pending', to:'codex-a', sender:'sender', preview:'Review this', body:'Review this', receivedAt:1 };
const snapshot = (status = 'pending') => ({structuredContent:{
  session:{threadId:'codex-a',name:'codex-a'}, auto:{state:'off'}, messages:[{...waiting,status}], unaddressed:[], otherSessions:[],
}});

test('a conversation panel has one tab bar and one Refresh; the queue in Codex is not called delivered', async () => {
  assert.match(html, /\[hidden\]\{display:none!important\}/);
  const f = fixture('thread', name => {
    if (name === 'inbox_team') return {structuredContent:{team:{joined:false,spaces:[],local:[]}}};
    const view = snapshot('submitted').structuredContent;
    return {structuredContent:{...view,messages:[{...view.messages[0],hostQueue:'q1'}]}};
  });
  await f.tick();
  assert.equal(f.nodes.get('tabs').hidden, true);
  assert.equal(f.nodes.get('refresh').hidden, false);
  assert.match(f.nodes.get('content').textContent, /Queued in Codex/);
  assert.doesNotMatch(f.nodes.get('content').textContent, /Delivered/);
  button(f.nodes.get('content'), 'Team').onclick();
  await f.tick();
  assert.equal(f.nodes.get('refresh').hidden, true);
  assert.equal(elements(f.nodes.get('content'), n => n.textContent === 'Refresh' && n.onclick).length, 1);
});

test('unidentified resource never reads or mutates a conversation', async () => {
  const f = fixture('unknown', () => assert.fail('unidentified surface called an inbox tool'));
  await f.tick();
  assert.deepEqual(toolNames(f.calls), []);
  assert.match(f.nodes.get('status').textContent, /Unknown panel resource identity/);
});

test('waiting, folded and expanded cards use text labels with separate machine and space metadata', async () => {
  const raw = 'raw-agent@machine.team (Original Label)';
  const long = '显示名'.repeat(100);
  const payload = {...waiting, sender:raw, displaySender:long, origin:{sender:'original-agent', displayName:'Older Name', device:'machine', space:'team'}};
  const f = fixture('thread', () => ({structuredContent:{...snapshot().structuredContent,
    messages:[payload, {...payload,id:'recent',seq:2,status:'submitted',displaySender:null},
      {...payload,id:'legacy',seq:3,displaySender:'',sender:raw,origin:{device:'machine',space:'team'}},
      {...payload,id:'origin',seq:4,displaySender:'',origin:{...payload.origin,displayName:''}}],
  }}));
  await f.tick();
  const content = f.nodes.get('content');
  const labels = () => elements(content,n => cssClass(n,'sender'));
  assert.deepEqual(labels().map(n => n.textContent),[long,'raw-agent','original-agent','Older Name']);
  assert.ok(labels().every(n => !n.onclick && n.title === n.textContent));
  assert.ok(!content.textContent.includes(raw));
  assert.ok(!content.textContent.includes('↗'));
  assert.ok(elements(content,n => cssClass(n,'message-meta')).every(n => /Machine: machine · Space: team/.test(n.textContent)));
  button(content,'Show message').onclick();
  assert.deepEqual(labels().map(n => n.textContent),[long,'raw-agent','original-agent','Older Name']);
  assert.ok(!content.textContent.includes(raw));
});

test('Team shows remote presence and opens only local waiting Codex conversations', async () => {
  const f=fixture('thread', name=>{
    if(name==='inbox_list')return snapshot();
    if(name==='inbox_team')return {structuredContent:{team:{now:2000,local:[
      {name:'local-one',pending:2,link:'codex://threads/next-id'},
      {name:'local-no-link',pending:1,link:'https://elsewhere.test'},
      {name:'nothing-waiting',pending:0,link:'codex://threads/idle'},
    ],desks:{team:{name:'previous',threadId:'other-id'}},spaces:[{space:'team',device:'mine',machines:[
      {name:'up',lastSeen:1980,displayName:'Online box'},{name:'away',lastSeen:1500},{name:'new'},
    ]}]}}};
    assert.fail('unexpected tool '+name);
  });
  await f.tick();const content=f.nodes.get('content');button(content,'Team').onclick();await f.tick();
  assert.match(content.textContent,/Current holder · previous/);
  assert.match(content.textContent,/Online box.*upOnline/);
  assert.match(content.textContent,/awayLast seen/);
  assert.match(content.textContent,/newLast seen never/);
  assert.match(content.textContent,/local-one · 2 waiting/);
  assert.match(content.textContent,/local-no-link · 1 waiting/);
  assert.doesNotMatch(content.textContent,/nothing-waiting/);
  const opens=elements(content,n=>n.onclick&&n.textContent==='Open');assert.equal(opens.length,1);
  await opens[0].onclick();assert.equal(f.calls.find(c=>c.method==='ui/open-link').params.url,'codex://threads/next-id');
});

test('Settings clears panel problems without making a server or delivery call', async () => {
  const f=fixture('thread',name=>{
    if(name==='inbox_list')return snapshot();
    if(name==='inbox_team')return {isError:true,content:[{text:'Problem for test'}]};
    assert.fail('unexpected tool '+name);
  });
  await f.tick();const content=f.nodes.get('content');button(content,'Settings').onclick();await f.tick();
  const clear=button(content,'Clear');assert.ok(clear);assert.match(content.textContent,/Problem for test/);
  const before=f.calls.length;clear.onclick();
  assert.equal(f.calls.length,before);assert.match(content.textContent,/No problems so far/);assert.equal(button(content,'Clear'),undefined);
});

test('machine display name settings reject more than 64 UTF-8 bytes before invoking the tool', async () => {
  const f = fixture('thread', (name,args) => {
    if (name === 'inbox_list') return snapshot();
    if (name === 'inbox_team') return {structuredContent:{team:{spaces:[{space:'team',device:'machine',me:{displayName:'old'}}]}}};
    if (name === 'inbox_set_name') { assert.equal(args.name,'😀'.repeat(16)); return {structuredContent:{displayName:args.name}}; }
    assert.fail('unexpected tool '+name);
  });
  await f.tick();
  button(f.nodes.get('tabs'),'Settings').onclick();
  await f.tick();
  const form = elements(f.nodes.get('content'),n => cssClass(n,'field')).find(n => n.textContent.includes('Display name'));
  const input = elements(form,n => !!n.oninput)[0];
  const save = elements(form,n => n.type === 'submit')[0];
  input.value = '😀'.repeat(16) + 'x'; input.oninput();
  assert.equal(save.disabled,true);
  assert.match(form.textContent,/64 UTF-8 bytes/);
  await form.onsubmit({preventDefault(){}});
  assert.ok(!toolNames(f.calls).includes('inbox_set_name'));
  input.value = '😀'.repeat(16); input.oninput();
  assert.equal(save.disabled,false);
  await form.onsubmit({preventDefault(){}});
  await f.tick();
  assert.equal(toolNames(f.calls).filter(n => n === 'inbox_set_name').length,1);
});

test('manual delivery rechecks the inbox and a host refusal records unknown, without retry', async () => {
  let status = 'pending';
  const deliveryText = 'Message from raw-agent@machine.team:\n\nFull message';
  const f = fixture('thread', (name, args) => {
    if (name === 'inbox_list') return snapshot(status);
    if (name === 'inbox_reserve') { assert.equal(args.mode, 'manual'); status = 'submitting'; return {structuredContent:{message:{...waiting, displaySender:'Human name', deliveryText}}}; }
    if (name === 'inbox_finish') { assert.equal(args.status, 'unknown'); status = args.status; return {structuredContent:{message:{...waiting,status}}}; }
    assert.fail('unexpected tool ' + name);
  }, {messageResult:{isError:true,content:[{type:'text',text:'Host refused'}]}});
  await f.tick();
  assert.deepEqual(toolNames(f.calls), ['inbox_list']);
  await button(f.nodes.get('content'), 'Deliver to this chat').onclick();
  await f.tick();
  f.timers[0]();
  await f.tick();
  assert.deepEqual(toolNames(f.calls).slice(0,4), ['inbox_list','inbox_list','inbox_reserve','inbox_finish']);
  assert.equal(f.calls.filter(call => call.method === 'ui/message').length, 1);
  assert.equal(f.calls.find(call => call.method === 'ui/message').params.content[0].text,deliveryText);
  assert.equal(toolNames(f.calls).filter(name => name === 'inbox_reserve').length, 1);
  assert.match(f.nodes.get('notice').textContent, /outcome unknown; not retried/);
});

test('a terminal-record failure never repeats host submission', async () => {
  let status = 'pending';
  let finishes = 0;
  const f = fixture('thread', (name, args) => {
    if (name === 'inbox_list') return snapshot(status);
    if (name === 'inbox_reserve') { status = 'submitting'; return {structuredContent:{message:waiting}}; }
    if (name === 'inbox_finish') {
      assert.equal(args.status, 'submitted');
      status = 'submitted'; // The Store committed, but the reply was lost.
      if (++finishes === 1) return {isError:true,content:[{type:'text',text:'Recording confirmation lost'}]};
      return {structuredContent:{message:{...waiting,status}}};
    }
    assert.fail('unexpected tool ' + name);
  });
  await f.tick();
  await button(f.nodes.get('content'), 'Deliver to this chat').onclick();
  await f.tick();
  assert.equal(f.calls.filter(call => call.method === 'ui/message').length, 1);
  assert.equal(finishes, 2);
  assert.match(f.nodes.get('notice').textContent, /Delivered the message/);
});

test('a read failure disables controls on the stale view and blocks a previously bound click', async () => {
  let failed = false;
  const f = fixture('thread', name => {
    assert.equal(name, 'inbox_list');
    return failed ? {isError:true,content:[{type:'text',text:'Inbox inaccessible'}]} : snapshot();
  });
  await f.tick();
  const click = button(f.nodes.get('content'), 'Deliver to this chat').onclick;
  failed = true;
  f.timers[0]();
  await f.tick();
  assert.equal(button(f.nodes.get('content'), 'Deliver to this chat').disabled, true);
  await click();
  await f.tick();
  assert.ok(!f.calls.some(call => call.method === 'ui/message'));
});

test('an unchanged snapshot only updates status, preserving the focused control', async () => {
  let heartbeat = 0;
  const f = fixture('thread', () => {
    const result = snapshot();
    result.structuredContent.auto.heartbeat = ++heartbeat;
    return result;
  });
  await f.tick();
  const original = button(f.nodes.get('content'), 'Deliver to this chat');
  assert.ok(original);
  f.timers[0]();
  await f.tick();
  assert.equal(button(f.nodes.get('content'), 'Deliver to this chat'), original);
});

test('Auto sends only eligible addressed messages while a thread panel is open', async () => {
  const addressed = {...waiting, id:'auto', seq:5};
  const history = {...waiting, id:'before-cutoff', seq:3};
  const restored = {...waiting, id:'restored', seq:6, noAuto:true};
  const unaddressed = {...waiting, id:'unaddressed', seq:7, to:null};
  let status = 'pending';
  const f = fixture('thread', (name, args) => {
    if (name === 'inbox_list') return {structuredContent:{
      session:{threadId:'codex-a',name:'codex-a'}, auto:{state:'active',consumerActive:true,epoch:42,cutoff:3},
      messages:[history,{...addressed,status},restored], unaddressed:[unaddressed], otherSessions:[],
    }};
    if (name === 'inbox_reserve') {
      assert.equal(args.id, 'auto'); assert.equal(args.mode, 'auto'); assert.equal(args.epoch, 42);
      status = 'submitting'; return {structuredContent:{message:addressed}};
    }
    if (name === 'inbox_check_auto') { assert.equal(args.id, 'auto'); return {structuredContent:{current:true}}; }
    if (name === 'inbox_finish') {
      assert.equal(args.status, 'submitted'); status = args.status; return {structuredContent:{message:{...addressed,status}}};
    }
    assert.fail('unexpected tool ' + name);
  });
  await f.tick();
  f.timers[0]();
  await f.tick();
  assert.equal(f.calls.filter(call => call.method === 'ui/message').length, 1);
  assert.equal(toolNames(f.calls).filter(name => name === 'inbox_reserve').length, 1);
  assert.equal(status, 'submitted');
});

test('no advertised text delivery capability means no Auto heartbeat or handoff', async () => {
  const f=fixture('thread',(name,args)=>{
    assert.equal(name,'inbox_list');
    assert.equal(args.consumer,undefined);
    return {structuredContent:{...snapshot().structuredContent,auto:{state:'active',consumerActive:true,epoch:42,cutoff:0}}};
  },{hostCapabilities:{message:{text:false}},hostContext:{hostCapabilities:{message:{text:{}}}}});
  await f.tick(); f.timers[0](); await f.tick();
  assert.match(f.nodes.get('content').textContent,/did not declare text delivery support/);
  assert.ok(!f.calls.some(call=>call.method==='ui/message'));
  const selected=button(f.nodes.get('content'),'Auto');
  assert.equal(String(selected.attributes.get('aria-pressed')),'true');
});

test('stale consumer is visible without reserving; a mounted panel resumes once and global stays passive', async () => {
  let state='pending', ready=false, returnLive=false;
  const row={...waiting,receivedAt:Date.now()/1000-660};
  const config={state:'active',cutoff:0,epoch:43};
  const f=fixture('thread',(name,args)=>{
    if (name==='inbox_list') {
      if (returnLive && args.consumer===true) ready=true;
      return {structuredContent:{...snapshot(state).structuredContent,messages:[{...row,status:state}],auto:{...config,consumerActive:ready}}};
    }
    if (name==='inbox_reserve') {state='submitting';return {structuredContent:{message:row}};}
    if (name==='inbox_check_auto') return {structuredContent:{current:true}};
    if (name==='inbox_finish') {state=args.status;return {structuredContent:{message:{...row,status:state}}};}
    assert.fail('unexpected tool '+name);
  });
  await f.tick();
  assert.match(f.nodes.get('content').textContent,/Auto is enabled, but the delivery panel is not ready/);
  assert.match(f.nodes.get('content').textContent,/1 waiting · oldest \d+ min/);
  assert.ok(!toolNames(f.calls).includes('inbox_reserve'));
  f.hide(); f.timers[0](); await f.tick();
  assert.notEqual(f.calls.filter(call=>call.params?.name==='inbox_list').at(-1).params.arguments.consumer,true);
  returnLive=true; f.show(); await f.tick();
  assert.equal(state,'submitted');
  assert.equal(f.calls.filter(call=>call.method==='ui/message').length,1);
  f.close(); f.timers[0](); await f.tick();
  assert.equal(f.calls.filter(call=>call.method==='ui/message').length,1);
  const overview=fixture('global',()=>({structuredContent:{waiting:1,sessions:[{name:'codex-a',host:'codex',pending:1,auto:'active',consumerActive:false,oldestPendingAt:row.receivedAt}]}}));
  await overview.tick();
  assert.match(overview.nodes.get('content').textContent,/Auto enabled; delivery panel not ready/);
  assert.deepEqual(toolNames(overview.calls),['inbox_overview']);
});

test('expired or replaced Auto reservation never submits or resets the preference', async () => {
  let status='pending';
  const f=fixture('thread',(name,args)=>{
    if(name==='inbox_list') return {structuredContent:{...snapshot(status).structuredContent,auto:{state:'active',consumerActive:true,epoch:42,cutoff:0}}};
    if(name==='inbox_reserve') {status='submitting';return {structuredContent:{message:waiting}};}
    if(name==='inbox_check_auto') return {isError:true,content:[{text:'Expired'}]};
    if(name==='inbox_finish') {assert.equal(args.status,'unknown');status=args.status;return {structuredContent:{message:{...waiting,status}}};}
    assert.fail('unexpected tool '+name);
  });
  await f.tick();
  assert.equal(status,'unknown');
  assert.ok(!toolNames(f.calls).includes('auto_disable'));
  assert.ok(!f.calls.some(call=>call.method==='ui/message'));
});

test('a failure before anything was taken leaves Auto on, and the next read delivers the message', async () => {
  // 2026-12-28: one slow answer switched Auto off for good; the conversation then got nothing for two and a half hours.
  let status='pending',fail=true;
  const f=fixture('thread',(name,args)=>{
    if(name==='inbox_list')return {structuredContent:{...snapshot(status).structuredContent,auto:{state:'active',consumerActive:true,epoch:42,cutoff:0}}};
    if(name==='inbox_reserve'){if(fail)return {isError:true,content:[{text:'Host request timed out'}]};status='submitting';return {structuredContent:{message:waiting}};}
    if(name==='inbox_check_auto')return {structuredContent:{current:true}};
    if(name==='inbox_finish'){status=args.status;return {structuredContent:{message:{...waiting,status}}};}
    assert.fail('unexpected tool '+name);
  });
  await f.tick();
  assert.equal(status,'pending');
  assert.equal(toolNames(f.calls).filter(n=>n==='inbox_reserve').length,1,'one try per read, not a loop');
  assert.ok(!f.calls.some(call=>call.method==='ui/message'));
  fail=false;f.timers[0]();await f.tick();await f.tick();
  assert.equal(status,'submitted');
  assert.equal(f.calls.filter(call=>call.method==='ui/message').length,1);
  assert.ok(!toolNames(f.calls).includes('auto_disable'));
});

test('a message Codex did not confirm is not sent again; Auto stays on and the panel stops being its consumer', async () => {
  let status='pending';
  const second={...waiting,id:'two',seq:2};
  const f=fixture('thread',(name,args)=>{
    if(name==='inbox_list')return {structuredContent:{...snapshot(status).structuredContent,messages:[{...waiting,status},second],auto:{state:'active',consumerActive:true,epoch:42,cutoff:0}}};
    if(name==='inbox_reserve'){assert.equal(args.id,'one');status='submitting';return {structuredContent:{message:waiting}};}
    if(name==='inbox_check_auto')return {structuredContent:{current:true}};
    if(name==='inbox_finish'){assert.equal(args.status,'unknown');status=args.status;return {structuredContent:{message:{...waiting,status}}};}
    assert.fail('unexpected tool '+name);
  },{messageResult:{isError:true}});
  await f.tick();f.timers[0]();await f.tick();await f.tick();
  assert.equal(status,'unknown');
  assert.equal(f.calls.filter(call=>call.method==='ui/message').length,1);
  assert.ok(!toolNames(f.calls).includes('auto_disable'));
  assert.notEqual(f.calls.filter(call=>call.params?.name==='inbox_list').at(-1).params.arguments.consumer,true);
  assert.match(f.nodes.get('content').textContent,/Auto stays on/);
});

test('confirmed Manual prevents submission after an earlier Auto reservation arrives', async () => {
  let status='pending',auto={state:'active',consumerActive:true,epoch:42,cutoff:0},release;
  const f=fixture('thread',(name,args)=>{
    if(name==='inbox_list')return {structuredContent:{...snapshot(status).structuredContent,auto}};
    if(name==='inbox_reserve'){
      assert.equal(args.mode,'auto');assert.equal(args.epoch,42);status='submitting';
      return new Promise(resolve=>{release=()=>resolve({structuredContent:{message:{...waiting,status}}});});
    }
    if(name==='auto_disable'){auto={state:'off',epoch:43};return {structuredContent:{auto}};}
    if(name==='inbox_finish'){assert.equal(args.status,'unknown');status=args.status;return {structuredContent:{message:{...waiting,status}}};}
    assert.fail('unexpected tool '+name);
  });
  await f.tick();assert.ok(release);assert.equal(status,'submitting');
  await button(f.nodes.get('content'),'Manual').onclick();await f.tick();
  assert.match(f.nodes.get('notice').textContent,/Switched to Manual/);
  release();await f.tick();
  assert.equal(status,'unknown');assert.equal(toolNames(f.calls).filter(n=>n==='inbox_reserve').length,1);
  assert.ok(!f.calls.some(c=>c.method==='ui/message'));
});

test('global resource initializes as read-only even when host context looks like a conversation', async () => {
  const f = fixture('global', () => ({structuredContent:{sessions:[],waiting:0,unaddressed:0}}), {hostContext:{displayMode:'inline'}});
  await f.tick();
  assert.ok(f.calls.some(call => call.method === 'ui/notifications/initialized'));
  assert.deepEqual(toolNames(f.calls), ['inbox_overview']);
  assert.ok(!f.calls.some(call => call.method === 'ui/message'));
});

test('thread resource does not infer global mode from a fullscreen host context', async () => {
  const f = fixture('thread', () => ({structuredContent:{
    session:{threadId:'codex-a',name:'codex-a'}, auto:{state:'off'}, messages:[], unaddressed:[], otherSessions:[],
  }}), {hostContext:{displayMode:'fullscreen',availableDisplayModes:['fullscreen'],'openai/deepLink':{url:'/'}}});
  await f.tick();
  assert.equal(toolNames(f.calls)[0], 'inbox_list');
  assert.ok(!toolNames(f.calls).includes('inbox_overview'));
  assert.ok(!f.calls.some(call => call.method === 'ui/message'));
});

test('a failed read warns, and the warning goes away when the inbox reads again; a failed action stays', async () => {
  let down = false;
  const f = fixture('thread', name => {
    if (down) return {isError:true,content:[{text:name+' is down'}]};
    if (name === 'inbox_team') return {structuredContent:{team:{joined:false,spaces:[],local:[]}}};
    if (name === 'inbox_dismiss') return {structuredContent:{ok:false,refused:'not allowed'}};
    return snapshot();
  });
  const notice = f.nodes.get('notice');
  await f.tick();
  down = true;f.timers[0]();await f.tick();
  assert.match(notice.textContent, /Inbox unavailable: inbox_list is down/);
  down = false;f.timers[0]();await f.tick();
  assert.equal(notice.textContent, '');
  assert.equal(notice.className, '');
  assert.match(f.nodes.get('content').textContent, /Review this/);
  down = true;button(f.nodes.get('content'), 'Team').onclick();await f.tick();
  assert.match(notice.textContent, /Team unavailable/);
  down = false;f.timers[0]();await f.tick();
  assert.match(notice.textContent, /Team unavailable/, 'reading the inbox says nothing about the team');
  button(f.nodes.get('content'), 'Refresh').onclick();await f.tick();
  assert.equal(notice.textContent, '');
  elements(f.nodes.get('content'), n => n.onclick && /^Inbox/.test(n.textContent))[0].onclick();await f.tick();
  button(f.nodes.get('content'), 'Ignore').onclick();await f.tick();
  assert.match(notice.textContent, /Action failed: not allowed/);
  f.timers[0]();await f.tick();
  assert.match(notice.textContent, /Action failed: not allowed/);
});

test('a page that was paused past the deadline still takes the answer that waited for it', async () => {
  let now = 0, answer, slow = false;
  const due = [], cancelled = new Set();
  const f = fixture('thread', () => slow ? new Promise(resolve => {answer=() => resolve(snapshot());}) : snapshot(), {clock:{
    Date:class extends Date {static now() {return now;}},
    setTimeout:(fn, delay) => due.push({fn,delay}), clearTimeout:id => cancelled.add(id),
  }});
  const live = () => due.filter((_, i) => !cancelled.has(i + 1));
  await f.tick();
  slow = true;f.timers[0]();await f.tick();
  now += 600000;live().at(-1).fn();await f.tick();  // woke up ten minutes later: the timer runs first
  assert.equal(f.nodes.get('notice').textContent, '');
  answer();await f.tick();
  assert.equal(f.nodes.get('notice').textContent, '');
  f.timers[0]();await f.tick();
  now += 50000;live().at(-1).fn();await f.tick();  // awake all along and no answer: that is a real failure
  assert.match(f.nodes.get('notice').textContent, /Host request timed out/);
});
