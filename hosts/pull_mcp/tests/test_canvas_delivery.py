import json
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from core import inbox_store
from hosts.pull_mcp import server
from hosts.pull_mcp.canvas_delivery import CanvasDelivery


class CanvasHandoffTest(unittest.TestCase):
    def test_failed_native_send_records_unknown_and_never_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=inbox_store.Store(Path(tmp));mid='pull-copilot-'+'a'*32;store.register_pull('copilot','copilot',mid)
            message=store.add('sender','body',to=mid)
            client,host=socket.socketpair()
            with client,host:
                handoff=CanvasDelivery(server.InboxTools(inbox_store,store.root,mid,'copilot'),client,timeout=1,start_worker=False)
                def reject():
                    data=b''
                    while b'\n' not in data:data+=host.recv(4096)
                    request=json.loads(data)
                    self.assertEqual(store.pull_view(mid,'copilot')[1][0]['status'],'submitting')
                    host.sendall(json.dumps({'id':request['id'],'ok':False,'uncertain':True}).encode()+b'\n')
                thread=threading.Thread(target=reject);thread.start()
                self.assertEqual(handoff.call({'id':message['id']})['status'],'unknown');thread.join(2)
                with self.assertRaisesRegex(ValueError,'unknown; no retry'):handoff.call({'id':message['id']})
                self.assertEqual(store.pull_view(mid,'copilot')[1][0]['status'],'unknown')

    def test_other_mailbox_or_session_input_never_reserves(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=inbox_store.Store(Path(tmp));mid='pull-copilot-'+'b'*32;store.register_pull('copilot','copilot',mid)
            other_id='pull-workbuddy-'+'c'*32;store.register_pull('other','workbuddy',other_id)
            other=store.add('sender','other',to=other_id)
            client,host=socket.socketpair()
            with client,host:
                handoff=CanvasDelivery(server.InboxTools(inbox_store,store.root,mid,'copilot'),client,start_worker=False)
                before=store.inbox.read_bytes()
                with self.assertRaises(ValueError):handoff.call({'id':other['id']})
                with self.assertRaises(ValueError):handoff.call({'id':other['id'],'sessionId':'attacker'})
                self.assertEqual(before,store.inbox.read_bytes())
