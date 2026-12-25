"""Isolated management boundaries: no real relay, configuration or host changes."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'core'))
import inbox_store
import relay_client

spec = importlib.util.spec_from_file_location('pull_management_server', ROOT / 'hosts/pull_mcp/server.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class ManagementTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='pull-management-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = inbox_store.Store(self.root / 'inbox')
        self.mid = 'pull-opencode-' + 'a' * 32
        self.other = 'pull-copilot-' + 'b' * 32
        self.store.register_pull('own-box', 'opencode', self.mid)
        self.store.register_pull('private-box', 'copilot', self.other)
        self.tools = server.InboxTools(inbox_store, self.store.root, self.mid, 'opencode')
        env = patch.dict(os.environ, {'AGENT_MSG_DELIVERY_HOME': str(self.root), 'AGENT_MSG_DELIVERY_RELAY_CONFIG': '', 'AGENT_MSG_DELIVERY_NO_NOTIFY': '1'})
        env.start(); self.addCleanup(env.stop)
        self.joined = []
        self.spaces = patch.object(relay_client, 'load_spaces', side_effect=lambda **_: self.joined)
        self.spaces.start(); self.addCleanup(self.spaces.stop)
        self.client = patch.object(relay_client.RelayClient, 'for_space', side_effect=AssertionError('real relay forbidden'))
        self.client.start(); self.addCleanup(self.client.stop)

    def payload(self, result):
        self.assertNotIn('isError', result, result)
        self.assertEqual(result['structuredContent'], json.loads(result['content'][0]['text']))
        return result['structuredContent']

    def action(self, action, **kwargs):
        return self.tools.call('agent_msg_action', {'action': action, **kwargs})

    def configure(self):
        self.joined = [{'space': s, 'device': 'device', 'url': 'https://' + s + '.test', 'token': 'TOP-SECRET'} for s in ('a','b')]
        self.store.set_spaces(['a','b'])

    def test_read_settings_and_team_do_not_claim_or_disclose_private_tasks(self):
        before = self.store.state.read_bytes()
        settings = self.payload(self.tools.call('agent_msg_settings', {}))['settings']
        self.assertEqual(settings['session']['id'], self.mid)
        self.assertFalse(settings['capabilities']['delivery'])
        self.assertFalse(settings['capabilities']['auto'])
        self.assertFalse(settings['capabilities']['share'])
        team = self.payload(self.tools.call('agent_msg_team', {}))['team']
        self.assertEqual([row['name'] for row in team['local']], ['own-box'])
        self.assertIsNone(team['frontDesk'])
        self.assertEqual(before, self.store.state.read_bytes())

    def test_only_current_mailbox_rename_and_summary_with_no_implicit_sharing(self):
        self.payload(self.action('rename', name='renamed-own'))
        self.payload(self.action('summary', text='  Building\n inbox  '))
        view = self.payload(self.tools.call('agent_msg_settings', {}))['settings']['session']
        self.assertEqual(view['name'],'renamed-own')
        self.assertEqual(view['summary'],'Building inbox')
        self.assertEqual(view['reach'],{})
        self.assertEqual(self.store.status(self.mid)['visibility'],'local')
        self.assertEqual(self.store.status(self.other)['name'],'private-box')
        self.assertTrue(self.action('rename',name='private-box')['isError'])
        for bad in ({'action':'rename','name':'elsewhere','target':self.other}, {'action':'summary','text':3},
                    {'action':'share','on':'yes','space':'a'}, {'action':'auto','on':True},
                    {'action':'front-desk','target':self.other}):
            try:
                result=self.tools.call('agent_msg_action',bad)
            except server.RpcError:
                continue
            self.assertTrue(result['isError'],bad)

    def test_marker_and_host_are_checked_before_any_read_or_mutation(self):
        raw=json.loads(self.store.state.read_text());raw['sessions'][self.mid]['pullMailbox']=1
        self.store.state.write_text(json.dumps(raw));before=self.store.state.read_bytes()
        for tool,args in [('agent_msg_team',{}),('agent_msg_settings',{}),('agent_msg_action',{'action':'rename','name':'not-now'})]:
            self.assertTrue(self.tools.call(tool,args)['isError'])
        self.assertEqual(before,self.store.state.read_bytes())
        raw['sessions'][self.mid]['pullMailbox']=True;raw['sessions'][self.mid]['host']='copilot'
        self.store.state.write_text(json.dumps(raw))
        self.assertTrue(self.action('summary',text='not now')['isError'])

    def test_per_space_directory_is_parallel_partial_and_sanitized(self):
        self.configure()
        barrier=threading.Barrier(2)
        class Fake:
            def __init__(self,cfg): self.cfg=cfg
            def me(self):
                barrier.wait(timeout=2)
                if self.cfg['space']=='b':raise relay_client.RelayError('TOP-SECRET bearer URL')
                return {'device':'device','displayName':'Friendly','role':'member','token':'TOP-SECRET'}
            def directory(self):return [{'name':'remote','displayName':'Machine','lastSeen':42,'sessions':[{'name':'review','summary':'Public','token':'TOP-SECRET'}],'token':'TOP-SECRET'}]
        with patch.object(relay_client.RelayClient,'for_space',side_effect=lambda cfg,**_:Fake(cfg)):
            before=self.store.state.read_bytes()
            team=self.payload(self.tools.call('agent_msg_team',{}))['team']
        self.assertEqual(team['spaces'][0]['machines'][0]['name'],'remote')
        self.assertIn('relayError',team['spaces'][1])
        self.assertNotIn('TOP-SECRET',json.dumps(team))
        self.assertNotIn('https://',json.dumps(team))
        self.assertEqual(before,self.store.state.read_bytes())

    def test_share_and_front_desk_are_known_space_and_current_only(self):
        self.configure()
        self.store.set_front_desk(self.other,space='a')
        before=self.store.state.read_bytes()
        self.assertTrue(self.action('front-desk',target=self.mid,space='a')['isError'])
        self.assertEqual(before,self.store.state.read_bytes())
        result=self.payload(self.action('front-desk',target=self.mid,space='a',confirmed=True))
        self.assertFalse(result['published'])
        self.assertEqual(self.store.overview()['desks']['a']['threadId'],self.mid)
        self.assertTrue(self.action('share',on=True,space='missing')['isError'])
        self.payload(self.action('share',on=True,space='b'))
        self.assertEqual(self.store.status(self.mid)['reach'],{'a':'front','b':'shared'})
        self.assertEqual(self.store.status(self.other)['reach'],{'a':'local','b':'local'})
        self.payload(self.action('front-desk',target='none',space='a',confirmed=True))
        self.assertEqual(self.store.overview()['desks']['a']['source'],'none')
        self.payload(self.action('front-desk',target='default',space='a',confirmed=True))
        self.assertEqual(self.store.overview()['desks']['a']['source'],'default')

    def test_machine_name_64_utf8_and_only_selected_relay(self):
        self.configure();calls=[]
        class Fake:
            def __init__(self,cfg):self.cfg=cfg
            def set_display_name(self,name):calls.append((self.cfg['space'],name));return {'displayName':name,'token':'TOP-SECRET'}
        with patch.object(relay_client.RelayClient,'for_space',side_effect=lambda cfg,**_:Fake(cfg)):
            for name in ('x'*64,'界'*21+'a','🙂'*16,'  multiple\n spaces '):
                result=self.payload(self.action('set-name',name=name,space='b'))
                self.assertNotIn('TOP-SECRET',json.dumps(result))
            for name in ('x'*65,'界'*22,'🙂'*17,'a@b','x\u202ey'):
                self.assertTrue(self.action('set-name',name=name,space='b')['isError'])
        self.assertEqual(len(calls),4)
        self.assertTrue(all(space=='b' for space,_ in calls))
        self.assertEqual(calls[-1][1],'multiple spaces')

    def test_large_team_is_byte_bounded_with_omission_counts(self):
        self.configure()
        class Large:
            def me(self):return {'device':'device','displayName':'friendly','role':'member'}
            def directory(self):
                return [{'name':'machine-'+str(n),'displayName':'界'*21,'sessions':[
                    {'name':'session-'+str(i),'summary':'中文'*70} for i in range(50)]} for n in range(50)]
        with patch.object(relay_client.RelayClient,'for_space',return_value=Large()):
            result=self.payload(self.tools.call('agent_msg_team',{}))
        team=result['team']
        self.assertLessEqual(len(json.dumps(team,ensure_ascii=True).encode('ascii')),48*1024)
        self.assertTrue(team['truncated'])
        self.assertGreater(team['omitted']['sessions'],0)
        self.assertTrue(any(row['current'] for row in team['local']))

    def test_mcp_metadata_separates_ui_writes_from_read_only(self):
        rpc=server.MCPServer(self.tools)
        rpc.dispatch('initialize',{'protocolVersion':'2025-11-25','capabilities':{'extensions':{server.UI_EXTENSION:{'mimeTypes':[server.UI_MIME]}}}})
        tools={tool['name']:tool for tool in rpc.dispatch('tools/list',{})['tools']}
        for name in ('agent_msg_team','agent_msg_settings','agent_msg_action'):
            self.assertEqual(tools[name]['_meta']['ui']['visibility'],['app'])
        self.assertFalse(tools['agent_msg_action']['annotations']['readOnlyHint'])
        self.assertTrue(tools['agent_msg_settings']['annotations']['readOnlyHint'])
        self.assertTrue(tools['agent_msg_view']['annotations']['readOnlyHint'])
        legacy=server.MCPServer(self.tools)
        legacy.dispatch('initialize', {'protocolVersion':'2025-11-25','capabilities':{}})
        plain={t['name']:t for t in legacy.dispatch('tools/list',{})['tools']}
        for name in ('agent_msg_team','agent_msg_settings','agent_msg_action'):
            self.assertEqual(plain[name]['_meta']['ui']['visibility'],['app'])
