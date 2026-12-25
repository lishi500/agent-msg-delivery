import contextlib
import http.client
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from core import inbox_store
from hosts.pull_mcp import server as mcp

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('pull_mcp_browser', ROOT / 'hosts/pull_mcp/browser.py')
browser = importlib.util.module_from_spec(SPEC)
# The standalone script resolves its adjacent server as the top-level `server`.
with patch.dict(sys.modules, {'server': mcp}):
    SPEC.loader.exec_module(browser)

LIST = '/api/agent_msg_list'
READ = '/api/agent_msg_read'
HOSTS = ('workbuddy', 'doubao-work', 'opencode', 'copilot')


def payload(wrapper):
    assert not wrapper.get('isError'), 'unexpected tool error'
    return json.loads(wrapper['content'][0]['text'])


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='agent-msg-browser-test-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name).resolve() / 'inbox'
        self.store = inbox_store.Store(self.path)

    def mailbox(self, host, digit='1', name=None):
        mid = f'pull-{host}-' + digit * 32
        self.store.register_pull(name or host, host, mid)
        return mcp.InboxTools(inbox_store, self.path, mid, host)

    @contextlib.contextmanager
    def running(self, tools, *, canvas=False):
        with contextlib.ExitStack() as stack:
            httpd, url = browser.open_server(tools, canvas=canvas)
            stack.enter_context(httpd)
            thread = threading.Thread(target=httpd.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
            thread.start()
            stack.callback(thread.join, 2)
            stack.callback(httpd.shutdown)
            yield httpd, url
        self.assertFalse(thread.is_alive(), 'the owned server did not stop')

    def request(self, httpd, url, path='/', *, method='GET', body=None, authenticate=True,
                headers=None, repeated=(), host=True, halfclose=False):
        address = urlsplit(url)
        token = parse_qs(address.fragment)['token'][0]
        fields = {'Host': address.netloc} if host else {}
        if method == 'POST':
            if authenticate:
                fields['Authorization'] = f'Bearer {token}'
            if body is None:
                body = b'{}'
            fields['Content-Type'] = 'application/json'
            fields['Content-Length'] = str(len(body))
        fields.update(headers or {})
        conn = http.client.HTTPConnection('127.0.0.1', httpd.server_port, timeout=3)
        try:
            conn.putrequest(method, path, skip_host=True)
            for k, v in [*fields.items(), *repeated]:
                conn.putheader(k, v)
            conn.endheaders(body)
            if halfclose:
                conn.sock.shutdown(socket.SHUT_WR)
            res = conn.getresponse()
            return res.status, res.headers, res.read()
        finally:
            conn.close()

    def test_native_canvas_shell_allows_embedding_but_never_anonymous_reads(self):
        tools = self.mailbox('copilot')
        own = self.store.add('fixture', 'Canvas fixture', to=tools.mailbox_id)
        with self.running(tools, canvas=True) as (httpd, url):
            code, headers, html = self.request(httpd, url)
            self.assertEqual(code, 200)
            self.assertNotIn('X-Frame-Options', headers)
            self.assertNotIn('frame-ancestors', headers['Content-Security-Policy'])
            self.assertNotIn('Canvas fixture', html.decode())
            self.assertEqual(self.request(httpd, url, LIST, method='POST', authenticate=False)[0], 401)
            self.assertEqual(self.request(httpd, url, LIST, method='POST', headers={'Origin': 'https://unrelated.test'})[0], 403)
            code, _, data = self.request(httpd, url, LIST, method='POST')
            self.assertEqual(code, 200)
            self.assertEqual(payload(json.loads(data))['messages'][0]['id'], own['id'])

    def test_canvas_opaque_origin_preflight_and_reads_still_require_token(self):
        tools = self.mailbox('copilot')
        self.store.add('tester', 'Opaque frame fixture', to=tools.mailbox_id)
        with self.running(tools, canvas=True) as (httpd, url):
            headers = {'Origin': 'null', 'Access-Control-Request-Method': 'POST',
                       'Access-Control-Request-Headers': 'authorization, content-type'}
            code, reply_headers, _ = self.request(httpd, url, LIST, method='OPTIONS', headers=headers)
            self.assertEqual(code, 204)
            self.assertEqual(reply_headers['Access-Control-Allow-Origin'], 'null')
            self.assertNotIn('Access-Control-Allow-Credentials', reply_headers)
            self.assertEqual(self.request(httpd, url, LIST, method='POST', headers={'Origin':'null'}, authenticate=False)[0], 401)
            code, reply_headers, data = self.request(httpd, url, LIST, method='POST', headers={'Origin':'null'})
            self.assertEqual(code, 200)
            self.assertEqual(reply_headers['Access-Control-Allow-Origin'], 'null')
            self.assertEqual(payload(json.loads(data))['messages'][0]['preview'], 'Opaque frame fixture')
            self.assertEqual(self.request(httpd, url, LIST, method='OPTIONS', headers=dict(headers, Origin='https://outside.test'))[0], 403)
            code, _, html = self.request(httpd, url)
            self.assertIn(b"INBOX_SURFACE */ 'canvas'", html)
        with self.running(tools) as (httpd, url):
            self.assertEqual(self.request(httpd, url, LIST, method='OPTIONS', headers=headers)[0], 403)

    def test_shell_is_loopback_only_and_contains_no_token_or_mailbox_data(self):
        tools = self.mailbox('workbuddy')
        self.store.add('test sender', 'synthetic private body', to=tools.mailbox_id)
        with self.running(tools) as (httpd, url):
            address = urlsplit(url)
            self.assertEqual(httpd.server_address[0], '127.0.0.1')
            self.assertEqual(address.hostname, '127.0.0.1')
            self.assertEqual(address.port, httpd.server_port)
            self.assertEqual(address.query, '')
            token = parse_qs(address.fragment)['token'][0]
            self.assertTrue(re.fullmatch(r'[A-Za-z0-9_-]{43,}', token), 'expected a fresh launch token')
            status, headers, data = self.request(httpd, url)
            self.assertEqual(status, 200)
            self.assertEqual(data, browser.browser_html())
            self.assertIn(b"const SURFACE = /* INBOX_SURFACE */ 'browser';", data)
            self.assertFalse(token.encode() in data, 'launch credential must not be present in the HTML')
            self.assertNotIn(b'synthetic private body', data)
            self.assertIn('text/html', headers['Content-Type'])
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertEqual(headers['Referrer-Policy'], 'no-referrer')
            self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])
            self.assertNotIn('Access-Control-Allow-Origin', headers)
            self.assertIn(self.request(httpd, url, LIST)[0], (404, 405))
            self.assertEqual(self.request(httpd, url, '/inbox.json')[0], 404)
            port = httpd.server_port
        with socket.socket() as probe:
            probe.settimeout(1)
            self.assertNotEqual(probe.connect_ex(('127.0.0.1', port)), 0, 'owned port remained open')
        self.assertIn("const SURFACE = /* INBOX_SURFACE */ 'mcp';", mcp.UI_TEMPLATE.read_text(encoding='utf-8'))

    def test_four_hosts_read_only_addressed_pending_messages(self):
        tools_by_host = {host: self.mailbox(host) for host in HOSTS}
        messages = {host: self.store.add('sender', f'Synthetic {host} marker', to=tools.mailbox_id)
                    for host, tools in tools_by_host.items()}
        self.store.add('sender', 'unaddressed marker')
        before = (self.store.state.read_bytes(), self.store.inbox.read_bytes())
        for host, tools in tools_by_host.items():
            with self.subTest(host=host), self.running(tools) as (httpd, url):
                origin = f'http://127.0.0.1:{httpd.server_port}'
                status, headers, data = self.request(httpd, url, LIST, method='POST', headers={'Origin': origin})
                self.assertEqual(status, 200)
                self.assertNotIn('Access-Control-Allow-Origin', headers)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertEqual([row['id'] for row in payload(json.loads(data))['messages']], [messages[host]['id']])
                status, _, data = self.request(httpd, url, READ, method='POST',
                                               body=json.dumps({'id': messages[host]['id']}).encode())
                self.assertEqual(status, 200)
                self.assertEqual(payload(json.loads(data))['message']['body'], f'Synthetic {host} marker')
                other = next(item for key, item in messages.items() if key != host)
                status, _, data = self.request(httpd, url, READ, method='POST', body=json.dumps({'id': other['id']}).encode())
                self.assertEqual(status, 200)
                self.assertTrue(json.loads(data)['isError'])
                self.assertNotIn(other['body'].encode(), data)
        self.assertEqual((self.store.state.read_bytes(), self.store.inbox.read_bytes()), before)

    def test_shared_view_reads_recent_without_acknowledging_or_crossing_mailbox(self):
        for host in HOSTS:
            tools = self.mailbox(host)
            pending = self.store.add('tester', 'Pending fixture', to=tools.mailbox_id)
            recent = self.store.add('tester', 'Recent fixture', to=tools.mailbox_id)
            self.store.reserve(recent['id'], tools.mailbox_id, 'manual')
            self.store.finish(recent['id'], 'submitted', thread_id=tools.mailbox_id)
            before = self.store.state.read_bytes(), self.store.inbox.read_bytes()
            with self.running(tools, canvas=True) as (httpd, url):
                status, _, data = self.request(httpd, url, '/api/agent_msg_view', method='POST', headers={'Origin':'null'})
                self.assertEqual(status, 200)
                snap = payload(json.loads(data))
                self.assertEqual({m['id'] for m in snap['messages']}, {pending['id'], recent['id']})
                status, _, data = self.request(httpd, url, '/api/agent_msg_message', method='POST', body=json.dumps({'id':recent['id']}).encode())
                self.assertEqual(payload(json.loads(data))['message']['status'], 'submitted')
                self.assertEqual(self.request(httpd, url, '/api/agent_msg_view', method='POST', authenticate=False)[0],401)
            self.assertEqual((self.store.state.read_bytes(), self.store.inbox.read_bytes()), before)

    def test_host_origin_and_bearer_checks_reject_ambiguous_headers(self):
        tools = self.mailbox('opencode')
        self.store.add('sender', 'synthetic private marker', to=tools.mailbox_id)
        with self.running(tools) as (httpd, url):
            origin = f'http://127.0.0.1:{httpd.server_port}'
            cases = [
                (401, {'authenticate': False}),
                (401, {'headers': {'Authorization': 'Bearer wrong'}}),
                (401, {'repeated': (('Authorization', 'Bearer wrong'),)}),
                (403, {'host': False}),
                (403, {'headers': {'Host': 'localhost:' + str(httpd.server_port)}}),
                (403, {'repeated': (('Host', urlsplit(url).netloc),)}),
                (403, {'headers': {'Origin': 'http://example.test'}}),
                (403, {'headers': {'Origin': 'null'}}),
                (403, {'headers': {'Origin': origin}, 'repeated': (('Origin', origin),)}),
            ]
            for expected, kwargs in cases:
                with self.subTest(kwargs=kwargs):
                    status, headers, data = self.request(httpd, url, LIST, method='POST', **kwargs)
                    self.assertEqual(status, expected)
                    self.assertNotIn('Access-Control-Allow-Origin', headers)
                    self.assertNotIn(b'synthetic private marker', data)
            status, headers, _ = self.request(httpd, url, LIST, method='OPTIONS', headers={'Origin': 'http://example.test'})
            self.assertGreaterEqual(status, 400)
            self.assertNotIn('Access-Control-Allow-Origin', headers)

    def test_only_two_read_routes_with_bounded_json_bodies(self):
        tools = self.mailbox('copilot')
        with self.running(tools) as (httpd, url):
            checks = [
                ('/api/agent_msg_ack', 404, {}),
                (LIST + '?id=other', 404, {}),
                (LIST, 415, {'headers': {'Content-Type': 'text/plain'}}),
                (LIST, 413, {'body': b' ' * 4097}),
                (LIST, 400, {'body': b'\xff'}),
                (LIST, 400, {'body': b'[]'}),
                (LIST, 400, {'body': b'{"mailbox":"elsewhere"}'}),
                (READ, 400, {'body': b'{"id":"abc"}'}),
                (LIST, 400, {'repeated': (('Content-Length', '2'),)}),
                (LIST, 400, {'headers': {'Content-Length': '+2'}}),
                (LIST, 400, {'headers': {'Content-Length': '4'}, 'halfclose': True}),
                (LIST, 415, {'repeated': (('Content-Type', 'application/json'),)}),
                (LIST, 400, {'headers': {'Transfer-Encoding': 'chunked'}}),
            ]
            for route, expected, kwargs in checks:
                with self.subTest(route=route, expected=expected):
                    self.assertEqual(self.request(httpd, url, route, method='POST', **kwargs)[0], expected)
            self.assertEqual(self.request(httpd, url, LIST, method='POST')[0], 200)

    def test_starting_does_not_look_up_a_name(self):
        tools = self.mailbox('workbuddy')
        with patch('socket.getfqdn', side_effect=AssertionError('slow name lookup')):
            httpd, url = browser.open_server(tools)
        self.addCleanup(httpd.server_close)
        self.assertIn(f'http://127.0.0.1:{httpd.server_port}/', url)

    def test_missing_nonpull_and_wrong_host_fail_before_bind(self):
        tools = self.mailbox('workbuddy')
        self.store.snapshot('ordinary-session', host='workbuddy')
        with patch.object(browser, 'LocalServer') as bind:
            for mid, host in ((tools.mailbox_id, 'copilot'), ('ordinary-session', 'workbuddy'),
                              ('pull-workbuddy-' + '9' * 32, 'workbuddy')):
                with self.subTest(mid=mid, host=host), self.assertRaises(mcp.MailboxUnavailable):
                    browser.open_server(mcp.InboxTools(inbox_store, self.path, mid, host))
            bind.assert_not_called()

    def test_missing_or_empty_runtime_is_not_created_or_initialized(self):
        missing = self.path.parent / 'absent-inbox'
        with patch.object(browser, 'open_server') as bind, contextlib.redirect_stderr(io.StringIO()):
            for path in (missing, self.path):
                with self.subTest(path=path), self.assertRaises(SystemExit) as stopped:
                    browser.main(['--host', 'workbuddy', '--runtime', str(path), '--no-open'])
                self.assertEqual(stopped.exception.code, 1)
        bind.assert_not_called()
        self.assertFalse(missing.exists())
        self.assertEqual(list(self.path.iterdir()), [])

    def test_cli_no_open_resolves_default_runtime_and_closes_on_interrupt(self):
        tools = self.mailbox('doubao-work', name='research-inbox')
        fake = MagicMock()
        fake.serve_forever.side_effect = KeyboardInterrupt
        stdout = io.StringIO()
        url = 'http://127.0.0.1:12345/#token=unit-test-placeholder'
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {'AGENT_INBOX_RUNTIME': str(self.path)}))
            launch = stack.enter_context(patch.object(browser, 'open_server', return_value=(fake, url)))
            opener = stack.enter_context(patch.object(browser.webbrowser, 'open'))
            stack.enter_context(contextlib.redirect_stdout(stdout))
            self.assertEqual(browser.main(['--host', 'doubao-work', '--name', 'research-inbox', '--no-open']), 0)
        opener.assert_not_called()
        instance = launch.call_args.args[0]
        self.assertEqual((instance.host, instance.mailbox_id, instance.runtime),
                         (tools.host, tools.mailbox_id, self.path))
        self.assertIn(url, stdout.getvalue())
        fake.__enter__.assert_called_once()
        fake.__exit__.assert_called_once()


if __name__ == '__main__':
    unittest.main()
