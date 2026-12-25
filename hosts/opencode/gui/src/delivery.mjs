export function captureTarget(session) {
  if (!session || session.pending || typeof session.id !== 'string' || !session.id || typeof session.directory !== 'string' ||
      !session.directory || !session.visit || !session.server?.local || !session.server?.connected ||
      typeof session.server.client?.session?.prompt !== 'function') return undefined;
  return {session,visit:session.visit,id:session.id,directory:session.directory,server:session.server,client:session.server.client};
}
export function targetCurrent(target, session) {
  return !!target && session===target.session && session.visit===target.visit && session.id===target.id &&
    session.directory===target.directory && session.server===target.server && session.server.client===target.client &&
    session.server.connected===true && session.pending!==true;
}
// Capture synchronously, before the IPC that stops Auto can yield to a route change.
export async function deliverFromClick({ id, getSession, stopAuto, send }) {
  const session = getSession();
  const target = captureTarget(session);
  if (!target) throw Error('No trusted local session');
  await stopAuto(session);
  if (!targetCurrent(target, getSession())) throw Error('Session route changed');
  return send(id, 'manual', target);
}

/** Exactly one native admission attempt. Reservation/finalization are owned by the fixed-mailbox main bridge. */
export function createNativeDelivery({bridge,getSession,onChange=()=>{},timeoutMs=20000}) {
  let ended=false,busy=false,automatic,epoch=0;
  const attempted=new Set();
  const current=target=>!ended && targetCurrent(target,getSession());
  async function disable() {
    const old=automatic;automatic=undefined;epoch++;onChange();
    if(old) try {await bridge.auto(JSON.stringify({operation:'disable',epoch:old.epoch,lease:old.lease}));}catch{}
  }
  async function enable() {
    await disable();const target=captureTarget(getSession());if(!target||ended)throw Error('No trusted local session');
    const generation=epoch;const payload=JSON.parse(await bridge.auto(JSON.stringify({operation:'enable'})));const result=payload.auto||payload;
    if(!result || result.state!=='active'||!Number.isSafeInteger(result.epoch)||typeof result.lease!=='string')throw Error('Auto unavailable');
    if(!current(target)||generation!==epoch){try{await bridge.auto(JSON.stringify({operation:'disable',epoch:result.epoch,lease:result.lease}));}catch{}return;}
    automatic={target,epoch:result.epoch,lease:result.lease};onChange();
  }
  async function send(id,mode='manual',boundTarget) {
    if(ended||busy||attempted.has(id))return false;
    const target=mode==='auto'?automatic?.target:boundTarget??captureTarget(getSession());
    if(!target||!current(target)) {if(mode==='auto')await disable();throw Error('Session route changed');}
    const lease=automatic;busy=true;onChange();let reserved=false;
    try {
      const args={id,mode,...(mode==='auto'?{epoch:lease.epoch,lease:lease.lease}:{})};
      const reply=JSON.parse(await bridge.reserve(JSON.stringify(args)));const message=reply.message;
      if(message?.id!==id||typeof message.deliveryText!=='string')throw Error('Invalid reservation');
      reserved=true;attempted.add(id);
      let acknowledged=false,timer;
      try {
        if(!current(target)||mode==='auto'&&automatic!==lease)throw Error('Session route changed');
        const controller=new AbortController();
        const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(Error('Admission timeout'));},timeoutMs);});
        const response=await Promise.race([target.client.session.prompt({sessionID:target.id,text:message.deliveryText,delivery:'queue'},
          {headers:{'x-opencode-directory':encodeURIComponent(target.directory)},signal:controller.signal}),timeout]);
        // A documented inbox user entry is the server's explicit admission acknowledgment.
        acknowledged=!!response && typeof response.id==='string' && !!response.id && response.type==='user' && response.sessionID===target.id && current(target);
      }catch{}finally{clearTimeout(timer);}
      await bridge.finish(JSON.stringify({id,status:acknowledged?'submitted':'unknown'}));
      if(!acknowledged)throw Error('Outcome unknown; never resend');
      return true;
    }catch(error){if(reserved&&mode==='auto'&&automatic===lease)await disable();throw error;}
    finally{busy=false;onChange();}
  }
  async function tick(messages) {
    if(!automatic||ended||busy)return;
    const lease=automatic;if(!current(lease.target)){await disable();return;}
    try {
      const payload=JSON.parse(await bridge.auto(JSON.stringify({operation:'heartbeat',epoch:lease.epoch,lease:lease.lease})));const state=payload.auto||payload;
      if(automatic!==lease)return;
      if(state?.state!=='active'||state.epoch!==lease.epoch){await disable();return;}
      const next=messages.find(message=>message.status==='pending'&&!attempted.has(message.id));if(next)await send(next.id,'auto');
    }catch{if(automatic===lease)await disable();}
  }
  function routeChanged(){if(automatic&&!current(automatic.target))void disable();}
  function dispose(){ended=true;void disable();}
  return {send,enable,disable,tick,routeChanged,dispose,state:()=>({busy,auto:!!automatic,available:!!captureTarget(getSession())})};
}
