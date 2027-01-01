"""Unit tests for GitHub README resolution and job table parsing."""

import json
import unittest
import job_parser

GITHUB_OVERVIEW_HTML = """
<table class="Box__0K17vj OverviewTable__rPbUfl">
    <thead>
        <tr>
            <th>Name</th>
            <th>Name</th>
            <th>Last commit message</th>
            <th>Last commit date</th>
        </tr>
    </thead>
    <tbody>
        <tr>
            <td>.github</td>
            <td>.github</td>
            <td>Update workflow</td>
            <td>2 days ago</td>
        </tr>
        <tr>
            <td>README.md</td>
            <td>README.md</td>
            <td>Update roles</td>
            <td>1 hour ago</td>
        </tr>
    </tbody>
</table>
"""

SIMPLIFY_HTML = """
<table>
    <thead>
        <tr>
            <th>Company</th>
            <th>Role</th>
            <th>Location</th>
            <th>Application</th>
            <th>Age</th>
        </tr>
    </thead>
    <tbody>
        <tr>
            <td>
                <strong><a href="https://simplify.jobs/c/CLEAR">CLEAR</a></strong>
            </td>
            <td>Engineering Intern</td>
            <td>NYC</td>
            <td><a href="https://boards.greenhouse.io/clear/1">Apply</a></td>
            <td>0d</td>
        </tr>
        <tr>
            <td>\u21b3</td>
            <td>Platform Intern</td>
            <td>
                <details>
                <summary>2 locations</summary>
                Austin, TX<br>Seattle, WA
                </details>
            </td>
            <td><a href="https://boards.greenhouse.io/clear/2">Apply</a></td>
            <td>1d</td>
        </tr>
    </tbody>
</table>
"""

MARKDOWN_TABLE = """
| Company | Role | Location | Application | Age |
| --- | --- | --- | --- | --- |
| **Northstar** | SWE Intern | Remote | [Apply](https://ns.example/1) | today |
| \u21b3 | ML Intern | Boston, MA | [Apply](https://ns.example/2) | 2d |
"""


class TestJobParser(unittest.TestCase):
    """Tests header-aware HTML/Markdown parsing and GitHub URL helpers."""

    # Verifies GitHub file browser tables are ignored completely.
    def test_skips_github_overview_file_table(self):
        """Skips GitHub OverviewTable file listings instead of parsing files."""
        jobs = job_parser.parse_postings_from_document(
            GITHUB_OVERVIEW_HTML,
            "https://github.com/SimplifyJobs/Summer2027-Internships",
        )
        self.assertEqual(jobs, [])

    # Verifies SimplifyJobs 5-column mapping, arrow carry-forward, and links.
    def test_parses_simplify_five_col_html_table(self):
        """Extracts apply link, age column, company carry-forward, locations."""
        jobs = job_parser.parse_postings_from_document(
            SIMPLIFY_HTML,
            "https://github.com/SimplifyJobs/Summer2027-Internships",
        )
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]["company"], "CLEAR")
        self.assertEqual(jobs[0]["title"], "Engineering Intern")
        self.assertEqual(
            jobs[0]["link"], "https://boards.greenhouse.io/clear/1"
        )
        self.assertEqual(jobs[1]["company"], "CLEAR")
        self.assertNotIn("2 locations", jobs[1]["location"])
        self.assertIn("Austin, TX", jobs[1]["location"])
        self.assertIn("Seattle, WA", jobs[1]["location"])

    # Verifies headerless 4-column tables still parse positionally.
    def test_parses_headerless_table_fallback(self):
        """Keeps positional parsing when no <th> headers exist."""
        html_doc = (
            "<table><tr>"
            "<td>Acme</td><td>SWE Intern</td><td>NYC</td><td>today</td>"
            "<td><a href='/apply'>Apply</a></td>"
            "</tr></table>"
        )
        jobs = job_parser.parse_postings_from_document(
            html_doc, "https://example.com/jobs"
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "Acme")
        self.assertEqual(jobs[0]["link"], "https://example.com/apply")

    # Verifies Markdown pipe-table fallback extracts roles and links.
    def test_parses_markdown_pipe_table(self):
        """Parses Markdown job tables when HTML tables are absent."""
        jobs = job_parser.parse_postings_from_document(
            MARKDOWN_TABLE, "https://github.com/org/internships"
        )
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]["company"], "Northstar")
        self.assertEqual(jobs[0]["link"], "https://ns.example/1")
        self.assertEqual(jobs[1]["company"], "Northstar")
        self.assertEqual(jobs[1]["title"], "ML Intern")

    # Verifies GitHub repo detection and embeddedData branch extraction.
    def test_github_url_detection_and_branch_extraction(self):
        """Resolves raw.githubusercontent.com candidates from embeddedData."""
        repo_url = "https://github.com/SimplifyJobs/Summer2027-Internships"
        self.assertTrue(job_parser.is_github_repo_url(repo_url))
        self.assertFalse(
            job_parser.is_github_repo_url("https://github.com/explore")
        )
        self.assertFalse(
            job_parser.is_github_repo_url(
                "https://raw.githubusercontent.com/a/b/main/README.md"
            )
        )

        payload = {
            "payload": {"codeViewRepoRoute": {"refInfo": {"name": "dev"}}}
        }
        html_doc = (
            '<script data-target="react-app.embeddedData" '
            f'type="application/json">{json.dumps(payload)}</script>'
        )
        candidates = job_parser.build_github_raw_candidates(repo_url, html_doc)
        self.assertEqual(
            candidates[0],
            "https://raw.githubusercontent.com/SimplifyJobs/"
            "Summer2027-Internships/dev/README.md",
        )

        blob_url = (
            "https://github.com/org/repo/blob/main/lists/summer.md"
        )
        self.assertEqual(
            job_parser.build_github_raw_candidates(blob_url),
            ["https://raw.githubusercontent.com/org/repo/main/lists/summer.md"],
        )

    # Verifies dedicated salary columns and inline compensation extraction.
    def test_parses_dedicated_and_inline_salary(self):
        """Extracts salary from headered Pay col or inline '$XX/hr' text."""
        html_with_col = (
            "<table><tr>"
            "<th>Company</th><th>Role</th><th>Compensation</th>"
            "<th>Location</th><th>Age</th>"
            "</tr><tr>"
            "<td>Apex</td><td>SWE Intern</td><td>$55/hr</td>"
            "<td>NYC</td><td>1d</td>"
            "</tr></table>"
        )
        jobs_col = job_parser.parse_postings_from_document(
            html_with_col, "https://example.com/jobs"
        )
        self.assertEqual(jobs_col[0]["salary"], "$55/hr")

        html_inline = (
            "<table><tr>"
            "<th>Company</th><th>Role</th><th>Location</th><th>Age</th>"
            "</tr><tr>"
            "<td>Nova</td><td>SWE Intern ($45 - $60/hr)</td>"
            "<td>Remote</td><td>today</td>"
            "</tr><tr>"
            "<td>Series 100</td><td>ML Intern</td>"
            "<td>Austin, TX</td><td>today</td>"
            "</tr></table>"
        )
        jobs_inline = job_parser.parse_postings_from_document(
            html_inline, "https://example.com/jobs"
        )
        self.assertEqual(jobs_inline[0]["salary"], "$45 - $60/hr")
        self.assertEqual(jobs_inline[1]["salary"], "")

        md_salary = (
            "| Company | Role | Location | Salary | Age |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| Orion | Quant Intern | Chicago | $120k | 2d |\n"
        )
        jobs_md = job_parser.parse_postings_from_document(
            md_salary, "https://example.com/md"
        )
        self.assertEqual(jobs_md[0]["salary"], "$120k")

    # Verifies Schema.org JSON-LD JobPosting fallback and EUR/GBP salaries.
    def test_parses_jsonld_job_postings_and_euro_salary(self):
        """Parses @graph JobPosting JSON-LD scripts and EUR/GBP salaries."""
        self.assertEqual(
            job_parser.extract_salary_text("Range: \u20ac150K - \u20ac250K"),
            "\u20ac150K - \u20ac250K",
        )
        jsonld = {
            "@context": "https://schema.org",
            "@graph": [{
                "@type": "JobPosting",
                "title": "Software Engineer Intern",
                "hiringOrganization": {"name": "Linear Labs"},
                "jobLocation": {
                    "address": {
                        "addressLocality": "Austin",
                        "addressRegion": "TX",
                    }
                },
                "datePosted": "2027-01-01",
                "url": "https://linearlabs.example/jobs/swe",
                "description": "<p>Requirements: Computer Science.</p>",
                "baseSalary": {
                    "currency": "USD",
                    "value": {
                        "minValue": 45,
                        "maxValue": 55,
                        "unitText": "HOUR",
                    },
                },
            }],
        }
        html_doc = (
            '<html><head><script type="application/ld+json">'
            f"{json.dumps(jsonld)}</script></head><body></body></html>"
        )
        jobs = job_parser.parse_postings_from_document(
            html_doc, "https://linearlabs.example/careers"
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["company"], "Linear Labs")
        self.assertEqual(jobs[0]["location"], "Austin, TX")
        self.assertEqual(jobs[0]["salary"], "$45 - $55/hour")
        self.assertEqual(jobs[0]["date_added"], "Jan-01-2027")
        self.assertIn("Computer Science", jobs[0]["description"])


if __name__ == "__main__":
    unittest.main()
