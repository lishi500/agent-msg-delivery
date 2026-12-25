import { StringDecoder } from 'node:string_decoder';
const MESSAGE_ID = /^[0-9a-f]{12,32}$/;
const CORRELATION = /^[A-Za-z0-9_-]{1,80}$/;

/** Private inherited socket; never exported to the renderer or model. */
export function attachDeliveryBridge(stream, {
  getSession, isActive, attempted = new Set(), timeoutMs = 15_000, statusTimeoutMs = 5_000,
} = {}) {
  const decoder = new StringDecoder('utf8');
  let stopped = false, buffer = '';
  const inFlight = new Set();
  function reply(id, result) {
    if (stopped || stream.destroyed) return;
    try { stream.write(JSON.stringify({ id, ...result }) + '\n'); } catch { /* Python records unknown on disconnect. */ }
  }
  async function deliver(request) {
    const id = typeof request?.id === 'string' && CORRELATION.test(request.id) ? request.id : undefined;
    if (!id) return;
    if (request?.method === 'status') {
      if (Object.keys(request).sort().join(',') !== 'id,method') return reply(id, { ok: false, available: false });
      let available = false, deadline;
      try {
        const session = getSession(), sessionId = session?.sessionId;
        const current = () => {
          try { return !stopped && isActive() && getSession() === session && session?.sessionId === sessionId; }
          catch { return false; }
        };
        available = !!session && typeof sessionId === 'string' && !!sessionId && typeof session.send === 'function' && current();
        if (available) {
          const canvasRpc = session.rpc?.canvas;
          if (typeof canvasRpc?.list === 'function') {
            const timeout = new Promise((_, reject) => { deadline = setTimeout(() => reject(new Error('SDK status timeout')), statusTimeoutMs); });
            const result = await Promise.race([Promise.resolve().then(() => {
              if (!current()) throw new Error('Native session changed');
              return canvasRpc.list(); // public read-only live RPC; never starts a model turn
            }), timeout]);
            if (!result || typeof result !== 'object' || Array.isArray(result)) throw new Error('Invalid SDK status response');
          }
          available = current(); // Fake SDK fixtures without RPC retain the same binding check.
        }
      } catch { available = false; }
      finally { clearTimeout(deadline); }
      return reply(id, { ok: true, available });
    }
    if (!request || Object.keys(request).sort().join(',') !== 'id,messageId,method,prompt' ||
        request.method !== 'deliver' || !MESSAGE_ID.test(request.messageId || '') ||
        typeof request.prompt !== 'string' || !request.prompt || Buffer.byteLength(request.prompt) > 96 * 1024) {
      return reply(id, { ok: false, uncertain: false });
    }
    let session, sessionId;
    try { session = getSession(); sessionId = session?.sessionId; } catch { /* No trusted binding. */ }
    const current = () => {
      try { return !stopped && isActive() && getSession() === session && session.sessionId === sessionId; }
      catch { return false; }
    };
    if (!session || typeof session.send !== 'function' || typeof sessionId !== 'string' || !sessionId || !current() ||
        attempted.has(request.messageId) || attempted.size >= 1024 || inFlight.size >= 8) {
      return reply(id, { ok: false, uncertain: false });
    }
    // Reserve-before-send is performed in the authenticated Python handler. This
    // second fence is process-wide: even another live Canvas may not send it twice.
    attempted.add(request.messageId);
    inFlight.add(id);
    let deadline;
    try {
      const timeout = new Promise((_, reject) => { deadline = setTimeout(() => reject(new Error('Send timeout')), timeoutMs); });
      const send = Promise.resolve().then(() => {
        if (!current()) throw new Error('Canvas binding changed');
        return session.send({ prompt: request.prompt }); // only the SDK-owned session, never caller input
      });
      const messageId = await Promise.race([send, timeout]);
      if (typeof messageId !== 'string' || !messageId || messageId.length > 256 || !current()) {
        reply(id, { ok: false, uncertain: true });
      } else reply(id, { ok: true, messageId });
    } catch { reply(id, { ok: false, uncertain: true }); }
    finally { clearTimeout(deadline); inFlight.delete(id); }
  }
  const data = chunk => {
    if (stopped) return;
    buffer += decoder.write(chunk);
    if (Buffer.byteLength(buffer) > 128 * 1024) { dispose(); stream.destroy(); return; }
    while (buffer.includes('\n')) {
      const at = buffer.indexOf('\n'); const line = buffer.slice(0, at); buffer = buffer.slice(at + 1);
      try { void deliver(JSON.parse(line)); } catch { /* Malformed messages never reach session.send. */ }
    }
  };
  const error = () => dispose();
  stream.on('data', data); stream.on('error', error); stream.on('close', error);
  function dispose() {
    stopped = true; buffer = '';
    stream.removeListener('data', data); stream.removeListener('error', error); stream.removeListener('close', error);
  }
  return dispose;
}
