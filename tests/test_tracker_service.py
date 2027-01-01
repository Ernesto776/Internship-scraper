"""Unit and integration tests for tracker_service.py."""

import unittest
import pandas as pd
import demo_service
import tracker_service


class TestTrackerService(unittest.TestCase):
    """Tests application status tracking and CSV persistence logic."""

    # Verifies status normalization handles case and unknown values safely.
    def test_normalize_status(self):
        """Maps known statuses case-insensitively and defaults to 'New'."""
        self.assertEqual(tracker_service.normalize_status("applied"), "Applied")
        self.assertEqual(
            tracker_service.normalize_status(" Interview "), "Interview"
        )
        self.assertEqual(tracker_service.normalize_status("unknown"), "New")
        self.assertEqual(tracker_service.normalize_status(""), "New")

    # Verifies filtered table edits preserve rows hidden by search filters.
    def test_apply_tracker_updates_preserves_hidden_rows(self):
        """Updates edited status/notes without dropping unfiltered items."""
        postings = [
            {
                "company": "Alpha",
                "title": "SWE Intern",
                "location": "Remote",
                "status": "New",
                "notes": "",
            },
            {
                "company": "Beta",
                "title": "Data Intern",
                "location": "NYC",
                "status": "Saved",
                "notes": "Follow up",
            },
        ]
        edited_df = pd.DataFrame([{
            "company": "Alpha",
            "title": "SWE Intern",
            "location": "Remote",
            "status": "Applied",
            "notes": "Submitted online",
        }])

        updated, changed = tracker_service.apply_tracker_updates(
            postings, edited_df
        )
        self.assertEqual(len(updated), 2)
        self.assertEqual(len(changed), 1)
        self.assertEqual(updated[0]["status"], "Applied")
        self.assertEqual(updated[0]["notes"], "Submitted online")
        self.assertEqual(updated[1]["status"], "Saved")
        self.assertEqual(updated[1]["notes"], "Follow up")

    # Verifies CSV export -> import round-trip and re-scrape preservation.
    def test_csv_roundtrip_and_rescrape_merge(self):
        """Preserves tracked status and notes across CSV export and scrape."""
        original = [{
            "company": "Orbit Labs",
            "title": "Security Intern",
            "salary": "$50/hr",
            "location": "Remote",
            "status": "Applied",
            "notes": "Referred by alumni",
            "date_added": "Jan-01-2027",
            "link": "https://orbit.example/apply",
            "source_url": "https://orbit.example/board",
            "scraped_at": "2027-01-01 09:00:00",
        }]
        csv_bytes = tracker_service.export_postings_csv(original)
        restored, added, updated_cnt, err = (
            tracker_service.import_postings_csv(csv_bytes, [])
        )
        self.assertEqual(err, "")
        self.assertEqual(added, 1)
        self.assertEqual(updated_cnt, 0)
        self.assertEqual(restored[0]["status"], "Applied")
        self.assertEqual(restored[0]["notes"], "Referred by alumni")

        # Re-scraping same role + new role keeps 'Applied' on Orbit Labs.
        incoming = [
            {
                "company": "Orbit Labs",
                "title": "Security Intern",
                "salary": "$50/hr",
                "location": "Remote",
                "date_added": "Jan-01-2027",
                "link": "https://orbit.example/apply",
                "source_url": "https://orbit.example/board",
            },
            {
                "company": "Helios",
                "title": "Backend Intern",
                "salary": "$45/hr",
                "location": "Austin, TX",
                "date_added": "Jan-01-2027",
                "link": "https://helios.example/apply",
                "source_url": "https://orbit.example/board",
            },
        ]
        merged, new_cnt, _ = demo_service.merge_unique_postings(
            restored, incoming
        )
        self.assertEqual(new_cnt, 1)
        by_company = {item["company"]: item for item in merged}
        self.assertEqual(by_company["Orbit Labs"]["status"], "Applied")
        self.assertEqual(
            by_company["Orbit Labs"]["notes"], "Referred by alumni"
        )
        self.assertEqual(by_company["Helios"]["status"], "New")

    # Verifies invalid CSVs and unsafe links are sanitized or rejected.
    def test_import_csv_validation_and_link_sanitization(self):
        """Rejects missing columns/oversized CSV and strips javascript:."""
        _, _, _, err_empty = tracker_service.import_postings_csv(b"", [])
        self.assertIn("empty", err_empty.lower())

        bad_cols = b"name,city\nAcme,NYC\n"
        _, _, _, err_cols = tracker_service.import_postings_csv(bad_cols, [])
        self.assertIn("company", err_cols.lower())

        unsafe_csv = (
            b"company,title,link,status\n"
            b"Acme,SWE Intern,javascript:alert(1),Interview\n"
        )
        merged, added, _, err = tracker_service.import_postings_csv(
            unsafe_csv, []
        )
        self.assertEqual(err, "")
        self.assertEqual(added, 1)
        self.assertEqual(merged[0]["link"], "#")
        self.assertEqual(merged[0]["status"], "Interview")

    # Verifies KPI count summary calculation for tracked statuses.
    def test_summarize_tracker_counts(self):
        """Counts Applied and active-pipeline postings accurately."""
        df = tracker_service.build_postings_dataframe([
            {"company": "A", "title": "1", "status": "New"},
            {"company": "B", "title": "2", "status": "Applied"},
            {"company": "C", "title": "3", "status": "Interview"},
            {"company": "D", "title": "4", "status": "Rejected"},
        ])
        counts = tracker_service.summarize_tracker_counts(df)
        self.assertEqual(counts["applied"], 1)
        self.assertEqual(counts["active"], 2)


if __name__ == "__main__":
    unittest.main()
