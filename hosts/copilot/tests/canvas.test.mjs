import assert from 'node:assert/strict';
import { EventEmitter, once } from 'node:events';
import { createHmac } from 'node:crypto';
import { createConnection } from 'node:net';
import { resolve } from 'node:path';
import { PassThrough } from 'node:stream';
import { test } from 'node:test';
import { createInboxCanvas, loadSdk, registerInboxCanvas, validateConfig } from '../canvas/runtime.mjs';

const config = { python: resolve('test/bin/python3'), browser: resolve('test/Agent Msg Delivery repo/browser.py'), runtime: resolve('test/local inbox'), mailbox: 'copilot' };
const prefix = 'Private Inbox URL (do not share): ';
const fixtureUrl = `http://127.0.0.1:54321/#token=${'s'.repeat(43)}`;

function fixture() {
  const calls = [];
  const spawn = (command, args, options) => {
    const child = new EventEmitter();
    child.stdin = new PassThrough();
    child.stdout = new PassThrough();
    child.stdio = [child.stdin, child.stdout, null, ...(options.stdio.length > 3 ? [new PassThrough()] : [])];
    child.signals = [];
    child.kill = signal => { child.signals.push(signal); return true; };
    calls.push({ command, args, options, child });
    return child;
  };
  const ready = (child, url = fixtureUrl) => child.stdout.write(prefix + url + '\n');
  return { calls, spawn, ready };
}

function event(id) { return { instanceId: id }; }

test('same instance coalesces concurrent opens; lifecycle and argv are scoped', async () => {
  const f = fixture();
  const canvas = createInboxCanvas(config, { spawn: f.spawn, env: { HOME: '/test', PATH: '/bin', GITHUB_TOKEN: 'not passed' } });
  const first = canvas.options.open(event('one'));
  assert.equal(canvas.options.open(event('one')), first);
  assert.equal(f.calls.length, 1);
  const { command, args, options, child } = f.calls[0];
  assert.equal(command, config.python);
  assert.deepEqual(args, [config.browser, '--host', 'copilot', '--no-open', '--canvas', '--runtime', config.runtime, '--name', 'copilot']);
  assert.equal(options.shell, false);
  assert.deepEqual(options.stdio, ['pipe', 'pipe', 'ignore']);
  assert.equal(options.env.GITHUB_TOKEN, undefined);
  assert.equal(child.stdin.destroyed, false);
  child.stdout.write(`A status line\n${prefix}${fixtureUrl.slice(0, 16)}`);
  child.stdout.write(`${fixtureUrl.slice(16)}\r\nOther status text\n`);
  assert.deepEqual(await first, { title: 'Agent Msg Inbox', url: fixtureUrl, status: 'ready' });
  assert.equal(await canvas.options.open(event('one')), await first);
  canvas.options.onClose(event('one'));
  assert.equal(child.stdin.destroyed, true);
  assert.deepEqual(child.signals, ['SIGTERM']);
  child.emit('exit');
  const reopened = canvas.options.open(event('one'));
  assert.equal(f.calls.length, 2);
  f.ready(f.calls[1].child);
  await reopened;
  canvas.dispose();
  f.calls[1].child.emit('exit');
  await assert.rejects(canvas.options.open(event('one')), /closed/);
});

test('stable mailbox ID is used instead of mutable display name', async () => {
  const f = fixture(); const mailboxId='pull-copilot-'+'a'.repeat(32);
  const canvas=createInboxCanvas({...config,mailbox:'renamed-mailbox',mailboxId},{spawn:f.spawn});
  const opening=canvas.options.open(event('fixed'));
  assert.deepEqual(f.calls[0].args.slice(-2),['--mailbox-id',mailboxId]);
  assert.ok(!f.calls[0].args.includes('--name'));
  f.ready(f.calls[0].child);await opening;
  canvas.dispose();f.calls[0].child.emit('exit');
  assert.throws(()=>validateConfig({...config,mailboxId:'pull-workbuddy-'+'a'.repeat(32)}),/mailbox ID/);
});

test('close during startup cancels readiness; a late exit does not forget the replacement', async () => {
  const f = fixture();
  const canvas = createInboxCanvas(config, { spawn: f.spawn });
  const old = canvas.options.open(event('one'));
  canvas.options.onClose(event('one'));
  await assert.rejects(old, /closed while starting/);
  const fresh = canvas.options.open(event('one'));
  f.calls[0].child.emit('exit');
  assert.equal(canvas.options.open(event('one')), fresh);
  f.ready(f.calls[1].child);
  await fresh;
  canvas.dispose();
  f.calls[1].child.emit('exit');
});

test('invalid launcher output fails closed without exposing the bad URL', async () => {
  const fixtureToken = 's'.repeat(43);
  for (const bad of [
    `https://remote.invalid/#token=${fixtureToken}`, `http://localhost:54321/#token=${fixtureToken}`,
    `http://127.0.0.1:70000/#token=${fixtureToken}`, `http://127.0.0.1:54321/?token=${fixtureToken}`,
  ]) {
    const f = fixture();
    const canvas = createInboxCanvas(config, { spawn: f.spawn });
    const waiting = canvas.options.open(event('one'));
    const child = f.calls[0].child;
    f.ready(child, bad);
    await assert.rejects(waiting, err => /private loopback URL/.test(err.message) && !err.message.includes(fixtureToken));
    assert.deepEqual(child.signals, ['SIGTERM']);
    child.emit('exit');
    canvas.dispose();
  }
});

test('bounded startup, unknown instance and launch error are handled', async () => {
  const f = fixture();
  const canvas = createInboxCanvas(config, { spawn: f.spawn, timeoutMs: 15, stopTimeoutMs: 15 });
  await assert.rejects(canvas.options.open({}), /Invalid/);
  await assert.rejects(canvas.options.open(event('one')), /Timed out/);
  const child = f.calls[0].child;
  assert.equal(child.stdin.destroyed, true);
  assert.deepEqual(child.signals, ['SIGTERM']);
  child.emit('exit');
  const retry = canvas.options.open(event('one'));
  f.calls[1].child.emit('error', new Error('private launch diagnostics'));
  await assert.rejects(retry, err => /Could not start/.test(err.message) && !err.message.includes('diagnostics'));
  f.calls[1].child.emit('exit');
  canvas.dispose();
});

test('official SDK-shaped registration only registers a Canvas and disposes on session end and exit', async () => {
  const lifecycle = new EventEmitter();
  const f = fixture();
  let options;
  let handlers;
  const sdk = {
    createCanvas(o) { options = o; return { declaration: { id: o.id, displayName: o.displayName }, open: o.open, onClose: o.onClose }; },
    async joinSession(o) { assert.deepEqual(Object.keys(o).sort(), ['canvases', 'hooks']); handlers = o.hooks.handlers; return o; },
  };
  await registerInboxCanvas(sdk, config, { ...f, lifecycle });
  assert.equal(options.id, 'agent-msg-inbox');
  assert.equal(lifecycle.listenerCount('exit'), 1);
  const opened = options.open(event('session-one'));
  f.ready(f.calls[0].child);
  await opened;
  handlers.onSessionEnd();
  assert.equal(lifecycle.listenerCount('exit'), 0);
  assert.deepEqual(f.calls[0].child.signals, ['SIGTERM']);
  f.calls[0].child.emit('exit');
  await assert.rejects(options.open(event('session-two')), /closed/);
  await registerInboxCanvas(sdk, config, { ...f, lifecycle });
  const pending = options.open(event('session-two'));
  lifecycle.emit('exit');
  await assert.rejects(pending, /closed/);
  f.calls[1].child.emit('exit');
});

test('Windows rendezvous rejects non-child authentication, then retires the one-shot port', {timeout:5000}, async () => {
  const f=fixture();
  let start, sends=0;
  const started=new Promise(resolve => {start=resolve;});
  const session={sessionId:'verified',send:async()=>{sends++;return 'accepted';}};
  const native=createInboxCanvas({...config,mailboxId:'pull-copilot-'+'b'.repeat(32)}, {
    platform:'win32',getSession:()=>session,
    spawn:(...args)=>{const child=f.spawn(...args);start(once(child.stdin,'data'));return child;},
  });
  const opening=native.options.open(event('windows'));
  const [wire]=await started;
  const {port,nonce}=JSON.parse(wire.toString());
  const proof=direction=>createHmac('sha256',Buffer.from(nonce,'hex')).update('agentconnect-canvas-v1/'+direction).digest('hex')+'\n';
  const {child,args,options}=f.calls[0];
  assert.deepEqual(options.stdio,['pipe','pipe','ignore']);
  assert.ok(args.includes('--canvas-delivery-stdin'));
  assert.ok(!args.includes('--canvas-delivery-fd'));
  assert.doesNotMatch(JSON.stringify({args,env:options.env}),new RegExp(nonce));
  const connect=()=>createConnection({host:'127.0.0.1',port});
  let wrong, good, extra;
  try {
    wrong=connect(); await once(wrong,'connect');
    const rejected = new Promise(resolve => wrong.once('close',resolve));wrong.on('error',()=>{});
    wrong.write(JSON.stringify({id:'not-from-child',method:'deliver',messageId:'abc123abc123',prompt:'must not send'})+'\n');
    await rejected;assert.equal(sends,0);
    f.ready(child);
    let ready=false;opening.then(()=>{ready=true;},()=>{});
    await new Promise(r=>setImmediate(r));assert.equal(ready,false);
    good=connect();await once(good,'connect');
    const response=once(good,'data');
    good.write(proof('child').slice(0,32));good.write(proof('child').slice(32));
    assert.equal((await response)[0].toString(),proof('parent'));
    assert.equal((await opening).url,fixtureUrl);assert.equal(sends,0);
    extra=connect();extra.on('error',()=>{});await assert.rejects(once(extra,'connect'),{code:'ECONNREFUSED'});
  } finally {
    wrong?.destroy();good?.destroy();extra?.destroy();native.dispose();child.emit('exit');await opening.catch(()=>{});
  }
});

test('Windows close while awaiting authentication closes listener and active unauthenticated peer', {timeout:5000}, async () => {
  const f=fixture();let start;
  const started=new Promise(resolve=>{start=resolve;});
  const session={sessionId:'verified',send:()=>assert.fail('must not admit before auth')};
  const native=createInboxCanvas({...config,mailboxId:'pull-copilot-'+'b'.repeat(32)}, {
    platform:'win32',getSession:()=>session,
    spawn:(...args)=>{const child=f.spawn(...args);start(once(child.stdin,'data'));return child;},
  });
  const opening=native.options.open(event('windows-closed'));
  const closing=assert.rejects(opening,/closed while starting/);
  let peer, extra;
  try {
    const [wire]=await started;const {port}=JSON.parse(wire.toString());
    const connect=()=>createConnection({host:'127.0.0.1',port});
    peer=connect();await once(peer,'connect');peer.on('error',()=>{});const disconnected=new Promise(resolve=>peer.once('close',resolve));
    native.options.onClose(event('windows-closed'));
    await closing;await disconnected;
    const {child}=f.calls[0];assert.equal(child.stdin.destroyed,true);assert.deepEqual(child.signals,['SIGTERM']);
    extra=connect();await assert.rejects(once(extra,'connect'),{code:'ECONNREFUSED'});
  } finally {
    native.dispose();peer?.destroy();extra?.destroy();f.calls[0]?.child.emit('exit');
  }
});

test('Canvas open before SDK join waits for the real session and creates a delivery-enabled child', async () => {
  const f = fixture(), lifecycle = new EventEmitter();
  let options, release;
  const session = { sessionId:'trusted-session', send:async()=>assert.fail('No model send during registration') };
  const sdk = { createCanvas(value) { options=value; return value; }, joinSession:()=>new Promise(resolve=>{release=resolve;}) };
  const registering = registerInboxCanvas(sdk, {...config,mailboxId:'pull-copilot-'+'a'.repeat(32)}, {...f,lifecycle,platform:'darwin'});
  const opening = options.open(event('early'));
  assert.equal(options.open(event('early')),opening);
  assert.equal(f.calls.length,0,'must not freeze a read-only child while join is pending');
  release(session); await registering; await new Promise(resolve=>setImmediate(resolve));
  assert.equal(f.calls.length,1);assert.ok(f.calls[0].args.includes('--canvas-delivery-fd'));
  assert.deepEqual(f.calls[0].options.stdio,['pipe','pipe','ignore','pipe']);
  f.ready(f.calls[0].child);await opening;
  lifecycle.emit('exit');f.calls[0].child.emit('exit');
});

test('pending join cancellation never starts a child after SDK resolves', async () => {
  const f=fixture(),lifecycle=new EventEmitter();let options,release;
  const sdk={createCanvas(value){options=value;return value;},joinSession:()=>new Promise(resolve=>release=resolve)};
  const registering=registerInboxCanvas(sdk,{...config,mailboxId:'pull-copilot-'+'b'.repeat(32)},{...f,lifecycle});
  const opening=options.open(event('cancelled'));options.onClose(event('cancelled'));
  await assert.rejects(opening,/closed while starting/);release({sessionId:'trusted',send:async()=>assert.fail('unexpected send')});
  const registered=await registering;await new Promise(resolve=>setImmediate(resolve));assert.equal(f.calls.length,0);registered.dispose();
});

test('a join that depends on open completion fails within a deadline without read-only fallback',async()=>{
  const f=fixture(),lifecycle=new EventEmitter();let options,release;
  const sdk={createCanvas(value){options=value;return value;},joinSession:()=>new Promise(resolve=>release=resolve)};
  const registering=registerInboxCanvas(sdk,config,{...f,lifecycle,timeoutMs:10});
  await assert.rejects(options.open(event('blocked')),/session binding is not ready/);
  assert.equal(f.calls.length,0);release({});const registered=await registering;registered.dispose();
});

test('SDK resolution uses documented package IDs and rejects unavailable surfaces', async () => {
  assert.throws(() => validateConfig({ ...config, python: 'python' }), /absolute/);
  const requested = [];
  const expected = { createCanvas() {}, joinSession() {} };
  assert.equal(await loadSdk(async path => {
    requested.push(path);
    if (requested.length === 1) throw Object.assign(new Error('not found'), { code: 'ERR_MODULE_NOT_FOUND' });
    return expected;
  }), expected);
  assert.deepEqual(requested, ['@microsoft/copilot-sdk/extension', '@github/copilot-sdk/extension']);
  await assert.rejects(loadSdk(async () => ({})), /Canvas-capable/);
});
