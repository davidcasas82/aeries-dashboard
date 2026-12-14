import re
import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import glance  # noqa: E402
import scraper  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
TODAY = datetime(2026, 10, 14)


class LabelsAndTokensTests(unittest.TestCase):
    def test_unflagged_past_due_is_waiting_on_a_grade_and_missing_only_for_aeries_missing(self):
        cls = {
            "period": 1,
            "course_name": "Biology",
            "mark": "B+",
            "percent": 88,
            "assignments": [
                {
                    "number": "1",
                    "description": "Unflagged Past Due Lab",
                    "due_date": "10/10/2026",
                    "points_earned": None,
                    "points_possible": 20,
                    "aeries_missing": False,
                    "status": "missing",  # must NOT trigger Missing without aeries_missing
                },
                {
                    "number": "2",
                    "description": "Confirmed Missing Quiz",
                    "due_date": "10/09/2026",
                    "points_earned": None,
                    "points_possible": 25,
                    "aeries_missing": True,
                },
                {
                    "number": "3",
                    "description": "Turned In Worksheet",
                    "due_date": "10/11/2026",
                    "points_earned": None,
                    "points_possible": 10,
                    "turned_in": True,
                },
            ],
        }
        rows = {r["name"]: r for r in glance.class_work_rows(cls, TODAY)}
        self.assertEqual(rows["Unflagged Past Due Lab"]["bucket"], "past_due")
        self.assertFalse(rows["Unflagged Past Due Lab"]["missing"])
        self.assertEqual(rows["Unflagged Past Due Lab"]["status"], "Waiting on a grade")

        self.assertEqual(rows["Confirmed Missing Quiz"]["bucket"], "missing")
        self.assertTrue(rows["Confirmed Missing Quiz"]["missing"])
        self.assertEqual(rows["Confirmed Missing Quiz"]["status"], "Missing")

        self.assertEqual(rows["Turned In Worksheet"]["bucket"], "turned_in")
        self.assertEqual(rows["Turned In Worksheet"]["status"], "Turned in · waiting on a grade")

        cards = glance.standing_cards([cls], today=TODAY)
        self.assertIn("1 waiting on a grade", cards[0]["count_line"])
        self.assertIn("1 missing", cards[0]["count_line"])
        self.assertNotIn("past due", cards[0]["count_line"].lower())

        pending_unsubmitted = {"due_date": "10/10/2026", "points_earned": None}
        self.assertEqual(
            scraper.assignment_due_label(pending_unsubmitted, TODAY, kind="pending"),
            "Waiting on a grade · was due Sat Oct 10",
        )
        pending_turned_in = {"due_date": "10/10/2026", "points_earned": None, "date_completed": "10/10/2026"}
        self.assertEqual(
            scraper.assignment_due_label(pending_turned_in, TODAY, kind="pending"),
            "Turned in · waiting on a grade",
        )

    def test_unified_root_tokens_and_body_font_at_least_17px(self):
        tokens_css = (REPO / "tokens.css").read_text(encoding="utf-8")
        html = (REPO / "index.html").read_text(encoding="utf-8")

        self.assertIn('<link rel="stylesheet" href="tokens.css">', html)
        self.assertNotIn("fonts.googleapis.com", html)
        self.assertNotIn("fonts.googleapis.com", tokens_css)
        self.assertIn("assets/fonts/inter-latin-var.woff2", tokens_css)
        self.assertTrue((REPO / "assets/fonts/inter-latin-var.woff2").is_file())

        # Option 2 Clean Modern exact values
        for expected in (
            "--bg:#f1f3f8",
            "--surface:#ffffff",
            "--accent:#4338ca",
            "--missing:#c0211d",
            "--wait:#8a5200",
            "--grade-a:#12803a",
            "--grade-b:#0b6f9a",
            "--radius-card:22px",
            "--fs-body:1rem",
            "--btn-primary-bg:#4338ca",
        ):
            self.assertIn(expected, tokens_css)

        # Cream/teal tokens gone
        self.assertNotIn("#f4f1ea", html)
        self.assertNotIn("#1f5c52", html)
        self.assertIn('<link rel="stylesheet" href="style.css">', html)

        # Base font size 18px phone (>=17px floor), 18px laptop, 22px car
        style_css = (REPO / "style.css").read_text(encoding="utf-8")
        self.assertIn("html{font-size:18px", style_css)
        self.assertIn("max(.9445rem, 17px)", style_css)
        self.assertIn("html{font-size:22px}", style_css)

    def test_dead_pre_glance_code_removed(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        for dead in (
            "function renderClassFeed(",
            "function renderClassPanel(",
            "function renderAssignmentList(",
            "function renderStudent(",
            "function renderGlance(",
            "function glanceBindProseCarets(",
            "function setupTonightSticky(",
            "function setupClassCards(",
            'id="tonightSticky"',
        ):
            self.assertNotIn(dead, html)


if __name__ == "__main__":
    unittest.main()
