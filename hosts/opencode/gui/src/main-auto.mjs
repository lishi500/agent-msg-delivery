import { OpenCode } from '@opencode/client';
import { isAbsolute } from 'node:path';

const text = value => typeof value === 'string' && value.length > 0 && value.length <= 1024 && !/[\0\r\n]/.test(value);
export function nativeBinding(session) {
  if (!session || session.pending || !text(session.id) || !text(session.directory) || !session.server?.local || !text(session.server.id)) return undefined;
  return { sessionID: session.id, directory: session.directory, serverID: session.server.id };
}
export function rendererRouting(previousBinding,previousRoute,session,path) {
  const next=nativeBinding(session);
  const observed=session&&text(session.id)&&text(session.directory)&&text(session.server?.id)?{sessionID:session.id,directory:session.directory,serverID:session.server.id}:undefined;
  const same=(a,b)=>!!a&&!!b&&a.sessionID===b.sessionID&&a.serverID===b.serverID&&a.directory===b.directory;
  const sameConfirmed=!!(next&&previousBinding&&same(previousBinding,next));
  const pathOnly=value=>typeof value==='string'?value.split('?')[0]:value;
  const clear=(!sameConfirmed&&previousRoute!==undefined&&path!==undefined&&pathOnly(path)!==pathOnly(previousRoute))||!!(previousBinding&&observed&&!same(previousBinding,observed));
  return {clear,binding:next||(clear?undefined:previousBinding),route:path===undefined?previousRoute:path,next};
}
export function bindingKey(binding) {
  if (!binding || Object.keys(binding).some(k => !['sessionID','directory','serverID'].includes(k)) ||
      !text(binding.sessionID) || !text(binding.serverID) || !text(binding.directory) || !isAbsolute(binding.directory)) throw Error('Invalid native session binding');
  return [binding.serverID,binding.sessionID,binding.directory].join('\0');
}
const payload = value => typeof value === 'string' ? JSON.parse(value) : value;
const autoValue = value => { const data=payload(value); return data.auto || data; };

/** Host-owned Auto. Renderer blur/remount never grants or revokes this worker. */
export function createMainAutoWorker({mailbox,endpoints,windows,makeClient=OpenCode.make,onChange=()=>{},intervalMs=3000,
  setIntervalFn=setInterval,clearIntervalFn=clearInterval,timeoutMs=20000}={}) {
  const records=new Map(),attempted=new Set(),windowWatches=new Map();let disposed=false;
  function windowAlive(id) { const window=windows.get(id);return !!window && !window.isDestroyed?.(); }
  function current(record) { return !disposed && !record.suspended && records.get(record.window)===record && windowAlive(record.window); }
  function snapshot(record,binding) {
    const matches=record && (!binding || record.key===bindingKey(binding));
    return matches ? {auto:record.wanted,status:record.phase,busy:record.running,suspended:!!record.suspended,binding:{...record.binding},notice:record.notice || ''} : {auto:false,status:'off',busy:false,notice:''};
  }
  function changed(record) {onChange(record.window,snapshot(record));}
  function suspend(window) {
    const record=records.get(window);if(!record)return;
    record.suspended=true;record.generation++;record.activation=undefined;record.starting=false;
    for(const controller of record.controllers||[])controller.abort();
    record.phase='paused';record.notice='Native renderer is reloading; waiting for its verified session.';changed(record);
  }
  function watch(window) {
    if(windowWatches.has(window))return;
    const contents=windows.get(window)?.webContents;if(!contents||typeof contents.on!=='function')return;
    const navigation=(_event,details,inPlace,mainFrame)=>{const full=details&&typeof details==='object'?details.isMainFrame===true&&details.isInPlace===false:mainFrame===true&&inPlace===false;if(full)suspend(window);};
    const gone=()=>suspend(window);
    contents.on('did-start-navigation',navigation);contents.on('render-process-gone',gone);
    windowWatches.set(window,()=>{try{contents.removeListener('did-start-navigation',navigation);contents.removeListener('render-process-gone',gone);}catch{}});
  }
  async function release(lease) {if(lease)try{await mailbox.auto({operation:'disable',epoch:lease.epoch,lease:lease.lease});}catch{/* Never revoke a replacement lease. */}}
  async function stop(record,reason='') {
    record.wanted=false;record.phase='off';record.generation++;record.activation=undefined;record.starting=false;for(const controller of record.controllers||[])controller.abort();record.notice=reason;const lease=record.lease;record.lease=undefined;changed(record);await release(lease);
  }
  async function bind(window,binding) {
    watch(window);const key=bindingKey(binding);let record=records.get(window);
    if(record?.key===key){
      if(record.suspended&&!windows.get(window)?.webContents?.isLoadingMainFrame?.()){record.suspended=false;record.generation++;record.phase=record.wanted?'paused':'off';record.notice=record.wanted?'Native session reattached; verifying before resuming Auto.':'';changed(record);}
      return record;
    }
    const stopping=record?stop(record,'Native session changed; Auto stopped.'):Promise.resolve();
    record={window,key,binding:{...binding},generation:0,wanted:false,phase:'off',running:false,starting:false,suspended:!!windows.get(window)?.webContents?.isLoadingMainFrame?.(),controllers:new Set(),activation:undefined,notice:'',lease:undefined};records.set(window,record);await stopping;return record;
  }
  function endpoint(binding) {
    const value=endpoints.get(binding.serverID);
    if(!value || value.id!==binding.serverID || value.sameMachine!==true || typeof value.url!=='string')throw Error('Native endpoint unavailable');
    const url=new URL(value.url);
    if(!['http:','https:'].includes(url.protocol)||!['127.0.0.1','localhost','[::1]'].includes(url.hostname)||url.username||url.password||url.hash)throw Error('Native endpoint unavailable');
    return {id:value.id,url:value.url,headers:{...(value.headers||{})}};
  }
  const requestOptions=(binding,signal)=>({headers:{'x-opencode-directory':encodeURIComponent(binding.directory)},signal});
  async function verify(record) {
    const target=endpoint(record.binding),client=makeClient({baseUrl:target.url,headers:target.headers});const controller=new AbortController();record.controllers.add(controller);let timer;
    try {
      const aborted=new Promise((_,reject)=>controller.signal.addEventListener('abort',()=>reject(Error('Native request cancelled')),{once:true}));
      const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(Error('Native session verification timed out'));},timeoutMs);});
      const info=await Promise.race([client.session.get({sessionID:record.binding.sessionID},requestOptions(record.binding,controller.signal)),timeout,aborted]);
      if(info?.id!==record.binding.sessionID || info.location?.directory!==record.binding.directory || info.time?.archived)throw Error('Native session does not match');
      if(!current(record)||endpoint(record.binding).url!==target.url)throw Error('Native endpoint changed');
      return {client,url:target.url};
    }finally{clearTimeout(timer);record.controllers.delete(controller);}
  }
  async function renew(record) {
    const lease=record.lease;if(!lease)throw Error('Auto lease missing');
    let value;
    try{value=autoValue(await mailbox.auto({operation:'heartbeat',epoch:lease.epoch,lease:lease.lease}));}
    catch{
      // Only verify()'d unchanged native sessions reach this resume operation.
      try{value=autoValue(await mailbox.auto({operation:'resume',epoch:lease.epoch,lease:lease.lease}));}
      catch{
        try{const state=autoValue(await mailbox.auto({operation:'state',epoch:lease.epoch,lease:lease.lease}));if(state.epoch!==lease.epoch&&current(record)&&record.lease===lease){await stop(record,'Auto lease was replaced; enable it explicitly again.');}}
        catch{}
        throw Error('Auto lease unavailable');
      }
    }
    if(value.state!=='active'||value.epoch!==lease.epoch||value.lease!==lease.lease)throw Error('Auto lease unavailable');
  }
  async function tick(record) {
    if(!current(record)||!record.wanted||record.running||record.starting)return;
    record.running=true;const generation=record.generation,lease=record.lease;changed(record);
    const valid=()=>current(record)&&record.wanted&&record.generation===generation&&record.lease===lease;
    let reserved;
    try {
      const target=await verify(record);if(!valid())return;
      await renew(record);if(!valid())return;
      const view=payload(await mailbox.list());if(!valid())return;if(!Array.isArray(view.messages))throw Error('Inbox unavailable');
      // The broker selects across the full queue, including beyond the visible page.
      // A legacy response may only nominate a displayed row explicitly marked eligible.
      const nextId = Object.hasOwn(view, 'nextAutoId') ? view.nextAutoId :
        view.messages.filter(m=>m.status==='pending'&&m.autoEligible===true).sort((a,b)=>(a.seq||0)-(b.seq||0))[0]?.id;
      if(nextId!=null&&(typeof nextId!=='string'||!/^[0-9a-f]{12,32}$/.test(nextId)))throw Error('Invalid Auto candidate');
      if(!nextId||attempted.has(nextId)){record.phase='active';record.notice='';return;}
      const response=payload(await mailbox.reserve({id:nextId,mode:'auto',epoch:lease.epoch,lease:lease.lease}));
      if(response.message?.id!==nextId || typeof response.message.deliveryText!=='string')throw Error('Invalid reservation');
      reserved=response.message.id;attempted.add(reserved);
      if(!valid()||endpoint(record.binding).url!==target.url)throw Error('Native binding changed');
      const checked=await verify(record);if(!valid()||checked.url!==target.url)throw Error('Native binding changed');
      // The last asynchronous check must be the grant check, not host discovery:
      // another window can replace the Auto grant while native verification awaits.
      const state=autoValue(await mailbox.auto({operation:'state',epoch:lease.epoch,lease:lease.lease}));
      if(state.state!=='active'||state.epoch!==lease.epoch||state.lease!==lease.lease||!valid()||endpoint(record.binding).url!==target.url)throw Error('Auto lease changed');
      const controller=new AbortController();record.controllers.add(controller);let timer,accepted=false;
      try {
        const aborted=new Promise((_,reject)=>controller.signal.addEventListener('abort',()=>reject(Error('Native request cancelled')),{once:true}));
        const timeout=new Promise((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(Error('Native admission timed out'));},timeoutMs);});
        const ack=await Promise.race([checked.client.session.prompt({sessionID:record.binding.sessionID,text:response.message.deliveryText,delivery:'queue'},requestOptions(record.binding,controller.signal)),timeout,aborted]);
        accepted=!!ack && typeof ack.id==='string' && !!ack.id && ack.type==='user' && ack.sessionID===record.binding.sessionID && valid() && endpoint(record.binding).url===target.url;
      }catch{}finally{clearTimeout(timer);record.controllers.delete(controller);}
      await mailbox.finish({id:reserved,status:accepted?'submitted':'unknown'});reserved=undefined;
      if(!valid())return;
      if(!accepted){if(valid())await stop(record,'Delivery outcome unknown; Auto stopped. Never resend.');return;}
      record.phase='active';record.notice='';
    }catch{
      if(reserved){try{await mailbox.finish({id:reserved,status:'unknown'});}catch{}if(valid())await stop(record,'Delivery outcome unknown; Auto stopped. Never resend.');}
      else if(valid()){record.phase='paused';record.notice='Waiting for the verified native session or inbox.';}
    }finally{record.running=false;if(current(record))changed(record);}
  }
  async function control(input,caller) {
    if(disposed||!Number.isInteger(caller?.window)||!windowAlive(caller.window)||caller.signal?.aborted)throw Error('Native window unavailable');
    const args=payload(input);
    if(!args||Object.keys(args).some(k=>!['operation','binding'].includes(k))||!['bind','state','enable','disable','clear'].includes(args.operation))throw Error('Invalid native Auto operation');
    const id=caller.window;
    if(args.operation==='clear'){const record=records.get(id);if(record)await stop(record,'Native route changed; Auto stopped.');return snapshot(record);}
    const key=bindingKey(args.binding);const existing=records.get(id);
    if(args.operation==='state')return snapshot(existing,args.binding);
    if(args.operation==='disable'){if(existing?.key===key)await stop(existing);return snapshot(records.get(id),args.binding);}
    const record=await bind(id,args.binding);if(!current(record))return snapshot(records.get(id),args.binding);if(args.operation==='bind')return snapshot(record);
    if(record.starting||record.wanted)return snapshot(record);
    const activation={};record.activation=activation;record.starting=true;record.phase='starting';const generation=record.generation;changed(record);
    try {
      await verify(record);if(!current(record)||record.generation!==generation)return snapshot(record);
      const lease=autoValue(await mailbox.auto({operation:'enable'}));
      if(lease.state!=='active'||!Number.isSafeInteger(lease.epoch)||!/^\w{32}$/.test(lease.lease||''))throw Error('Auto lease unavailable');
      if(!current(record)||record.generation!==generation){await release(lease);return snapshot(record);}
      record.lease={epoch:lease.epoch,lease:lease.lease};record.wanted=true;record.phase='active';record.notice='';
    }catch{if(current(record)&&record.generation===generation){record.wanted=false;record.phase='off';record.notice='Could not verify this native session. Auto was not enabled.';}}
    finally{if(record.activation===activation){record.starting=false;record.activation=undefined;}if(current(record))changed(record);}
    return snapshot(record);
  }
  const timer=setIntervalFn(()=>{for(const record of records.values())void tick(record);},intervalMs);timer?.unref?.();
  const removeClose=windows.on('close',window=>{windowWatches.get(window.id)?.();windowWatches.delete(window.id);const record=records.get(window.id);if(record){records.delete(window.id);void stop(record,'Native window closed.');}});
  async function dispose(){disposed=true;clearIntervalFn(timer);removeClose?.();for(const remove of windowWatches.values())remove();windowWatches.clear();const pending=[...records.values()].map(r=>stop(r));records.clear();await Promise.all(pending);}
  return {control:async(input,caller)=>JSON.stringify(await control(input,caller)),state:window=>snapshot(records.get(window)),tick:window=>{const r=records.get(window);return r?tick(r):Promise.resolve();},dispose};
}
