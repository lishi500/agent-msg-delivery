"""connector.py connect: put one conversation on Agent Msg Delivery, one step after the other.

Each step is checked before the next one starts, and the first one that is not done stops the command with
"NOT CONNECTED" and what to do about it. Running the same command again goes on from there:

  1 relay         this machine is in the relay (skipped when it only connects sessions on this machine)
  2 connector     the background program runs, starts at login, and reaches that relay
  3 conversation  the name belongs to a real conversation with an Agent Msg Inbox, and the relay lists it
  4 check         a check message has entered that conversation

Only step 4 proves anything: a name, a relay join, or a message that was sent all look fine while nothing can come back.
send.py asks why_not() before it writes to another machine.
"""
import os
import time
from pathlib import Path

import autostart
import connector_health
import inbox_store
from relay_client import RelayClient, RelayError, check_url, home as relay_home, load_spaces, pick_space

CHECK_SENDER = 'connection-check'
APPS = {'claude': 'Claude Code', 'codex': 'Codex', 'cursor': 'Cursor', 'antigravity': 'Antigravity', 'dsh': 'DeepSeek Harness',
        'perplexity': 'Perplexity'}
# Set by the app for the commands its agent runs.
SESSION_VARIABLES = (('CLAUDE_CODE_SESSION_ID', 'claude'), ('CODEX_THREAD_ID', 'codex'), ('PERPLEXITY_TASK_ID', 'perplexity'))
OPEN_INBOX = {
    'claude': 'it is there in every session started after the plugin was installed. If the plugin is missing, install it '
              '(docs/agent-setup.md, step 3); then the user starts a NEW session, and the agent there runs this command',
    'codex': 'call the inbox_panel tool now. If there is no such tool, install the plugin (docs/agent-setup.md, step 3); '
             'then the user restarts Codex, says "open the inbox", and this command is run again',
    None: 'Cursor: the user types /inbox; Antigravity and DeepSeek Harness: open the Agent Msg Inbox there. No inbox in '
          'this app yet: install its plugin (docs/agent-setup.md, step 3)',
}
CONNECTOR_WAIT = 45
SLOW = 120  # a check message that waits longer than this gets the reason in the answer


class NotConnected(Exception):
    """One step is not done: which one, what is missing, and what to do next."""
    def __init__(self, step, what, todo, instead=None):
        super().__init__(what)
        self.step, self.what, self.todo, self.instead = step, what, todo, instead  # instead: the command to run now


def tool(script):
    return '%s "%s"' % ('python' if os.name == 'nt' else 'python3', Path(__file__).resolve().with_name(script))


def conversations(environ=None):
    """The Claude Code, Codex or Perplexity conversations this command runs in, from the variables those apps set: [(id, app)].
    Two when one of them started the other."""
    environ = os.environ if environ is None else environ
    return [(environ[var], app) for var, app in SESSION_VARIABLES if environ.get(var)]


def again(name, space=None, extra=''):
    return '%s connect %s%s%s' % (tool('connector.py'), name, ' --space %s' % space if space else '', extra)


# --- the steps --------------------------------------------------------------------------------------------------------
def step_relay(opts, join):
    """The space to connect in, or None on a machine without a relay."""
    spaces = load_spaces()
    if opts.relay:
        url = check_url(opts.relay)
        cfg = next((c for c in spaces if c['url'].rstrip('/') == url.rstrip('/')), None)
        if cfg is None:
            missing = [flag for flag, value in (('--invite <code>', opts.invite), ('--machine <name>', opts.machine)) if not value]
            if missing:
                raise NotConnected(1, 'this machine is not in the relay %s' % url,
                                   'add %s. The invitation has the code; ask the user what to call this machine (2-32 '
                                   'lowercase letters, digits or -, for example alex-laptop)' % ' and '.join(missing))
            try:
                cfg = join(url, opts.invite, opts.machine, opts.space, opts.cert_sha256)
            except RelayError as error:
                raise NotConnected(1, 'the relay was not joined: %s' % error,
                                   'fix that and run this command again. A code works once and expires: if it was refused, '
                                   'ask the inviter for a new invitation')
    elif opts.space or len(spaces) == 1:
        try:
            cfg = pick_space(opts.space)
        except RelayError as error:
            raise NotConnected(1, str(error), 'name one of this machine\'s spaces with --space, or use --relay and --invite '
                                              'from an invitation')
    elif spaces:
        raise NotConnected(1, 'this machine is in several spaces (%s)' % ', '.join(c['space'] for c in spaces),
                           'add --space <the one this conversation is for>')
    else:
        return None
    try:
        client = RelayClient.for_space(cfg, timeout=15)
        client.me()
        if opts.display_name:
            client.set_display_name(opts.display_name)
    except RelayError as error:
        if error.status in (401, 403):
            raise NotConnected(1, 'the relay does not accept this machine (HTTP %d): it was removed' % error.status,
                               'ask the inviter for a new invitation')
        raise NotConnected(1, 'the relay does not answer: %s' % error, 'check the network, then run this command again')
    return cfg


def step_connector(cfg, home, connector, wait=CONNECTOR_WAIT):
    todo = 'look at %s, fix the cause, and run this command again' % (home / 'connector.log')
    if autostart.running(home) is None or not autostart.target_path().exists():
        try:
            inbox_store.remember_runtime()
            autostart.install(connector, home)
        except (OSError, RuntimeError) as error:
            raise NotConnected(2, 'the connector could not be started: %s' % error, todo)
    end = time.time() + wait
    while True:
        pid = autostart.running(home)
        health = connector_health.read(home, pid=pid)
        space = health['spaces'].get(cfg['space'], {}) if cfg else {}
        if pid is not None and (cfg is None or pid == -1 or space.get('poll') == space.get('publish') == 'connected'):
            return
        if space.get('transport') == 'auth_rejected':
            raise NotConnected(2, 'the relay refuses this machine\'s connector', 'ask the inviter for a new invitation')
        if time.time() > end:
            raise NotConnected(2, 'the connector is not running' if pid is None else
                               'the connector runs but has not reached the space %s' % cfg['space'], todo)
        time.sleep(0.5)


def step_conversation(store, name, opts, cfg, publish):
    """Give the conversation its name. Returns its session id."""
    if not inbox_store.NAME_RE.match(name):
        raise NotConnected(3, '%r is not a session name' % name, 'use 2-32 lowercase letters, digits or dashes')
    space = cfg['space'] if cfg else None
    rows = {s['threadId']: s for s in store.sessions()}
    holder, here, app = store.find(name), conversations(), None
    if opts.session:
        thread = store.find(opts.session)
        if thread is None:
            raise NotConnected(3, 'there is no session called %s here' % opts.session, 'see %s --list' % tool('send.py'))
    elif len(here) > 1:
        raise NotConnected(3, 'this command cannot tell which conversation it runs in: one agent started another',
                           'add --session <this conversation\'s present name, shown at the top of its inbox>')
    elif here:
        thread, app = here[0]
    elif holder is not None and not store.is_address(holder):
        thread = holder  # an app that does not say which conversation a command runs in: its inbox shows the name
    else:
        raise NotConnected(3, 'no conversation here is called %s, and this app does not say which conversation this command '
                              'runs in' % name,
                           'open the Agent Msg Inbox of this conversation (%s). Then run this command with the name shown at '
                           'the top of it, or with --session <that name> to give it the name %s' % (OPEN_INBOX[None], name))
    if app == 'perplexity' and thread not in rows:  # no panel there: the connector reaches the session by its ID
        store.snapshot(thread, host='perplexity')
        rows = {s['threadId']: s for s in store.sessions()}
    if thread not in rows or store.is_address(thread):
        raise NotConnected(3, 'this %s conversation has no Agent Msg Inbox yet, so nothing can deliver to it' % APPS.get(app, 'app\'s'),
                           'open the inbox: %s' % OPEN_INBOX.get(app, OPEN_INBOX[None]))
    present = rows[thread]['name']
    automatic = present.startswith('%s-%s' % (rows[thread]['host'] or 'codex', thread.replace('-', '')[-6:].lower()))
    if present != name and not automatic and not inbox_store.AUTO_NAME_RE.match(present):
        raise NotConnected(3, 'this conversation is already called %s, and others may write to it by that name' % present,
                           'keep that name', again(present, space))
    if holder is not None and holder != thread:
        if not store.is_address(holder):
            raise NotConnected(3, '%s is another conversation here' % name, 'choose another name')
        if not opts.take_over:
            raise NotConnected(3, '%s is only an address (made with "register"): it belongs to no conversation, so its messages '
                                  'wait unseen' % name,
                               'if it was made for this conversation, take it over with its waiting messages; if not, '
                               'choose another name', again(name, space, ' --take-over'))
    store.bind(name, thread, space=space, auto=opts.auto)
    if cfg:
        try:
            publish(store)
            listed = any(d['name'] == cfg['device'] and any(s['name'] == name for s in d['sessions'])
                         for d in RelayClient.for_space(cfg, timeout=15).directory())
        except RelayError as error:
            raise NotConnected(3, 'the relay did not take the name: %s' % error, 'run this command again')
        if not listed:
            raise NotConnected(3, 'the relay does not list %s yet' % name, 'wait a minute and run this command again')
    return thread


def step_check(store, name, thread, cfg):
    space = cfg['space'] if cfg else None
    link = store.connection(thread, recent=True)
    if link['state'] == 'ok':
        return
    if link['state'] != 'checking' or link['again']:  # 'again': put away by hand, which proves nothing
        store.start_check(thread, CHECK_SENDER, 'This message entered your conversation, so %s is connected%s. Nothing to '
                          'answer. Tell your user that the connection works.\nTo write to another session: %s --to <name%s> %s '
                          '"<message>"' % (name, ' to the space %s: other machines reach it as %s@%s' % (space, name, cfg['device'])
                                           if cfg else ' on this machine', tool('send.py'), '@machine' if cfg else '', name))
        link = store.connection(thread)
    if link['auto']:
        todo = ('end your turn now; Auto lets the check message in when the conversation is idle. Until you see it, tell the '
                'user that the connection is NOT ready')
    elif store.status(thread)['host'] == 'perplexity':
        todo = ('ask the user whether messages may come in by themselves: each one starts a turn here and costs Perplexity '
                'credits. After a yes, run this command with --auto. There is no inbox panel in Perplexity')
    else:
        todo = ('ask the user to open the Agent Msg Inbox of this conversation and press Deliver on the check message (or turn '
                'Auto on there, which lets later messages in without asking), then end your turn')
    if link['waited'] > SLOW:
        reason = store.consumer(thread)['reason']
        todo += '. It has waited %d minutes%s' % (link['waited'] // 60, ': ' + reason if reason else '')
    raise NotConnected(4, 'the check message has not entered this conversation yet', todo)


def run(opts, *, connector, join, publish, wait=CONNECTOR_WAIT, out=print):
    """0 when the conversation is connected; 1, with the step that is not done, when it is not."""
    name = opts.name.strip().lower()
    home = relay_home()
    done = []
    try:
        cfg = step_relay(opts, join)
        done.append('relay: %s as %s (space %s)' % (cfg['url'], cfg['device'], cfg['space']) if cfg else
                    'relay: none, this machine only (to reach others: --relay and --invite from an invitation)')
        store = inbox_store.Store(inbox_store.default_runtime())
        store.set_spaces([c['space'] for c in load_spaces()])
        step_connector(cfg, home, connector, wait)
        done.append('connector: running%s, starts at login' % (' and connected' if cfg else ''))
        thread = step_conversation(store, name, opts, cfg, publish)
        done.append('conversation: %s' % name)
        step_check(store, name, thread, cfg)
        done.append('check: a message has entered this conversation')
    except NotConnected as stop:
        for n, line in enumerate(done, 1):
            out('ok   %d/4 %s' % (n, line))
        out('STOP %d/4 %s' % (stop.step, stop.what))
        out('\nNOT CONNECTED. Do not report this as connected, and do not go on with other work that needs it.\nDo this: %s.' % stop.todo)
        out('Then run: %s' % stop.instead if stop.instead else 'Then run the same command again.' if not done else
            'Then run again: %s' % again(
            name, cfg['space'] if cfg else None, (' --session %s' % opts.session if opts.session and stop.step < 4 else '')
            + (' --auto' if opts.auto and stop.step < 4 else '')))
        return 1
    for n, line in enumerate(done, 1):
        out('ok   %d/4 %s' % (n, line))
    auto = store.connection(thread)['auto']
    out('\nCONNECTED. %s' % ('Other machines reach this conversation as %s@%s.' % (name, cfg['device']) if cfg else
                            'Sessions on this machine reach this conversation as %s.' % name))
    out('Auto is %s' % ('on: messages come in by themselves.' if auto else
                        'off: messages wait in the inbox until the user presses Deliver.'))
    out('Write: %s --to <name%s> %s "<message>"   (who is there: --list%s)' % (
        tool('send.py'), '@machine' if cfg else '', name, ' --all' if cfg else ''))
    return 0


# --- for send.py ------------------------------------------------------------------------------------------------------
def why_not(store, sender, space, home):
    """(why a message from `sender` to another machine is refused, or None; a note to print, or None). An answer must be
    able to come back: the sender is a session here, not a bare address made inside a conversation, its check is through,
    and the connector runs."""
    thread, here = store.find(sender), conversations()
    if thread is None:
        mine = next((s['name'] for t, _ in here for s in store.sessions() if s['threadId'] == t), None)
        return ('no session here is called %s, so no answer could come back.\n%s' % (
            sender, 'This conversation is called %s: use that name as the sender.' % mine if mine and len(here) == 1 else
            'Connect this conversation first: %s' % again(sender, space))), None
    if autostart.running(home) is None:
        return ('the connector is not running here, so no answer could come back.\nStart it: %s autostart install'
                % tool('connector.py')), None
    link = store.connection(thread)
    if link['state'] == 'address' and here:
        return ('%s is only an address: it belongs to no conversation, so answers would wait unseen.\n'
                'Give the name to this conversation: %s' % (sender, again(sender, space, ' --take-over'))), None
    if link['state'] == 'checking':
        return ('the check message has not entered the conversation %s yet, so an answer might not either.\n'
                'See what is missing: %s' % (sender, again(sender, space))), None
    if link['state'] == 'address':
        return None, ('NOTE: %s is only an address. An answer enters no conversation by itself; look for it with: %s inbox %s'
                      % (sender, tool('connector.py'), sender))
    return None, None
