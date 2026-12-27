"""Unit tests for allowlisted Streamlit secrets sync in config.py."""

import os
import unittest
from unittest.mock import patch
import config


class _BrokenSecrets:
    """Simulates Streamlit's missing secrets.toml lookup exception."""

    def __contains__(self, _key):
        raise FileNotFoundError("No secrets.toml")


class TestConfigSecrets(unittest.TestCase):
    """Tests safe allowlist-only syncing from Streamlit secrets."""

    # Verifies allowlisted keys sync while non-allowlisted keys are ignored.
    @patch.dict(
        os.environ,
        {
            "DEMO_MODE": "",
            "ALERT_EMAIL": "",
            "ALERT_PASSWORD": "",
            "PATH": "/safe/path",
        },
        clear=False,
    )
    def test_sync_allowlisted_secrets_only(self):
        """Copies allowlisted scalar keys and blocks arbitrary overrides."""
        fake_secrets = {
            "DEMO_MODE": True,
            "ALERT_EMAIL": "  bot@example.com ",
            "ALERT_PASSWORD": "abcd efgh ijkl mnop",
            "PATH": "/malicious/path",
            "UNLISTED_SECRET": "should-not-sync",
        }
        config.sync_streamlit_secrets(fake_secrets)

        self.assertEqual(os.environ.get("DEMO_MODE"), "true")
        self.assertEqual(os.environ.get("ALERT_EMAIL"), "bot@example.com")
        self.assertEqual(
            os.environ.get("ALERT_PASSWORD"), "abcd efgh ijkl mnop"
        )
        self.assertEqual(os.environ.get("PATH"), "/safe/path")
        self.assertNotIn("UNLISTED_SECRET", os.environ)

    # Verifies existing non-empty os.environ values are never overwritten.
    @patch.dict(
        os.environ, {"ALERT_EMAIL": "env@example.com"}, clear=False
    )
    def test_sync_does_not_clobber_existing_env(self):
        """Preserves existing non-empty environment variables."""
        config.sync_streamlit_secrets({"ALERT_EMAIL": "secret@example.com"})
        self.assertEqual(os.environ["ALERT_EMAIL"], "env@example.com")

    # Verifies missing or raising secrets mappings fail closed safely.
    def test_sync_handles_missing_secrets_mapping(self):
        """Ignores missing secrets files without raising exceptions."""
        config.sync_streamlit_secrets(None)
        config.sync_streamlit_secrets(_BrokenSecrets())


if __name__ == "__main__":
    unittest.main()
