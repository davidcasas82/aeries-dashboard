import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import classroom  # noqa: E402
import glance  # noqa: E402
import progress  # noqa: E402
import scraper  # noqa: E402


class TrendsAndProgressTests(unittest.TestCase):
    def test_1_parse_trend_html_does_not_substring_match_up_on_down_trend(self):
        # "popup" / "group" contain "up" as a substring even when the trend class is down.
        html = '<span class="popup gradebook-trend-down" title="Forecasted value of 81.5% based on average of the last four overall scores 82.0%"></span>'
        parsed = scraper.parse_trend_html(html)
        self.assertEqual(parsed["direction"], "down")
        self.assertEqual(parsed["forecast_pct"], 81.5)

        html_same = '<span class="group gradebook-trend-same"></span>'
        self.assertEqual(scraper.parse_trend_html(html_same)["direction"], "same")

        html_up = '<span class="gradebook-trend-up"></span>'
        self.assertEqual(scraper.parse_trend_html(html_up)["direction"], "up")

    def test_2_progress_skips_phantom_zero_and_uses_perc_is_not_none(self):
        snapshots = [
            {"date": "2026-09-14", "classes": {"Algebra": {"pct": 0, "mark": ""}}},
            {"date": "2026-09-15", "classes": {"Algebra": {"pct": 0.0, "mark": "   "}}},
            {"date": "2026-09-16", "classes": {"Algebra": {"pct": 88.0, "mark": "B+"}}},
            {"date": "2026-09-17", "classes": {"Algebra": {"pct": 0.0, "mark": "F"}}},
        ]
        series = progress._series(snapshots, "Algebra")
        self.assertEqual([p["date"].isoformat() for p in series], ["2026-09-16", "2026-09-17"])

        class_meta = {
            "counted_insight": {
                "categories": [
                    {"name": "Participation", "perc": 0.0, "weight_pct": 0, "counts": False, "kind": "practice"},
                    {"name": "Tests", "perc": 82.4, "weight_pct": 60, "counts": True, "kind": "assessment"},
                ],
            }
        }
        spots = {s["name"]: s for s in progress._weak_spots(class_meta)}
        self.assertEqual(spots["Participation"]["percent"], 0)
        self.assertEqual(spots["Tests"]["percent"], 82)

    def test_3_weak_spots_sorted_by_lowest_percent(self):
        class_meta = {
            "counted_insight": {
                "categories": [
                    {"name": "Homework", "perc": 95.0, "weight_pct": 20, "counts": True},
                    {"name": "Tests", "perc": 68.0, "weight_pct": 50, "counts": True},
                    {"name": "Labs", "perc": 81.0, "weight_pct": 30, "counts": True},
                ],
            }
        }
        spots = progress._weak_spots(class_meta)
        self.assertEqual([s["name"] for s in spots], ["Tests", "Labs", "Homework"])

    def test_4_classroom_fit_block_trims_only_assignments_not_materials_or_announcements(self):
        today = datetime(2026, 11, 15)
        block = {
            "courses": [{
                "id": "c1",
                "name": "Biology",
                "items": [
                    {"id": "a1", "type": "assignment", "title": "Old HW", "due": "2026-08-20", "aeries_match": None},
                    {"id": "m1", "type": "material", "title": "Syllabus", "updated_on": "2026-08-20"},
                    {"id": "n1", "type": "announcement", "title": "Welcome", "updated_on": "2026-08-20"},
                ],
            }],
        }
        classroom.fit_block(block, today, budget=10)
        remaining_ids = [it["id"] for it in block["courses"][0]["items"]]
        self.assertNotIn("a1", remaining_ids)
        self.assertIn("m1", remaining_ids)
        self.assertIn("n1", remaining_ids)

    def test_5_glance_period_zero_string_zero_phantom_and_pacific_last_checked(self):
        cls_p0 = {
            "period": 0,
            "course_name": "Zero Period Band",
            "mark": "A",
            "percent": 96,
            "assignments": [],
            "classroom": {
                "announcements": [
                    {"title": "Concert Friday Oct 16", "posted_on": "2026-10-14"},
                ],
            },
        }
        cards = glance.standing_cards([cls_p0], datetime(2026, 10, 14))
        self.assertEqual(cards[0]["id"], "standing-0")
        self.assertEqual(glance._standing_id(cls_p0), "standing-0")

        cls_phantom_str = {
            "period": 5,
            "course_name": "Advisory",
            "mark": "",
            "percent": "0",
            "assignments": [],
        }
        self.assertEqual(glance._grade_class(cls_phantom_str, ""), "grade-none")

        # 2026-10-15T03:07:00Z is 2026-10-14 20:07 PDT in Pacific time
        self.assertEqual(glance._last_checked_label("2026-10-15T03:07:00Z"), "Oct 14")

    def test_6_ci_logs_omit_attendance_counts_and_probe_attendance_redacts(self):
        src = (Path(__file__).resolve().parents[1] / "scraper.py").read_text(encoding="utf-8")
        self.assertNotIn("absences={att.get", src)
        self.assertNotIn("absences={attendance.get", src)
        self.assertNotIn("tardies={att.get", src)
        self.assertNotIn("tardies={attendance.get", src)

        fake_student = {"sn": "987654", "name": "Jane Testperson", "school_code": "95"}
        fake_html = (
            '<html><body>'
            '<a href="/student/Attendance.aspx?sn=987654">Jane Testperson Attendance</a>'
            '<span title="Jane Testperson absent 3 days">3</span>'
            '<div>Days Enrolled: 50 Days Present: 47 Excused: 2 Unexcused: 1 Periods Tardy: 4</div>'
            '</body></html>'
        )
        fake_resp = mock.Mock(
            status_code=200,
            url="https://portal.example/student/Attendance.aspx?sn=987654",
            text=fake_html,
        )
        fake_session = mock.Mock()
        fake_session.get.return_value = fake_resp
        buf = io.StringIO()
        with mock.patch.object(scraper, "require_scrape_config"), \
                mock.patch.object(scraper, "login", return_value=fake_session), \
                mock.patch.object(scraper, "switch_student"), \
                mock.patch.object(scraper, "STUDENTS", [fake_student]), \
                redirect_stdout(buf):
            scraper.probe_attendance()
        out = buf.getvalue()
        self.assertNotIn("987654", out)
        self.assertNotIn("Jane Testperson", out)
        self.assertNotIn('"absences": 3', out)
        self.assertNotIn('"tardies": 4', out)


if __name__ == "__main__":
    unittest.main()
