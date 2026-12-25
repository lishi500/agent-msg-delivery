import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { resolve, join } from 'node:path';
import { execFileSync, spawn } from 'node:child_process';
import test from 'node:test';
import { attachDeliveryBridge } from '../canvas/delivery.mjs';
import { createInboxCanvas } from '../canvas/runtime.mjs';

const flush=()=>new Promise(r=>setImmediate(r));
const testPython = () => execFileSync(process.env.AGENT_MSG_DELIVERY_TEST_PYTHON || (process.platform==='win32' ? 'python' : 'python3'), ['-X','utf8','-c','import sys; print(sys.executable)'], {encoding:'utf8'}).trim();
const nativePlatforms = process.platform==='win32' ? ['win32'] : [process.platform,'win32'];
class Channel extends EventEmitter { replies=[];destroyed=false;write(text){this.replies.push(JSON.parse(text));}destroy(){this.destroyed=true;} }
const request=(id='a',messageId='abcdef012345')=>({id,messageId,method:'deliver',prompt:'Raw sender and body'});

test('private status checks original native liveness without model messages',async()=>{
 const stream=new Channel();let active=true,sends=0;const session={sessionId:'private-id',send:async()=>{sends++;return 'not called';}};
 const stop=attachDeliveryBridge(stream,{getSession:()=>session,isActive:()=>active});
 stream.emit('data',Buffer.from(JSON.stringify({id:'status-one',method:'status'})+'\n'));await flush();
 assert.deepEqual(stream.replies[0],{id:'status-one',ok:true,available:true});assert.equal(sends,0);
 active=false;stream.emit('data',Buffer.from(JSON.stringify({id:'status-two',method:'status'})+'\n'));await flush();
 assert.equal(stream.replies[1].available,false);assert.equal(sends,0);assert.ok(!JSON.stringify(stream.replies).includes('private-id'));stop();
});

test('native status uses public canvas.list and rejects disconnected cached sessions',async()=>{
 const stream=new Channel();let probes=0,broken=false;const session={sessionId:'cached',send:()=>assert.fail('no model send'),rpc:{canvas:{list:async()=>{probes++;if(broken)throw Error('connection closed');return {canvases:[]};}}}};
 const stop=attachDeliveryBridge(stream,{getSession:()=>session,isActive:()=>true});
 stream.emit('data',Buffer.from(JSON.stringify({id:'live',method:'status'})+'\n'));await flush();assert.equal(probes,1);assert.equal(stream.replies[0].available,true);
 broken=true;stream.emit('data',Buffer.from(JSON.stringify({id:'closed',method:'status'})+'\n'));await flush();assert.equal(probes,2);assert.equal(stream.replies[1].available,false);stop();
});

test('slow status RPC times out and cannot validate a changed original binding',async()=>{
 const stream=new Channel();let release;const session={sessionId:'original',send:()=>assert.fail('no model send'),rpc:{canvas:{list:()=>new Promise(resolve=>release=resolve)}}};
 const stop=attachDeliveryBridge(stream,{getSession:()=>session,isActive:()=>true,statusTimeoutMs:5});
 stream.emit('data',Buffer.from(JSON.stringify({id:'timeout',method:'status'})+'\n'));await new Promise(resolve=>setTimeout(resolve,15));assert.equal(stream.replies[0].available,false);release({canvases:[]});await flush();assert.equal(stream.replies.length,1);
 stream.emit('data',Buffer.from(JSON.stringify({id:'changed',method:'status'})+'\n'));await flush();session.sessionId='different';release({canvases:[]});await flush();assert.equal(stream.replies[1].available,false);stop();
});

test('private bridge targets captured SDK session and fences duplicate messages', async()=>{
 const stream=new Channel();let sends=0;const session={sessionId:'trusted',send:async input=>{assert.equal(input.prompt,'Raw sender and body');sends++;return 'admitted-user-message';}};
 const stop=attachDeliveryBridge(stream,{getSession:()=>session,isActive:()=>true});
 stream.emit('data',Buffer.from(JSON.stringify(request())+'\n'));await flush();
 assert.equal(sends,1);assert.equal(stream.replies[0].ok,true);
 stream.emit('data',Buffer.from(JSON.stringify(request('b'))+'\n'));await flush();assert.equal(sends,1);assert.equal(stream.replies[1].ok,false);
 stream.emit('data',Buffer.from(JSON.stringify({...request('c','abcdef012346'),sessionId:'attacker'})+'\n'));await flush();assert.equal(sends,1);stop();
});

test('a Canvas refuses delivery after the same SDK object changes session identity',async()=>{
 const session={sessionId:'original',send:async()=>{assert.fail('wrong-session send');}};
 const child=new EventEmitter();child.stdin=new Channel();child.stdout=new EventEmitter();const socket=new Channel();child.stdio=[child.stdin,child.stdout,null,socket];child.kill=()=>{child.emit('exit');return true;};
 const canvas=createInboxCanvas({python:resolve('test/python'),browser:resolve('test/browser.py'),runtime:resolve('test/inbox'),mailbox:'copilot',mailboxId:'pull-copilot-'+'a'.repeat(32)},{getSession:()=>session,spawn:()=>child,platform:'darwin'});
 const opening=canvas.options.open({instanceId:'old'});child.stdout.emit('data',Buffer.from('Private Inbox URL (do not share): http://127.0.0.1:54321/#token='+ 's'.repeat(43)+'\n'));await opening;
 session.sessionId='different';socket.emit('data',Buffer.from(JSON.stringify(request())+'\n'));await flush();assert.equal(socket.replies[0].ok,false);canvas.dispose();
});

test('UTF-8 payload survives a split inside a Chinese character',async()=>{
 const stream=new Channel();let actual;
 const session={sessionId:'trusted',send:async({prompt})=>{actual=prompt;return 'admitted';}};
 const stop=attachDeliveryBridge(stream,{getSession:()=>session,isActive:()=>true});
 const prompt='原始发件人：中文正文';const wire=Buffer.from(JSON.stringify({...request(),prompt})+'\n');const split=wire.indexOf(Buffer.from('原'))+1;
 stream.emit('data',wire.subarray(0,split));stream.emit('data',wire.subarray(split));await flush();assert.equal(actual,prompt);stop();
});

test('send timeout is unknown and a late success never retries',async()=>{
 const stream=new Channel();let done,sends=0;const session={sessionId:'trusted',send:()=>{sends++;return new Promise(r=>done=r);}};
 const stop=attachDeliveryBridge(stream,{getSession:()=>session,isActive:()=>true,timeoutMs:5});
 stream.emit('data',Buffer.from(JSON.stringify(request())+'\n'));await new Promise(r=>setTimeout(r,15));
 assert.equal(stream.replies[0].uncertain,true);done('late');await flush();assert.equal(stream.replies.length,1);assert.equal(sends,1);stop();
});

for (const platform of nativePlatforms) {
test(`${platform} Canvas Auto runs without renderer heartbeat or delivery calls`,async()=>{
 const root=resolve(import.meta.dirname,'../../..'),temp=mkdtempSync(join(tmpdir(),'ac-native-auto-')),runtime=join(temp,'inbox'),python=testPython(),mailboxId='pull-copilot-'+'b'.repeat(32);let canvas,childClosed,sends=0;
 const code=`import sys;sys.path.insert(0,${JSON.stringify(join(root,'core'))})\nfrom inbox_store import Store\ns=Store(${JSON.stringify(runtime)})\ns.register_pull('copilot','copilot',${JSON.stringify(mailboxId)})\na=s.add('sender','auto fixture',to=${JSON.stringify(mailboxId)})\nprint(a['id'])`;
 const id=execFileSync(python,['-c',code],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}}).toString().trim();
 try{
  const session={sessionId:'bound-native',send:async()=>{sends++;return 'admitted';}};
  canvas=createInboxCanvas({python,browser:join(root,'hosts/pull_mcp/browser.py'),runtime,mailbox:'copilot',mailboxId},{platform,getSession:()=>session,spawn:(...args)=>{
   const child=spawn(...args);childClosed=new Promise(resolve=>child.once('close',resolve));return child;
  }});
  const view=await canvas.options.open({instanceId:'auto-test'}),u=new URL(view.url),token=new URLSearchParams(u.hash.slice(1)).get('token');u.hash='';
  const post=(name,args)=>fetch(new URL('/api/'+name,u),{method:'POST',headers:{Origin:'null',Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify(args)});
  assert.equal((await post('agent_msg_deliver',{id,mode:'auto',epoch:0,lease:'a'.repeat(32)})).status,400);assert.equal(sends,0);
  const enabled=await (await post('agent_msg_auto',{operation:'enable'})).json(),lease=enabled.structuredContent.auto;assert.equal(lease.state,'active');
  let submitted=false;
  for(let attempt=0;attempt<100&&!submitted;attempt++){
   const view=await (await post('agent_msg_view',{})).json();
   submitted=view.structuredContent.messages.some(m=>m.id===id&&m.status==='submitted');
   if(!submitted) await new Promise(resolve=>setTimeout(resolve,30));
  }
  assert.equal(submitted,true);
  assert.equal(sends,1);
  const restored=await (await post('agent_msg_auto',{operation:'state'})).json();assert.equal(restored.structuredContent.workerOwned,true);assert.equal(restored.structuredContent.auto.lease,lease.lease);
  const statusCode=`import sys;sys.path.insert(0,${JSON.stringify(join(root,'core'))})\nfrom inbox_store import Store\ns=Store(${JSON.stringify(runtime)})\nprint(s.pull_view(${JSON.stringify(mailboxId)},'copilot')[1][0]['status'])`;
  assert.equal(execFileSync(python,['-c',statusCode],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}}).toString().trim(),'submitted');
  await post('agent_msg_auto',{operation:'disable',epoch:lease.epoch,lease:lease.lease});
  assert.equal((await post('agent_msg_deliver',{id,mode:'auto',epoch:lease.epoch,lease:lease.lease})).status,400);assert.equal(sends,1);
 }finally{canvas?.dispose();await childClosed;assert.ok(resolve(temp).startsWith(join(resolve(tmpdir()),'ac-native-auto-')));rmSync(temp,{recursive:true,force:true});}
});

test(`authenticated ${platform} Canvas handoff reserves before SDK send and records submitted once`,async()=>{
 const root=resolve(import.meta.dirname,'../../..');const temp=mkdtempSync(join(tmpdir(),'ac-native-delivery-'));const runtime=join(temp,'inbox');
 const mailboxId='pull-copilot-'+'a'.repeat(32);const python=testPython();let canvas, childClosed;
 const setup=`import sys;sys.path.insert(0,${JSON.stringify(join(root,'core'))})\nfrom inbox_store import Store\ns=Store(${JSON.stringify(runtime)})\ns.register_pull('copilot','copilot',${JSON.stringify(mailboxId)})\na=s.add('raw-sender','Synthetic native delivery body',to=${JSON.stringify(mailboxId)})\nprint(a['id'])`;
 const id=execFileSync(python,['-c',setup],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}}).toString().trim();let sends=0;
 const status=()=>execFileSync(python,['-c',`import sys;sys.path.insert(0,${JSON.stringify(join(root,'core'))})\nfrom inbox_store import Store\ns=Store(${JSON.stringify(runtime)})\nprint(s.pull_view(${JSON.stringify(mailboxId)},'copilot')[1][0]['status'])`],{env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}}).toString().trim();
 try {
  const session={sessionId:'native-sdk-session',send:async({prompt})=>{assert.equal(status(),'submitting');assert.match(prompt,/raw-sender/);assert.match(prompt,/Synthetic native delivery body/);sends++;return 'admitted-user-message';}};
  canvas=createInboxCanvas({python,browser:join(root,'hosts/pull_mcp/browser.py'),runtime,mailbox:'copilot',mailboxId},{platform,getSession:()=>session,spawn:(...args)=>{
   const child=spawn(...args);childClosed=new Promise(resolve=>child.once('close',resolve));return child;
  }});
  const view=await canvas.options.open({instanceId:'test'});const url=new URL(view.url);const token=new URLSearchParams(url.hash.slice(1)).get('token');url.hash='';
  const post=(name,args,auth=true)=>fetch(new URL('/api/'+name,url),{method:'POST',headers:{Origin:'null','Content-Type':'application/json',...(auth?{Authorization:'Bearer '+token}:{})},body:JSON.stringify(args)});
  assert.equal((await post('agent_msg_deliver',{id},false)).status,401);assert.equal(status(),'pending');
  assert.equal((await post('agent_msg_deliver',{id,sessionId:'attacker'})).status,400);assert.equal(sends,0);
  const reply=await (await post('agent_msg_deliver',{id})).json();assert.equal(reply.structuredContent.status,'submitted');assert.equal(sends,1);assert.equal(status(),'submitted');
  assert.equal((await post('agent_msg_deliver',{id})).status,400);assert.equal(sends,1);
 } finally {canvas?.dispose();await childClosed;assert.ok(resolve(temp).startsWith(join(resolve(tmpdir()),'ac-native-delivery-')));rmSync(temp,{recursive:true,force:true});}
});
}
