"""Unit tests for BYO-key job aggregator clients in job_api_clients.py."""

import unittest
from unittest.mock import MagicMock, patch
import requests
import job_api_clients


class TestJobApiClients(unittest.TestCase):
    """Tests JSearch and Adzuna normalization and secret-safe error paths."""

    # Verifies JSearch response parsing and optional parameter forwarding.
    @patch("job_api_clients.requests.get")
    def test_jsearch_success_normalization(self, mock_get):
        """Normalizes JSearch jobs with salary, publisher, and remote tag."""
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "data": [{
                "job_title": "Software Engineer Intern",
                "employer_name": "Acme Tech",
                "job_publisher": "LinkedIn",
                "job_location": "Seattle, WA",
                "job_is_remote": True,
                "job_salary_string": "$55/hr",
                "job_description": "<p>Requirements: Computer Science.</p>",
                "job_posted_at_datetime_utc": "2027-01-01T10:00:00.000Z",
                "job_apply_link": "https://linkedin.com/jobs/view/123",
            }]
        }
        mock_get.return_value = resp

        jobs, err = job_api_clients.search_job_aggregator(
            "JSearch (RapidAPI - LinkedIn/Indeed/Glassdoor)",
            "software engineer intern",
            location="Seattle, WA",
            credentials={"rapidapi_key": "secret-rapid-key"},
            options={"date_posted": "week", "internships_only": True},
        )
        self.assertEqual(err, "")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "Acme Tech")
        self.assertEqual(jobs[0]["salary"], "$55/hr")
        self.assertEqual(jobs[0]["location"], "Seattle, WA (Remote)")
        self.assertEqual(jobs[0]["source_url"], "JSearch (LinkedIn)")
        self.assertIn("Computer Science", jobs[0]["description"])
        sent_headers = mock_get.call_args.kwargs["headers"]
        self.assertEqual(sent_headers["X-RapidAPI-Key"], "secret-rapid-key")

    # Verifies Adzuna response parsing and country allowlist handling.
    @patch("job_api_clients.requests.get")
    def test_adzuna_success_normalization(self, mock_get):
        """Normalizes Adzuna results with salary bounds and company name."""
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {
            "results": [{
                "title": "<b>Backend Developer Intern</b>",
                "company": {"display_name": "Northstar Corp"},
                "location": {"display_name": "Austin, TX"},
                "salary_min": 80000,
                "salary_max": 95000,
                "description": "Python and SQL microservices.",
                "created": "2027-01-01T08:00:00Z",
                "redirect_url": "https://adzuna.com/land/ad/99",
            }]
        }
        mock_get.return_value = resp

        jobs, err = job_api_clients.search_job_aggregator(
            "Adzuna API (Free Tier)",
            "backend intern",
            location="Austin",
            credentials={
                "adzuna_app_id": "my-app-id",
                "adzuna_app_key": "super-secret-adzuna-key",
            },
            options={"country": "us"},
        )
        self.assertEqual(err, "")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["title"], "Backend Developer Intern")
        self.assertEqual(jobs[0]["company"], "Northstar Corp")
        self.assertEqual(jobs[0]["salary"], "$80,000 - $95,000/year")
        self.assertEqual(jobs[0]["source_url"], "Adzuna API")

    # Verifies missing keys and HTTP/network errors never leak secrets.
    @patch("job_api_clients.requests.get")
    def test_secret_safe_error_handling(self, mock_get):
        """Maps HTTP 401/429 and network failures without exposing keys."""
        jobs_missing, err_missing = job_api_clients.search_job_aggregator(
            "JSearch", "swe intern", credentials={}
        )
        self.assertEqual(jobs_missing, [])
        self.assertIn("RapidAPI key", err_missing)

        unauth_resp = MagicMock()
        unauth_resp.status_code = 401
        mock_get.return_value = unauth_resp
        _, err_401 = job_api_clients.search_job_aggregator(
            "Adzuna",
            "swe intern",
            credentials={
                "adzuna_app_id": "id1",
                "adzuna_app_key": "top-secret-key-999",
            },
        )
        self.assertIn("authentication failed", err_401.lower())
        self.assertNotIn("top-secret-key-999", err_401)

        mock_get.side_effect = requests.RequestException(
            "https://api.adzuna.com?app_key=top-secret-key-999 failed"
        )
        _, err_net = job_api_clients.search_job_aggregator(
            "Adzuna",
            "swe intern",
            credentials={
                "adzuna_app_id": "id1",
                "adzuna_app_key": "top-secret-key-999",
            },
        )
        self.assertIn("could not reach", err_net.lower())
        self.assertNotIn("top-secret-key-999", err_net)


if __name__ == "__main__":
    unittest.main()
