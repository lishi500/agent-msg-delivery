import assert from 'node:assert/strict';
import test from 'node:test';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {StringDecoder} from 'node:string_decoder';

const flush=()=>new Promise(r=>setImmediate(r));
function fixture(){
 const calls=[],writes=[];let tick,closed=false,loaded=false,stateReply;
 let session={id:'native',directory:'/scope/native',visit:{},server:{id:'sidecar',local:true,connected:true,client:{session:{prompt:()=>assert.fail('renderer must not run Auto')}}}};
 const binding={sessionID:session.id,directory:session.directory,serverID:session.server.id};
 const state={auto:true,status:'paused',suspended:true,busy:false,binding};
 const bridge={state:()=>JSON.stringify(state),list:async()=>JSON.stringify({session:{name:'opencode',host:'opencode'},messages:[],unaddressed:[],remaining:0}),
  autoWorker:async text=>{const arg=JSON.parse(text);calls.push(arg);if(arg.operation==='state'&&stateReply)return new Promise(resolve=>stateReply.resolve=resolve);return JSON.stringify(arg.operation==='bind'&&loaded?{...state,status:'active',suspended:false}:state);},
  auto:()=>assert.fail('renderer must not renew or enable Auto'),reserve:()=>assert.fail('renderer must not reserve automatically')};
 const registry={Plugin:{define:x=>x},Ipc:{define:x=>x},Panel:'panel',Command:'command',MenuItem:'menu',ComposerPill:'pill'};
 const modules={'@opencode/plugin/gui':registry,'@opencode/client':{OpenCode:{make:()=>assert.fail('renderer has no client factory')}},
  effect:{Schema:{String:'string',Struct:x=>x}},'solid-js':{createEffect:fn=>fn(),createSignal:initial=>{let value=initial;return[()=>value,next=>{value=typeof next==='function'?next(value):next;writes.push(value);}];}},
  'solid-js/web':{template:()=>()=>({}),createComponent:()=>({}),delegateEvents:()=>{}},'node:path':{isAbsolute:()=>true},'node:child_process':{},'node:string_decoder':{StringDecoder}};
 const module={exports:{}};
 runInNewContext(readFileSync(new URL('../dist/gui-experimental.cjs',import.meta.url),'utf8'),{module,exports:module.exports,require:key=>{assert.ok(key in modules,key);return modules[key];},process:{env:{}},setInterval:fn=>{tick=fn;return 1;},clearInterval:()=>{closed=true;}});
 const plugin=module.exports.default;
 const dispose=plugin.setup({id:'agent-msg-opencode-inbox',t:key=>key,main:()=>bridge,sessions:{current:()=>session},router:{path:()=>'/session'},add:()=>{},layout:{}});
 return{calls,writes,dispose,deliverFromClick:module.exports.deliverFromClick,tick:()=>tick(),loaded:()=>{loaded=true;},deferState:()=>{stateReply={};return()=>stateReply.resolve(JSON.stringify(state));},changeSession:()=>{session={...session,id:'different',directory:'/scope/other'};},closed:()=>closed};
}

test('compiled manual click never starts reservation in a different session or routing visit',async()=>{
 const f=fixture();
 try {
  const original={id:'A',directory:'/scope/A',visit:{},server:{id:'sidecar',local:true,connected:true,client:{session:{prompt(){}}}}};
  for(const replacement of [{...original,id:'B'}, {...original,visit:{}}, original]) {
   let session=original, release, captured, sends=0;
   const delivery=f.deliverFromClick({id:'abcdef123456',getSession:()=>session,stopAuto:owner=>{captured=owner;return new Promise(resolve=>{release=resolve;});},
     send:(id,mode,target)=>{sends++;assert.equal(id,'abcdef123456');assert.equal(mode,'manual');assert.equal(target.session,original);assert.equal(target.client,original.server.client);return true;}});
   assert.equal(captured,original);session=replacement;release();
   if(replacement===original)assert.equal(await delivery,true);
   else await assert.rejects(delivery,/Session route changed/);
   assert.equal(sends,replacement===original?1:0);
  }
 }finally{f.dispose();}
});

test('renderer state poll re-reports same ready SDK binding, never enable/resume or send',async()=>{
 const f=fixture();await flush();assert.equal(f.calls.filter(c=>c.operation==='bind').length,1);
 f.loaded();await f.tick();await flush();assert.equal(f.calls.filter(c=>c.operation==='bind').length,2);
 assert.ok(f.writes.some(x=>x&&x.auto===true&&x.status==='active'));assert.ok(f.calls.every(c=>['state','bind'].includes(c.operation)));
 f.dispose();assert.equal(f.closed(),true);assert.ok(f.calls.every(c=>!['enable','disable','resume'].includes(c.operation)));
});

test('late state response cannot rebind a now-different SDK session',async()=>{
 const f=fixture();await flush();const release=f.deferState();const polling=f.tick();await flush();f.changeSession();release();await polling;await flush();
 assert.equal(f.calls.filter(c=>c.operation==='bind').length,1);assert.ok(f.calls.every(c=>!['enable','resume'].includes(c.operation)));f.dispose();
});
