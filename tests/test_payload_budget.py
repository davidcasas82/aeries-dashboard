"""Published latest stays under 860,000 when the gradebook is 2x and 3x today's rows.

Production section sizes on 2026-12-07, both students together, 228 gradebook
rows: view 391,126, assignments_by_class 184,075, classroom 262,935. The view
was that large because every raw row was copied into it. This test grows the
row count, not a Classroom filler string.
"""
import copy
import unittest
from datetime import datetime

import scraper
from classroom import json_chars


TODAY = datetime(2026, 12, 8)
# Today's fall gradebook, both students.
BASE_COUNTS = (106, 122)
RAW_TARGET = 184_075
CLASSROOM_TARGET = 262_935


def _row(index):
    """About the same JSON size as a stored gradebook row (184,075 / 228)."""
    row = {
        "number": str((index % 40) + 1),
        "description": f"Homework set {index:03d}",
        "category": "Homework",
        "score_raw": "8.5 / 10",
        "points_earned": 8.5,
        "points_possible": 10,
        "percentage": 85.0,
        # Not copied onto the view. Brings the raw row up to the stored average.
        "correct_raw": "x" * 250,
        "correct_earned": 17,
        "correct_possible": 20,
        "comment": "Nice work" if index % 17 == 0 else "",
        "documents": "",
        "date_assigned": "08/20/2026",
        "date_completed": "08/21/2026",
        "due_date": "09/15/2026" if index % 11 else "01/15/2027",
        "grading_complete": True,
        "extra_credit": False,
        "aeries_missing": False,
        "counts_toward_grade": True,
    }
    if index % 4 == 0:
        row["points_earned"] = None
        row["score_raw"] = ""
        row["percentage"] = None
        row["date_completed"] = ""
        row["classroom"] = {
            "id": f"item-{index}",
            "link": "https://classroom.google.com/c/course/a/item",
            "state": "TURNED_IN" if index % 8 == 0 else "CREATED",
            "state_label": "Turned in" if index % 8 == 0 else "Assigned",
            "late": False,
            "turned_in_on": "2026-09-15" if index % 8 == 0 else "",
            "instructions": "Show the steps for every problem in this set.",
            "description": "Practice set for the week",
            "excerpt": "Show the steps.",
            "grade_category": "Homework",
            "rubric": [
                {"title": "Work shown", "max_points": 4},
                {"title": "Complete", "max_points": 6},
            ],
            "materials": [{"kind": "drive", "title": "Notes"}],
        }
    return row


def _classroom(chars, course):
    """A real course-item block near the stored Classroom size, not one filler string."""
    item = {
        "id": "0",
        "type": "assignment",
        "title": "Class note",
        "description": "Read the section and write the definitions.",
        "due": "2026-12-01T15:00:00.000Z",
    }
    items = []
    block = {
        "captured_at": "2026-12-07T23:00:00.000Z",
        "courses": [{
            "id": "c1",
            "name": course,
            "aeries_period": 1,
            "aeries_course_name": course,
            "items": items,
        }],
    }
    i = 0
    while json_chars(block) < chars:
        items.append(dict(item, id=str(i)))
        i += 1
    return block


def _student(index, n_assignments, classroom_chars):
    per, extra = divmod(n_assignments, 7)
    classes = []
    groups = []
    cursor = 0
    for period in range(1, 10):
        name = f"Course {period}"
        classes.append({
            "period": period,
            "course_name": name,
            "teacher": "Teacher",
            "percent": "88" if period <= 7 else "",
            "mark": "B" if period <= 7 else "",
            "counted_insight": {
                "layout": "percent_of_grade",
                "categories": [{"name": "Homework", "weight_pct": 100}],
            } if period <= 7 else None,
        })
        if period > 7:
            continue
        count = per + (extra if period == 7 else 0)
        groups.append({
            "class_name": name,
            "period": period,
            "term": "fall",
            "assignments": [_row(cursor + offset) for offset in range(count)],
        })
        cursor += count
    student = {
        "sn": str(index),
        "name": f"Kid {index}",
        "school_code": "1",
        "classes": classes,
        "assignments_by_class": groups,
        "attendance": {"absences": 0, "tardies": 0},
        "since_yesterday": "Course 1 is up 2 points.",
        "insight_facts": {"as_of": "2026-12-08", "facts": [{"id": "next:course1"}]},
        "classroom": _classroom(classroom_chars, "Course 1"),
    }
    scraper.attach_student_view(student)
    return student


def _payload(scale):
    counts = tuple(n * scale for n in BASE_COUNTS)
    # Split the stored Classroom size across the two students the way it was.
    rooms = (int(CLASSROOM_TARGET * 0.58), CLASSROOM_TARGET - int(CLASSROOM_TARGET * 0.58))
    students = [
        _student(i + 1, count, room)
        for i, (count, room) in enumerate(zip(counts, rooms))
    ]
    return {
        "last_updated": "2026-12-08T00:00:00+00:00",
        "district": "Tustin USD",
        "portal_url": "https://example.invalid",
        "students": students,
        "summer_break": False,
    }


class ViewBoundTests(unittest.TestCase):
    def test_one_x_sections_match_the_stored_payload(self):
        data = _payload(1)
        raw = sum(json_chars(s["assignments_by_class"]) for s in data["students"])
        room = sum(json_chars(s["classroom"]) for s in data["students"])
        self.assertAlmostEqual(raw, RAW_TARGET, delta=RAW_TARGET * 0.15)
        self.assertAlmostEqual(room, CLASSROOM_TARGET, delta=CLASSROOM_TARGET * 0.15)
        rows = sum(
            len(a)
            for s in data["students"]
            for g in s["assignments_by_class"]
            for a in [g["assignments"]]
        )
        self.assertEqual(rows, sum(BASE_COUNTS))

    def test_published_size_stays_under_the_target_at_2x_and_3x(self):
        self.assertEqual(scraper.FAMILY_LATEST_MAX_CHARS, 900_000)
        self.assertEqual(scraper.FAMILY_LATEST_TARGET_CHARS, 860_000)
        for scale in (2, 3):
            data = _payload(scale)
            expected = sum(n * scale for n in BASE_COUNTS)
            size = scraper.fit_payload_for_family_data(data, today=TODAY)
            self.assertLessEqual(size, scraper.FAMILY_LATEST_TARGET_CHARS)
            got = 0
            for student in data["students"]:
                self.assertNotIn("classroom", student)
                self.assertIn("insight_facts", student)
                self.assertTrue(student["since_yesterday"])
                for cls in student["view"]["classes"]:
                    for row in cls.get("assignments") or []:
                        got += 1
                        self.assertTrue(row.get("description"))
                        self.assertTrue(row.get("due_date"))
                work = [
                    item
                    for card in student["view"]["glance"]["standing"]
                    for item in (card.get("drawer") or {}).get("work") or []
                ]
                self.assertGreater(len(work), 0)
                self.assertIn("B", [c.get("mark") for c in student["classes"]])
            self.assertEqual(got, expected)

    def test_empty_view_classes_does_not_slim_the_gradebook(self):
        stamp = {"instructions": "Show the steps.", "state": "CREATED"}
        student = {
            "sn": "1",
            "view": {"classes": []},
            "classroom": {"courses": [{"items": [{"title": "Keep"}]}]},
            "assignments_by_class": [{
                "class_name": "Course 1",
                "period": 1,
                "term": "fall",
                "assignments": [{
                    "description": "Homework set 001",
                    "points_earned": 8,
                    "points_possible": 10,
                    "classroom": dict(stamp),
                }],
            }],
        }
        data = {"students": [student]}
        scraper.fit_payload_for_family_data(data, today=TODAY)
        kept = data["students"][0]
        self.assertEqual(kept["classroom"]["courses"][0]["items"][0]["title"], "Keep")
        self.assertEqual(kept["assignments_by_class"][0]["assignments"][0]["classroom"], stamp)


class SnapshotCapTests(unittest.TestCase):
    """One history snapshot, per student, with the score maps kept.

    family-data rejects a snapshot over 20,000 JSON chars. The fitter starts
    dropping scores at 19,000, so a 3x gradebook has to land under that with
    the maps still complete.
    """

    def test_a_3x_gradebook_snapshot_keeps_every_score_under_the_cap(self):
        self.assertEqual(scraper.FAMILY_LATEST_MAX_CHARS, 900_000)
        self.assertEqual(scraper.FAMILY_LATEST_TARGET_CHARS, 860_000)
        sizes = []
        for count in (BASE_COUNTS[0] * 3, BASE_COUNTS[1] * 3):
            student = _student(1, count, 1000)
            snap = scraper.build_student_snapshot(student, [], include_items=True)
            snap["since_yesterday"] = "Course 1 is up 2 points."
            snap["change_note_date"] = snap["date"]
            snap["change_events"] = [{
                "type": "marked",
                "class_name": "Course 1",
                "title": "Homework set 001",
                "due": "2026-09-15",
            }]
            for row in snap["classes"].values():
                row["missing_count"] = 8
                row["missing_names"] = [f"Missing homework {i}" for i in range(8)]
            size = scraper.snapshot_json_chars(snap)
            sizes.append(size)
            scored = sum(len(row.get("scores") or {}) for row in snap["classes"].values())
            self.assertGreater(scored, count // 2)
            self.assertLess(size, 20_000, sizes)
            self.assertLess(size, scraper.SNAPSHOT_MAX_CHARS, sizes)
            self.assertEqual(scraper.fit_snapshot_scores(copy.deepcopy(snap)), 0)
        # Room to spare: the larger snapshot stays at least 4,000 under the cap.
        self.assertLess(max(sizes), 16_000, sizes)


if __name__ == "__main__":
    unittest.main()
