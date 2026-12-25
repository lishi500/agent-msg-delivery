import assert from 'node:assert/strict';
import test from 'node:test';
import { EventEmitter } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve, join, basename, dirname } from 'node:path';
import { execFileSync } from 'node:child_process';
import { createMainAutoWorker, rendererRouting } from '../src/main-auto.mjs';
import { createMailbox } from '../src/mailbox.mjs';
import { testPython } from './test-python.mjs';

const binding={sessionID:'native-session',directory:resolve(tmpdir(),'native fixture'),serverID:'sidecar'};
const caller={window:1};
const parsed=value=>JSON.parse(value);
function fixture() {
  const events=[],rows=[{id:'abcdef123456',status:'pending',seq:1}];let overrideCandidate;let epoch=0,lease,state='off',expired=false,close,endpointOn=true,badDirectory=false,badAck=false,failRead=false,holdVerify=false;
  const contents=new EventEmitter();let loading=false;contents.isLoadingMainFrame=()=>loading;
  const open=new Map([[1,{id:1,isDestroyed:()=>false,webContents:contents}],[2,{id:2,isDestroyed:()=>false}]]);
  const mailbox={
    async auto(args){events.push(['auto',args.operation]);
      if(args.operation==='enable'){epoch++;lease='a'.repeat(31)+epoch;state='active';expired=false;return JSON.stringify({auto:{state,epoch,lease}});}
      const matches=args.epoch===epoch&&args.lease===lease;
      if(args.operation==='state')return JSON.stringify({auto:matches&&!expired&&state==='active'?{state,epoch,lease}:{state:'off',epoch}});
      if(!matches)throw Error('replaced');
      if(args.operation==='heartbeat'&&expired)throw Error('expired');
      if(args.operation==='resume'){expired=false;return JSON.stringify({auto:{state,epoch,lease}});}
      if(args.operation==='disable'){state='off';return JSON.stringify({auto:{state,epoch}});}
      return JSON.stringify({auto:{state,epoch,lease}});
    },
    async list(){events.push(['list']);if(failRead)throw Error('temporary');return JSON.stringify({messages:rows.slice(0,20),nextAutoId:overrideCandidate===undefined?(rows.find(r=>r.status==='pending'&&r.autoEligible!==false)?.id??null):overrideCandidate});},
    async reserve(args){events.push(['reserve',args.mode]);assert.equal(args.epoch,epoch);assert.equal(args.lease,lease);const row=rows.find(r=>r.id===args.id);assert.equal(row.status,'pending');row.status='submitting';return JSON.stringify({message:{id:row.id,status:row.status,deliveryText:'original raw text'}});},
    async finish(args){events.push(['finish',args.status]);rows.find(r=>r.id===args.id).status=args.status;return JSON.stringify({message:{id:args.id,status:args.status}});},
  };
  const windows={get:id=>open.get(id),on:(_event,fn)=>{close=fn;return()=>{close=undefined;};}};
  const endpoints={get:id=>endpointOn?{id,url:'http://127.0.0.1:12345',headers:{authorization:'private-auth'},sameMachine:true}:undefined};
  const clients=[];
  const makeClient=options=>{clients.push(options);return{session:{
    get:async(args,opts)=>{events.push(['verify',args.sessionID]);if(holdVerify){if(typeof holdVerify==='function')await holdVerify();else return new Promise(()=>{});}assert.equal(opts.headers['x-opencode-directory'],encodeURIComponent(binding.directory));return{id:args.sessionID,location:{directory:badDirectory?'/wrong':binding.directory},time:{}};},
    prompt:async(args,opts)=>{events.push(['prompt',args]);assert.equal(rows.filter(r=>r.status==='submitting').length,1);assert.equal(args.delivery,'queue');assert.equal(args.text,'original raw text');assert.equal(opts.headers['x-opencode-directory'],encodeURIComponent(binding.directory));return{id:'admitted',type:'user',sessionID:badAck?'wrong':args.sessionID};},
  }};};
  let cleared=false;
  const worker=createMainAutoWorker({mailbox,endpoints,windows,makeClient,setIntervalFn:()=>({unref(){}}),clearIntervalFn:()=>{cleared=true;}});
  return{worker,events,rows,clients,mailbox,open,windows,endpoints,contents,candidate:id=>{overrideCandidate=id;},loading:value=>{loading=value;},
    expired:()=>{expired=true;},endpointOff:()=>{endpointOn=false;},endpointOn:()=>{endpointOn=true;},badDirectory:()=>{badDirectory=true;},badAck:()=>{badAck=true;},hangVerify:()=>{holdVerify=true;},recoverVerify:()=>{holdVerify=false;},beforeVerify:fn=>{holdVerify=fn;},failRead:()=>{failRead=true;},recoverRead:()=>{failRead=false;},close:id=>{open.delete(id);close?.({id});},cleared:()=>cleared,
    control:(operation,b=binding,c=caller)=>worker.control(JSON.stringify({operation,...(b?{binding:b}:{})}),c),};
}

test('renderer routing keeps same-session blur/remount but clears a real route or server change',()=>{
 const session={id:binding.sessionID,directory:binding.directory,visit:{},server:{id:binding.serverID,local:true}};
 assert.equal(rendererRouting(binding,'/session',undefined,'/session').clear,false);
 assert.deepEqual(rendererRouting(binding,'/session',undefined,'/session').binding,binding);
 assert.equal(rendererRouting(binding,'/session',{...session,visit:{}},'/session').clear,false);
 assert.equal(rendererRouting(binding,'/session',{...session,visit:{}},'/session?focused=true').clear,false);
 assert.equal(rendererRouting(binding,'/session',undefined,'/session?focused=true').clear,false);
 assert.equal(rendererRouting(binding,'/session',undefined,'/home').clear,true);
 assert.equal(rendererRouting(binding,'/session',{...session,server:{id:'other',local:false}},'/session').clear,true);
});

test('main worker is off by default and receives only verified native endpoints',async()=>{
 const f=fixture();try{
  await f.control('bind');await f.worker.tick(1);assert.equal(f.events.filter(e=>e[0]==='prompt').length,0);
  await assert.rejects(f.worker.control(JSON.stringify({operation:'enable',binding:{...binding,url:'https://attacker'}}),caller),/Invalid/);
  await assert.rejects(f.worker.control(JSON.stringify({operation:'enable',binding,window:2}),caller),/Invalid/);
  await assert.rejects(f.control('enable',binding,{window:99}),/window/);
  f.badDirectory();await f.control('enable');assert.equal(f.worker.state(1).auto,false);assert.equal(f.events.some(e=>e[1]==='enable'),false);
 }finally{await f.worker.dispose();}
});

test('Manual and state remain responsive during a slow native SDK verification',async()=>{
 const f=fixture();try{
  f.hangVerify();const enabling=f.control('enable');await new Promise(r=>setImmediate(r));
  assert.equal(parsed(await f.control('state')).status,'starting');
  await f.control('disable');assert.equal(f.worker.state(1).auto,false);await enabling;
  assert.equal(f.events.some(e=>e[1]==='enable'),false);
  f.recoverVerify();await f.control('enable');assert.equal(f.worker.state(1).auto,true);
 }finally{await f.worker.dispose();}
});

test('main Auto survives focus loss, no renderer polling and same-session remount',async()=>{
 const f=fixture();try{
  await f.control('enable');assert.equal(f.worker.state(1).auto,true);
  await f.worker.tick(1);assert.equal(f.rows[0].status,'submitted');assert.equal(f.events.filter(e=>e[0]==='prompt').length,1);
  await f.control('bind',{...binding});assert.equal(parsed(await f.control('state')).auto,true);
  await f.worker.tick(1);assert.equal(f.events.filter(e=>e[0]==='prompt').length,1);
  assert.equal(f.clients[0].baseUrl,'http://127.0.0.1:12345');assert.equal(f.clients[0].headers.authorization,'private-auth');
  const publicState=JSON.stringify(f.worker.state(1));assert.ok(!publicState.includes('private-auth'));assert.ok(!publicState.includes('a'.repeat(31)));
 }finally{await f.worker.dispose();assert.equal(f.cleared(),true);}
});

test('public renderer navigation suspends execution until same SDK binding returns ready',async()=>{
 const f=fixture();try{
  await f.control('enable');f.contents.emit('blur');f.contents.emit('did-start-navigation',{},'app://same',true,true);assert.equal(f.worker.state(1).suspended,false);
  f.loading(true);f.contents.emit('did-start-navigation',{},'app://reload',false,true);assert.equal(f.worker.state(1).auto,true);assert.equal(f.worker.state(1).suspended,true);
  await f.worker.tick(1);assert.equal(f.events.some(e=>e[0]==='prompt'),false);assert.equal(parsed(await f.control('state')).auto,true);
  await f.control('bind');assert.equal(f.worker.state(1).suspended,true);
  f.loading(false);await f.control('bind');assert.equal(f.worker.state(1).suspended,false);assert.equal(f.worker.state(1).auto,true);
  await f.worker.tick(1);assert.equal(f.rows[0].status,'submitted');assert.equal(f.events.filter(e=>e[0]==='auto'&&e[1]==='enable').length,1);
 }finally{await f.worker.dispose();}
});

test('renderer crash keeps preference but different binding or Manual turns it off',async()=>{
 const f=fixture();const otherListener=()=>{};f.contents.on('render-process-gone',otherListener);
 try{
  await f.control('enable');f.contents.emit('render-process-gone',{}, {reason:'crashed'});await f.worker.tick(1);assert.equal(f.worker.state(1).auto,true);assert.equal(f.worker.state(1).suspended,true);assert.equal(f.rows[0].status,'pending');
  await f.control('disable');assert.equal(f.worker.state(1).auto,false);await f.control('bind');assert.equal(f.worker.state(1).auto,false);
  await f.control('enable');f.contents.emit('render-process-gone',{},{});await f.control('bind',{...binding,sessionID:'changed'});assert.equal(f.worker.state(1).auto,false);
 }finally{await f.worker.dispose();assert.equal(f.contents.listenerCount('did-start-navigation'),0);assert.equal(f.contents.listenerCount('render-process-gone'),1);}
});

test('expired same-owner lease resumes only after native session revalidation',async()=>{
 const f=fixture();try{
  await f.control('enable');f.expired();f.events.length=0;await f.worker.tick(1);
  const resume=f.events.findIndex(e=>e[0]==='auto'&&e[1]==='resume'),verify=f.events.findIndex(e=>e[0]==='verify');
  assert.ok(verify>=0&&resume>verify);assert.equal(f.events.some(e=>e[1]==='enable'),false);assert.equal(f.rows[0].status,'submitted');
 }finally{await f.worker.dispose();}
});

test('Auto skips manual-only and unsupported rows beyond the visible page',async()=>{
 const f=fixture();try{
  const visible=Array.from({length:20},(_,i)=>({id:(i+100).toString(16).padStart(12,'0'),status:'pending',seq:i+1,autoEligible:false,...(i%2?{noAuto:true}:{attachments:[{name:'unsupported.txt'}]})}));
  f.rows.splice(0,1,...visible,{id:'abcdef123456',status:'pending',seq:21,autoEligible:true});
  f.candidate(null);await f.control('enable');await f.worker.tick(1);
  assert.ok(!f.events.some(e=>e[0]==='reserve'));assert.equal(f.worker.state(1).status,'active');
  f.candidate('abcdef123456');await f.worker.tick(1);
  assert.equal(f.rows[20].status,'submitted');assert.ok(visible.every(row=>row.status==='pending'));
  assert.equal(f.events.filter(e=>e[0]==='prompt').length,1);
 }finally{await f.worker.dispose();}
});

test('another owner replacing the Auto lease during final SDK verification prevents handoff',async()=>{
 const f=fixture();try{
   await f.control('enable');let checks=0;
   f.beforeVerify(async()=>{if(++checks===2)await f.mailbox.auto({operation:'enable'});});
   await f.worker.tick(1);
   assert.equal(f.rows[0].status,'unknown');assert.ok(!f.events.some(e=>e[0]==='prompt'));
   assert.equal(JSON.parse(await f.mailbox.auto({operation:'state',epoch:2,lease:'a'.repeat(31)+'2'})).auto.state,'active');
 }finally{await f.worker.dispose();}
});

test('temporary endpoint/read loss pauses wanted Auto rather than turning it into Manual',async()=>{
 const f=fixture();try{
  await f.control('enable');f.endpointOff();await f.worker.tick(1);assert.equal(f.worker.state(1).auto,true);assert.equal(f.worker.state(1).status,'paused');assert.equal(f.rows[0].status,'pending');
  f.endpointOn();f.failRead();await f.worker.tick(1);assert.equal(f.worker.state(1).auto,true);assert.equal(f.rows[0].status,'pending');
  f.recoverRead();await f.worker.tick(1);assert.equal(f.rows[0].status,'submitted');
 }finally{await f.worker.dispose();}
});

test('actual route change and explicit Manual stop; stale window close cannot revoke replacement',async()=>{
 const f=fixture();try{
  await f.control('enable');await f.control('bind',{...binding,sessionID:'another'});assert.equal(f.worker.state(1).auto,false);await f.worker.tick(1);assert.equal(f.rows[0].status,'pending');
  await f.control('enable',binding,{window:2});f.close(1);await new Promise(r=>setImmediate(r));assert.equal(f.worker.state(2).auto,true);
  await f.control('disable',binding,{window:2});assert.equal(f.worker.state(2).auto,false);await f.worker.tick(2);assert.equal(f.rows[0].status,'pending');
 }finally{await f.worker.dispose();}
});

test('old failed admission finalization cannot stop a new same-session grant',async()=>{
 const f=fixture();let complete;
 try{
  await f.control('enable');f.badAck();const finish=f.mailbox.finish;
  f.mailbox.finish=args=>args.status==='unknown'?new Promise(resolve=>{complete=async()=>resolve(await finish(args));}):finish(args);
  const old=f.worker.tick(1);await new Promise(r=>setImmediate(r));assert.ok(complete);
  await f.control('disable');await f.control('enable');assert.equal(f.worker.state(1).auto,true);
  await complete();await old;assert.equal(f.worker.state(1).auto,true);
 }finally{await f.worker.dispose();}
});

test('old empty list cannot replace a new starting phase',async()=>{
 const f=fixture();let complete;
 try{
  await f.control('enable');f.mailbox.list=()=>new Promise(resolve=>{complete=()=>resolve(JSON.stringify({messages:[]}));});
  const old=f.worker.tick(1);await new Promise(r=>setImmediate(r));assert.ok(complete);
  await f.control('disable');f.hangVerify();const next=f.control('enable');await new Promise(r=>setImmediate(r));assert.equal(f.worker.state(1).status,'starting');
  complete();await old;assert.equal(f.worker.state(1).status,'starting');await f.control('disable');await next;
 }finally{await f.worker.dispose();}
});

test('old lease state response cannot revoke a replacement same-record grant',async()=>{
 const f=fixture();let complete;
 try{
  await f.control('enable');f.expired();const auto=f.mailbox.auto;
  f.mailbox.auto=args=>args.operation==='resume'?Promise.reject(Error('temporary')):args.operation==='state'&&args.epoch===1?new Promise(resolve=>{complete=()=>resolve(JSON.stringify({auto:{state:'off',epoch:2}}));}):auto(args);
  const old=f.worker.tick(1);await new Promise(r=>setImmediate(r));assert.ok(complete);
  await f.control('disable');await f.control('enable');complete();await old;assert.equal(f.worker.state(1).auto,true);
 }finally{await f.worker.dispose();}
});

test('failed admission records unknown once and stops wanted Auto',async()=>{
 const f=fixture();try{
  await f.control('enable');f.badAck();await f.worker.tick(1);assert.equal(f.rows[0].status,'unknown');assert.equal(f.worker.state(1).auto,false);
  await f.control('enable');f.rows[0].status='pending';await f.worker.tick(1);assert.equal(f.events.filter(e=>e[0]==='prompt').length,1);
 }finally{await f.worker.dispose();}
});

test('real mailbox reserve/finalize works without a renderer timer or a model',async()=>{
 const root=resolve(import.meta.dirname,'../../../..'),temp=mkdtempSync(join(tmpdir(),'ac-main-auto-')),runtime=join(temp,'inbox'),python=testPython();const mailboxId='pull-opencode-'+'e'.repeat(32);
 const dir=resolve(temp),b={...binding,directory:dir};let worker,mailbox;
 try{
  execFileSync(python,['-c',`import sys;sys.path.insert(0,${JSON.stringify(join(root,'core'))})\nfrom inbox_store import Store\ns=Store(${JSON.stringify(runtime)})\ns.register_pull('opencode','opencode',${JSON.stringify(mailboxId)})\ns.add('test','main-host-auto',to=${JSON.stringify(mailboxId)})`],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
  mailbox=createMailbox({python,server:join(root,'hosts/pull_mcp/server.py'),storeCode:join(root,'core'),runtime,mailboxId});
  let sends=0;worker=createMainAutoWorker({mailbox,windows:{get:()=>({id:1,isDestroyed:()=>false}),on:()=>()=>{}},endpoints:{get:id=>({id,url:'http://127.0.0.1:1234',headers:{},sameMachine:true})},makeClient:()=>({session:{get:async()=>({id:b.sessionID,location:{directory:dir},time:{}}),prompt:async({text})=>{sends++;assert.match(text,/main-host-auto/);return{id:'admitted',type:'user',sessionID:b.sessionID};}}}),setIntervalFn:()=>({unref(){}}),clearIntervalFn:()=>{}});
  await worker.control(JSON.stringify({operation:'enable',binding:b}),caller);
  execFileSync(python,['-c',`import sys,time;sys.path.insert(0,${JSON.stringify(join(root,'core'))})\nfrom inbox_store import Store\ns=Store(${JSON.stringify(runtime)})\nwith s._locked():\n _,state=s._load()\n state['auto'][${JSON.stringify(mailboxId)}]['nativeHeartbeat']=time.time()-45\n s._save_state(state)`],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
  await worker.tick(1);
  const view=parsed(await mailbox.list());assert.equal(view.messages[0].status,'submitted');assert.equal(sends,1);await worker.tick(1);assert.equal(sends,1);
 }finally{await worker?.dispose();mailbox?.dispose();assert.equal(dirname(resolve(temp)),resolve(tmpdir()));assert.ok(basename(temp).startsWith('ac-main-auto-'));rmSync(temp,{recursive:true,force:true});}
});
