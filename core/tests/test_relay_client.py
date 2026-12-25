import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from relay_client import RelayClient, RelayError  # noqa: E402


class DisplayNameTests(unittest.TestCase):
    def setUp(self):
        self.client = RelayClient('http://localhost:8787')

    def test_normalizes_whitespace_and_sends_at_most_64_utf8_bytes(self):
        with patch.object(RelayClient, 'request') as request:
            for value, expected in [('x' * 64, 'x' * 64), ('名' * 21 + 'x', '名' * 21 + 'x'),
                                    ('🙂' * 16, '🙂' * 16), ('  多\n 行  ', '多 行'), (' ', '')]:
                self.client.set_display_name(value)
                request.assert_called_once_with('PUT', '/v1/me', {'displayName': expected})
                request.reset_mock()

    def test_rejects_over_limit_before_relay_request(self):
        with patch.object(RelayClient, 'request') as request:
            for value in ('x' * 65, '名' * 22, '🙂' * 17):
                with self.assertRaisesRegex(RelayError, '64 UTF-8 bytes'):
                    self.client.set_display_name(value)
            with self.assertRaisesRegex(RelayError, 'valid UTF-8'):
                self.client.set_display_name('\ud800')
            request.assert_not_called()


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.client = RelayClient('http://localhost:8787')
        self.listed = {'name': 'shared', 'listed': True}
        self.private = {'name': 'reply-only', 'listed': False}

    def test_legacy_unknown_or_unreachable_health_never_publishes_reply_only(self):
        for advertised in (
            {'ok': True, 'version': '0.2.0'},
            {'platform': 'cloudflare', 'version': '0.3.0'},
            {'platform': 'cloudflare', 'version': '0.6.0', 'capabilities': {'replyOnly': False}},
            RelayError('temporary health failure'),
        ):
            with self.subTest(advertised=advertised), patch.object(self.client, 'request', side_effect=[advertised, {'count': 1}]) as req:
                self.assertEqual(self.client.put_sessions([self.private, self.listed]), {'count': 1})
                req.assert_called_with('PUT', '/v1/sessions', {'sessions': [self.listed]})

    def test_new_and_known_old_cloudflare_preserve_reply_only_for_exact_replies(self):
        for advertised in ({'capabilities': {'replyOnly': True}}, {'platform': 'cloudflare', 'version': '0.6.0'}):
            with self.subTest(advertised=advertised), patch.object(self.client, 'request', side_effect=[advertised, {'count': 2}]) as req:
                self.client.put_sessions([self.private, self.listed])
                req.assert_called_with('PUT', '/v1/sessions', {'sessions': [self.private, self.listed]})

    def test_web_admin_legacy_error_names_supported_cli_alternative(self):
        with patch.object(self.client, 'request', return_value={'ok': True, 'version': '0.2.0'}) as req:
            with self.assertRaisesRegex(RelayError, 'server CLI'):
                self.client.web_link()
            req.assert_called_once_with('GET', '/v1/health', timeout=15)
