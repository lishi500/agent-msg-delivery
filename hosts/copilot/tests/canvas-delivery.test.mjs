import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import test from 'node:test';
import { attachDeliveryBridge } from '../canvas/delivery.mjs';

const flush=()=>new Promise(resolve=>setImmediate(resolve));
function fixture(options={}) {
 const stream=new EventEmitter();stream.destroyed=false;const replies=[];
 stream.write=data=>replies.push(JSON.parse(data));stream.destroy=()=>{stream.destroyed=true;stream.emit('close');};
 const sends=[];const session={sessionId:'trusted-native-session',send:async input=>{sends.push(input);return 'submitted-user-message';}};
 const state={session,active:true};
 const dispose=attachDeliveryBridge(stream,{getSession:()=>state.session,isActive:()=>state.active,timeoutMs:20,...options});
 const request=(changes={})=>stream.emit('data',Buffer.from(JSON.stringify({id:'correlation',method:'deliver',messageId:'abcdef123456',prompt:'raw-sender\nraw body',...changes})+'\n'));
 return {stream,replies,sends,session,state,dispose,request};
}

test('private native send happens once and duplicate never retries',async()=>{
 const f=fixture();f.request();await flush();
 assert.deepEqual(f.sends,[{prompt:'raw-sender\nraw body'}]);
 assert.deepEqual(f.replies[0],{id:'correlation',ok:true,messageId:'submitted-user-message'});
 f.request({id:'second'});await flush();assert.equal(f.sends.length,1);assert.equal(f.replies[1].ok,false);f.dispose();
});

test('untrusted session fields, wrong IDs and oversized prompts never send',async()=>{
 const f=fixture();
 f.request({sessionId:'attacker'});f.request({messageId:'bad'});f.request({prompt:'x'.repeat(97*1024)});
 await flush();assert.equal(f.sends.length,0);assert.equal(f.replies.length,3);assert.ok(f.replies.every(r=>r.ok===false));f.dispose();
});

test('inactive or replaced native session fails closed without send',async()=>{
 const f=fixture();f.state.active=false;f.request();await flush();assert.equal(f.sends.length,0);
 f.state.active=true;f.request({id:'changed'});f.state.session={sessionId:'other',send:()=>assert.fail('replacement must not send')};
 await flush();assert.equal(f.sends.length,0);assert.equal(f.replies.at(-1).uncertain,true);f.dispose();
});

test('send rejection or ambiguous return is unknown and never replayed',async()=>{
 for(const send of [async()=>{throw Error('network');},async()=>undefined]) {
  const f=fixture();let count=0;f.session.send=async p=>{count++;return send(p);};
  f.request();await flush();assert.equal(f.replies[0].uncertain,true);
  f.request({id:'retry'});await flush();assert.equal(count,1);f.dispose();
 }
});

test('timeout becomes unknown, late acceptance cannot produce a second terminal reply',async()=>{
 const f=fixture();let resolve;f.session.send=()=>new Promise(r=>{resolve=r;});
 f.request();await new Promise(r=>setTimeout(r,30));
 assert.deepEqual(f.replies,[{id:'correlation',ok:false,uncertain:true}]);
 resolve('late-message');await flush();assert.equal(f.replies.length,1);f.request({id:'retry'});await flush();assert.equal(f.replies.at(-1).uncertain,false);f.dispose();
});

test('closing Canvas while send is pending produces no success for a stale instance',async()=>{
 const f=fixture();let resolve;f.session.send=()=>new Promise(r=>{resolve=r;});f.request();await flush();
 f.state.active=false;resolve('accepted-but-stale');await flush();assert.equal(f.replies[0].uncertain,true);f.dispose();
});
