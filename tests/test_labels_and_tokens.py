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
        html = (REPO / "index.html").read_text(encoding="utf-8")
        root_m = re.search(r":root\s*\{([^}]+)\}", html)
        self.assertIsNotNone(root_m)
        root_block = root_m.group(1)

        for var in ("--fs-body", "--fs-sub", "--fs-meta"):
            m = re.search(rf"{re.escape(var)}:\s*(\d+)px", root_block)
            self.assertIsNotNone(m, f"{var} missing in :root")
            self.assertGreaterEqual(int(m.group(1)), 17, f"{var} must be >= 17px")

        for token in ("--g-ink", "--radius-card", "--g-shadow", "--btn-bg", "--btn-primary-bg"):
            self.assertIn(token, root_block)

        glance_m = re.search(r"\.glance\s*\{([^}]+)\}", html)
        self.assertIsNotNone(glance_m)
        self.assertNotIn("--g-ink:", glance_m.group(1))
        self.assertNotIn("--g-fs-h2:", glance_m.group(1))

    def test_dead_pre_glance_code_removed(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        for dead in (
            "function renderClassFeed(",
            "function renderClassPanel(",
            "function renderAssignmentList(",
            "function setupTonightSticky(",
            "function setupClassCards(",
            'id="tonightSticky"',
        ):
            self.assertNotIn(dead, html)


if __name__ == "__main__":
    unittest.main()
