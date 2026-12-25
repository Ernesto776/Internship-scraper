"""Unit and security tests for email_verifier.py."""

import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
import email_verifier


class TestEmailVerifier(unittest.TestCase):
    """Tests OTP codes, signed magic links, and anti-spam throttling."""

    # Resets in-memory rate-limit and nonce caches before each test.
    def setUp(self):
        """Clears module-level rate limiter and nonce tracking."""
        email_verifier.reset_verifier_state()

    # Verifies syntax validation and header-injection protection.
    def test_email_validation_and_injection_block(self):
        """Rejects invalid syntax and CR/LF or multi-recipient strings."""
        ok, clean, err = email_verifier.validate_email_address(
            "  User@Example.COM "
        )
        self.assertTrue(ok)
        self.assertEqual(clean, "user@example.com")
        self.assertEqual(err, "")

        bad_emails = [
            "",
            "not-an-email",
            "victim@example.com\r\nBcc:evil@example.com",
            "a@b.com,c@d.com",
            "user@example.com;other@example.com",
        ]
        for bad in bad_emails:
            valid, _, _ = email_verifier.validate_email_address(bad)
            self.assertFalse(valid, f"Expected rejection for {bad!r}")

    # Verifies 6-digit OTP generation, matching, and attempt lockout.
    def test_otp_verify_success_and_lockout(self):
        """Accepts valid 6-digit code and locks out after max failures."""
        challenge, code, _ = email_verifier.issue_verification_challenge(
            "user@example.com", now_ts=1000.0
        )
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())

        wrong = "000000" if code != "000000" else "111111"
        ok, updated, _ = email_verifier.verify_otp_code(
            challenge, wrong, now_ts=1010.0
        )
        self.assertFalse(ok)
        self.assertEqual(updated["attempts"], 1)

        ok_match, cleared, _ = email_verifier.verify_otp_code(
            updated, code, now_ts=1020.0
        )
        self.assertTrue(ok_match)
        self.assertIsNone(cleared)

        # Exhaust attempts on a fresh challenge.
        state = challenge
        for _ in range(5):
            ok_fail, state, _ = email_verifier.verify_otp_code(
                state, wrong, now_ts=1030.0
            )
            self.assertFalse(ok_fail)
        self.assertIsNone(state)

    # Verifies OTP expiration rejects late submissions.
    def test_otp_expiry(self):
        """Rejects an OTP code once its TTL has elapsed."""
        challenge, code, _ = email_verifier.issue_verification_challenge(
            "user@example.com", now_ts=1000.0
        )
        ok, next_state, msg = email_verifier.verify_otp_code(
            challenge, code, now_ts=2000.0
        )
        self.assertFalse(ok)
        self.assertIsNone(next_state)
        self.assertIn("expired", msg.lower())

    # Verifies HMAC magic links work once and resist tampering/replay.
    @patch.dict(
        os.environ, {"VERIFICATION_SECRET": "test-secret-key-123"}, clear=False
    )
    def test_magic_link_verify_tamper_and_replay(self):
        """Validates signed link once, then blocks replay or tampering."""
        _, _, url = email_verifier.issue_verification_challenge(
            "Alice@Example.com",
            base_url="https://demo.streamlit.app",
            now_ts=1000.0,
        )
        token = parse_qs(urlparse(url).query)["verify_token"][0]

        # Tamper with signature.
        tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
        ok_bad, _, _ = email_verifier.verify_magic_token(
            tampered, now_ts=1010.0
        )
        self.assertFalse(ok_bad)

        # First valid use succeeds.
        ok, addr, _ = email_verifier.verify_magic_token(token, now_ts=1010.0)
        self.assertTrue(ok)
        self.assertEqual(addr, "alice@example.com")

        # Replay of the same link is rejected.
        ok_replay, _, msg = email_verifier.verify_magic_token(
            token, now_ts=1020.0
        )
        self.assertFalse(ok_replay)
        self.assertIn("used", msg.lower())

    # Verifies per-recipient cooldown and sliding-window caps.
    def test_send_rate_limiting(self):
        """Enforces cooldown and window max sends per email address."""
        email = "user@example.com"
        for idx in range(3):
            ts = 1000.0 + idx * 70.0
            allowed, _, _ = email_verifier.check_send_limit(email, now_ts=ts)
            self.assertTrue(allowed)
            email_verifier.record_send_timestamp(email, now_ts=ts)

        # Too soon after previous send (cooldown).
        allowed_cd, wait_cd, _ = email_verifier.check_send_limit(
            email, now_ts=1150.0
        )
        self.assertFalse(allowed_cd)
        self.assertGreater(wait_cd, 0)

        # Past cooldown, but exceeds 3 sends per 15 min window.
        allowed_win, wait_win, msg = email_verifier.check_send_limit(
            email, now_ts=1250.0
        )
        self.assertFalse(allowed_win)
        self.assertGreater(wait_win, 0)
        self.assertIn("too many", msg.lower())


if __name__ == "__main__":
    unittest.main()
