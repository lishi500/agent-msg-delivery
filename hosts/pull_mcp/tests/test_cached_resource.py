import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import inbox_store
from hosts.pull_mcp import server


class CachedResourceTest(unittest.TestCase):
    def test_cached_doubao_resource_keeps_loading_after_template_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp);store=inbox_store.Store(path/'inbox');mid='pull-doubao-work-'+'a'*32
            store.register_pull('doubao-work','doubao-work',mid);store.add('fixture','cached resource fixture',to=mid)
            before=store.state.read_bytes(),store.inbox.read_bytes()
            html=path/'inbox.html';html.write_text('<html>old template</html>')
            hello={'protocolVersion':'2025-11-25','capabilities':{'extensions':{server.UI_EXTENSION:{'mimeTypes':[server.UI_MIME]}}}}
            with patch.object(server,'UI_TEMPLATE',html):
                old=server.MCPServer(server.InboxTools(inbox_store,store.root,mid,'doubao-work'));old.dispatch('initialize',hello);old_uri=old.ui['uri']
                html.write_text('<html>new three page template</html>')
                current=server.MCPServer(server.InboxTools(inbox_store,store.root,mid,'doubao-work'));current.dispatch('initialize',hello)
                self.assertNotEqual(old_uri,current.ui['uri'])
                resource=current.dispatch('resources/read',{'uri':old_uri})['contents'][0]
                self.assertEqual(resource['uri'],old_uri);self.assertEqual(resource['text'],html.read_text())
                opener=next(t for t in current.dispatch('tools/list',{})['tools'] if t['name']=='agent_msg_open')
                self.assertEqual(opener['_meta']['ui']['resourceUri'],current.ui['uri'])
                self.assertNotIn('_meta',current.dispatch('tools/call',{'name':'agent_msg_open'}))
                for bad in ('file:///etc/passwd','ui://other/0123456789abcdef/inbox.html','ui://agent-msg-inbox/0123456789abcdef/../inbox.html','ui://agent-msg-inbox/0123456789abcdef/inbox.html?anything'):
                    with self.assertRaises(server.RpcError):current.dispatch('resources/read',{'uri':bad})
            self.assertEqual((store.state.read_bytes(),store.inbox.read_bytes()),before)
