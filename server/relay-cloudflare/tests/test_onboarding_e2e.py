"""One-paste onboarding against a real isolated Worker; no user profile or model."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from threading import Thread

from test_cf_relay import ADMIN, CORE, CloudflareRelayHarness

class CloudflareOnboarding(CloudflareRelayHarness):
    def test_one_invitation_scopes_local_state_and_waits_for_exact_peer(self):
        root = Path(self.tmp.name).resolve()
        src, dst = root / 'inviter', root / 'invitee'
        code = r'''
import json, sys
from pathlib import Path
from inbox_store import Store,default_runtime
import onboarding
from relay_client import RelayClient,save_space
from connector import run
command, url = sys.argv[1:]
s = Store(default_runtime())
if command == 'inviter-setup':
    joined = RelayClient(url).join(sys.stdin.read(), 'review-device')
    save_space(dict(joined,url=url,space='review'))
    s.set_spaces(['review'])
    t = s.register_named('review-session',host='dsh',space='review')
    s.set_profile(t,shared=True,space='review')
    run(once=True)
elif command == 'invitee-setup':
    save_space(dict(url='https://different-relay.example',device='test-device',token='f'*48,space='other',joinedAt=1))
    s.set_spaces(['other'])
    other = s.register_named('other-session',host='dsh',space='other')
    s.set_front_desk(other,space='other')
elif command == 'join':
    print(json.dumps(onboarding.accept_invitation(sys.stdin.read(),'current-dsh-session',allow_loopback_http=True)))
elif command == 'status':
    print(json.dumps(onboarding.invitation_status('current-dsh-session',handshake_id=sys.stdin.read(),allow_loopback_http=True)))
elif command == 'ack':
    before = s.inbox.read_bytes() if s.inbox.exists() else None
    run(once=True)
    after = s.inbox.read_bytes() if s.inbox.exists() else None
    # Any ordinary Relay membership notice may arrive; never insert probe data.
    if after and after != before:
        assert all(item['sender'].startswith('relay') for item in json.loads(after))
'''

        def cli(home, command, secret=''):
            env = {**os.environ, 'PYTHONPATH': str(CORE), 'AGENT_MSG_DELIVERY_HOME': str(home),
                   'AGENT_INBOX_RUNTIME': str(home/'inbox'), 'AGENT_MSG_DELIVERY_RELAY_CONFIG': '',
                   'AGENT_MSG_DELIVERY_NO_NOTIFY': '1', 'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONUTF8': '1'}
            p = subprocess.run([sys.executable, '-c', code, command, self.url], input=secret,
                               encoding='utf-8', capture_output=True, timeout=45, env=env)
            self.assertEqual(p.returncode, 0, f'{command} failed ({p.returncode})')
            return p.stdout

        cli(src, 'inviter-setup', self.invite())
        cli(dst, 'invitee-setup')
        inviter = json.loads((src/'spaces/review.json').read_text(encoding='utf-8'))['token']
        code_status, invitation = self.call('POST', '/v1/invites', {'space':'demo-space-test','destination':'review-session'}, inviter)
        self.assertEqual(code_status, 200)
        envelope = invitation['message']
        other_config = (dst/'spaces/other.json').read_bytes()
        before = json.loads((dst/'inbox/state.json').read_text(encoding='utf-8'))
        dsh = os.environ.get('AGENT_MSG_DELIVERY_TEST_DSH_INSTALL_DIR')
        if dsh:
            shim = root/'shim'
            shim.mkdir()
            (shim/'onboarding.py').write_text(f'''import sys
from functools import partial
sys.path.insert(0, {str(CORE)!r})
import onboarding
onboarding.accept_invitation = partial(onboarding.accept_invitation, allow_loopback_http=True)
onboarding.invitation_status = partial(onboarding.invitation_status, allow_loopback_http=True)
raise SystemExit(onboarding.main())
''', encoding='utf-8')
            # Test-only input: node --test does not forward the child test's stdin.
            paste = root/'synthetic-invitation.txt'
            with os.fdopen(os.open(paste, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w', encoding='utf-8') as stream:
                stream.write(envelope)
            outcome = root/'dsh-outcome.json'
            errors = []
            finished = []

            def receive():
                try:
                    deadline = time.monotonic()+24
                    while not finished and time.monotonic()<deadline:
                        cli(src, 'ack')
                        time.sleep(0.25)
                except Exception as error:
                    errors.append(error)

            receiver = Thread(target=receive)
            receiver.start()
            try:
                env = {**os.environ,'AGENT_MSG_DELIVERY_TEST_INVITEE_HOME':str(dst),
                       'AGENT_MSG_DELIVERY_TEST_ONBOARDING_SHIM':str(shim),
                       'AGENT_MSG_DELIVERY_TEST_ONBOARDING_PYTHON':sys.executable,
                       'AGENT_MSG_DELIVERY_TEST_ONBOARDING_ENVELOPE':str(paste),
                       'AGENT_MSG_DELIVERY_TEST_ONBOARDING_OUTCOME':str(outcome)}
                p = subprocess.run(['node','--test','--test-name-pattern=installed DSH registry',
                                    str(CORE.parent/'hosts/dsh/tests/onboarding.test.js')],
                                   stdin=subprocess.DEVNULL,encoding='utf-8',capture_output=True,timeout=80,env=env)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertTrue(outcome.exists(), 'native DSH smoke was skipped')
                initial = json.loads(outcome.read_text(encoding='utf-8'))
                self.assertEqual((initial['ok'],initial['status'],initial['ack']),(True,'complete','delivered'))
            finally:
                finished.append(True)
                receiver.join(45)
            self.assertFalse(receiver.is_alive())
            self.assertEqual(errors, [])
        else:
            initial = json.loads(cli(dst, 'join', envelope))
            self.assertEqual((initial['ok'],initial['status'],initial['ack']), (True,'pending_ack','pending'))
        self.assertNotIn(invitation['invite'],json.dumps(initial))
        after = json.loads((dst/'inbox/state.json').read_text(encoding='utf-8'))
        self.assertEqual((dst/'spaces/other.json').read_bytes(),other_config)
        self.assertEqual(after['spaceDesks']['other'],before['spaceDesks']['other'])
        self.assertEqual(after['spaceDesks']['demo-space-test']['threadId'],'current-dsh-session')
        self.assertEqual(after['sessions']['current-dsh-session']['sharedIn'],['demo-space-test'])
        self.assertEqual([row['name'] for row in self.call('GET','/v1/directory',token=inviter)[1]['devices']
                          if row['name']==initial['device']], [initial['device']])
        cli(src, 'ack')
        complete = json.loads(cli(dst, 'status', initial['handshakeId']))
        repeated = json.loads(cli(dst, 'join', envelope))
        self.assertEqual(repeated['handshakeId'], complete['handshakeId'])
        self.assertEqual(repeated['status'], 'complete')
        self.assertEqual((complete['ok'],complete['status'],complete['ack']), (True,'complete','delivered'))
        self.assertEqual(complete['handshakeId'],initial['handshakeId'])
        self.assertEqual(complete['device'],initial['device'])
        status, devices = self.call('GET', '/v1/admin/devices', token=ADMIN)
        self.assertEqual(status,200)
        self.assertEqual(sorted(row['name'] for row in devices['devices'] if not row['revoked']), ['review-device','test-device'])
