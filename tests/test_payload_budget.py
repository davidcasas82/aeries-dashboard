"""Worst case for family-data's latest cap: both students, 120 days of history, full Classroom.

Stored latest on 2026-12-07 was 882,350 chars after insight facts were already
dropped. Classroom blocks were 262,935 of that and already past every trim.
The rest was view (391,126) plus a second copy of the same rows in
assignments_by_class (184,075), then classes and class_trends. The next run
crossed 900,000. History snapshots are a separate document (176 rows,
376,358 chars) and are not part of latest.
"""
import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import progress
import scraper
from classroom import json_chars


TODAY = date(2026, 12, 8)
TODAY_DT = datetime(2026, 12, 8)
HISTORY_DAYS = 120
# Larger than a trimmed block, so this is a full Classroom export, not the leftover.
FULL_CLASSROOM_CHARS = 400_000
ASSIGNMENT_COUNTS = (106, 122)


def _assignment(index, *, unscored=False, stamped=False):
    row = {
        "number": str((index % 40) + 1),
        "description": f"Homework set {index:03d}",
        "category": "Homework",
        "score_raw": "" if unscored else "8.5 / 10",
        "points_earned": None if unscored else 8.5,
        "points_possible": 10,
        "percentage": None if unscored else 85.0,
        "correct_raw": "" if unscored else "17 / 20",
        "correct_earned": None if unscored else 17,
        "correct_possible": 20,
        "comment": "",
        "documents": "",
        "date_assigned": "08/20/2026",
        "date_completed": "" if unscored else "08/21/2026",
        "due_date": "01/15/2027" if unscored else "09/15/2026",
        "grading_complete": not unscored,
        "extra_credit": False,
        "aeries_missing": False,
        "counts_toward_grade": True,
    }
    if stamped:
        row["classroom"] = {
            "id": f"item-{index}",
            "state": "TURNED_IN",
            "state_label": "Turned in",
            "late": False,
            "turned_in_on": "2026-09-15",
            "instructions": "Show the steps for every problem in this set. " * 8,
            "description": "Practice set for the week",
        }
    return row


def _snapshots(course):
    """120 evenings. The percent steps up in the last week so was_now has a line."""
    start = TODAY - timedelta(days=HISTORY_DAYS - 1)
    snaps = []
    for offset in range(HISTORY_DAYS):
        day = start + timedelta(days=offset)
        pct = 82.0 if offset < HISTORY_DAYS - 4 else 90.0
        snaps.append({
            "date": day.isoformat(),
            "classes": {course: {"pct": pct, "mark": "B" if pct < 90 else "A"}},
        })
    return snaps


def _student(index, n_assignments):
    classes = []
    groups = []
    per_class, extra = divmod(n_assignments, 7)
    cursor = 0
    for period in range(1, 10):
        name = f"Course {period}"
        classes.append({
            "period": period,
            "course_name": name,
            "teacher": "Teacher",
            "percent": "90" if period == 1 else "88" if period <= 7 else "",
            "mark": "A" if period == 1 else "B" if period <= 7 else "",
            "counted_insight": {
                "layout": "percent_of_grade",
                "categories": [{"name": "Homework", "weight_pct": 100}],
            } if period <= 7 else None,
        })
        if period > 7:
            continue
        count = per_class + (extra if period == 7 else 0)
        groups.append({
            "class_name": name,
            "period": period,
            "term": "fall",
            "assignments": [
                _assignment(cursor + offset, unscored=(offset == 0), stamped=(offset % 4 == 0))
                for offset in range(count)
            ],
        })
        cursor += count
    return {
        "sn": str(index),
        "name": f"Kid {index}",
        "school_code": "1",
        "classes": classes,
        "assignments_by_class": groups,
        "attendance": {"absences": 1, "tardies": 0},
        "since_yesterday": "Course 1 is up 8 points.",
        "insight_facts": {"as_of": TODAY.isoformat(), "facts": [{"id": "next:course1"}]},
        "classroom": {
            "captured_at": "2026-12-07T23:00:00.000Z",
            "courses": [{
                "id": "c1",
                "name": "Course 1",
                "aeries_period": 1,
                "aeries_course_name": "Course 1",
                "link": "https://classroom.google.com/c/example",
                "items": [{
                    "id": "only",
                    "type": "assignment",
                    "title": "Posted only in Classroom",
                    "due_date": "01/20/2027",
                    "due": "2027-01-20T15:00:00.000Z",
                    "description": "Bring the worksheet",
                    "submission": {"state": "CREATED", "state_label": "Assigned"},
                }],
            }],
        },
    }


def _worst_case():
    students = [_student(i + 1, n) for i, n in enumerate(ASSIGNMENT_COUNTS)]
    history = {"students": {}}
    for student in students:
        snaps = _snapshots(student["classes"][0]["course_name"])
        history["students"][student["sn"]] = {"name": student["name"], "snapshots": snaps}
        context, _classes = scraper._prepare_student_view(student, history)
        scraper.attach_student_view(student, history_context=context)
        # Full export, after the view has already taken the context it shows.
        student["classroom"]["export_body"] = "x" * FULL_CLASSROOM_CHARS
    return {
        "last_updated": "2026-12-08T00:00:00+00:00",
        "district": "Tustin USD",
        "portal_url": "https://example.invalid",
        "students": students,
        "summer_break": False,
    }, history


class WorstCasePayloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload, cls.history = _worst_case()
        cls.before = json_chars(cls.payload)
        cls.snapshot_counts = {
            key: len(entry["snapshots"])
            for key, entry in cls.history["students"].items()
        }
        buf = io.StringIO()
        with redirect_stdout(buf):
            cls.size = scraper.fit_payload_for_family_data(cls.payload, today=TODAY_DT)
        cls.log = buf.getvalue()

    def test_the_unfitted_payload_is_over_the_cap(self):
        self.assertGreater(self.before, scraper.FAMILY_LATEST_MAX_CHARS)
        self.assertEqual(scraper.FAMILY_LATEST_MAX_CHARS, 900_000)
        self.assertEqual(scraper.FAMILY_LATEST_TARGET_CHARS, 860_000)

    def test_fit_payload_stays_at_or_under_the_target(self):
        self.assertLessEqual(self.size, scraper.FAMILY_LATEST_TARGET_CHARS)
        self.assertEqual(self.size, json_chars(self.payload))
        for student in self.payload["students"]:
            self.assertIn("insight_facts", student)

    def test_history_snapshots_are_not_dropped(self):
        for key, count in self.snapshot_counts.items():
            self.assertEqual(count, HISTORY_DAYS)
            self.assertEqual(len(self.history["students"][key]["snapshots"]), HISTORY_DAYS)
        series = progress._series(self.history["students"]["1"]["snapshots"], "Course 1")
        self.assertIsNotNone(progress.was_now(series, TODAY))

    def test_pages_still_have_grades_due_dates_work_and_classroom_context(self):
        for student in self.payload["students"]:
            self.assertNotIn("classroom", student)
            self.assertTrue(student["since_yesterday"])
            self.assertTrue(student["attendance"])
            marks = [c.get("mark") for c in student["classes"]]
            self.assertIn("A", marks)
            self.assertIn("B", marks)
            view_rows = [
                row for cls in student["view"]["classes"] for row in cls.get("assignments") or []
            ]
            self.assertGreaterEqual(len(view_rows), 100)
            self.assertTrue(all(row.get("due_date") and row.get("description") for row in view_rows))
            self.assertTrue(any(isinstance(row.get("classroom"), dict) and row["classroom"].get("instructions") for row in view_rows))
            work = [
                item
                for card in student["view"]["glance"]["standing"]
                for item in (card.get("drawer") or {}).get("work") or []
            ]
            self.assertGreaterEqual(len(work), len(view_rows))
            contexts = [cls.get("classroom") for cls in student["view"]["classes"]]
            self.assertTrue(any(contexts))
            trend = student["class_trends"]["Course 1"]["pct_history"]
            self.assertGreaterEqual(len(trend), 2)
            self.assertLessEqual(len(trend), scraper.PCT_HISTORY_UI_POINTS)

    def test_section_log_has_counts_only(self):
        self.assertNotIn("Kid", self.log)
        self.assertNotIn("Homework", self.log)
        self.assertIn("view=", self.log)
        self.assertIn("assignments_by_class=", self.log)


class PersistKeepsTheScrapeTests(unittest.TestCase):
    def test_the_posted_body_is_fitted_and_the_scrape_object_is_not(self):
        data, history = _worst_case()
        out = Path("/tmp/aeries-payload-budget-grades.json")
        try:
            with patch.object(scraper, "OUTPUT_FILE", out), \
                 patch.object(scraper, "publish_family_data") as publish:
                scraper.persist_grades(data, history)
            posted = publish.call_args.kwargs["latest"]
            self.assertLessEqual(json_chars(posted), scraper.FAMILY_LATEST_TARGET_CHARS)
            self.assertNotIn("classroom", posted["students"][0])
            self.assertIn("export_body", data["students"][0]["classroom"])
            self.assertIn("classroom", data["students"][0]["assignments_by_class"][0]["assignments"][0])
            self.assertEqual(len(history["students"]["1"]["snapshots"]), HISTORY_DAYS)
            saved = json.loads(out.read_text())
            self.assertIn("classroom", saved["students"][0])
        finally:
            out.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
