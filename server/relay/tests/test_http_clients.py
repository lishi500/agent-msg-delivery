"""HTTP client policy for ordinary redirects on a temporary loopback server."""
import importlib.util
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'core'))
from relay_client import RelayClient, RelayError  # noqa: E402

spec = importlib.util.spec_from_file_location('relay_admin', ROOT / 'server/relay-cloudflare/admin.py')
admin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin)


class RedirectPolicyTests(unittest.TestCase):
    def test_clients_do_not_follow_an_authenticated_redirect(self):
        paths = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                paths.append(self.path)
                if self.path == '/next':
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{}')
                else:
                    self.send_response(307)
                    self.send_header('Location', '/next')
                    self.end_headers()

        with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
            url = 'http://127.0.0.1:%d' % server.server_port
            serving = threading.Thread(target=server.serve_forever, daemon=True)
            serving.start()
            try:
                with self.assertRaisesRegex(RelayError, 'configure its final API URL') as error:
                    RelayClient(url, 'test-token').me()
                self.assertEqual(error.exception.status, 307)
                with self.assertRaisesRegex(SystemExit, 'configure its final API URL'):
                    admin.call(url, 'test-token', 'GET', '/v1/admin/devices')
                self.assertEqual(paths, ['/v1/me', '/v1/admin/devices'])
            finally:
                server.shutdown()
                serving.join(10)
