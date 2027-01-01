"""Unit and integration tests for demo_service.py."""

import os
import socket
import unittest
from unittest.mock import MagicMock, patch
import demo_service
import email_verifier


SAMPLE_HTML = """
<table>
    <tr>
        <td>CloudNine</td>
        <td>Platform Intern</td>
        <td>Boston, MA</td>
        <td>1d ago</td>
        <td><a href="/apply/123">Apply</a></td>
    </tr>
</table>
"""


class TestDemoService(unittest.TestCase):
    """Tests ephemeral demo scraping, verification orchestration, filtering."""

    # Clears verifier state before each test.
    def setUp(self):
        """Resets rate-limiting state between test runs."""
        email_verifier.reset_verifier_state()

    # Verifies URL parsing splits commas/newlines and removes duplicates.
    def test_parse_url_lines(self):
        """Normalizes and deduplicates multi-line and comma-split URLs."""
        raw = (
            "https://a.com\nhttps://b.com, https://a.com\n\n"
            "  https://c.com  "
        )
        parsed = demo_service.parse_url_lines(raw)
        self.assertEqual(
            parsed, ["https://a.com", "https://b.com", "https://c.com"]
        )

    # Verifies cooldown enforcement blocks rapid consecutive actions.
    def test_cooldown_check(self):
        """Enforces rate-limiting window between user-triggered actions."""
        ok_first, rem_first = demo_service.check_cooldown(0.0, 100.0)
        self.assertTrue(ok_first)
        self.assertEqual(rem_first, 0)

        ok_wait, rem_wait = demo_service.check_cooldown(
            100.0, now_ts=102.0, cooldown=5
        )
        self.assertFalse(ok_wait)
        self.assertEqual(rem_wait, 3)

    # Verifies initial demo data starts empty without DB config.
    @patch.dict(os.environ, {"DATABASE_URL": ""}, clear=False)
    @patch("db.DATABASE_URL", "")
    def test_initial_demo_postings_without_db(self):
        """Starts empty when no database is configured."""
        rows = demo_service.get_initial_demo_postings()
        self.assertEqual(rows, [])

    # Verifies keyword and source-site filtering on the postings DataFrame.
    def test_filter_postings_df(self):
        """Filters postings by keyword and source site accurately."""
        rows = [
            {
                "company": "Alpha",
                "title": "SWE Intern",
                "salary": "$55/hr",
                "location": "Remote",
                "status": "Applied",
                "notes": "Submitted Tuesday",
                "date_added": "Aug-10-2026",
                "link": "https://a.example/1",
                "source_url": "https://site-a.com",
                "scraped_at": "2026-08-10 10:00:00",
            },
            {
                "company": "Beta",
                "title": "Data Intern",
                "salary": "",
                "location": "Austin, TX",
                "status": "New",
                "notes": "",
                "date_added": "Aug-10-2026",
                "link": "https://b.example/2",
                "source_url": "https://site-b.com",
                "scraped_at": "2026-08-10 11:00:00",
            },
        ]
        df = demo_service.postings_to_dataframe(rows)
        self.assertIn("salary", df.columns)
        self.assertIn("status", df.columns)
        self.assertEqual(
            demo_service.get_source_options(df),
            ["All Sites", "https://site-a.com", "https://site-b.com"],
        )

        by_query = demo_service.filter_postings_df(df, query="austin")
        self.assertEqual(len(by_query), 1)
        self.assertEqual(by_query.iloc[0]["company"], "Beta")

        by_salary = demo_service.filter_postings_df(df, query="$55/hr")
        self.assertEqual(len(by_salary), 1)
        self.assertEqual(by_salary.iloc[0]["company"], "Alpha")

        by_status = demo_service.filter_postings_df(
            df, status_filter="Applied"
        )
        self.assertEqual(len(by_status), 1)
        self.assertEqual(by_status.iloc[0]["company"], "Alpha")

        hidden = demo_service.filter_postings_df(df, hide_applied=True)
        self.assertEqual(len(hidden), 1)
        self.assertEqual(hidden.iloc[0]["company"], "Beta")

        by_site = demo_service.filter_postings_df(
            df, source_filter="https://site-a.com"
        )
        self.assertEqual(len(by_site), 1)
        self.assertEqual(by_site.iloc[0]["company"], "Alpha")

    # Integration test: demo scrape parses HTML without DB or SMTP calls.
    @patch("smtplib.SMTP")
    @patch("db.get_connection")
    @patch("url_guard.requests.get")
    @patch("url_guard.socket.getaddrinfo")
    def test_scrape_demo_urls_ephemeral_integration(
        self, mock_dns, mock_get, mock_db, mock_smtp
    ):
        """Scrapes valid URL in memory and skips DB and SMTP completely."""
        def dns_side_effect(host, _port):
            ip = "127.0.0.1" if host == "localhost" else "93.184.216.34"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

        mock_dns.side_effect = dns_side_effect
        ok_resp = MagicMock()
        ok_resp.is_redirect = False
        ok_resp.is_permanent_redirect = False
        ok_resp.encoding = "utf-8"
        ok_resp.iter_content.return_value = [SAMPLE_HTML.encode("utf-8")]
        mock_get.return_value = ok_resp

        existing = demo_service.get_initial_demo_postings()
        updated, added, new_rows, notices = demo_service.scrape_demo_urls(
            "https://jobs.example.com/list\nhttp://localhost:8080",
            existing,
        )

        self.assertEqual(added, 1)
        self.assertEqual(len(new_rows), 1)
        self.assertEqual(len(updated), len(existing) + 1)
        self.assertEqual(updated[0]["company"], "CloudNine")
        self.assertEqual(
            updated[0]["link"], "https://jobs.example.com/apply/123"
        )
        self.assertEqual(len(notices), 1)
        self.assertIn("blocked", notices[0].lower())
        mock_db.assert_not_called()
        mock_smtp.assert_not_called()

    # Integration test: request_email_verification sends and records limit.
    def test_request_email_verification_flow(self):
        """Issues OTP + link, calls sender, and enforces cooldown."""
        sent_calls = []

        def fake_send(recipient, code, verify_url=""):
            sent_calls.append((recipient, code, verify_url))
            return True

        ok, challenge, _ = demo_service.request_email_verification(
            "User@Example.com",
            send_fn=fake_send,
            base_url="https://demo.streamlit.app",
        )
        self.assertTrue(ok)
        self.assertEqual(challenge["email"], "user@example.com")
        self.assertEqual(len(sent_calls), 1)
        self.assertIn("?verify_token=", sent_calls[0][2])

        # Immediate second request hits per-email cooldown.
        ok_second, _, msg_second = demo_service.request_email_verification(
            "user@example.com",
            send_fn=fake_send,
            base_url="https://demo.streamlit.app",
        )
        self.assertFalse(ok_second)
        self.assertIn("wait", msg_second.lower())

    # Verifies safe user messages are mapped for SMTP error reason codes.
    def test_request_email_verification_error_mapping(self):
        """Maps auth_failed and missing_config into safe UI messages."""
        ok_auth, _, msg_auth = demo_service.request_email_verification(
            "a@example.com",
            send_fn=lambda *_args, **_kw: (False, "auth_failed"),
        )
        self.assertFalse(ok_auth)
        self.assertIn("app password", msg_auth.lower())

        ok_cfg, _, msg_cfg = demo_service.request_email_verification(
            "b@example.com",
            send_fn=lambda *_args, **_kw: (False, "missing_config"),
        )
        self.assertFalse(ok_cfg)
        self.assertIn("not configured", msg_cfg.lower())

    # Verifies included/excluded keyword and description filtering.
    def test_keyword_description_and_internship_filters(self):
        """Filters roles by included keywords, excluded titles, and intern."""
        df = demo_service.postings_to_dataframe([
            {
                "company": "Acme",
                "title": "Software Engineer Intern",
                "location": "Remote",
                "description": "Requirements: Computer Science or equivalent.",
            },
            {
                "company": "Acme",
                "title": "Data Analyst",
                "location": "NYC",
                "description": "SQL dashboards for marketing.",
            },
            {
                "company": "Acme",
                "title": "HR Coordinator",
                "location": "NYC",
                "description": "Recruiting operations.",
            },
            {
                "company": "Acme",
                "title": "Senior Software Engineer",
                "location": "NYC",
                "description": "Computer Science background preferred.",
            },
        ])

        swe_only = demo_service.filter_postings_df(
            df, included_keywords="Software engineer"
        )
        self.assertEqual(
            list(swe_only["title"]),
            ["Software Engineer Intern", "Senior Software Engineer"],
        )

        cs_desc = demo_service.filter_postings_df(
            df, included_keywords="computer science"
        )
        self.assertEqual(len(cs_desc), 2)

        all_match = demo_service.filter_postings_df(
            df,
            included_keywords="software engineer, intern",
            match_all_keywords=True,
        )
        self.assertEqual(list(all_match["title"]), ["Software Engineer Intern"])

        no_hr_data = demo_service.filter_postings_df(
            df, excluded_keywords="hr, analyst"
        )
        self.assertEqual(len(no_hr_data), 2)

        interns = demo_service.filter_postings_df(df, internships_only=True)
        self.assertEqual(list(interns["title"]), ["Software Engineer Intern"])

    # Verifies gated platforms return notices without scraping attempts.
    @patch("url_guard.socket.getaddrinfo")
    def test_scrape_demo_urls_gated_platform_notice(self, mock_dns):
        """Skips fetch and returns notice for LinkedIn and Handshake URLs."""
        mock_dns.return_value = [
            (2, 1, 6, "", ("93.184.216.34", 0))
        ]
        fake_fetch = MagicMock()
        _, added, _, notices = demo_service.scrape_demo_urls(
            "https://www.linkedin.com/jobs\nhttps://app.joinhandshake.com",
            [],
            fetch_fn=fake_fetch,
        )
        self.assertEqual(added, 0)
        self.assertEqual(len(notices), 2)
        self.assertIn("byo api key", notices[0].lower())
        self.assertIn("sso", notices[1].lower())
        fake_fetch.assert_not_called()

    # Integration test: search_aggregator_jobs merges unique BYO-key rows.
    def test_search_aggregator_jobs_integration(self):
        """Merges API search postings into session state without duplicates."""
        fake_search = MagicMock(return_value=([{
            "company": "Acme",
            "title": "Software Engineer Intern",
            "location": "Remote",
            "salary": "$50/hr",
            "description": "Computer Science degree required.",
            "date_added": "Jan-01-2027",
            "link": "https://linkedin.com/jobs/view/1",
            "source_url": "JSearch (LinkedIn)",
        }], ""))

        merged, added, new_rows, err = demo_service.search_aggregator_jobs(
            "JSearch",
            "software engineer intern",
            "Remote",
            {"rapidapi_key": "abc"},
            [],
            search_fn=fake_search,
        )
        self.assertEqual(err, "")
        self.assertEqual(added, 1)
        self.assertEqual(len(new_rows), 1)
        self.assertEqual(merged[0]["status"], "New")

        _, added_again, _, _ = demo_service.search_aggregator_jobs(
            "JSearch",
            "software engineer intern",
            "Remote",
            {"rapidapi_key": "abc"},
            merged,
            search_fn=fake_search,
        )
        self.assertEqual(added_again, 0)


if __name__ == "__main__":
    unittest.main()
