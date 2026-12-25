"""Unit tests for SSRF protection and bounded fetching in url_guard.py."""

import socket
import unittest
from unittest.mock import MagicMock, patch
import url_guard


class TestUrlGuard(unittest.TestCase):
    """Tests URL validation, IP filtering, and safe redirect handling."""

    # Verifies publicly routable HTTPS URLs pass validation.
    @patch("url_guard.socket.getaddrinfo")
    def test_valid_public_url(self, mock_dns):
        """Accepts a standard HTTPS URL resolving to a public IPv4."""
        mock_dns.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))
        ]
        ok, err = url_guard.validate_public_url("https://example.com/jobs")
        self.assertTrue(ok)
        self.assertEqual(err, "")

    # Verifies non-HTTP schemes and embedded credentials are rejected.
    def test_invalid_schemes_and_credentials(self):
        """Rejects empty URLs, file/ftp schemes, and userinfo URLs."""
        cases = [
            "",
            "file:///etc/passwd",
            "ftp://example.com/list",
            "https://user:pass@example.com",
            "https://",
        ]
        for bad_url in cases:
            ok, _ = url_guard.validate_public_url(bad_url)
            self.assertFalse(ok, f"Expected rejection for {bad_url}")

    # Verifies private, loopback, and metadata IPs are blocked.
    @patch("url_guard.socket.getaddrinfo")
    def test_private_and_loopback_ips_blocked(self, mock_dns):
        """Blocks loopback, RFC1918 private, link-local, and IPv6 local."""
        blocked_ips = [
            "127.0.0.1",
            "10.0.0.5",
            "172.16.0.10",
            "192.168.1.1",
            "169.254.169.254",
            "::1",
        ]
        for ip in blocked_ips:
            family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            mock_dns.return_value = [
                (family, socket.SOCK_STREAM, 6, "", (ip, 0))
            ]
            ok, err = url_guard.validate_public_url("https://internal.test")
            self.assertFalse(ok, f"Expected block for IP {ip}")
            self.assertIn("blocked", err.lower())

    # Verifies DNS resolution failures return a clear error.
    @patch(
        "url_guard.socket.getaddrinfo",
        side_effect=socket.gaierror("DNS failed"),
    )
    def test_dns_failure_rejected(self, _mock_dns):
        """Rejects hosts that fail DNS lookup."""
        ok, err = url_guard.validate_public_url("https://nonexistent.invalid")
        self.assertFalse(ok)
        self.assertIn("resolve", err.lower())

    # Verifies redirects to internal hosts are stopped before requesting.
    @patch("url_guard.requests.get")
    @patch("url_guard.socket.getaddrinfo")
    def test_redirect_to_localhost_blocked(self, mock_dns, mock_get):
        """Blocks an HTTP redirect pointing from public host to loopback."""
        def dns_side_effect(host, _port):
            ip = "127.0.0.1" if host == "127.0.0.1" else "93.184.216.34"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

        mock_dns.side_effect = dns_side_effect
        redirect_resp = MagicMock()
        redirect_resp.is_redirect = True
        redirect_resp.is_permanent_redirect = False
        redirect_resp.headers = {"Location": "http://127.0.0.1/secret"}
        mock_get.return_value = redirect_resp

        html, err = url_guard.fetch_safe_html(
            "https://example.com/start", headers={}
        )
        self.assertEqual(html, "")
        self.assertIn("blocked", err.lower())
        self.assertEqual(mock_get.call_count, 1)

    # Verifies oversized responses are aborted before exhausting memory.
    @patch("url_guard.requests.get")
    @patch("url_guard.socket.getaddrinfo")
    def test_max_bytes_limit_enforced(self, mock_dns, mock_get):
        """Stops streaming when body size exceeds max_bytes."""
        mock_dns.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))
        ]
        big_resp = MagicMock()
        big_resp.is_redirect = False
        big_resp.is_permanent_redirect = False
        big_resp.encoding = "utf-8"
        big_resp.iter_content.return_value = [b"a" * 64, b"b" * 64]
        mock_get.return_value = big_resp

        html, err = url_guard.fetch_safe_html(
            "https://example.com/huge", headers={}, max_bytes=100
        )
        self.assertEqual(html, "")
        self.assertIn("limit", err.lower())


if __name__ == "__main__":
    unittest.main()

