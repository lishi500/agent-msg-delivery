import { spawn } from 'node:child_process';
import { StringDecoder } from 'node:string_decoder';
import { isAbsolute } from 'node:path';

export function validateOptions(options) {
  const keys = ['python', 'server', 'storeCode', 'runtime'];
  if (!options || keys.some(k => typeof options[k] !== 'string' || !isAbsolute(options[k]) || /[\0\r\n]/.test(options[k])) ||
      !/^pull-opencode-[0-9a-f]{32}$/.test(options.mailboxId || '')) {
    throw new Error('Invalid Agent Msg Inbox configuration. Re-run the GUI installer.');
  }
  return Object.fromEntries([...keys, 'mailboxId'].map(k => [k, options[k]]));
}

export function pythonChildEnv(environ = process.env, platform = process.platform) {
  const keys = ['PATH', 'HOME', 'TMPDIR', 'TEMP', 'TMP', 'LANG', 'LC_ALL', 'LC_CTYPE'];
  if (platform === 'win32') keys.push('SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'APPDATA', 'LOCALAPPDATA');
  // Windows environment keys are case-insensitive; emit only one spelling per key.
  const source = platform === 'win32' ? Object.fromEntries(Object.entries(environ).map(([key,value])=>[key.toUpperCase(),value])) : environ;
  const env = Object.fromEntries(keys.filter(key=>typeof source[key]==='string').map(key=>[key,source[key]]));
  return {...env,PYTHONIOENCODING:'utf-8',PYTHONDONTWRITEBYTECODE:'1',AGENT_MSG_DELIVERY_NO_NOTIFY:'1'};
}

export function createMailbox(options, { spawnProcess = spawn, timeoutMs = 10000 } = {}) {
  const config = validateOptions(options);
  const children = new Set();
  let closed = false;
  function request(name, args = {}) {
    if (closed) return Promise.reject(new Error('Inbox plugin is closed.'));
    if (!['agent_msg_view', 'agent_msg_message', 'agent_msg_team', 'agent_msg_settings', 'agent_msg_action', 'agent_msg_reserve', 'agent_msg_finish', 'agent_msg_auto'].includes(name) ||
        name === 'agent_msg_message' && !/^[0-9a-f]{12,32}$/.test(args.id || '')) {
      return Promise.reject(new Error('Invalid inbox request.'));
    }
    if (name === 'agent_msg_action') {
      const fields = {rename:['action','name'],summary:['action','text'],share:['action','on','space'],
        'set-name':['action','name','space'],'front-desk':['action','target','space','confirmed']};
      const allowed = fields[args.action];
      if (!allowed || Object.keys(args).some(key=>!allowed.includes(key)) ||
          ['rename','set-name'].includes(args.action) && typeof args.name !== 'string' ||
          args.action==='summary' && typeof args.text !== 'string' ||
          args.action==='share' && (typeof args.on !== 'boolean' || typeof args.space !== 'string') ||
          args.action==='set-name' && typeof args.space !== 'string' ||
          args.action==='front-desk' && (![config.mailboxId,'none','default'].includes(args.target) || args.confirmed!==true)) {
        return Promise.reject(new Error('Invalid mailbox configuration action.'));
      }
    }
    if (['agent_msg_reserve','agent_msg_finish','agent_msg_auto'].includes(name)) {
      const fields = name==='agent_msg_reserve'?['id','mode','epoch','lease']:name==='agent_msg_finish'?['id','status']:['operation','epoch','lease'];
      if (!args || Object.keys(args).some(key=>!fields.includes(key)) ||
          name!=='agent_msg_auto' && !/^[0-9a-f]{12,32}$/.test(args.id||'') ||
          name==='agent_msg_reserve' && !['manual','auto'].includes(args.mode) ||
          name==='agent_msg_finish' && !['submitted','unknown'].includes(args.status) ||
          name==='agent_msg_auto' && !['enable','disable','heartbeat','state','resume'].includes(args.operation)) {
        return Promise.reject(new Error('Invalid native delivery operation.'));
      }
    }
    if (children.size >= 8) return Promise.reject(new Error('Inbox is busy. Try refreshing shortly.'));
    return new Promise((resolve, reject) => {
      const decoder = new StringDecoder('utf8');
      let output = '', settled = false, timer;
      const child = spawnProcess(config.python, [config.server, '--host', 'opencode', '--store-code', config.storeCode,
        '--runtime', config.runtime, '--mailbox-id', config.mailboxId], {
        shell: false, windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'],
        env: pythonChildEnv(),
      });
      children.add(child);
      const finish = (error, value) => {
        if (settled) return;
        settled = true; clearTimeout(timer);
        if (error) { child.kill(); reject(error); } else resolve(value);
      };
      child.on('error', () => finish(new Error('Could not start the local Inbox service.')));
      child.stdin.on('error', () => finish(new Error('Inbox command could not receive its request.')));
      child.stdout.on('data', data => {
        output += decoder.write(data);
        if (Buffer.byteLength(output) > 256 * 1024) finish(new Error('Inbox response exceeded its limit.'));
      });
      child.once('close', code => {
        children.delete(child);
        if (settled) return;
        if (code !== 0) return finish(new Error('Inbox service failed. Check its configured mailbox.'));
        try {
          const responses = output.trim().split('\n').map(line => JSON.parse(line));
          const reply = responses.find(row => row.id === 2);
          if (!reply || reply.error || reply.result?.isError) throw new Error('Inbox read failed.');
          const text = reply.result.content?.find(b => b.type === 'text')?.text;
          const payload = JSON.parse(text);
          if (name === 'agent_msg_view' && (!Array.isArray(payload.messages) || payload.messages.length > 50 ||
              payload.session?.host !== 'opencode' || typeof payload.session?.name !== 'string' ||
              payload.unaddressed?.length || !Number.isSafeInteger(payload.remaining) || payload.remaining < 0 ||
              payload.messages.some(message => !message || !/^[0-9a-f]{12,32}$/.test(message.id || '') ||
                !['pending', 'submitting', 'submitted', 'unknown', 'dismissed'].includes(message.status))) ||
              name === 'agent_msg_message' && (payload.message?.id !== args.id || typeof payload.message.body !== 'string' ||
                Buffer.byteLength(payload.message.body, 'utf8') > 16 * 1024 ||
                !['pending', 'submitting', 'submitted', 'unknown', 'dismissed'].includes(payload.message.status))) {
            throw new Error('Invalid Inbox response.');
          }
          if (name==='agent_msg_team' && (!payload.team || !Array.isArray(payload.team.spaces) || !Array.isArray(payload.team.local)) ||
              name==='agent_msg_settings' && (payload.settings?.session?.host!=='opencode' || payload.settings.session.id!==config.mailboxId) ||
              name==='agent_msg_action' && (payload.ok!==true || payload.settings?.session?.host!=='opencode' || payload.settings.session.id!==config.mailboxId)) {
            throw new Error('Invalid mailbox settings response.');
          }
          if (name==='agent_msg_reserve' && (payload.message?.id!==args.id || payload.message.status!=='submitting' || typeof payload.message.deliveryText!=='string') ||
              name==='agent_msg_finish' && (payload.message?.id!==args.id || payload.message.status!==args.status) ||
              name==='agent_msg_auto' && !['off','active'].includes((payload.auto||payload).state)) throw new Error('Invalid native handoff response');
          finish(undefined, JSON.stringify(payload));
        } catch { finish(new Error('Inbox read failed. Refresh or check the mailbox configuration.')); }
      });
      const budget = ['agent_msg_team','agent_msg_action'].includes(name) ? Math.max(timeoutMs, 25000) : timeoutMs;
      timer = setTimeout(() => finish(new Error('Inbox request timed out.')), budget);
      child.stdin.end(JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'initialize',
        params: { protocolVersion: '2025-11-25', capabilities: {}, clientInfo: { name: 'Agent Msg Delivery OpenCode GUI', version: '0.1.0' } } }) + '\n' +
        JSON.stringify({ jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name, arguments: args } }) + '\n');
    });
  }
  function dispose() {
    closed = true;
    for (const child of children) { child.stdin.destroy(); child.kill(); }
  }
  return { list: () => request('agent_msg_view'), read: ({ id }) => request('agent_msg_message', { id }),
    team:()=>request('agent_msg_team'),settings:()=>request('agent_msg_settings'),
    reserve:args=>request('agent_msg_reserve',args),finish:args=>request('agent_msg_finish',args),auto:args=>request('agent_msg_auto',args),
    action:args=>request('agent_msg_action',args),dispose };
}
