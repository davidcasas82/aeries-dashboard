"""Published latest stays under 860,000 when the gradebook is 2x and 3x today's rows.

Production section sizes on 2026-12-07, both students together, 228 gradebook
rows: view 391,126, assignments_by_class 184,075, classroom 262,935. The view
was that large because every raw row was copied into it. This test grows the
row count, not a Classroom filler string.
"""
import copy
import unittest
from datetime import datetime
from unittest.mock import patch

import scraper
import work_doc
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
                self.assertNotIn("glance", student["view"])
                self.assertIn("insight_facts", student)
                self.assertTrue(student["since_yesterday"])
                for cls in student["view"]["classes"]:
                    for row in cls.get("assignments") or []:
                        got += 1
                        self.assertTrue(row.get("description"))
                        self.assertTrue(row.get("due_date"))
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


class ModularWorkDocTests(unittest.TestCase):
    def test_3x_spring_work_doc_stays_under_budget_and_keeps_rich_fields(self):
        data = _payload(3)
        # Enrich one row with full Classroom metadata (topic, rubric, materials with url, >600-char instructions, history)
        sample_row = data["students"][0]["assignments_by_class"][0]["assignments"][0]
        sample_row["classroom"] = {
            "id": "rich-1",
            "link": "https://classroom.google.com/c/course/a/rich-1",
            "state": "TURNED_IN",
            "state_label": "Turned in",
            "late": True,
            "turned_in_on": "2026-12-07",
            "topic": "Unit 4: Kinematics",
            "instructions": "Explain your reasoning step by step. " * 30,
            "rubric": [
                {"title": "Work shown", "max_points": 4},
                {"title": "Accuracy", "max_points": 6},
            ],
            "materials": [
                {"kind": "drive", "title": "Lab Guide", "url": "https://drive.google.com/file/d/abc/view"},
            ],
        }
        data["students"][0]["classroom"]["courses"][0]["items"].append({
            "id": "rich-1",
            "type": "assignment",
            "title": sample_row["description"],
            "topic": "Unit 4: Kinematics",
            "instructions": "Explain your reasoning step by step. " * 30,
            "materials": [
                {"kind": "drive", "title": "Lab Guide", "url": "https://drive.google.com/file/d/abc/view"},
            ],
            "rubric": {
                "criteria": [
                    {"title": "Work shown", "max_points": 4},
                    {"title": "Accuracy", "max_points": 6},
                ],
            },
            "submission": {
                "state": "TURNED_IN",
                "state_label": "Turned in",
                "turned_in_on": "2026-12-07",
                "late": True,
                "history": [{"kind": "state", "on": "2026-12-07", "state": "TURNED_IN"}],
            },
        })

        doc = work_doc.build_work_doc(data["students"], today=TODAY)
        size, _trimmed = work_doc.fit_work_doc(doc)
        self.assertLessEqual(size, work_doc.WORK_DOC_TARGET_CHARS)
        self.assertLessEqual(size, work_doc.WORK_DOC_MAX_CHARS)

        # Verify both upcoming and done items exist across full horizon
        buckets = {item["bucket"] for st in doc["students"] for item in st["items"]}
        self.assertIn("upcoming", buckets)
        self.assertIn("done", buckets)

        # Verify rich fields on the enriched item
        rich = next(
            it for it in doc["students"][0]["items"]
            if it["title"] == sample_row["description"] and it.get("topic") == "Unit 4: Kinematics"
        )
        self.assertEqual(rich["topic"], "Unit 4: Kinematics")
        self.assertEqual(rich["rubric"], [{"title": "Work shown", "max_points": 4}, {"title": "Accuracy", "max_points": 6}])
        self.assertEqual(rich["materials"], [{"kind": "drive", "title": "Lab Guide", "url": "https://drive.google.com/file/d/abc/view"}])
        self.assertLessEqual(len(rich["instructions"]), work_doc.WORK_INSTRUCTIONS_MAX_CHARS)
        self.assertEqual(rich["submission"]["state"], "TURNED_IN")
        self.assertEqual(rich["turned_in_on"], "2026-12-07")
        self.assertTrue(rich["late"])
        self.assertIn("history", rich)
        self.assertEqual(rich["history"]["turned_in_on"], "2026-12-07")

    def test_publish_work_doc_puts_to_v1_docs_aeries_work(self):
        data = _payload(1)
        calls = []

        def fake_request(method, path, token, payload=None):
            calls.append((method, path, payload))
            if method == "GET":
                return {"doc": {}, "version": 3}
            return {"ok": True, "version": 4}

        with patch.object(scraper, "family_data_configured", return_value=True), \
             patch.object(scraper, "family_unlock", return_value="tok"), \
             patch.object(scraper, "family_request", side_effect=fake_request):
            doc = scraper.publish_work_doc(data["students"], today=TODAY)

        self.assertIsNotNone(doc)
        puts = [call for call in calls if call[0] == "PUT"]
        self.assertEqual(puts[-1][1], "/v1/docs/aeries/work")
        self.assertEqual(puts[-1][2]["version"], 3)
        self.assertEqual(calls[-1][0], "GET")
        self.assertEqual(calls[-1][1], "/v1/docs/aeries/work")

    def test_failed_carried_student_keeps_previous_work_doc_classroom_items(self):
        # First run: both students succeed with full Classroom blocks and Classroom-only items
        full = _payload(1)
        full["students"][1]["classroom"]["courses"][0]["items"].append({
            "id": "cr-only-99",
            "type": "assignment",
            "title": "Classroom-Only Study Guide",
            "topic": "Finals Prep",
            "due": "2026-12-18T15:00:00.000Z",
            "instructions": "Complete sections 1-3 before Friday.",
            "materials": [{"kind": "drive", "title": "Study Guide PDF", "url": "https://drive.google.com/file/d/sg/view"}],
            "submission": {"state": "CREATED", "state_label": "Assigned", "late": False},
        })
        existing_work = work_doc.build_work_doc(full["students"], today=TODAY)

        # Next run: student 1 scrapes fresh; student 2 fails and is carried forward from slim published latest
        slim_published = scraper.family_publish_payload(full, today=TODAY)
        carried_s2 = slim_published["students"][1]
        self.assertNotIn("classroom", carried_s2)

        fresh_s1 = copy.deepcopy(full["students"][0])
        fresh_s1["assignments_by_class"][0]["assignments"][0]["description"] = "Fresh Homework S1"

        calls = []

        def fake_request(method, path, token, payload=None):
            calls.append((method, path, payload))
            if method == "GET" and path == "/v1/docs/aeries/work":
                return {"doc": existing_work, "version": 7}
            if method == "GET":
                return {"doc": {}, "version": 1}
            return {"ok": True, "version": 8}

        with patch.object(scraper, "family_data_configured", return_value=True), \
             patch.object(scraper, "family_unlock", return_value="tok"), \
             patch.object(scraper, "family_request", side_effect=fake_request):
            doc = scraper.publish_work_doc([fresh_s1, carried_s2], today=TODAY, failed_sns={"2"})

        s1_titles = {it["title"] for it in doc["students"][0]["items"]}
        self.assertIn("Fresh Homework S1", s1_titles)

        s2_items = doc["students"][1]["items"]
        cr_only = [it for it in s2_items if it["title"] == "Classroom-Only Study Guide"]
        self.assertEqual(len(cr_only), 1)
        self.assertEqual(cr_only[0]["topic"], "Finals Prep")
        self.assertEqual(cr_only[0]["materials"][0]["url"], "https://drive.google.com/file/d/sg/view")
        puts = [call for call in calls if call[0] == "PUT"]
        self.assertEqual(puts[-1][2]["version"], 7)


if __name__ == "__main__":
    unittest.main()
