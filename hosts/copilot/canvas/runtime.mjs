import { spawn as spawnProcess } from 'node:child_process';
import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { createServer } from 'node:net';
import { readFile } from 'node:fs/promises';
import { isAbsolute } from 'node:path';
import { attachDeliveryBridge } from './delivery.mjs';

const TITLE = 'Agent Msg Inbox';
const ID = 'agent-msg-inbox';
const READY_PREFIX = 'Private Inbox URL (do not share): ';
const PRIVATE_URL = /^http:\/\/127\.0\.0\.1:([1-9][0-9]{0,4})\/#token=[-_A-Za-z0-9]{32,128}$/;
const CONFIG_URL = new URL('./config.json', import.meta.url);
const SDK_NAMES = ['@microsoft/copilot-sdk/extension', '@github/copilot-sdk/extension'];

export function validateConfig(config) {
  if (!config || typeof config !== 'object' || Array.isArray(config)) {
    throw new Error('Invalid Agent Msg Delivery Canvas configuration.');
  }
  const { python, browser, runtime, mailbox, mailboxId } = config;
  if (![python, browser, runtime].every(path => typeof path === 'string' && isAbsolute(path) && !path.includes('\0')) ||
      typeof mailbox !== 'string' || !/^[a-z0-9][a-z0-9-]{1,31}$/.test(mailbox)) {
    throw new Error('Agent Msg Delivery Canvas requires absolute python, browser and runtime paths and a valid mailbox name.');
  }
  if (mailboxId !== undefined && (typeof mailboxId !== 'string' || !/^pull-copilot-[0-9a-f]{32}$/.test(mailboxId))) {
    throw new Error('Invalid Copilot Canvas mailbox ID.');
  }
  return { python, browser, runtime, mailbox, ...(mailboxId ? { mailboxId } : {}) };
}

function isolatedEnv(current) {
  const env = {};
  for (const key of ['PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'SystemRoot', 'WINDIR', 'TMPDIR', 'TMP', 'TEMP', 'LANG', 'LC_ALL']) {
    if (typeof current[key] === 'string') env[key] = current[key];
  }
  env.PYTHONDONTWRITEBYTECODE = '1';
  env.AGENT_MSG_DELIVERY_NO_NOTIFY = '1';
  return env;
}

// Windows has no inherited POSIX socket at fd 3. Bind a one-shot port and
// send its bootstrap key only through the actual child's private stdin pipe.
function openRendezvous({ onListen, onAuthenticated, onFailure, isCurrent }) {
  const key = randomBytes(32);
  const proof = direction => Buffer.from(createHmac('sha256', key).update(`agentconnect-canvas-v1/${direction}`).digest('hex') + '\n');
  const expected = proof('child'), reply = proof('parent');
  const peers = new Set();
  let closed = false;
  const server = createServer({ allowHalfOpen: false }, socket => {
    if (closed || !isCurrent() || socket.remoteAddress !== '127.0.0.1' || peers.size >= 8) {socket.destroy();return;}
    peers.add(socket);
    let received = Buffer.alloc(0);
    const timeout = setTimeout(() => socket.destroy(), 1000);
    socket.on('error', () => socket.destroy());
    socket.once('close', () => {clearTimeout(timeout);peers.delete(socket);});
    function authenticate(chunk) {
      if (closed || !isCurrent() || received.length + chunk.length > expected.length) {socket.destroy();return;}
      received = Buffer.concat([received, chunk]);
      if (received.length < expected.length) return;
      if (!timingSafeEqual(received, expected)) {socket.destroy();return;}
      clearTimeout(timeout);
      socket.removeListener('data', authenticate);
      peers.delete(socket);
      close();
      try {
        onAuthenticated(socket);
        socket.write(reply);
      } catch {
        socket.destroy();
        onFailure();
      }
    }
    socket.on('data', authenticate);
  });
  function close() {
    if (closed) return;
    closed = true;
    for (const peer of peers) peer.destroy();
    peers.clear();
    server.close();
  }
  server.on('error', () => {if (!closed) {close();onFailure();}});
  server.listen({host:'127.0.0.1', port:0, backlog:8, exclusive:true}, () => {
    if (closed || !isCurrent()) {server.close();return;}
    onListen({port:server.address().port, nonce:key.toString('hex')});
  });
  return close;
}

export function createInboxCanvas(config, {
  spawn = spawnProcess, timeoutMs = 10_000, stopTimeoutMs = 1_000, env = process.env, getSession, waitForSession,
  platform = process.platform,
} = {}) {
  const { python, browser, runtime, mailbox, mailboxId } = validateConfig(config);
  const entries = new Map();
  const attempted = new Set();
  let disposed = false;

  function forget(entry) {
    if (entries.get(entry.id) === entry) entries.delete(entry.id);
  }

  function fail(entry, message) {
    clearTimeout(entry.deadline);
    if (!entry.settled) {
      entry.settled = true;
      entry.reject(new Error(message));
    }
  }

  function disconnectDelivery(entry) {
    entry.closeRendezvous?.();
    entry.deliveryDispose?.();
    entry.deliverySocket?.destroy();
  }

  function stop(entry, message) {
    forget(entry);
    fail(entry, message);
    disconnectDelivery(entry);
    if (!entry.child || entry.exited || entry.stopping) return;
    entry.stopping = true;
    entry.child.stdin?.destroy(); // EOF also stops the loopback process if the extension exits abruptly.
    try { entry.child.kill('SIGTERM'); } catch { /* Child may already be gone. */ }
    if (!entry.exited) {
      entry.force = setTimeout(() => {
        if (!entry.exited) {
          try { entry.child.kill('SIGKILL'); } catch { /* Child may already be gone. */ }
        }
      }, stopTimeoutMs);
      entry.force.unref?.();
    }
  }

  function open({ instanceId } = {}) {
    if (disposed) return Promise.reject(new Error('Agent Msg Inbox Canvas is closed.'));
    if (typeof instanceId !== 'string' || !instanceId || instanceId.length > 256) {
      return Promise.reject(new Error('Invalid Agent Msg Inbox Canvas instance.'));
    }
    const existing = entries.get(instanceId);
    if (existing) return existing.promise;
    const entry = { id: instanceId, settled: false, exited: false, stopping: false };
    entry.promise = new Promise((resolve, reject) => { Object.assign(entry, { resolve, reject }); });
    entries.set(instanceId, entry);
    const current = () => !disposed && entries.get(instanceId) === entry && !entry.exited && !entry.stopping;
    function launch() {
      if (!current() || entry.settled) return;
      clearTimeout(entry.deadline);
      entry.deadline = setTimeout(() => stop(entry, 'Timed out starting the local Agent Msg Inbox.'), timeoutMs);
      const session = getSession?.();
      const boundSessionId = session?.sessionId;
      const boundSession = () => getSession?.() === session && session?.sessionId === boundSessionId ? session : undefined;
      const delivery = !!(mailboxId && session && typeof boundSessionId === 'string' && boundSessionId && typeof session.send === 'function');
      const windowsDelivery = delivery && platform === 'win32';
      const startupFailure = () => stop(entry, 'Could not start the local Agent Msg Inbox.');
      let deliveryReady = !delivery, url;
      function complete() {
        if (!current() || entry.settled || !deliveryReady || !url) return;
        clearTimeout(entry.deadline);
        entry.settled = true;
        entry.resolve({ url, title: TITLE, status: 'ready' });
      }
      function attach(socket) {
        if (!socket || !current() || !boundSession()) throw new Error('Delivery session unavailable');
        entry.deliverySocket = socket;
        entry.deliveryDispose = attachDeliveryBridge(socket, { getSession: boundSession, isActive: current, attempted });
        socket.once('close', () => { if (current()) stop(entry, 'The local Agent Msg Delivery delivery channel closed.'); });
        deliveryReady = true;
        complete();
      }
      function startChild(bootstrap) {
        if (!current() || entry.settled) return;
        try {
          const binding = mailboxId ? ['--mailbox-id', mailboxId] : ['--name', mailbox];
          const useFd = delivery && !windowsDelivery;
          const transport = useFd ? ['--canvas-delivery-fd', '3'] : windowsDelivery ? ['--canvas-delivery-stdin'] : [];
          const child = entry.child = spawn(python, [browser, '--host', 'copilot', '--no-open', '--canvas', '--runtime', runtime, ...binding, ...transport], {
            shell: false, windowsHide: true, stdio: useFd ? ['pipe', 'pipe', 'ignore', 'pipe'] : ['pipe', 'pipe', 'ignore'], env: isolatedEnv(env),
          });
          const exited = () => {
            entry.exited = true;
            disconnectDelivery(entry);
            clearTimeout(entry.force);
            forget(entry);
            fail(entry, 'The local Agent Msg Inbox exited before it was ready. Check the mailbox and launcher configuration.');
          };
          child.once('exit', exited);
          child.once('close', exited);
          child.on('error', startupFailure);
          child.stdin?.on('error', () => {if (!entry.settled) startupFailure();});
          child.stdout.on('error', () => stop(entry, 'Could not read the local Agent Msg Inbox startup status.'));
          let output = '', received = 0;
          child.stdout.on('data', chunk => {
            if (entry.settled || url) return;
            received += Buffer.byteLength(chunk);
            if (received > 4096) {stop(entry, 'The local Agent Msg Inbox returned an invalid startup response.');return;}
            output += chunk.toString('utf8');
            while (output.includes('\n')) {
              const end = output.indexOf('\n');
              const line = output.slice(0, end).replace(/\r$/, '');
              output = output.slice(end + 1);
              if (!line.startsWith(READY_PREFIX)) continue;
              const candidate = line.slice(READY_PREFIX.length);
              const match = PRIVATE_URL.exec(candidate);
              // Never log the URL or any raw child output (private bootstrap or UI capability).
              if (!match || match[0] !== candidate || Number(match[1]) > 65535) {
                stop(entry, 'The local Agent Msg Inbox did not return a private loopback URL.');return;
              }
              url = candidate;
              complete();
              return;
            }
          });
          if (useFd) attach(child.stdio?.[3]);
          if (bootstrap) child.stdin.write(JSON.stringify(bootstrap) + '\n');
        } catch {startupFailure();}
      }
      if (windowsDelivery) {
        entry.closeRendezvous = openRendezvous({ onListen:startChild, onAuthenticated:attach, onFailure:startupFailure, isCurrent:current });
      } else startChild();
    }
    const joining = waitForSession?.();
    if (joining) {
      entry.deadline = setTimeout(() => stop(entry, 'Copilot session binding is not ready. Close the Canvas and retry after the extension has joined.'), timeoutMs);
      Promise.resolve(joining).then(launch, () => stop(entry, 'Copilot session binding could not be established.'));
    } else launch();
    return entry.promise;
  }

  function onClose({ instanceId } = {}) {
    const entry = entries.get(instanceId);
    if (entry) stop(entry, 'Agent Msg Inbox Canvas was closed while starting.');
  }

  function dispose() {
    disposed = true;
    for (const entry of entries.values()) stop(entry, 'Agent Msg Inbox Canvas is closed.');
  }

  return {
    options: { id: ID, displayName: TITLE, description: 'Read the local Agent Msg Delivery inbox beside this conversation.', open, onClose },
    dispose,
  };
}

export async function registerInboxCanvas(sdk, config, { lifecycle = process, ...options } = {}) {
  let trustedSession, joinFinished = false, registrationClosed = false, releaseJoin;
  const joinReady = new Promise(resolve => { releaseJoin = resolve; });
  const canvas = createInboxCanvas(config, { ...options, getSession: () => trustedSession,
    waitForSession: () => joinFinished ? undefined : joinReady });
  function dispose() {
    registrationClosed = true;
    trustedSession = undefined;
    joinFinished = true;
    releaseJoin();
    lifecycle.removeListener('exit', dispose);
    canvas.dispose();
  }
  lifecycle.once('exit', dispose);
  try {
    const session = await sdk.joinSession({
      canvases: [sdk.createCanvas(canvas.options)],
      hooks: { handlers: { onSessionEnd: dispose } },
    });
    if (registrationClosed) throw new Error('Copilot session ended during extension registration.');
    trustedSession = session;
    joinFinished = true;
    releaseJoin();
    return { session, dispose };
  } catch {
    dispose();
    throw new Error('Copilot could not register the Agent Msg Inbox Canvas. Confirm Canvas support and trust in the host.');
  }
}

export async function loadSdk(load = specifier => import(specifier)) {
  for (const specifier of SDK_NAMES) {
    try {
      const sdk = await load(specifier);
      if (typeof sdk.createCanvas === 'function' && typeof sdk.joinSession === 'function') return sdk;
    } catch (error) {
      if (!['ERR_MODULE_NOT_FOUND', 'ERR_PACKAGE_PATH_NOT_EXPORTED', 'MODULE_NOT_FOUND'].includes(error?.code)) {
        throw new Error('The Copilot Canvas SDK could not load.');
      }
    }
  }
  throw new Error('This Copilot host did not supply a Canvas-capable extension SDK.');
}

export async function readCanvasConfig(path = CONFIG_URL) {
  try {
    return validateConfig(JSON.parse(await readFile(path, 'utf8')));
  } catch {
    throw new Error('Agent Msg Delivery Canvas config.json is missing or invalid. Run the Canvas installer first.');
  }
}
