"""Unit tests for Greenhouse, Lever, and Ashby ATS board adapters."""

import json
import unittest
import ats_adapters


class TestAtsAdapters(unittest.TestCase):
    """Tests ATS URL detection, embedded discovery, and JSON parsing."""

    # Verifies direct Greenhouse, Lever, and Ashby URL patterns match.
    def test_detect_direct_ats_boards(self):
        """Detects Greenhouse, Lever, and Ashby board URLs and EU hosts."""
        gh = ats_adapters.detect_ats_board(
            "https://job-boards.greenhouse.io/clear/jobs/123"
        )
        self.assertEqual(gh["ats_type"], "greenhouse")
        self.assertEqual(
            gh["api_url"],
            "https://boards-api.greenhouse.io/v1/boards/clear/jobs"
            "?content=true",
        )

        gh_embed = ats_adapters.detect_ats_board(
            "https://boards.eu.greenhouse.io/embed/job_board?for=acme-eu"
        )
        self.assertEqual(gh_embed["ats_type"], "greenhouse")
        self.assertIn("boards-api.eu.greenhouse.io", gh_embed["api_url"])
        self.assertIn("/acme-eu/jobs", gh_embed["api_url"])

        lever = ats_adapters.detect_ats_board(
            "https://jobs.lever.co/palantir/abc-123"
        )
        self.assertEqual(lever["ats_type"], "lever")
        self.assertEqual(
            lever["api_url"],
            "https://api.lever.co/v0/postings/palantir?mode=json",
        )

        ashby = ats_adapters.detect_ats_board("https://jobs.ashbyhq.com/ashby")
        self.assertEqual(ashby["ats_type"], "ashby")
        self.assertIn("/job-board/ashby", ashby["api_url"])

    # Verifies embedded ATS iframes/links inside custom career HTML match.
    def test_detect_embedded_ats_from_custom_html(self):
        """Finds embedded Lever or Greenhouse board in company careers HTML."""
        html_doc = (
            '<html><body><iframe src="'
            'https://boards.greenhouse.io/embed/job_board?for=stripe'
            '"></iframe></body></html>'
        )
        found = ats_adapters.detect_ats_board(
            "https://custom-company.example/careers", html_text=html_doc
        )
        self.assertIsNotNone(found)
        self.assertEqual(found["ats_type"], "greenhouse")
        self.assertEqual(found["company"], "Stripe")

    # Verifies Greenhouse JSON parsing extracts descriptions and salaries.
    def test_parse_greenhouse_json(self):
        """Normalizes Greenhouse jobs with unescaped description and pay."""
        payload = {
            "jobs": [{
                "title": "Software Engineer Intern",
                "company_name": "CLEAR",
                "location": {"name": "New York, NY"},
                "first_published": "2027-01-01T12:00:00-05:00",
                "absolute_url": "https://job-boards.greenhouse.io/clear/jobs/1",
                "content": (
                    "&lt;p&gt;Requirements: Computer Science degree. "
                    "Pay: $55/hr.&lt;/p&gt;"
                ),
            }]
        }
        jobs = ats_adapters.parse_ats_response(
            "greenhouse",
            json.dumps(payload),
            "https://job-boards.greenhouse.io/clear",
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "CLEAR")
        self.assertEqual(jobs[0]["salary"], "$55/hr")
        self.assertIn("Computer Science", jobs[0]["description"])
        self.assertEqual(jobs[0]["date_added"], "Jan-01-2027")

    # Verifies Lever JSON parsing extracts lists, salaryRange, and epoch ms.
    def test_parse_lever_json(self):
        """Normalizes Lever postings with lists description and salaryRange."""
        payload = [{
            "text": "Backend Intern",
            "categories": {"location": "Seattle, WA"},
            "createdAt": 1798761600000,
            "hostedUrl": "https://jobs.lever.co/acme/1",
            "descriptionPlain": "Build distributed APIs.",
            "lists": [{"text": "Requirements", "content": "<li>Python</li>"}],
            "salaryRange": {
                "min": 45,
                "max": 60,
                "currency": "USD",
                "interval": "hr",
            },
        }]
        jobs = ats_adapters.parse_ats_response(
            "lever",
            json.dumps(payload),
            "https://jobs.lever.co/acme",
            company_fallback="Acme",
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "Acme")
        self.assertEqual(jobs[0]["salary"], "$45 - $60/hr")
        self.assertIn("Python", jobs[0]["description"])

    # Verifies Ashby JSON parsing extracts compensation, remote, unlisted.
    def test_parse_ashby_json(self):
        """Normalizes Ashby postings, filtering unlisted and keeping comp."""
        payload = {
            "jobs": [
                {
                    "title": "Hidden Role",
                    "isListed": False,
                },
                {
                    "title": "ML Engineer",
                    "location": "San Francisco",
                    "isRemote": True,
                    "isListed": True,
                    "publishedAt": "2027-01-01T00:00:00.000Z",
                    "jobUrl": "https://jobs.ashbyhq.com/ashby/1",
                    "descriptionPlain": "Requirements: Machine Learning.",
                    "compensation": {
                        "scrapeableCompensationSalarySummary": "$150K - $200K"
                    },
                },
            ]
        }
        jobs = ats_adapters.parse_ats_response(
            "ashby",
            json.dumps(payload),
            "https://jobs.ashbyhq.com/ashby",
            company_fallback="Ashby",
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["location"], "San Francisco (Remote)")
        self.assertEqual(jobs[0]["salary"], "$150K - $200K")
        self.assertIn("Machine Learning", jobs[0]["description"])

    # Verifies Handshake, LinkedIn, Indeed, and Glassdoor return notices.
    def test_detect_gated_job_platform(self):
        """Returns guidance for gated boards and empty for open sites."""
        hs = ats_adapters.detect_gated_job_platform(
            "https://cmu.joinhandshake.com/stu/postings"
        )
        self.assertIn("sso", hs.lower())

        for url in (
            "https://www.linkedin.com/jobs/search/",
            "https://www.indeed.com/jobs?q=intern",
            "https://www.glassdoor.com/Job/index.htm",
        ):
            msg = ats_adapters.detect_gated_job_platform(url)
            self.assertIn("byo api key", msg.lower())

        self.assertEqual(
            ats_adapters.detect_gated_job_platform(
                "https://boards.greenhouse.io/clear"
            ),
            "",
        )


if __name__ == "__main__":
    unittest.main()
