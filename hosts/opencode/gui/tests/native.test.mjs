import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve, join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { EventEmitter } from 'node:events';
import { StringDecoder } from 'node:string_decoder';
import { runInNewContext } from 'node:vm';
import test from 'node:test';
import { createMailbox, validateOptions, pythonChildEnv } from '../src/mailbox.mjs';
import { createNativeDelivery } from '../src/delivery.mjs';
import { testPython } from './test-python.mjs';

const root = resolve(import.meta.dirname, '../../../..');

test('native bundle declares pinned side Panel and updates its user-only composer pill', async () => {
  let plugin; let tick; let timerClosed=false;
  const writes=[];
  const registry = { Panel: 'Panel', MenuItem: 'MenuItem', Command: 'Command', ComposerPill: 'ComposerPill',
    Plugin: { define: d => { plugin = d; return d; } }, Ipc: { define: d => d } };
  const externals = { '@opencode/client':{OpenCode:{make:()=>assert.fail('main only native client')}},'@opencode/plugin/gui':registry, effect:{Schema:{String:'string',Struct:x=>x}},
    'solid-js':{createEffect:fn=>fn(),createSignal:initial=>{let value=initial;return [()=>value,next=>{writes.push(next);value=typeof next==='function'?next(value):next;}];}},'solid-js/web':{ template:()=>()=>({}),createComponent:()=>({}),delegateEvents:()=>{} },
    'node:string_decoder':{StringDecoder},'node:child_process':{spawn:()=>assert.fail('inert module scope')},'node:path':{isAbsolute:()=>true} };
  const module={exports:{}};
  runInNewContext(readFileSync(new URL('../dist/gui-experimental.cjs',import.meta.url),'utf8'),{module,exports:module.exports,require:key=>{
    if (!(key in externals)) throw Error('Unsupported runtime import '+key);return externals[key];
  },process:{env:{}},setInterval:fn=>{tick=fn;return 1;},clearInterval:()=>{timerClosed=true;}});
  const header = module.exports.cardHeader({id:'abcdef123456',status:'pending',sender:'agent@host.space',displaySender:'Display Name',
    origin:{device:'host',space:'space'},receivedAt:1}, key=>key, ()=> '12:00');
  assert.deepEqual(JSON.parse(JSON.stringify(header)), {sender:'Display Name',source:'Other machine · space',time:'12:00'});
  const product=module.exports.InboxProduct;
  const selectedStyle=module.exports.nativeButtonStyle(true), idleStyle=module.exports.nativeButtonStyle(false);
  assert.notEqual(selectedStyle.background,idleStyle.background);assert.notEqual(selectedStyle.color,idleStyle.color);
  assert.match(selectedStyle.background,/#222/);assert.match(selectedStyle.color,/#fff/);
  assert.deepEqual(Array.from(product.tabs),['inbox','team','settings']);
  const primitive={t:x=>x,stack:(...nodes)=>({type:'stack',nodes}),row:(...nodes)=>({type:'row',nodes}),
    title:x=>x,address:x=>x,badge:x=>x,muted:x=>x,strong:x=>x,warning:x=>x,feedback:x=>x,nav:nodes=>nodes,
    section:(title,nodes)=>({title,nodes}),card:nodes=>nodes,button:(title,run,options)=>({title,run,options}),
    field:(key,title,value,help,save,disabled)=>({key,title,value,help,save,disabled}),select:()=>({})};
  const navigated=[];
  const shell=product.shell({tab:'settings',session:{name:'opencode',id:'own'},waiting:2},primitive,{
    tab:key=>navigated.push(key),inbox:()=>assert.fail('wrong tab'),team:()=>assert.fail('wrong tab'),settings:()=>({rendered:'settings'})});
  shell.nodes[2][1].run();assert.deepEqual(navigated,['team']);assert.equal(shell.nodes.at(-1).rendered,'settings');
  const settingsView=product.settings({session:{id:'own',name:'opencode',summary:'local'},capabilities:{rename:true,summary:true},team:{spaces:[]}},primitive,
    {rename:()=>{},summary:()=>{},about:'Native shared product'});
  assert.equal(settingsView.nodes[0].title,'This session');
  assert.equal(settingsView.nodes[0].nodes[0][0].key,'name');
  assert.equal(settingsView.nodes[0].nodes[0][1].key,'summary');
  const localTeam=product.team({team:{spaces:[],local:[{name:'opencode',host:'opencode'}]}},primitive,{refresh:()=>{}});
  assert.ok(JSON.stringify(localTeam).includes('This machine'));
  const done=Array.from({length:35},(_,i)=>({id:String(i),status:'submitted',seq:i}));
  const grouping=module.exports.InboxView.groups({messages:[...done,{status:'pending',seq:37},{status:'submitting',seq:36}],unaddressed:[]});
  assert.equal(grouping.waiting.length,2);
  assert.equal(module.exports.InboxView.visibleRecent(grouping.recent).length,3);
  assert.equal(module.exports.InboxView.visibleRecent(grouping.recent,true).length,30);
  assert.equal(module.exports.nativePendingCount({messages:[{status:'submitted'},{status:'pending'},{status:'submitting'}],remaining:12}),1);
  assert.equal(module.exports.nativePendingCount({messages:[],pendingCount:22,remaining:12}),22);
  const added = new Map(); const calls=[];const session={id:'test'};
  let rows=[{id:'abcdef123456',status:'pending',preview:'one'}, {id:'abcdef123455',status:'submitted',preview:'done'}];
  const ctx = {id:'agent-msg-opencode-inbox',t:(key,params)=>{
    const value=plugin.i18n.en[key];
    return value?.replace(/\{\{(\w+)\}\}/g,(match,name)=>params?.[name] === undefined ? match : String(params[name]));
  },main:()=>({list:async()=>JSON.stringify({session:{name:'opencode',host:'opencode'},messages:rows,unaddressed:[],remaining:0})}),add:(key,value)=>added.set(key,typeof value==='function'?value():value),
    sessions:{current:()=>session},layout:{open:(...args)=>calls.push(args)}};
  const dispose=plugin.setup(ctx);
  await new Promise(resolve=>setImmediate(resolve));
  const panel=added.get('Panel');assert.equal(panel.region,'side');assert.equal(panel.list()[0].pinned,true);
  assert.equal(panel.list()[0].closable,false);
  added.get('Command').run();assert.equal(calls[0][0],'agent-msg-opencode-inbox:inbox');assert.equal(calls[0][1],session);
  assert.equal(added.get('MenuItem').menu,'session.panel');
  const pill=added.get('ComposerPill');assert.equal(pill.show({session}).label,'OpenCode Inbox: 1 pending');
  writes.length=0;rows=[...rows,{id:'abcdef123457',status:'pending',preview:'new arrival'},{id:'abcdef123458',status:'submitting',preview:'in flight'}];await tick();await new Promise(resolve=>setImmediate(resolve));
  assert.equal(pill.show({session}).label,'OpenCode Inbox: 2 pending');
  assert.ok(!writes.includes(true),'background refresh must not insert a loading spinner');
  pill.show({session}).run();assert.equal(calls.at(-1)[1],session);
  dispose();assert.equal(timerClosed,true);writes.length=0;await tick();assert.equal(writes.length,0);
});

test('full native product labels stay defined with real missing-key SDK behavior in English and Chinese', () => {
  const module={exports:{}};
  const external={
    '@opencode/client':{OpenCode:{make:()=>assert.fail('no module-scope client calls')}},
    '@opencode/plugin/gui':{Plugin:{define:value=>value},Ipc:{define:value=>value}},
    effect:{Schema:{String:'string',Struct:x=>x}},'solid-js':{},
    'solid-js/web':{template:()=>()=>({}),delegateEvents:()=>{}},
    'node:string_decoder':{StringDecoder},'node:child_process':{},'node:path':{},
  };
  runInNewContext(readFileSync(new URL('../dist/gui-experimental.cjs',import.meta.url),'utf8'),{
    module,exports:module.exports,require:name=>{assert.ok(name in external,name);return external[name];},process:{env:{}},
  });
  const {InboxProduct:product,nativeTranslate,nativeMessages,nativeModeControls,nativeAutoNotice,nativeButtonStyle}=module.exports;
  assert.ok(nativeMessages.en && nativeMessages['zh-CN'],'OpenCode registers the canonical locales');
  assert.equal(nativeMessages.zh,nativeMessages['zh-CN'],'OpenCode short-tag SDK lookup remains supported');
  const slots=[];const requiredKeys=new Set();
  for(const locale of ['en','zh-CN']) {
    // Detect both missing-key and default-English SDK behavior when the localized catalog is not loaded.
    const loaded={title:nativeMessages[locale].title};
    const zh=locale==='zh-CN';
    const ctx={t:key=>loaded[key],locale:{locale:()=>zh?'zh-cn':'en-US'}};
    assert.equal(ctx.t('Inbox'),undefined);
    const tr=key=>{requiredKeys.add(key);return nativeTranslate(ctx,key);};
    const labels=[],badges=[];
    const text=value=>{assert.equal(typeof value,'string');assert.ok(value.trim(),'label must not be empty');assert.ok(!value.includes('undefined'),value);labels.push(value);return value;};
    const primitive={t:tr,stack:(...nodes)=>({nodes}),row:(...nodes)=>({nodes}),title:text,strong:text,address:text,muted:text,
      badge:value=>{badges.push(text(value));return value;},warning:text,feedback:x=>x,
      nav:nodes=>nodes,section:(title,nodes)=>({title:text(title),nodes}),card:nodes=>nodes,
      button:(title,run,options)=>({title:text(title),run,options}),
      field:(key,title,value,help,save,disabled)=>({key,title:text(title),value,help:text(help),save,disabled}),
      select:(title,value,choices)=>({title:text(title),value,choices})};
    const actions={tab:()=>{},inbox:()=>({page:'inbox'}),team:()=>({page:'team'}),settings:()=>({page:'settings'}),
      refresh:()=>{},space:()=>{},desk:()=>{},rename:()=>{},summary:()=>{},share:()=>{},setName:()=>{},about:'Agent Msg Delivery'};
    const session={name:'opencode',id:'own',host:'opencode',visibility:'local',summary:'Working locally',reach:{s:'local'}};
    const spaces=[{space:'s',device:'local-device',me:{role:'member',displayName:'My machine'},machines:[{name:'remote-device',sessions:[]}]},
      {space:'other',device:'local-device',machines:[]}];
    const state={session,space:spaces[0],waiting:3,capabilities:{rename:true,summary:true,share:true,setName:true,frontDesk:true,delivery:false},
      team:{spaces,local:[session],truncated:true,omitted:{sessions:4},frontDesk:null},problems:[]};
    for(const tab of product.tabs){
      const shell=product.shell({...state,tab},primitive,actions);
      slots.push(...shell.nodes[2].map(button=>button.title));
    }
    product.team(state,primitive,actions);product.team({...state,team:undefined,loading:true},primitive,actions);
    product.team({...state,space:undefined,team:{spaces:[],local:[session]}},primitive,actions);
    product.settings(state,primitive,actions);product.settings({...state,capabilities:{delivery:true}},primitive,actions);
    assert.ok(badges.includes(zh?'仅本机':'Local only'),'reach badge must not be blank');
    assert.equal(nativeTranslate(ctx,'newMessages',{count:3}),zh?'OpenCode 收件箱：3 条待处理':'OpenCode Inbox: 3 pending');
    assert.equal(nativeTranslate({...ctx,t:key=>nativeMessages.en[key]},'delivery.auto'),zh?'自动':'Auto');
    assert.equal(nativeTranslate(ctx,'future-label'),'future-label','unknown future labels need a deterministic literal fallback');
    for(const key of requiredKeys)assert.ok(nativeMessages[locale][key] || ['Agent Msg Inbox','Refresh','Waiting','Recent'].includes(key),`missing ${locale} ${key}`);
    const manual = nativeModeControls({auto:false,autoStatus:'off',available:true},false,true,tr);
    const active = nativeModeControls({auto:true,autoStatus:'active',available:true},false,true,tr);
    const paused = nativeModeControls({auto:true,autoStatus:'paused',available:false},false,true,tr);
    assert.deepEqual([manual.label,manual.manual.label,manual.automatic.label],zh?['投递模式','手动','自动']:['Delivery mode','Manual','Auto']);
    for(const state of [active,paused]) {
      assert.equal(state.manual.label,manual.manual.label);assert.equal(state.automatic.label,manual.automatic.label);
      assert.equal(state.manual.pressed,false);assert.equal(state.automatic.pressed,true);
    }
    assert.equal(manual.manual.pressed,true);assert.equal(manual.automatic.pressed,false);
    assert.notEqual(nativeButtonStyle(manual.manual.pressed).background,nativeButtonStyle(active.manual.pressed).background);
    assert.equal(paused.manual.disabled,false,'Manual can revoke a paused grant');
    assert.equal(nativeModeControls({auto:false,autoStatus:'starting',available:true},true,true,tr).manual.disabled,false,'Manual can cancel an in-flight enable');
    const notice=nativeAutoNotice({auto:true,autoStatus:'paused',available:false},'Native session reattached; verifying before resuming Auto.',tr);
    assert.match(notice,zh?/恢复自动投递/:/resuming Auto/);
    if(zh)assert.ok(!/\bAuto\b/.test([...labels,notice,tr('deliveryHelp')].join(' ')),'use localized Auto in Chinese UI and status');
  }
  for(const label of ['Inbox · 3','Team','Settings','收件箱 · 3','团队','设置'])assert.ok(slots.includes(label),label);
  assert.ok(!slots.some(label=>label.includes('undefined')));
});

test('main bridge reads only OpenCode and leaves state untouched', async () => {
  const temporary=mkdtempSync(join(tmpdir(),'native-opencode-'));const runtime=join(temporary,'inbox');
  const mid='pull-opencode-'+'a'.repeat(32);const python=testPython();
  const config={python,server:join(root,'hosts/pull_mcp/server.py'),storeCode:join(root,'core'),runtime,mailboxId:mid};
  const create=`import sys;sys.path.insert(0,${JSON.stringify(config.storeCode)})\nfrom inbox_store import Store\ns=Store(${JSON.stringify(runtime)})\ns.register_pull('opencode','opencode',${JSON.stringify(mid)})\na=s.add('sender','Native sidebar marker',to=${JSON.stringify(mid)})\nb=s.add('sender','Delivered history',to=${JSON.stringify(mid)})\ns.reserve(b['id'],${JSON.stringify(mid)},'manual')\ns.finish(b['id'],'submitted',thread_id=${JSON.stringify(mid)})\ns.add('sender','hidden unaddressed')\nprint(a['id']);print(b['id'])`;
  let bridge;
  try {
    const [id,history]=execFileSync(python,['-c',create],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}}).toString().trim().split(/\r?\n/);
    const before=readFileSync(join(runtime,'inbox.json'));
    bridge=createMailbox(config);
    const list=JSON.parse(await bridge.list());assert.equal(list.messages.length,2);assert.equal(list.pendingCount,1);
    assert.equal(list.messages[0].id,id);assert.equal(list.messages[1].id,history);assert.equal(list.messages[1].status,'submitted');
    assert.equal(list.messages[0].body,undefined);assert.equal(list.unaddressed.length,0);
    assert.equal(JSON.parse(await bridge.read({id})).message.body,'Native sidebar marker');
    assert.equal(JSON.parse(await bridge.read({id:history})).message.body,'Delivered history');
    await assert.rejects(bridge.read({id:'ffffffffffff'}),/read failed/);
    assert.deepEqual(readFileSync(join(runtime,'inbox.json')),before);
    const settings=JSON.parse(await bridge.settings()).settings;
    assert.equal(settings.session.id,mid);assert.equal(settings.session.host,'opencode');
    assert.equal(settings.capabilities.delivery,false);assert.equal(settings.capabilities.auto,false);
    const team=JSON.parse(await bridge.team()).team;assert.ok(Array.isArray(team.spaces));
    const configured=JSON.parse(await bridge.action({action:'summary',text:'Native shared app summary'}));
    assert.equal(configured.ok,true);assert.equal(configured.settings.session.summary,'Native shared app summary');
    await assert.rejects(bridge.action({action:'front-desk',target:'other-session',confirmed:true}),/Invalid mailbox configuration action/);
    await assert.rejects(bridge.action({action:'deliver',id}),/Invalid mailbox configuration action/);
    assert.deepEqual(readFileSync(join(runtime,'inbox.json')),before);
    let sends=0;
    const host={id:'native-real-session',directory:temporary,visit:{},pending:false,server:{local:true,connected:true,client:{session:{prompt:async(input)=>{
      sends++;assert.equal(JSON.parse(await bridge.read({id})).message.status,'submitting');assert.match(input.text,/sender/);assert.match(input.text,/Native sidebar marker/);
      return {id:'acknowledged-message',type:'user',sessionID:'native-real-session'};
    }}}}};
    const privateBridge={reserve:text=>bridge.reserve(JSON.parse(text)),finish:text=>bridge.finish(JSON.parse(text)),auto:text=>bridge.auto(JSON.parse(text))};
    const delivery=createNativeDelivery({bridge:privateBridge,getSession:()=>host});
    await delivery.send(id);assert.equal(JSON.parse(await bridge.read({id})).message.status,'submitted');assert.equal(sends,1);
    await delivery.send(id);assert.equal(sends,1);delivery.dispose();
    bridge.dispose();await assert.rejects(bridge.list(),/closed/);
  } finally {
    bridge?.dispose();assert.ok(resolve(temporary).includes('native-opencode-'));rmSync(temporary,{recursive:true,force:true});
  }
});

test('native stdio preserves UTF-8 split inside a sender/body character',async()=>{
 const id='abcdef123456',body='中文原始正文';const options={python:join(root,'fixture','python'),server:join(root,'fixture','server'),storeCode:join(root,'fixture','core'),runtime:join(root,'fixture','inbox'),mailboxId:'pull-opencode-'+'a'.repeat(32)};
 const bridge=createMailbox(options,{spawnProcess:()=>{
  const child=new EventEmitter();child.stdout=new EventEmitter();child.kill=()=>true;
  child.stdin={on:()=>{},destroy:()=>{},end:()=>queueMicrotask(()=>{
   const wire=Buffer.from(JSON.stringify({id:2,result:{content:[{type:'text',text:JSON.stringify({message:{id,status:'pending',body}})}]}})+'\n'),at=wire.indexOf(Buffer.from('中'))+1;
   child.stdout.emit('data',wire.subarray(0,at));child.stdout.emit('data',wire.subarray(at));child.emit('close',0);
  })};return child;
 }});
 try{assert.equal(JSON.parse(await bridge.read({id})).message.body,body);}finally{bridge.dispose();}
});

test('Python child environment preserves Windows essentials without inheriting credentials',()=>{
 const input={Path:'C:\\Python',SystemRoot:'C:\\Windows',UserProfile:'C:\\Users\\tester',LocalAppData:'C:\\Users\\tester\\AppData\\Local',Temp:'C:\\scratch',TMPDIR:'/test/tmp',HOME:'/test/home',AGENT_MSG_DELIVERY_TOKEN:'private',PYTHONPATH:'untrusted'};
 const win=pythonChildEnv(input,'win32');
 assert.equal(win.PATH,input.Path);assert.equal(win.SYSTEMROOT,input.SystemRoot);assert.equal(win.USERPROFILE,input.UserProfile);
 assert.equal(win.LOCALAPPDATA,input.LocalAppData);assert.equal(win.TEMP,input.Temp);assert.equal(win.PYTHONIOENCODING,'utf-8');
 assert.ok(!Object.hasOwn(win,'Path')&&!Object.hasOwn(win,'AGENT_MSG_DELIVERY_TOKEN')&&!Object.hasOwn(win,'PYTHONPATH'));
 const mac=pythonChildEnv({...input,PATH:'/test/bin'},'darwin');
 assert.equal(mac.PATH,'/test/bin');assert.equal(mac.TMPDIR,input.TMPDIR);assert.equal(mac.HOME,input.HOME);assert.ok(!Object.hasOwn(mac,'SYSTEMROOT'));
});

test('invalid config is rejected before starting a child', () => {
  assert.throws(()=>validateOptions({}),/Invalid/);
  assert.throws(()=>validateOptions({python:'python',server:'/s',storeCode:'/c',runtime:'/r',mailboxId:'anything'}),/Invalid/);
});
