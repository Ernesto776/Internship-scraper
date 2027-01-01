"""System tests verifying Dashboard.py end-to-end in verified demo mode."""

import os
import socket
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse
from streamlit.testing.v1 import AppTest
import email_verifier

DASHBOARD_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "Dashboard.py")
)

DEMO_HTML = """
<table>
    <tr>
        <td>Orbit Labs</td>
        <td>Security Intern ($50/hr)</td>
        <td>Remote</td>
        <td>today</td>
        <td><a href="https://orbit.example/apply">Apply</a></td>
    </tr>
    <tr>
        <td>Helios Data</td>
        <td>Backend Intern</td>
        <td>Austin, TX</td>
        <td>today</td>
        <td><a href="https://helios.example/apply">Apply</a></td>
    </tr>
</table>
"""


class TestDashboardSystem(unittest.TestCase):
    """End-to-end Streamlit AppTest checks for Dashboard.py in demo mode."""

    # Resets verifier caches before each system test.
    def setUp(self):
        """Clears rate limiter and nonce caches before running AppTest."""
        email_verifier.reset_verifier_state()

    # Verifies guest boot starts empty and filters after scraping.
    @patch.dict(
        os.environ, {"DEMO_MODE": "true", "DATABASE_URL": ""}, clear=False
    )
    @patch("url_guard.requests.get")
    @patch("url_guard.socket.getaddrinfo")
    def test_guest_boot_and_keyword_filter(self, mock_dns, mock_get):
        """Boots empty in guest mode, scrapes site, and filters postings."""
        mock_dns.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))
        ]
        ok_resp = MagicMock()
        ok_resp.is_redirect = False
        ok_resp.is_permanent_redirect = False
        ok_resp.encoding = "utf-8"
        ok_resp.iter_content.return_value = [DEMO_HTML.encode("utf-8")]
        mock_get.return_value = ok_resp

        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=15)
        at.run()

        self.assertEqual(len(at.exception), 0)
        self.assertGreater(len(at.info), 0)
        self.assertIn("verify", at.info[0].value.lower())
        self.assertEqual(int(at.metric[0].value), 0)

        at.sidebar.text_area[0].set_value("https://orbit.example/board")
        at.sidebar.button[1].click().run()
        self.assertEqual(int(at.metric[0].value), 2)
        rendered_df = at.dataframe[0].value
        self.assertIn("salary", rendered_df.columns)
        self.assertIn("status", rendered_df.columns)
        self.assertIn("notes", rendered_df.columns)
        self.assertEqual(list(rendered_df["salary"]), ["$50/hr", "Not Listed"])

        at.text_input[0].set_value("$50/hr").run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(int(at.metric[0].value), 1)

        # Mark Orbit Labs as Applied in session and verify Hide Applied works.
        at.text_input[0].set_value("").run()
        updated = list(at.session_state["demo_postings"])
        updated[0] = dict(updated[0], status="Applied", notes="Sent!")
        at.session_state["demo_postings"] = updated
        at.checkbox[0].check().run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(int(at.metric[0].value), 1)

    # Exercises 6-digit OTP verification and verified alert sending via UI.
    @patch.dict(
        os.environ,
        {
            "DEMO_MODE": "true",
            "DATABASE_URL": "",
            "ALERT_EMAIL": "sender@example.com",
            "ALERT_PASSWORD": "app-password",
            "APP_BASE_URL": "https://demo.streamlit.app",
        },
        clear=False,
    )
    @patch("Scraper.smtplib.SMTP")
    def test_otp_verification_unlocks_alerts(self, mock_smtp):
        """Sends OTP email, verifies code in UI, and emails results."""
        smtp_inst = MagicMock()
        mock_smtp.return_value.__enter__.return_value = smtp_inst

        captured_codes = []
        orig_send = email_verifier.issue_verification_challenge

        def spy_issue(email, base_url="", now_ts=None):
            challenge, code, url = orig_send(
                email, base_url=base_url, now_ts=now_ts
            )
            captured_codes.append(code)
            return challenge, code, url

        with patch(
            "demo_service.issue_verification_challenge", side_effect=spy_issue
        ):
            at = AppTest.from_file(DASHBOARD_PATH, default_timeout=15)
            at.run()
            at.session_state["demo_postings"] = [{
                "company": "Orbit Labs",
                "title": "Security Intern",
                "location": "Remote",
                "date_added": "Dec-25-2026",
                "link": "https://orbit.example/apply",
                "source_url": "https://orbit.example/board",
                "scraped_at": "2026-12-25 12:00:00",
            }]
            at.sidebar.text_input[0].set_value("visitor@example.com")
            at.sidebar.button[0].click().run()

        self.assertEqual(len(at.exception), 0)
        self.assertEqual(len(captured_codes), 1)
        otp_inputs = [
            inp for inp in at.sidebar.text_input if "6-digit" in inp.label.lower()
        ]
        self.assertEqual(len(otp_inputs), 1)

        otp_inputs[0].set_value(captured_codes[0])
        verify_btns = [
            btn for btn in at.sidebar.button if btn.label == "Verify Code"
        ]
        verify_btns[0].click().run()

        self.assertEqual(len(at.exception), 0)
        self.assertEqual(
            at.session_state["verified_email"], "visitor@example.com"
        )
        self.assertGreater(len(at.success), 0)

        # Trigger sending current results to verified address.
        at.sidebar.button[0].click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(smtp_inst.sendmail.call_count, 2)

    # Exercises ?verify_token=... magic link auto-verification on load.
    @patch.dict(
        os.environ,
        {
            "DEMO_MODE": "true",
            "DATABASE_URL": "",
            "VERIFICATION_SECRET": "system-test-secret-xyz",
        },
        clear=False,
    )
    def test_magic_link_query_param_verifies_session(self):
        """Auto-verifies session when valid ?verify_token is supplied."""
        _, _, url = email_verifier.issue_verification_challenge(
            "linkuser@example.com", base_url="https://demo.streamlit.app"
        )
        token = parse_qs(urlparse(url).query)["verify_token"][0]

        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=15)
        at.query_params["verify_token"] = token
        at.run()

        self.assertEqual(len(at.exception), 0)
        self.assertEqual(
            at.session_state["verified_email"], "linkuser@example.com"
        )
        self.assertNotIn("verify_token", at.query_params)
        self.assertGreater(len(at.success), 0)

    # Verifies live scraping updates table and private URLs show warnings.
    @patch.dict(
        os.environ, {"DEMO_MODE": "true", "DATABASE_URL": ""}, clear=False
    )
    @patch("url_guard.requests.get")
    @patch("url_guard.socket.getaddrinfo")
    def test_live_scrape_and_private_url_block(self, mock_dns, mock_get):
        """Scrapes valid public URL and warns when private URL is entered."""
        def dns_side_effect(host, _port):
            ip = "127.0.0.1" if host == "127.0.0.1" else "93.184.216.34"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]

        mock_dns.side_effect = dns_side_effect
        ok_resp = MagicMock()
        ok_resp.is_redirect = False
        ok_resp.is_permanent_redirect = False
        ok_resp.encoding = "utf-8"
        ok_resp.iter_content.return_value = [DEMO_HTML.encode("utf-8")]
        mock_get.return_value = ok_resp

        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=15)
        at.run()
        before_count = int(at.metric[0].value)

        at.sidebar.text_area[0].set_value("https://orbit.example/board")
        at.sidebar.button[1].click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(int(at.metric[0].value), before_count + 2)

        # Reset cooldown so private URL check runs cleanly.
        at.session_state["last_scrape_ts"] = 0.0
        at.sidebar.text_area[0].set_value("http://127.0.0.1:8000")
        at.sidebar.button[1].click().run()
        self.assertTrue(
            any("blocked" in w.value.lower() for w in at.sidebar.warning)
        )

    # Exercises Greenhouse ATS scraping and keyword/description filtering.
    @patch.dict(
        os.environ, {"DEMO_MODE": "true", "DATABASE_URL": ""}, clear=False
    )
    @patch("url_guard.requests.get")
    @patch("url_guard.socket.getaddrinfo")
    def test_greenhouse_board_and_keyword_filters(self, mock_dns, mock_get):
        """Scrapes Greenhouse API via UI and filters by included keywords."""
        mock_dns.return_value = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))
        ]
        gh_json = (
            '{"jobs": ['
            '{"title": "Software Engineer Intern", "company_name": "Clear", '
            '"location": {"name": "NYC"}, "first_published": "2027-01-01", '
            '"absolute_url": "https://job-boards.greenhouse.io/clear/jobs/1", '
            '"content": "<p>Requirements: Computer Science.</p>"},'
            '{"title": "Marketing Manager", "company_name": "Clear", '
            '"location": {"name": "NYC"}, "first_published": "2027-01-01", '
            '"absolute_url": "https://job-boards.greenhouse.io/clear/jobs/2", '
            '"content": "<p>Manage brand campaigns.</p>"}'
            "]}"
        )
        ok_resp = MagicMock()
        ok_resp.is_redirect = False
        ok_resp.is_permanent_redirect = False
        ok_resp.encoding = "utf-8"
        ok_resp.iter_content.return_value = [gh_json.encode("utf-8")]
        mock_get.return_value = ok_resp

        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=15)
        at.run()
        at.sidebar.text_area[0].set_value(
            "https://job-boards.greenhouse.io/clear"
        )
        at.sidebar.button[1].click().run()

        self.assertEqual(len(at.exception), 0)
        self.assertEqual(int(at.metric[0].value), 2)

        # Filter by Included Keywords matching description ("Computer Science").
        at.text_input[1].set_value("Computer Science").run()
        self.assertEqual(len(at.exception), 0)
        self.assertEqual(int(at.metric[0].value), 1)
        self.assertEqual(
            list(at.dataframe[0].value["title"]), ["Software Engineer Intern"]
        )

    # Exercises BYO-key JSearch aggregator search from the sidebar expander.
    @patch.dict(
        os.environ, {"DEMO_MODE": "true", "DATABASE_URL": ""}, clear=False
    )
    @patch("job_api_clients.requests.get")
    def test_byo_key_jsearch_sidebar_search(self, mock_get):
        """Submits BYO RapidAPI key + query in sidebar and renders jobs."""
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "data": [{
                "job_title": "Software Engineer Intern",
                "employer_name": "LinkedIn Partner Co",
                "job_publisher": "LinkedIn",
                "job_location": "Remote",
                "job_salary_string": "$52/hr",
                "job_description": "Requirements: Computer Science.",
                "job_posted_at_datetime_utc": "2027-01-01T00:00:00Z",
                "job_apply_link": "https://www.linkedin.com/jobs/view/777",
            }]
        }
        mock_get.return_value = resp

        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=15)
        at.run()

        # Sidebar inputs: [0]=verify email, [1]=rapidapi key, [2]=query, [3]=loc
        at.sidebar.text_input[1].set_value("visitor-rapid-key")
        at.sidebar.text_input[2].set_value("software engineer intern")
        api_buttons = [
            btn for btn in at.sidebar.button if btn.label == "Search Job API"
        ]
        self.assertEqual(len(api_buttons), 1)
        api_buttons[0].click().run()

        self.assertEqual(len(at.exception), 0)
        self.assertEqual(int(at.metric[0].value), 1)
        self.assertEqual(
            list(at.dataframe[0].value["company"]), ["LinkedIn Partner Co"]
        )

    # Verifies the blue '?' button toggles JSearch and Adzuna setup guides.
    @patch.dict(
        os.environ, {"DEMO_MODE": "true", "DATABASE_URL": ""}, clear=False
    )
    def test_byo_api_help_button_toggles_provider_guide(self):
        """Toggles '?' guide card and switches content with provider."""
        at = AppTest.from_file(DASHBOARD_PATH, default_timeout=15)
        at.run()

        help_buttons = [
            btn for btn in at.sidebar.button if btn.label == "?"
        ]
        self.assertEqual(len(help_buttons), 1)
        self.assertFalse(
            any(
                '<div class="byo-api-guide-card"' in md.value
                for md in at.sidebar.markdown
            )
        )

        # Open help card for default JSearch provider.
        help_buttons[0].click().run()
        self.assertEqual(len(at.exception), 0)
        jsearch_cards = [
            md.value
            for md in at.sidebar.markdown
            if '<div class="byo-api-guide-card"' in md.value
        ]
        self.assertEqual(len(jsearch_cards), 1)
        self.assertIn("How to Get a JSearch (RapidAPI) Key", jsearch_cards[0])
        self.assertIn("rapidapi.com", jsearch_cards[0])

        # Switch to Adzuna and confirm guide card updates immediately.
        provider_boxes = [
            sb
            for sb in at.sidebar.selectbox
            if sb.label == "Aggregator provider:"
        ]
        self.assertEqual(len(provider_boxes), 1)
        provider_boxes[0].select("Adzuna API (Free Tier)").run()
        self.assertEqual(len(at.exception), 0)
        adzuna_cards = [
            md.value
            for md in at.sidebar.markdown
            if '<div class="byo-api-guide-card"' in md.value
        ]
        self.assertEqual(len(adzuna_cards), 1)
        self.assertIn("How to Get an Adzuna API Key", adzuna_cards[0])
        self.assertIn("developer.adzuna.com", adzuna_cards[0])

        # Click '?' again to collapse the guide card.
        help_buttons = [
            btn for btn in at.sidebar.button if btn.label == "?"
        ]
        help_buttons[0].click().run()
        self.assertEqual(len(at.exception), 0)
        self.assertFalse(
            any(
                '<div class="byo-api-guide-card"' in md.value
                for md in at.sidebar.markdown
            )
        )


if __name__ == "__main__":
    unittest.main()
