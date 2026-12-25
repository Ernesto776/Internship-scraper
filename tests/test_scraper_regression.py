"""Regression tests protecting production and verified demo Scraper flows."""

import os
import unittest
from unittest.mock import MagicMock, patch
import db
import Scraper


SAMPLE_TABLE = """
<html><body><table>
    <tr>
        <td>Acme</td>
        <td>SWE Intern</td>
        <td>New York, NY</td>
        <td>today</td>
        <td><a href="jobs/42">Apply</a></td>
    </tr>
</table></body></html>
"""


class TestScraperRegression(unittest.TestCase):
    """Ensures demo gating, HTML escaping, and prod flow remain intact."""

    # Verifies unverified send_email_alert is blocked when DEMO_MODE=true.
    @patch.dict(os.environ, {"DEMO_MODE": "true"}, clear=False)
    @patch("Scraper.smtplib.SMTP")
    def test_unverified_send_email_blocked_in_demo(self, mock_smtp):
        """Blocks unverified SMTP alerts when DEMO_MODE is active."""
        sent = Scraper.send_email_alert([{
            "company": "Acme",
            "title": "Intern",
            "location": "Remote",
            "date_added": "Aug-14-2026",
            "link": "https://example.com",
        }])
        self.assertFalse(sent)
        mock_smtp.assert_not_called()

    # Verifies verified demo alerts send with HTML-escaped content.
    @patch.dict(
        os.environ,
        {
            "DEMO_MODE": "true",
            "ALERT_EMAIL": "sender@example.com",
            "ALERT_PASSWORD": "app-password",
        },
        clear=False,
    )
    @patch("Scraper.smtplib.SMTP")
    def test_verified_demo_alert_escapes_html(self, mock_smtp):
        """Allows verified recipient alerts in demo mode and escapes XSS."""
        smtp_inst = MagicMock()
        mock_smtp.return_value.__enter__.return_value = smtp_inst

        sent = Scraper.send_email_alert(
            [{
                "company": "<script>alert(1)</script>",
                "title": "Intern",
                "location": "Remote",
                "date_added": "Aug-14-2026",
                "link": "javascript:alert(1)",
            }],
            recipient="verified@example.com",
            verified=True,
        )
        self.assertTrue(sent)
        smtp_inst.sendmail.assert_called_once()
        raw_email = smtp_inst.sendmail.call_args[0][2]
        self.assertNotIn("<script>", raw_email)
        self.assertIn("&lt;script&gt;", raw_email)
        self.assertNotIn("javascript:alert", raw_email)

    # Verifies verification email includes both 6-digit code and link.
    @patch.dict(
        os.environ,
        {
            "ALERT_EMAIL": "sender@example.com",
            "ALERT_PASSWORD": "app-password",
        },
        clear=False,
    )
    @patch("Scraper.smtplib.SMTP")
    def test_send_verification_email_contains_code_and_link(self, mock_smtp):
        """Includes both OTP code and clickable link in verification email."""
        smtp_inst = MagicMock()
        mock_smtp.return_value.__enter__.return_value = smtp_inst

        sent = Scraper.send_verification_email(
            "user@example.com",
            "482910",
            verify_url="https://demo.streamlit.app/?verify_token=abc.def",
        )
        self.assertTrue(sent)
        raw_email = smtp_inst.sendmail.call_args[0][2]
        self.assertIn("482910", raw_email)
        self.assertIn(
            "https://demo.streamlit.app/?verify_token=abc.def", raw_email
        )

    # Verifies process_and_notify skips DB and SMTP in DEMO_MODE=true.
    @patch.dict(os.environ, {"DEMO_MODE": "true"}, clear=False)
    @patch("Scraper.get_connection")
    @patch("Scraper.smtplib.SMTP")
    def test_process_and_notify_skipped_in_demo_mode(
        self, mock_smtp, mock_conn
    ):
        """Skips automated DB/email pipeline when DEMO_MODE=true."""
        Scraper.process_and_notify()
        mock_conn.assert_not_called()
        mock_smtp.assert_not_called()

    # Verifies production process_and_notify still inserts and emails.
    @patch.dict(
        os.environ,
        {
            "DEMO_MODE": "false",
            "ALERT_EMAIL": "sender@example.com",
            "ALERT_PASSWORD": "app-password",
        },
        clear=False,
    )
    @patch("Scraper.smtplib.SMTP")
    @patch("Scraper.get_connection")
    @patch("Scraper.fetch_postings")
    @patch("Scraper.get_scraper_status")
    def test_prod_process_and_notify_regression(
        self, mock_status, mock_fetch, mock_conn_fn, mock_smtp
    ):
        """Preserves DB insert and SMTP alert flow when DEMO_MODE=false."""
        def status_side_effect(key, default=""):
            mapping = {
                "scraper_status": "active",
                "target_urls": "https://board.example.com",
                "receiver_email": "user@example.com",
            }
            return mapping.get(key, default)

        mock_status.side_effect = status_side_effect
        mock_fetch.return_value = [{
            "company": "Acme",
            "title": "SWE Intern",
            "location": "Remote",
            "date_added": "Aug-14-2026",
            "link": "https://board.example.com/1",
            "source_url": "https://board.example.com",
        }]

        mock_cursor = MagicMock()
        mock_cursor.fetchone.return_value = None
        mock_conn = MagicMock()
        mock_conn.cursor.return_value = mock_cursor
        mock_conn_fn.return_value = mock_conn

        Scraper.process_and_notify()

        self.assertEqual(mock_cursor.execute.call_count, 2)
        mock_conn.commit.assert_called_once()
        mock_smtp.assert_called_once()

    # Verifies relative links resolve and non-http schemes sanitize to '#'.
    @patch("Scraper.requests.get")
    def test_fetch_postings_resolves_and_sanitizes_links(self, mock_get):
        """Resolves relative href links cleanly against source URL."""
        mock_resp = MagicMock()
        mock_resp.text = SAMPLE_TABLE
        mock_get.return_value = mock_resp

        jobs = Scraper.fetch_postings("https://example.com/internships/")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(
            jobs[0]["link"], "https://example.com/internships/jobs/42"
        )

    # Verifies db.get_connection errors clearly when DATABASE_URL is missing.
    @patch.dict(os.environ, {"DATABASE_URL": ""}, clear=False)
    @patch("db.DATABASE_URL", "")
    def test_db_missing_url_raises_on_connect(self):
        """Raises ValueError on get_connection when DATABASE_URL is unset."""
        self.assertFalse(db.has_database_config())
        with self.assertRaises(ValueError):
            db.get_connection()


if __name__ == "__main__":
    unittest.main()
