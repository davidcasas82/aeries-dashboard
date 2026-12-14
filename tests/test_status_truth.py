import json
import re
import subprocess
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import classroom  # noqa: E402
import glance  # noqa: E402
import insights  # noqa: E402
import scraper  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
TODAY = datetime(2026, 10, 14)


class StatusTruthTests(unittest.TestCase):
    def test_1_build_student_view_formats_each_bucket_and_missing_never_awaiting(self):
        student = {
            "classes": [{"period": 1, "course_name": "Algebra", "percent": 82, "mark": "B-"}],
            "assignments_by_class": [{
                "class_name": "1 Algebra",
                "period": 1,
                "assignments": [
                    {
                        "number": "101",
                        "description": "Missing Essay",
                        "category": "Tests",
                        "due_date": "10/10/2026",
                        "points_earned": None,
                        "points_possible": 50,
                        "aeries_missing": True,
                    },
                    {
                        "number": "102",
                        "description": "Awaiting Lab",
                        "category": "Labs",
                        "due_date": "10/12/2026",
                        "points_earned": None,
                        "points_possible": 20,
                        "aeries_missing": False,
                    },
                    {
                        "number": "103",
                        "description": "Upcoming Quiz",
                        "category": "Quizzes",
                        "due_date": "10/16/2026",
                        "points_earned": None,
                        "points_possible": 30,
                    },
                ],
            }],
        }
        with mock.patch.object(scraper, "pacific_today_dt", return_value=TODAY):
            view = scraper.build_student_view(student)

        rows = {a["name"]: a for a in view["classes"][0]["assignments"]}
        self.assertEqual(rows["Missing Essay"]["due_state"], "overdue")
        self.assertNotIn("awaiting", rows["Missing Essay"].get("due_label", "").lower())
        self.assertEqual(rows["Missing Essay"].get("days_overdue"), 4)
        self.assertEqual(rows["Awaiting Lab"]["due_state"], "pending")
        self.assertEqual(rows["Awaiting Lab"].get("days_past_due"), 2)
        self.assertEqual(rows["Upcoming Quiz"]["due_state"], "upcoming")
        self.assertEqual(rows["Upcoming Quiz"].get("days_until_due"), 2)

    def test_2_status_codes_never_due_tonight_or_grade_notes(self):
        codes = ("EX", "NA", "TX", "NT")
        assignments = [
            {
                "number": str(i + 1),
                "description": f"Exempt Item {code}",
                "category": "Tests",
                "due_date": "10/14/2026",
                "points_earned": None,
                "points_possible": 25,
                "score_raw": code,
            }
            for i, code in enumerate(codes)
        ]
        student = {
            "classes": [{
                "period": 1,
                "course_name": "Biology",
                "percent": 88,
                "mark": "B+",
                "counted_insight": {
                    "categories": [
                        {"name": "Tests", "weight_pct": 100, "points_earned": 88, "points_possible": 100},
                    ],
                },
            }],
            "assignments_by_class": [{
                "class_name": "1 Biology",
                "period": 1,
                "assignments": assignments,
            }],
        }
        with mock.patch.object(scraper, "pacific_today_dt", return_value=TODAY):
            analytics = scraper.build_class_analytics(student)
            view = scraper.build_student_view(student)

        self.assertEqual(view["classes"][0]["upcoming"], [])
        self.assertEqual(analytics["classes"][0]["upcoming"], [])
        self.assertEqual(analytics["tonight_plan"]["items"], [])
        self.assertEqual(view["tonight"], [])
        for row in view["classes"][0]["assignments"]:
            self.assertEqual(row["due_state"], "completed")
            self.assertNotIn("due ", row.get("due_label", "").lower())

        cls_for_insights = {
            "course_name": "Biology",
            "percent": 88,
            "mark": "B+",
            "counted_insight": student["classes"][0]["counted_insight"],
            "assignments": [
                {
                    "description": "Past Test",
                    "category": "Tests",
                    "due_date": "10/01/2026",
                    "points_earned": 88,
                    "points_possible": 100,
                },
                *assignments,
            ],
        }
        model = insights.build_class_model(
            "Biology",
            cls_for_insights["counted_insight"],
            cls_for_insights["assignments"],
        )
        upcoming_notes = insights._upcoming(cls_for_insights, model, TODAY.date())
        self.assertEqual(upcoming_notes, [])

    def test_3_recurring_same_title_survives_glance_due_soon_and_history(self):
        assignments = [
            {
                "number": "201",
                "description": "Weekly Warmup",
                "category": "Practice",
                "due_date": "10/14/2026",
                "points_earned": None,
                "points_possible": 10,
            },
            {
                "number": "202",
                "description": "Weekly Warmup",
                "category": "Practice",
                "due_date": "10/16/2026",
                "points_earned": None,
                "points_possible": 10,
            },
        ]
        student = {
            "classes": [{"period": 2, "course_name": "History", "percent": 91, "mark": "A-"}],
            "assignments_by_class": [{
                "class_name": "2 History",
                "period": 2,
                "assignments": assignments,
            }],
        }
        with mock.patch.object(scraper, "pacific_today_dt", return_value=TODAY):
            view = scraper.build_student_view(student)

        g = glance.build_glance(view["classes"], TODAY)
        due_soon_items = g["bands"]["due_soon"]["items"]
        self.assertEqual(len(due_soon_items), 2)
        self.assertEqual(
            sorted(i["due_key"] for i in due_soon_items),
            ["2026-10-14", "2026-10-16"],
        )
        self.assertEqual(len({i["id"] for i in due_soon_items}), 2)

        work_rows = glance.class_work_rows(view["classes"][0], TODAY)
        self.assertEqual(len(work_rows), 2)

        snap_items = scraper.snapshot_items_for_class(assignments, TODAY)
        self.assertEqual(len(snap_items), 2)
        self.assertEqual(sorted(r["due"] for r in snap_items), ["2026-10-14", "2026-10-16"])

    def test_4_classroom_match_keeps_date_gap_guard_for_high_similarity(self):
        items = [{"type": "assignment", "title": "Weekly Reading Log", "due": "2026-10-20"}]
        rows = [{"description": "Weekly Reading Log", "due_date": "09/01/2026"}]
        self.assertEqual(classroom.match_items_to_assignments(items, rows), {})

    def test_5_classroom_only_upcoming_merged_into_view_classes_upcoming(self):
        student = {
            "classes": [{"period": 3, "course_name": "English", "percent": 90, "mark": "A-"}],
            "assignments_by_class": [{
                "class_name": "3 English",
                "period": 3,
                "assignments": [],
            }],
            "classroom": {
                "captured_at": "2026-10-14T15:00:00Z",
                "courses": [{
                    "id": "c-eng",
                    "name": "English P3",
                    "aeries_period": 3,
                    "aeries_course": "English",
                    "items": [{
                        "id": "cr-1",
                        "type": "assignment",
                        "title": "Chapter 5 Reading Check",
                        "due": "2026-10-16",
                        "due_date": "10/16/2026",
                        "days_until_due": 2,
                        "submission": {"state": "CREATED"},
                    }],
                }],
            },
        }
        with mock.patch.object(scraper, "pacific_today_dt", return_value=TODAY):
            view = scraper.build_student_view(student)

        upcoming_names = [a["name"] for a in view["classes"][0]["upcoming"]]
        self.assertIn("Chapter 5 Reading Check", upcoming_names)

    def test_6_recent_includes_items_graded_on_or_before_due_date(self):
        student = {
            "classes": [{"period": 4, "course_name": "Chemistry", "percent": 95, "mark": "A"}],
            "assignments_by_class": [{
                "class_name": "4 Chemistry",
                "period": 4,
                "assignments": [
                    {
                        "number": "301",
                        "description": "Graded On Due Date",
                        "category": "Labs",
                        "due_date": "10/14/2026",
                        "points_earned": 19,
                        "points_possible": 20,
                        "percentage": 95.0,
                    },
                    {
                        "number": "302",
                        "description": "Graded Early",
                        "category": "Labs",
                        "due_date": "10/17/2026",
                        "points_earned": 20,
                        "points_possible": 20,
                        "percentage": 100.0,
                    },
                ],
            }],
        }
        with mock.patch.object(scraper, "pacific_today_dt", return_value=TODAY):
            view = scraper.build_student_view(student)
            analytics = scraper.build_class_analytics(student)

        recent_view = [a["name"] for a in view["classes"][0]["recent"]]
        recent_analytics = [a["name"] for a in analytics["classes"][0]["recent_scores"]]
        self.assertIn("Graded On Due Date", recent_view)
        self.assertIn("Graded Early", recent_view)
        self.assertIn("Graded On Due Date", recent_analytics)
        self.assertIn("Graded Early", recent_analytics)

    def test_7_is_past_due_ungraded_uses_loose_null_check(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        m = re.search(r"function isPastDueUngraded\s*\([^)]*\)\s*\{[^}]+\}", html)
        self.assertIsNotNone(m, "isPastDueUngraded not found in index.html")
        body = m.group(0)
        self.assertIn("a.points_earned == null", body)
        self.assertNotIn("a.points_earned === null", body)

    def test_8_build_student_snapshot_derives_date_from_captured_at(self):
        # 2026-10-15T03:00:00Z is 2026-10-14 20:00 PDT in Pacific time
        captured = datetime(2026, 10, 15, 3, 0, 0, tzinfo=timezone.utc)
        student = {
            "classes": [{"period": 1, "course_name": "Algebra", "percent": 90, "mark": "A"}],
            "assignments_by_class": [{"class_name": "1 Algebra", "period": 1, "assignments": []}],
        }
        with mock.patch.object(scraper, "pacific_today", return_value=datetime(2026, 12, 1).date()):
            snap = scraper.build_student_snapshot(student, [], captured_at=captured)
        self.assertEqual(snap["date"], "2026-10-14")

    def test_9_main_era_snapshot_without_ids_does_not_retrigger_missing_or_drop_kept(self):
        # Prior snapshot saved by main: items have no "id" field.
        main_era_yesterday = {
            "date": "2026-10-13",
            "classes": {
                "Algebra": {
                    "pct": 85.0,
                    "mark": "B",
                    "items": [
                        {"title": "Missing Essay", "due": "2026-10-10", "state": "missing"},
                        {"title": "Old Tracked Project", "due": "2026-09-01", "state": "turned_in"},
                    ],
                },
            },
        }
        student = {
            "classes": [{"period": 1, "course_name": "Algebra", "percent": 85.0, "mark": "B"}],
            "assignments_by_class": [{
                "class_name": "1 Algebra",
                "period": 1,
                "assignments": [
                    {
                        "number": "101",
                        "description": "Missing Essay",
                        "due_date": "10/10/2026",
                        "points_earned": None,
                        "aeries_missing": True,
                    },
                    {
                        "number": "102",
                        "description": "Old Tracked Project",
                        "due_date": "09/01/2026",
                        "points_earned": None,
                        "date_completed": "9/01/2026",
                    },
                ],
            }],
        }
        prior_items = {
            "Algebra": set(scraper._class_item_index(main_era_yesterday["classes"]["Algebra"]))
        }
        today_snap = scraper.build_student_snapshot(
            student,
            [],
            captured_at=datetime(2026, 10, 14, 20, 0, tzinfo=scraper.PACIFIC),
            include_items=True,
            prior_items=prior_items,
        )
        # (1) Already-missing item must NOT be reported as newly_missing again.
        events = scraper.diff_change_events(today_snap, main_era_yesterday, today=TODAY.date())
        self.assertEqual([e for e in events if e["type"] == "newly_missing"], [])
        # (2) Older tracked item outside the 21-day window must still be kept.
        kept_titles = {row["title"] for row in today_snap["classes"]["Algebra"]["items"]}
        self.assertIn("Old Tracked Project", kept_titles)

    def test_10_repeat_title_scores_without_number_keep_bare_title_key(self):
        import score_match
        assignments = [
            {"description": "Weekly Warmup", "due_date": "10/07/2026", "points_earned": 8, "points_possible": 10},
            {"description": "Weekly Warmup", "due_date": "10/14/2026", "points_earned": 10, "points_possible": 10},
        ]
        scores = scraper.snapshot_scores_for_class(assignments)
        self.assertEqual(len(scores), 2)
        entries = score_match.score_entries(scores)
        self.assertEqual([e["key"] for e in entries], ["weeklywarmup", "weeklywarmup"])


if __name__ == "__main__":
    unittest.main()
