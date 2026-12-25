import assert from 'node:assert/strict';
import test from 'node:test';
import {createNativeDelivery,captureTarget} from '../src/delivery.mjs';
const id='abcdef123456';
function fixture(){
 let current, sends=0,status='pending',auto={state:'off',epoch:0},args=[];
 const session={id:'real',directory:'/real workspace',visit:{},pending:false,server:{local:true,connected:true,client:{session:{prompt:async(input,options)=>{
  sends++;assert.equal(status,'submitting');assert.equal(input.sessionID,'real');assert.equal(input.text,'Raw sender\nBody');assert.equal(input.delivery,'queue');assert.equal(options.headers['x-opencode-directory'],'%2Freal%20workspace');return {id:'message-id',sessionID:'real',type:'user'};
 }}}}};current=session;
 const bridge={reserve:async text=>{const arg=JSON.parse(text);args.push(arg);if(status!=='pending')throw Error('no retry');status='submitting';return JSON.stringify({message:{id,status,deliveryText:'Raw sender\nBody'}});},finish:async text=>{status=JSON.parse(text).status;return JSON.stringify({message:{id,status}});},auto:async text=>{
 const a=JSON.parse(text);if(a.operation==='enable')auto={state:'active',epoch:auto.epoch+1,lease:'a'.repeat(32)};
 if(a.operation==='disable')auto={state:'off',epoch:auto.epoch};return JSON.stringify(auto);
 }};
 const delivery=createNativeDelivery({bridge,getSession:()=>current});
 return {delivery,bridge,session,route:next=>current=next,sends:()=>sends,status:()=>status,args};
}
test('manual reserves before exact native prompt and duplicate clicks never resend',async()=>{
 const f=fixture();assert.ok(captureTarget(f.session));await f.delivery.send(id);assert.equal(f.status(),'submitted');assert.equal(f.sends(),1);await f.delivery.send(id);assert.equal(f.sends(),1);f.delivery.dispose();
});
test('route changes after reservation prevent submission and record unknown',async()=>{
 const f=fixture();const reserve=f.bridge.reserve;f.bridge.reserve=async text=>{const result=await reserve(text);f.route({...f.session,visit:{}});return result;};
 await assert.rejects(f.delivery.send(id),/unknown/);assert.equal(f.sends(),0);assert.equal(f.status(),'unknown');f.delivery.dispose();
});
test('Auto is opt-in and bound to private lease and mounted route',async()=>{
 const f=fixture();await f.delivery.tick([{id,status:'pending'}]);assert.equal(f.sends(),0);
 await f.delivery.enable();assert.equal(f.delivery.state().auto,true);await f.delivery.tick([{id,status:'pending'}]);assert.equal(f.sends(),1);assert.equal(f.args[0].mode,'auto');assert.equal(f.args[0].lease,'a'.repeat(32));
 f.route({...f.session,visit:{}});f.delivery.routeChanged();await new Promise(r=>setImmediate(r));assert.equal(f.delivery.state().auto,false);f.delivery.dispose();
});
test('server refusal and wrong acknowledgement are unknown and never retried',async()=>{
 const f=fixture();f.session.server.client.session.prompt=async()=>({id:'wrong',sessionID:'other',type:'user'});
 await assert.rejects(f.delivery.send(id),/unknown/);assert.equal(f.status(),'unknown');await f.delivery.send(id);assert.equal(f.args.length,1);f.delivery.dispose();
});
