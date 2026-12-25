import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { runInNewContext } from 'node:vm';

const html = readFileSync(new URL('../hosts/pull_mcp/inbox.html', import.meta.url), 'utf8');
const source = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const marker = "const SURFACE = /* INBOX_SURFACE */ 'mcp';";
const ids = [...html.matchAll(/\bid="([\w-]+)"/g)].map(([, id]) => id);
const token = 'synthetic-test-token', a = 'abcdef012345', b = 'abcdef012346';
const row = (id, status = 'pending', seq = 1, extra = {}) => ({ id, sender: 'Sender', preview: 'Test preview', status, seq, receivedAt: 100, truncated: false, ...extra });
const snapshot = messages => ({ session: {name:'test-mailbox',host:'test-host'}, messages, unaddressed: [],auto:{state:'off'},nextAutoId:messages.find(m=>m.status==='pending'&&m.autoEligible!==false)?.id??null });
const result = payload => ({ content: [{ type:'text', text:JSON.stringify(payload) }] });
const flush = () => new Promise(resolve => setImmediate(resolve));

class Element {
  children = []; attributes = new Map(); events = new Map(); hidden = false; disabled = false;
  _text = '';
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child=>child.textContent ?? String(child)).join(''); }
  set innerHTML(_) { assert.fail('Untrusted text must not use innerHTML'); }
  setAttribute(k,v) { this.attributes.set(k,v); }
  addEventListener(k,fn) { this.events.set(k,fn); }
  click() { if(!this.disabled) this.events.get('click')?.(); }
  choose(value) { if(!this.disabled) {this.value=value;this.events.get('change')?.();} }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text='';this.children=children; }
}
const walk = (root,predicate) => [...(predicate(root)?[root]:[]),...root.children.flatMap(child=>child instanceof Element?walk(child,predicate):[])];
function fixture({surface='mcp',hash='',language='en-US',fetch,embedded=true,clipboard,preferExpanded=false}={}) {
  const nodes=new Map(ids.map(id=>[id,new Element()])); const $=id=>nodes.get(id);
  const document={getElementById:$,createElement:tag=>Object.assign(new Element(),{tag}),documentElement:{}};
  const sent=[],history=[],timers=new Map(),windowEvents=new Map(); let tick=0;
  const parent={postMessage:(message,origin)=>sent.push({message,origin})};
  const window={location:{pathname:'/inbox',search:'',hash},history:{replaceState:(...args)=>history.push(args)},addEventListener:(key,fn)=>windowEvents.set(key,fn)};
  window.parent=embedded?parent:window;
  const requests=()=>sent.map(s=>s.message).filter(m=>m.id);
  const response=(id,value,options={})=>windowEvents.get('message')?.({source:options.source??parent,origin:options.origin??'https://host.test',data:{jsonrpc:'2.0',id,...(options.error?{error:value}:{result:value})}});
  const timeOut=()=>{assert.equal(timers.size,1);const [key,{callback}]=timers.entries().next().value;timers.delete(key);callback();};
  const stamped = preferExpanded ? source.replace('/* INBOX_PLACEMENT */ false','/* INBOX_PLACEMENT */ true') : source;
  runInNewContext(stamped.replace(marker,marker.replace("'mcp'",`'${surface}'`)),{
    window,document,navigator:{language,clipboard},TextEncoder,TextDecoder,URLSearchParams,AbortController,
    fetch:fetch||(()=>assert.fail('MCP must not fetch')),setTimeout:(callback,delay)=>{const key=++tick;timers.set(key,{callback,delay});return key;},clearTimeout:key=>timers.delete(key),
  });
  const notify=(method,params)=>windowEvents.get('message')?.({source:parent,origin:'https://host.test',data:{jsonrpc:'2.0',method,params}});
  const hostRequest=(method,id,params={})=>windowEvents.get('message')?.({source:parent,origin:'https://host.test',data:{jsonrpc:'2.0',method,id,params}});
  return {$,document,sent,history,requests,response,timeOut,timers,windowEvents,notify,hostRequest,
    card:id=>walk($('content'),node=>node.attributes.get('data-message-id')===id)[0],
    buttons:()=>walk($('content'),node=>node.tag==='button'),
    button:(label,id)=>walk(id?walk($('content'),n=>n.attributes.get('data-message-id')===id)[0]:$('content'),node=>node.tag==='button'&&node.textContent===label)[0],
  };
}
async function initialize(ui,hostCapabilities={},hostContext={}) {
  const first=ui.requests()[0];assert.equal(first.method,'ui/initialize');assert.equal(ui.sent[0].origin,'*');
  ui.response(first.id,{protocolVersion:'2026-01-26',hostCapabilities,hostContext});await flush();
  assert.equal(ui.sent[1].message.method,'ui/notifications/initialized');assert.equal(ui.sent[1].origin,'https://host.test');
  assert.equal(ui.requests().at(-1).params.name,'agent_msg_view');
}
async function load(ui,messages,payload={}) {await initialize(ui);ui.response(ui.requests().at(-1).id,result({...snapshot(messages),...payload}));await flush();}

function assertMode(ui,selected,labels=['Manual','Auto']) {
  const controls=walk(ui.$('content'),node=>node.attributes.get('role')==='group');
  assert.equal(controls.length,1);
  assert.deepEqual(controls[0].children.map(node=>node.textContent),labels);
  for (const [i,button] of controls[0].children.entries()) {
    assert.equal(button.className,i===selected?'primary':'');
    assert.equal(button.attributes.get('aria-pressed'),String(i===selected));
  }
}

test('Doubao requests host expansion after handshake without waiting for the Inbox read',async()=>{
 const ui=fixture({preferExpanded:true});
 assert.deepEqual(ui.requests().map(r=>r.method),['ui/initialize']);
 await initialize(ui,{message:{text:{}}},{displayMode:'inline',availableDisplayModes:['inline','fullscreen']});
 const [,expansion,view]=ui.requests();assert.equal(expansion.method,'ui/request-display-mode');assert.equal(expansion.params.mode,'fullscreen');
 assert.ok(ui.sent.findIndex(({message})=>message.method==='ui/notifications/initialized')<ui.sent.findIndex(({message})=>message.id===expansion.id));
 assert.ok(!ui.button('Deliver'));assert.equal(ui.$('content').children.length,0);
 ui.response(expansion.id,{mode:'fullscreen'});await flush();assert.ok(!ui.button('Auto'));
 ui.response(view.id,result({...snapshot([row(a)]),session:{name:'doubao-work',host:'doubao-work'}}));await flush();
 assertMode(ui,0);assert.match(ui.$('content').textContent,/After restarting Doubao/);
 ui.$('refresh').click();await flush();ui.response(ui.requests().at(-1).id,result({...snapshot([]),session:{name:'doubao-work',host:'doubao-work'}}));await flush();
 assert.equal(ui.requests().filter(r=>r.method==='ui/request-display-mode').length,1);assert.ok(!ui.requests().some(r=>r.method==='ui/open-link'||r.method==='ui/message'||r.params?.name==='agent_msg_auto'));assert.equal(ui.timers.size,0);
 for(const [preferExpanded,modes] of [[true,['inline']],[false,['inline','fullscreen']]]){
  const other=fixture({preferExpanded});await initialize(other,{}, {displayMode:'inline',availableDisplayModes:modes});other.response(other.requests().at(-1).id,result({...snapshot([]),session:{host:'doubao-work',name:'doubao-work'}}));await flush();assert.ok(!other.requests().some(r=>r.method==='ui/request-display-mode'));
 }
});

test('MCP accepts only parent and bound origin; shared template renders plain-text Pending cards',async()=>{
  const ui=fixture();ui.response(ui.requests()[0].id,{}, {source:{}});await flush();assert.equal(ui.sent.length,1);
  await initialize(ui);const view=ui.requests().at(-1);
  ui.response(view.id,result(snapshot([row(a)])),{origin:'https://other.test'});await flush();assert.equal(ui.$('content').children.length,0);
  const sender='<img src=x onerror=alert(1)>'+ 'x'.repeat(500);
  ui.response(view.id,{structuredContent:{...snapshot([row(a,'pending',1,{displaySender:sender,preview:'<b>plain</b>'}),row('bad/id')]),remaining:3}});await flush();
  assert.equal(walk(ui.$('content'),n=>n.attributes.has('data-message-id')).length,1);
  assert.equal(walk(ui.card(a),n=>n.className==='message-sender')[0].textContent,sender.slice(0,256));
  assert.ok(ui.card(a).textContent.includes('<b>plain</b>'));
  assert.match(ui.$('content').textContent,/Waiting · 1/);assert.match(ui.$('content').textContent,/3 more pending/);
  assert.equal(ui.$('session').textContent,'test-mailbox · test-host');
  assert.ok(!ui.buttons().some(b=>/Deliver|Ignore|Auto|Undo/.test(b.textContent)));
  assert.match(ui.$('footer').textContent,/message submission and Auto remain unavailable/i);
});

test('manual Delivery appears only for an SDK-bound Canvas and sends one exact ID',async()=>{
 let status='pending', sends=0, finish;
 const ui=fixture({surface:'canvas',hash:'#token='+token,fetch:async(url,opts)=>{
  const name=url.split('/').at(-1);
  if(name==='agent_msg_deliver') {sends++;assert.deepEqual(JSON.parse(opts.body),{id:a});return new Promise(resolve=>finish=()=>{status='submitted';resolve({ok:true,json:async()=>result({status:'submitted',id:a,ok:true})});});}
  return {ok:true,json:async()=>result({...snapshot([row(a,status)]),capabilities:{delivery:true,auto:false}})};
 }});
 await flush();const button=ui.button('Deliver',a);assert.ok(button);button.click();button.click();await flush();assert.equal(sends,1);
 finish();await flush();await flush();assert.equal(ui.button('Deliver',a),undefined);assert.match(ui.$('notice').textContent,/Host accepted the message for this conversation/);
});

test('native Canvas reload restores its existing worker mode without UI heartbeats or sends',async()=>{
 const operations=[];let wanted=true;
 const fetch=async(url,opts)=>{
  const name=url.split('/').at(-1);if(name==='agent_msg_deliver')assert.fail('renderer must not drive native Auto');
  if(name==='agent_msg_auto') {const args=JSON.parse(opts.body);operations.push(args.operation);assert.notEqual(args.operation,'heartbeat');assert.notEqual(args.operation,'enable');if(args.operation==='disable')wanted=false;return{ok:true,json:async()=>result({workerOwned:true,auto:wanted?{state:'active',epoch:1,lease:'a'.repeat(32)}:{state:'off'}})};}
  return{ok:true,json:async()=>result({...snapshot([row(a)]),capabilities:{delivery:true,auto:true}})};
 };
 const first=fixture({surface:'canvas',hash:'#token='+token,fetch});await flush();await flush();assertMode(first,1);assert.equal(first.history.length,0);
 first.windowEvents.get('focus')();await flush();assertMode(first,1);first.timeOut();await flush();await flush();assert.ok(operations.every(x=>x==='state'));first.windowEvents.get('pagehide')();await flush();assert.equal(wanted,true);assert.ok(!operations.includes('disable'));
 const restored=fixture({surface:'canvas',hash:'#token='+token,fetch});await flush();await flush();assertMode(restored,1);assert.match(restored.$('mode').textContent,/Auto/);
 restored.button('Manual').click();await flush();assert.equal(wanted,false);assertMode(restored,0);assert.equal(operations.filter(x=>x==='disable').length,1);restored.windowEvents.get('pagehide')();
});

test('delivery mode labels stay fixed and exclusive in Chinese, with progress outside the buttons',async()=>{
 const ui=fixture({language:'zh-Hans-CN'}),lease='a'.repeat(32);
 await initialize(ui,{message:{text:{}}});ui.response(ui.requests().at(-1).id,result(snapshot([])));await flush();
 assert.equal(ui.document.documentElement.lang,'zh-CN');assert.equal(ui.$('language').attributes.get('aria-label'),'收件箱语言');assertMode(ui,0,['手动','自动']);
 ui.button('自动').click();await flush();assertMode(ui,0,['手动','自动']);
 assert.match(ui.$('content').textContent,/正在切换投递模式/);assert.equal(ui.button('自动').disabled,true);
 ui.response(ui.requests().at(-1).id,result({auto:{state:'active',epoch:1,lease}}));await flush();assertMode(ui,1,['手动','自动']);
 assert.equal(ui.$('mode').textContent,'自动投递');
 const requestCount=ui.requests().length;ui.button('自动').click();await flush();assert.equal(ui.requests().length,requestCount);
 const options=ui.$('language').children.map(option=>option.value);assert.ok(options.includes('en')&&options.includes('zh-CN'));assert.equal(new Set(options).size,options.length);
 ui.$('language').choose('en');assert.equal(ui.document.documentElement.lang,'en');assertMode(ui,1);assert.equal(ui.requests().length,requestCount);
 ui.button('Manual').click();await flush();const disable=ui.requests().at(-1);assert.equal(disable.params.arguments.operation,'disable');
 ui.response(disable.id,result({auto:{state:'off'}}));await flush();assertMode(ui,0);assert.equal(ui.timers.size,0);
});

test('paused native Auto remains selected; explanation is not part of either label',async()=>{
 const ui=fixture({surface:'canvas',hash:'#token='+token,language:'es-MX',fetch:async(url)=>({ok:true,json:async()=>result(url.endsWith('_auto')?{workerOwned:true,auto:{state:'paused'}}:{...snapshot([]),capabilities:{delivery:true,auto:true}})})});
 await flush();await flush();assert.equal(ui.document.documentElement.lang,'en');assertMode(ui,1);
 assert.match(ui.$('content').textContent,/Auto paused/);assert.match(ui.$('footer').textContent,/Auto is paused/);
 ui.$('language').choose('zh-CN');assertMode(ui,1,['手动','自动']);assert.match(ui.$('content').textContent,/自动投递已暂停/);
 ui.windowEvents.get('pagehide')();assert.equal(ui.timers.size,0);
});

test('MCP text-message capability submits only after reservation and targets the bound host',async()=>{
 const ui=fixture();await initialize(ui,{message:{text:{}}});ui.response(ui.requests().at(-1).id,result(snapshot([row(a)])));await flush();
 ui.button('Deliver',a).click();await flush();let req=ui.requests().at(-1);assert.equal(req.params.name,'agent_msg_reserve');assert.deepEqual(JSON.parse(JSON.stringify(req.params.arguments)),{id:a,mode:'manual'});
 ui.response(req.id,result({message:{id:a,status:'submitting',deliveryText:'Original sender and raw text'}}));await flush();req=ui.requests().at(-1);assert.equal(req.method,'ui/message');assert.deepEqual(JSON.parse(JSON.stringify(req.params)),{role:'user',content:[{type:'text',text:'Original sender and raw text'}]});
 ui.response(req.id,{});await flush();req=ui.requests().at(-1);assert.equal(req.params.name,'agent_msg_finish');assert.equal(req.params.arguments.status,'submitted');
 ui.response(req.id,result({message:{id:a,status:'submitted'}}));await flush();ui.response(ui.requests().at(-1).id,result(snapshot([row(a,'submitted')])));await flush();assert.equal(ui.button('Deliver',a),undefined);
});

test('cancelled Auto enable cannot restart after its delayed lease reply',async()=>{
 const ui=fixture();await initialize(ui,{message:{text:{}}});ui.response(ui.requests().at(-1).id,result(snapshot([row(a)])));await flush();
 ui.button('Auto').click();await flush();const enabling=ui.requests().at(-1);assert.equal(enabling.params.name,'agent_msg_auto');
 ui.button('Manual').click();await flush();
 ui.response(enabling.id,result({auto:{state:'active',epoch:1,lease:'a'.repeat(32)}}));await flush();const cleanup=ui.requests().at(-1);assert.equal(cleanup.params.arguments.operation,'disable');
 ui.response(cleanup.id,result({auto:{state:'off'}}));await flush();assertMode(ui,0);assert.ok(!ui.requests().some(r=>r.method==='ui/message'));assert.equal(ui.timers.size,0);
});

test('opt-in MCP Auto heartbeats its own lease, submits once and stops in Manual',async()=>{
 const ui=fixture(),lease='a'.repeat(32);await initialize(ui,{message:{text:{}}});ui.response(ui.requests().at(-1).id,result(snapshot([row(a)])));await flush();
 assert.ok(!ui.requests().some(r=>r.method==='ui/message'));ui.button('Auto').click();await flush();
 ui.response(ui.requests().at(-1).id,result({auto:{state:'active',epoch:1,lease}}));await flush();assert.equal(ui.timers.size,1);ui.timeOut();await flush();
 let req=ui.requests().at(-1);assert.equal(req.params.arguments.operation,'heartbeat');assert.equal(req.params.arguments.lease,lease);
 ui.response(req.id,result({auto:{state:'active',epoch:1,lease}}));await flush();assert.equal(ui.$('status').hidden,true);req=ui.requests().at(-1);assert.equal(req.params.name,'agent_msg_view');
 ui.response(req.id,result(snapshot([row(a)])));await flush();req=ui.requests().at(-1);assert.deepEqual(JSON.parse(JSON.stringify(req.params.arguments)),{id:a,mode:'auto',epoch:1,lease});
 ui.response(req.id,result({message:{id:a,status:'submitting',deliveryText:'auto raw sender and body'}}));await flush();req=ui.requests().at(-1);assert.equal(req.params.arguments.operation,'state');
 ui.response(req.id,result({auto:{state:'active',epoch:1,lease}}));await flush();req=ui.requests().at(-1);assert.equal(req.method,'ui/message');
 ui.response(req.id,{});await flush();req=ui.requests().at(-1);assert.equal(req.params.arguments.status,'submitted');ui.response(req.id,result({message:{id:a,status:'submitted'}}));await flush();
 ui.response(ui.requests().at(-1).id,result(snapshot([row(a,'submitted')])));await flush();assert.equal(ui.requests().filter(r=>r.method==='ui/message').length,1);
 ui.button('Manual').click();await flush();req=ui.requests().at(-1);assert.equal(req.params.arguments.operation,'disable');ui.response(req.id,result({auto:{state:'off'}}));await flush();assert.equal(ui.timers.size,0);
});

test('Manual cancels pending Auto handoff before the delayed reservation can send',async()=>{
 const ui=fixture(),lease='a'.repeat(32);await initialize(ui,{message:{text:{}}});
 ui.response(ui.requests().at(-1).id,result({...snapshot([row(a,'pending',1,{autoEligible:false})]),nextAutoId:b}));await flush();
 ui.button('Auto').click();await flush();ui.response(ui.requests().at(-1).id,result({auto:{state:'active',epoch:1,lease}}));await flush();ui.timeOut();await flush();
 ui.response(ui.requests().at(-1).id,result({auto:{state:'active',epoch:1,lease}}));await flush();
 ui.response(ui.requests().at(-1).id,result({...snapshot([row(a,'pending',1,{autoEligible:false})]),nextAutoId:b}));await flush();
 const reserve=ui.requests().at(-1);assert.equal(reserve.params.name,'agent_msg_reserve');assert.equal(reserve.params.arguments.id,b);
 ui.button('Manual').click();await flush();const disable=ui.requests().at(-1);assert.equal(disable.params.arguments.operation,'disable');ui.response(disable.id,result({auto:{state:'off'}}));await flush();
 ui.response(reserve.id,result({message:{id:b,status:'submitting',deliveryText:'synthetic only'}}));await flush();
 const finish=ui.requests().at(-1);assert.equal(finish.params.name,'agent_msg_finish');assert.equal(finish.params.arguments.status,'unknown');
 ui.response(finish.id,result({message:{id:b,status:'unknown'}}));await flush();ui.response(ui.requests().at(-1).id,result(snapshot([])));await flush();
 assert.ok(!ui.requests().some(r=>r.method==='ui/message'));assert.equal(ui.timers.size,0);
});

test('Refresh and visual host context changes keep Auto; changed tool-call binding stops it',async()=>{
 const ui=fixture(),lease='a'.repeat(32);await initialize(ui,{message:{text:{}}},{toolInfo:{id:'original',tool:{name:'agent_msg_open'}}});ui.response(ui.requests().at(-1).id,result(snapshot([row(a)])));await flush();
 ui.button('Auto').click();await flush();ui.response(ui.requests().at(-1).id,result({auto:{state:'active',epoch:1,lease}}));await flush();assertMode(ui,1);
 const before=ui.requests().length;
 ui.notify('ui/notifications/host-context-changed',{theme:'dark',containerDimensions:{height:800,width:400},displayMode:'fullscreen'});await flush();assertMode(ui,1);assert.equal(ui.requests().length,before);
 ui.$('refresh').click();await flush();const refresh=ui.requests().at(-1);assert.equal(refresh.params.name,'agent_msg_view');ui.response(refresh.id,result(snapshot([row(a)])));await flush();assertMode(ui,1);
 ui.notify('ui/notifications/host-context-changed',{toolInfo:{id:'replacement',tool:{name:'agent_msg_open'}}});await flush();const stopped=ui.requests().at(-1);assert.equal(stopped.params.arguments.operation,'disable');
 ui.response(stopped.id,result({auto:{state:'off'}}));await flush();assertMode(ui,0);assert.equal(ui.timers.size,0);assert.match(ui.$('notice').textContent,/binding changed/);
});

test('host pings are answered and expansion uses the declared native display-mode API',async()=>{
 const ui=fixture(),lease='a'.repeat(32);await initialize(ui,{message:{text:{}}},{displayMode:'inline',availableDisplayModes:['inline','fullscreen'],toolInfo:{id:'same',tool:{name:'agent_msg_open'}}});
 assert.deepEqual(JSON.parse(JSON.stringify(ui.requests()[0].params.appCapabilities.availableDisplayModes)),['inline','fullscreen','pip']);
 ui.response(ui.requests().at(-1).id,result(snapshot([row(a)])));await flush();ui.button('Auto').click();await flush();ui.response(ui.requests().at(-1).id,result({auto:{state:'active',epoch:1,lease}}));await flush();
 ui.hostRequest('ping','health-1');await flush();assert.deepEqual(JSON.parse(JSON.stringify(ui.sent.find(s=>s.message.id==='health-1').message)),{jsonrpc:'2.0',id:'health-1',result:{}});assertMode(ui,1);
 ui.button('Expand in host').click();await flush();const request=ui.requests().at(-1);assert.equal(request.method,'ui/request-display-mode');assert.equal(request.params.mode,'fullscreen');
 ui.response(request.id,{mode:'fullscreen'});await flush();assert.equal(ui.button('Expand in host'),undefined);assertMode(ui,1);assert.match(ui.$('content').textContent,/mode fullscreen/);
 ui.button('Manual').click();await flush();ui.response(ui.requests().at(-1).id,result({auto:{state:'off'}}));await flush();assert.equal(ui.timers.size,0);
});

test('pending expands inline using the UI-only message tool and collapses without writes',async()=>{
  const ui=fixture();await load(ui,[row(a)]);
  ui.button('Show all',a).click();assert.match(ui.card(a).textContent,/Loading message/);await flush();
  const read=ui.requests().at(-1);assert.equal(read.params.name,'agent_msg_message');assert.equal(read.params.arguments.id,a);
  ui.response(read.id,result({message:row(a,'pending',1,{body:'<script>not executable</script>\n正文',truncated:true})}));await flush();
  assert.ok(ui.card(a).textContent.includes('<script>not executable</script>\n正文'));
  assert.match(ui.card(a).textContent,/truncated at the display limit/);
  assert.equal(ui.button('Copy text',a),undefined);
  ui.button('Show less',a).click();assert.ok(!ui.card(a).textContent.includes('正文'));assert.ok(ui.button('Show all',a));
  assert.equal(ui.timers.size,0);
});

test('Recent uses shared descending order and 3/30 limits, folds done lines, copies only opened terminal bodies',async()=>{
  const copied=[];const ui=fixture({clipboard:{writeText:async text=>copied.push(text)}});
  const recent=Array.from({length:35},(_,i)=>row((1000+i).toString(16).padStart(12,'0'),'submitted',i));
  await load(ui,[row(a),...recent]);
  const cards=()=>walk(ui.$('content'),n=>n.attributes.has('data-message-id'));
  assert.equal(cards().length,4);const latest=recent[34].id;assert.ok(ui.card(latest).className.includes('folded'));
  ui.button('Older ▾').click();assert.equal(cards().length,31);
  ui.button('Show message',latest).click();await flush();
  ui.response(ui.requests().at(-1).id,{structuredContent:{message:{...recent[34],body:'Copied original body'}}});await flush();
  ui.button('Copy text',latest).click();await flush();assert.deepEqual(copied,['Copied original body']);assert.equal(ui.$('notice').textContent,'Copied.');
  ui.button('Fold recent').click();assert.equal(cards().length,4);assert.ok(ui.card(latest).className.includes('folded'));
  assert.ok(ui.requests().filter(x=>x.method==='tools/call').every(x=>['agent_msg_view','agent_msg_message'].includes(x.params.name)));
});

test('collapse and refresh invalidate stale inline detail replies and bound UTF-8 bodies',async()=>{
  const ui=fixture();await load(ui,[row(a),row(b)]);
  ui.button('Show all',a).click();await flush();const old=ui.requests().at(-1).id;
  ui.button('Close',a).click();ui.button('Show all',a).click();await flush();const current=ui.requests().at(-1).id;
  ui.response(current,result({message:row(a,'pending',1,{body:'a'+'🙂'.repeat(6000)})}));await flush();
  ui.response(old,result({message:row(a,'pending',1,{body:'Stale secret body'})}));await flush();
  assert.ok(!ui.card(a).textContent.includes('Stale secret'));assert.ok(ui.card(a).textContent.includes('a'+'🙂'.repeat(4095)));
  ui.$('refresh').click();await flush();ui.response(ui.requests().at(-1).id,result(snapshot([row(b)])));await flush();assert.equal(ui.card(a),undefined);
});

test('browser and opaque Canvas preserve transport authentication and show structured view data',async()=>{
  for(const surface of ['browser','canvas']) {
    const calls=[];const ui=fixture({surface,hash:'#token='+token,language:'zh-CN',fetch:async(url,options)=>{
      calls.push({url,options});return {ok:true,json:async()=>({structuredContent:url.endsWith('_view')?snapshot([row(a)]):{message:row(a,'pending',1,{body:'测试正文'})}})};
    }});await flush();ui.button('展开全文',a).click();await flush();
    assert.deepEqual(calls.map(c=>c.url),['/api/agent_msg_view','/api/agent_msg_message']);
    assert.deepEqual(calls.map(c=>JSON.parse(c.options.body)),[{}, {id:a}]);assert.deepEqual(ui.history,surface==='canvas'?[]:[[null,'','/inbox']]);
    for(const {url,options} of calls) {assert.equal(options.mode,surface==='canvas'?'cors':'same-origin');assert.equal(options.headers.Authorization,'Bearer '+token);assert.equal(options.credentials,'omit');assert.equal(options.redirect,'error');assert.equal(options.referrerPolicy,'no-referrer');assert.ok(!url.includes(token));}
    assert.ok(ui.card(a).textContent.includes('测试正文'));assert.equal(ui.$('title').textContent,'鸿雁');ui.$('language').choose('en');assert.equal(ui.$('title').textContent,'Agent Msg Inbox');assert.ok(ui.card(a).textContent.includes('测试正文'));
  }
});

test('failed handshake, browser auth error and timeout are recoverable; missing tokens make no requests',async()=>{
  const ui=fixture();const expired=ui.requests()[0].id;ui.timeOut();await flush();assert.match(ui.$('status').textContent,/Could not load/);
  ui.$('refresh').click();ui.response(expired,{});const retry=ui.requests().at(-1);assert.notEqual(retry.id,expired);ui.response(retry.id,{});await flush();ui.response(ui.requests().at(-1).id,result(snapshot([])));await flush();assert.match(ui.$('content').textContent,/No messages waiting/);
  const auth=fixture({surface:'canvas',hash:'#token='+token,fetch:async()=>({ok:false,status:401})});await flush();assert.match(auth.$('status').textContent,/authorization failed/);
  let attempts=0;const timed=fixture({surface:'browser',hash:'#'+token,fetch:async(_,opts)=>{if(++attempts===1)return new Promise((resolve,reject)=>opts.signal.addEventListener('abort',()=>reject(Error('aborted'))));return{ok:true,json:async()=>result(snapshot([]))};}});
  timed.timeOut();await flush();timed.$('refresh').click();await flush();assert.match(timed.$('content').textContent,/No messages waiting/);
  const absent=fixture({surface:'browser'});assert.match(absent.$('status').textContent,/fresh Agent Msg Delivery browser link/);assert.equal(absent.$('refresh').disabled,true);assert.equal(absent.timers.size,0);
});

test('shared header source metadata is passive and page disposal rejects late content',async()=>{
  const ui=fixture();await load(ui,[row(a,'unknown',1,{displaySender:'Friendly Name',origin:{device:'machine',space:'team',to:'@local.team'}})]);
  assert.match(ui.card(a).textContent,/Friendly Name/);assert.match(ui.card(a).textContent,/Machine: machine · Space: team/);
  ui.button('Show message',a).click();await flush();const id=ui.requests().at(-1).id;ui.windowEvents.get('pagehide')();assert.equal(ui.timers.size,0);ui.response(id,result({message:row(a,'unknown',1,{body:'must not render'})}));await flush();assert.ok(!ui.$('content').textContent.includes('must not render'));
});

test('host protocol diagnostics contain names/types only, never routing or authentication values',async()=>{
 const ui=fixture();await initialize(ui,{}, {sessionId:'PRIVATE_SESSION_VALUE',session:{id:'PRIVATE_NESTED_ID',authorization:'SECRET_VALUE'},authorization:'SECRET_ROOT',toolInfo:{id:123,tool:{name:'agent_msg_open'}}});
 ui.response(ui.requests().at(-1).id,result(snapshot([])));await flush();ui.button('Settings').click();await flush();
 ui.response(ui.requests().find(r=>r.params?.name==='agent_msg_team').id,result({team:{spaces:[],local:[]}}));
 ui.response(ui.requests().find(r=>r.params?.name==='agent_msg_settings').id,result({settings:{session:{name:'box'},capabilities:{}}}));await flush();
 const text=ui.$('content').textContent;assert.match(text,/Host protocol fields/);assert.match(text,/identityCandidateFields/);assert.match(text,/sessionId/);assert.ok(!/PRIVATE_SESSION_VALUE|PRIVATE_NESTED_ID|SECRET_VALUE|SECRET_ROOT/.test(text));assert.ok(!ui.requests().some(r=>r.params?.name==='agent_msg_auto'||r.method==='ui/message'));
});

test('full shared product renders three pages, real Team data and scoped Settings actions', async()=>{
  const ui=fixture();await load(ui,[row(a)]);
  for(const label of ['Inbox · 1','Team','Settings'])assert.ok(ui.button(label));
  ui.button('Team').click();await flush();
  const reqs=ui.requests(),teamReq=reqs.find(r=>r.params?.name==='agent_msg_team'),settingsReq=reqs.find(r=>r.params?.name==='agent_msg_settings');assert.ok(teamReq&&settingsReq);
  const id='pull-workbuddy-'+'a'.repeat(32),session={id,name:'workbuddy-box',host:'workbuddy',summary:'Reviewing UI',reach:{a:'shared',b:'local'}};
  const caps={delivery:false,auto:false,rename:true,summary:true,share:true,setName:true,frontDesk:true,team:true};
  ui.response(teamReq.id,result({team:{joined:true,local:[{threadId:id,name:'workbuddy-box',host:'workbuddy',reach:session.reach}],desks:{a:{source:'space',name:'old-desk'}},spaces:[{space:'a',device:'mac',me:{role:'member',displayName:'Office Mac'},machines:[{name:'windows',displayName:'Reviewer PC',role:'member',sessions:[{name:'review',summary:'Reviews changes'}]}]},{space:'b',device:'other-mac',me:{role:'admin'},machines:[]}],now:100}}));
  ui.response(settingsReq.id,result({settings:{session,capabilities:caps}}));await flush();
  assert.match(ui.$('content').textContent,/This machine · mac/);assert.match(ui.$('content').textContent,/Reviewer PC/);assert.match(ui.$('content').textContent,/Shared here: workbuddy-box/);
  ui.button('No one').click();assert.ok(ui.button('Confirm change'));assert.ok(!ui.requests().some(r=>r.params?.name==='agent_msg_action'));ui.button('Cancel').click();
  ui.button('Settings').click();assert.match(ui.$('content').textContent,/What it works on/);assert.match(ui.$('content').textContent,/Who can reach it/);assert.match(ui.$('content').textContent,/Display name/);
  const form=walk(ui.$('content'),n=>n.tag==='form'&&n.textContent.includes('Name'))[0],input=walk(form,n=>n.tag==='input')[0];input.value='new-mailbox';input.events.get('input')();form.events.get('submit')({preventDefault(){}});await flush();
  const action=ui.requests().find(r=>r.params?.name==='agent_msg_action');assert.equal(JSON.stringify(action.params.arguments),JSON.stringify({action:'rename',name:'new-mailbox'}));ui.windowEvents.get('pagehide')();
});

test('read-only capabilities keep the complete product while hiding unsupported edit controls',async()=>{
  const ui=fixture();await load(ui,[]);ui.button('Settings').click();await flush();const reqs=ui.requests();
  ui.response(reqs.find(r=>r.params?.name==='agent_msg_team').id,result({team:{joined:false,spaces:[],local:[]}}));
  ui.response(reqs.find(r=>r.params?.name==='agent_msg_settings').id,result({settings:{session:{name:'box',host:'workbuddy',summary:'Readonly profile'},capabilities:{delivery:false,auto:false,rename:false,summary:false,share:false,setName:false,frontDesk:false}}}));await flush();
  assert.match(ui.$('content').textContent,/Readonly profile/);assert.equal(walk(ui.$('content'),n=>n.tag==='form').length,0);assert.match(ui.$('content').textContent,/Message delivery and Auto are unavailable/);
});

test('HTML uses actual shared generated templates, not a second two-pane mock shell',()=>{
  assert.equal(source.split(marker).length,2);
  for(const name of ['inbox-model','inbox-template','inbox-i18n']) {
    assert.ok(source.includes('// BEGIN GENERATED: '+name));assert.ok(source.includes('// END GENERATED: '+name));
    assert.ok(source.includes('ui/templates/'+name+'.js'));
  }
  assert.ok(source.includes('InboxTemplate.renderCardHeader'));assert.ok(source.includes('InboxTemplate.renderInboxSections'));
  assert.match(html,/<meta name="referrer" content="no-referrer">/);assert.match(html,/@media\(max-width:610px\)/);assert.match(html,/overflow-wrap:anywhere/);
  assert.doesNotMatch(html,/<(?:img|script|link|iframe)[^>]+(?:src|href)\s*=/i);assert.doesNotMatch(source,/innerHTML|localStorage|sessionStorage|document\.cookie|eval\(/);
  assert.doesNotMatch(html,/id="reader"|grid-template-columns/);
});
