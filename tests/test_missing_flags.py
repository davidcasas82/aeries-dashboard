import io
import sys
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest import mock

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import scraper  # noqa: E402
import work_doc  # noqa: E402


DUE = "12/01/2026"
TODAY = datetime(2026, 12, 14)
LINK = (
    '<a class="MissingAssignment" '
    'href="Widgets/ClassSummary/RedirectToGradebook?GradebookNumber=100'
    '&amp;Missing=1&amp;Term=F&amp;CDS=1&amp;SC=1"><span>4</span></a>'
)


def _row(number, title, due, score=""):
    number_cell = f"{number}<br>Date Assigned: 11/03/2026" if number else "Date Assigned: 11/03/2026"
    return f"""
    <tr class="assignment-info">
      <td>{number_cell}</td>
      <td>{title}</td>
      <td>Labs</td>
      <td>{score}</td>
      <td></td><td>/</td><td>10</td>
      <td></td><td></td><td></td><td></td>
      <td></td><td></td><td></td>
      <td>{due}</td>
      <td></td>
      <td></td>
    </tr>
    """


def _table(rows):
    return "<table>" + "".join(rows) + "</table>"


def _parse(rows):
    return scraper.parse_assignment_rows(BeautifulSoup(_table(rows), "html.parser"))


def _physics(assignments, count=4, html=LINK):
    return (
        [{
            "period": 1,
            "course_name": "Physics",
            "missing_count": count,
            "missing_assignments": html,
        }],
        [{
            "class_name": "Physics",
            "period": 1,
            "assignments": assignments,
        }],
    )


class MissingListTests(unittest.TestCase):
    def test_link_text_still_sets_the_class_count(self):
        count = scraper.aeries_missing_count({
            "missing_count": 0,
            "missing_assignments": LINK,
        })
        self.assertEqual(count, 4)

    def test_filtered_list_flags_the_same_count_by_assignment_number(self):
        titles = [f"Lab check {n}" for n in range(1, 5)]
        rows = [_row(n, title, DUE) for n, title in enumerate(titles, start=1)]
        rows.append(_row(5, "Warmup sheet", DUE, "10 / 10"))
        assignments = _parse(rows)
        classes, groups = _physics(assignments)
        session = mock.Mock()
        session.get.return_value = _Response(200, _table(rows[:4]), scraper.BASE_URL + "/student/GradebookDetails.aspx")
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        text = out.getvalue()
        flagged = [row["description"] for row in assignments if row["aeries_missing"]]
        picked = scraper.select_missing_assignments(assignments, classes[0], TODAY)
        self.assertEqual(flagged, titles)
        self.assertEqual([row["description"] for row in picked], titles)
        self.assertEqual(assignments[4]["aeries_missing"], False)
        self.assertNotIn("::warning::", text)
        url = session.get.call_args.args[0]
        self.assertIn("RedirectToGradebook", url)
        self.assertIn("Missing=1", url)
        self.assertNotIn("Lab check", text)

    def test_name_and_due_date_match_when_the_number_does_not(self):
        assignments = _parse([_row(2, "Lab check 2", DUE), _row(3, "Warmup sheet", DUE)])
        listed = _parse([_row("", "Lab check 2", DUE)])
        classes, groups = _physics(assignments, count=1, html=LINK.replace(">4<", ">1<"))
        session = mock.Mock()
        session.get.return_value = _Response(200, _table([_row("", "Lab check 2", DUE)]), "https://example.test/list")
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        text = out.getvalue()
        self.assertIn(
            "missing check: student ? class 1/1 aeries_count=1 link_count=1 listed=1 flagged=1",
            text,
        )
        self.assertNotIn("::warning::", text)
        self.assertEqual(
            [(row["description"], row["aeries_missing"]) for row in assignments],
            [("Lab check 2", True), ("Warmup sheet", False)],
        )
        self.assertEqual(listed[0]["number"], "")

    def test_a_short_list_warns_with_the_class_name_only(self):
        titles = [f"Lab check {n}" for n in range(1, 5)]
        assignments = _parse([_row(n, title, DUE) for n, title in enumerate(titles, start=1)])
        classes, groups = _physics(assignments)
        session = mock.Mock()
        session.get.return_value = _Response(
            200,
            _table([_row(1, "Lab check 1", DUE), _row(2, "Lab check 2", DUE)]),
            "https://example.test/list",
        )
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        text = out.getvalue()
        self.assertIn("::warning::missing assignments for class 1/1: flagged 2 of 4", text)
        self.assertNotIn("Physics", text)
        for title in titles:
            self.assertNotIn(title, text)
        self.assertEqual(
            [row["description"] for row in assignments if row["aeries_missing"]],
            ["Lab check 1", "Lab check 2"],
        )

    def test_a_page_longer_than_the_count_flags_nothing(self):
        assignments = _parse([_row(n, f"Lab check {n}", DUE) for n in range(1, 5)])
        classes, groups = _physics(assignments)
        listed = [_row(n, f"Lab check {n}", DUE) for n in range(1, 7)]
        session = mock.Mock()
        session.get.return_value = _Response(200, _table(listed), "https://example.test/list")
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        self.assertIn("::warning::missing assignments for class 1/1: flagged 0 of 4", out.getvalue())
        self.assertTrue(all(row["aeries_missing"] is False for row in assignments))
        picked = scraper.select_missing_assignments(assignments, classes[0], TODAY)
        self.assertEqual(picked, [])

    def test_a_colliding_number_with_a_different_name_flags_nothing(self):
        assignments = _parse([_row(1, "Lab check 1", DUE)])
        classes, groups = _physics(assignments, count=1, html=LINK.replace(">4<", ">1<"))
        session = mock.Mock()
        session.get.return_value = _Response(
            200,
            _table([_row(1, "Warmup sheet", DUE)]),
            scraper.BASE_URL + "/student/GradebookDetails.aspx",
        )
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        text = out.getvalue()
        self.assertFalse(assignments[0]["aeries_missing"])
        self.assertIn("a list number did not match the assignment name", text)
        self.assertNotIn("Lab check", text)
        self.assertNotIn("Warmup sheet", text)

    def test_a_disagreeing_number_falls_through_to_the_name_and_due_date(self):
        assignments = _parse([
            _row(1, "Lab check 1", DUE),
            _row(9, "Warmup sheet", DUE),
        ])
        classes, groups = _physics(assignments, count=1, html=LINK.replace(">4<", ">1<"))
        session = mock.Mock()
        session.get.return_value = _Response(
            200,
            _table([_row(1, "Warmup sheet", DUE)]),
            scraper.BASE_URL + "/student/GradebookDetails.aspx",
        )
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        self.assertEqual(
            [(row["description"], row["aeries_missing"]) for row in assignments],
            [("Lab check 1", False), ("Warmup sheet", True)],
        )
        self.assertIn("a list number did not match the assignment name", out.getvalue())

    def test_a_malformed_link_warns_and_flags_nothing(self):
        assignments = _parse([_row(1, "Lab check 1", DUE)])
        html = '<a class="MissingAssignment" href="http://[::1?Missing=1"><span>1</span></a>'
        classes, groups = _physics(assignments, count=1, html=html)
        session = mock.Mock()
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        session.get.assert_not_called()
        self.assertFalse(assignments[0]["aeries_missing"])
        self.assertIn("::warning::missing assignments for class 1/1: flagged 0 of 1", out.getvalue())
        self.assertNotIn("Physics", out.getvalue())

    def test_a_link_on_another_host_warns_and_flags_nothing(self):
        assignments = _parse([_row(1, "Lab check 1", DUE)])
        html = (
            '<a class="MissingAssignment" '
            'href="https://evil.example/Widgets/ClassSummary/RedirectToGradebook?Missing=1">'
            '<span>1</span></a>'
        )
        classes, groups = _physics(assignments, count=1, html=html)
        session = mock.Mock()
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        session.get.assert_not_called()
        self.assertFalse(assignments[0]["aeries_missing"])
        self.assertIn("::warning::missing assignments for class 1/1: flagged 0 of 1", out.getvalue())
        self.assertNotIn("Physics", out.getvalue())
        self.assertNotIn("evil.example", out.getvalue())

    def test_log_lines_do_not_contain_fixture_titles(self):
        class_titles = ["First Course", "Second Course"]
        assignment_titles = ["Item Alpha", "Item Beta", "Item Gamma"]
        assignments = _parse([
            _row(1, assignment_titles[0], DUE),
            _row(2, assignment_titles[1], DUE),
        ])
        classes = [
            {
                "period": 1,
                "course_name": class_titles[0],
                "missing_count": 1,
                "missing_assignments": LINK.replace(">4<", ">1<"),
            },
            {
                "period": 2,
                "course_name": class_titles[1],
                "missing_count": 0,
                "missing_assignments": "",
            },
        ]
        groups = [
            {"class_name": class_titles[0], "period": 1, "assignments": assignments},
            {"class_name": class_titles[1], "period": 2, "assignments": []},
        ]
        session = mock.Mock()
        session.get.return_value = _Response(
            200,
            _table([_row(1, assignment_titles[2], DUE)]),
            scraper.BASE_URL + "/student/GradebookDetails.aspx",
        )
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        text = out.getvalue()
        self.assertIn("::warning::missing assignments for class 1/2: flagged 0 of 1", text)
        self.assertIn(
            "::warning::missing assignments for class 1/2: "
            "a list number did not match the assignment name",
            text,
        )
        for title in class_titles + assignment_titles:
            self.assertNotIn(title, text)

    def test_widget_count_without_a_list_does_not_flag_rows(self):
        assignments = _parse([_row(1, "Lab check 1", DUE)])
        classes, groups = _physics(
            assignments,
            count=4,
            html='<span class="NonMissingAssignment">0</span>',
        )
        session = mock.Mock()
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups)
        session.get.assert_not_called()
        self.assertFalse(assignments[0]["aeries_missing"])
        self.assertIn("::warning::missing assignments for class 1/1: flagged 0 of 4", out.getvalue())

    def test_zero_count_without_link_text_flags_the_list_into_the_work_doc(self):
        titles = [f"Lab check {n}" for n in range(1, 5)]
        rows = [_row(n, title, DUE) for n, title in enumerate(titles, start=1)]
        rows.append(_row(5, "Warmup sheet", DUE, "10 / 10"))
        assignments = _parse(rows)
        html = (
            '<a class="MissingAssignment" '
            'href="Widgets/ClassSummary/RedirectToGradebook?GradebookNumber=100'
            '&amp;Missing=1&amp;Term=F"><span></span></a>'
        )
        parsed = scraper.parse_class_summary([{
            "Period": 4,
            "CourseName": "Lab Course",
            "NumMissingAssignments": 0,
            "MissingAssignments": html,
        }])
        self.assertEqual(parsed[0]["missing_count"], 0)
        classes = [
            {"period": n, "course_name": f"Course {n}", "missing_count": 0, "missing_assignments": ""}
            for n in (1, 2, 3)
        ]
        classes.append(parsed[0])
        classes.extend(
            {"period": n, "course_name": f"Course {n}", "missing_count": 0, "missing_assignments": ""}
            for n in range(5, 10)
        )
        groups = [{
            "class_name": "4- Lab Course",
            "period": 4,
            "assignments": assignments,
        }]
        session = mock.Mock()
        session.get.return_value = _Response(
            200,
            _table(rows[:4]),
            scraper.BASE_URL + "/student/GradebookDetails.aspx",
        )
        with redirect_stdout(io.StringIO()) as out:
            checks = scraper.apply_missing_flags(session, classes, groups, student_index=2)
        text = out.getvalue()
        self.assertEqual(session.get.call_count, 1)
        self.assertEqual(
            [row["description"] for row in assignments if row["aeries_missing"]],
            titles,
        )
        self.assertFalse(assignments[4]["aeries_missing"])
        self.assertIn(
            "missing check: student 2 class 4/9 "
            "aeries_count=0 link_count=0 listed=4 flagged=4",
            text,
        )
        self.assertIn("missing check: student 2 total flagged=4", text)
        self.assertNotIn("::warning::", text)
        for secret in ["Lab Course", "Warmup sheet", *titles, "Course 1"]:
            self.assertNotIn(secret, text)

        student = {
            "sn": "s2",
            "name": "Student 2",
            "classes": classes,
            "assignments_by_class": groups,
        }
        doc = work_doc.build_work_doc([student], today=TODAY)
        missing = [item for item in doc["students"][0]["items"] if item["bucket"] == "missing"]
        self.assertEqual(sorted(item["title"] for item in missing), titles)
        self.assertEqual(len(missing), 4)

        remote = {"doc": doc, "version": 1}

        def fake_request(method, path, token, payload=None):
            self.assertEqual(method, "GET")
            self.assertEqual(path, scraper.WORK_DOC_PATH)
            self.assertEqual(token, "tok")
            return remote

        with redirect_stdout(io.StringIO()) as out, mock.patch.object(
            scraper, "family_request", side_effect=fake_request
        ):
            scraper.log_missing_readback("tok", [student], [{
                "student_index": 2,
                "student_pos": 1,
                "classes": checks,
            }])
        readback = out.getvalue()
        self.assertIn("missing readback: student 2 class 4/9 bucket=4", readback)
        self.assertIn("missing readback: student 2 total bucket=4", readback)
        self.assertNotIn("::warning::", readback)
        for secret in ["Lab Course", "s2", "Student 2", *titles]:
            self.assertNotIn(secret, readback)

        for item in doc["students"][0]["items"]:
            if item["bucket"] == "missing":
                item["bucket"] = "upcoming"
        with redirect_stdout(io.StringIO()) as out, mock.patch.object(
            scraper, "family_request", return_value=remote
        ):
            scraper.log_missing_readback("tok", [student], [{
                "student_index": 2,
                "student_pos": 1,
                "classes": checks,
            }])
        warned = out.getvalue()
        self.assertIn(
            "::warning::missing readback: student 2 class 4/9 listed=4 bucket=0",
            warned,
        )
        for secret in ["Lab Course", "s2", "Student 2", *titles]:
            self.assertNotIn(secret, warned)

    def test_every_class_for_both_students_is_flagged_and_totaled(self):
        """A zero count on every class still flags each list. Totals are per student."""

        def link(number):
            return (
                '<a class="MissingAssignment" '
                f'href="Widgets/ClassSummary/RedirectToGradebook?GradebookNumber={number}'
                '&amp;Missing=1"><span></span></a>'
            )

        def schedule(specs):
            classes = []
            groups = []
            pages = {}
            for period, count, titles in specs:
                rows = [_row(n, title, DUE) for n, title in enumerate(titles, start=1)]
                classes.append({
                    "period": period,
                    "course_name": f"Course {period}",
                    "missing_count": 0,
                    "missing_assignments": link(period) if count else "",
                })
                groups.append({
                    "class_name": f"{period}- Course {period}",
                    "period": period,
                    "assignments": _parse(rows),
                })
                if count:
                    pages[str(period)] = _table(rows)
            return classes, groups, pages

        # Student 1: two classes with lists, one class with no link.
        first_classes, first_groups, first_pages = schedule([
            (1, 2, ["Lab check 1", "Lab check 2"]),
            (2, 1, ["Lab check 3"]),
            (3, 0, []),
        ])
        # Student 2: a different class, also stored as count 0.
        second_classes, second_groups, second_pages = schedule([
            (1, 4, [f"Lab check {n}" for n in range(1, 5)]),
        ])

        def fetch(pages):
            def _get(url, allow_redirects=True, timeout=None):
                number = url.rsplit("GradebookNumber=", 1)[-1].split("&", 1)[0]
                return _Response(200, pages[number], scraper.BASE_URL + "/student/GradebookDetails.aspx")
            session = mock.Mock()
            session.get.side_effect = _get
            return session

        with redirect_stdout(io.StringIO()) as out:
            first_checks = scraper.apply_missing_flags(
                fetch(first_pages), first_classes, first_groups, student_index=1
            )
        first_log = out.getvalue()
        self.assertIn(
            "missing check: student 1 class 1/3 aeries_count=0 link_count=0 listed=2 flagged=2",
            first_log,
        )
        self.assertIn(
            "missing check: student 1 class 2/3 aeries_count=0 link_count=0 listed=1 flagged=1",
            first_log,
        )
        self.assertIn(
            "missing check: student 1 class 3/3 aeries_count=0 link_count=0 listed=0 flagged=0",
            first_log,
        )
        self.assertIn("missing check: student 1 total flagged=3", first_log)
        self.assertNotIn("::warning::", first_log)
        for secret in ["Course", "Lab check"]:
            self.assertNotIn(secret, first_log)

        with redirect_stdout(io.StringIO()) as out:
            second_checks = scraper.apply_missing_flags(
                fetch(second_pages), second_classes, second_groups, student_index=2
            )
        second_log = out.getvalue()
        self.assertIn(
            "missing check: student 2 class 1/1 aeries_count=0 link_count=0 listed=4 flagged=4",
            second_log,
        )
        self.assertIn("missing check: student 2 total flagged=4", second_log)
        self.assertNotIn("Course", second_log)
        self.assertNotIn("Lab check", second_log)

        students = [
            {"sn": "s1", "name": "Student 1", "classes": first_classes, "assignments_by_class": first_groups},
            {"sn": "s2", "name": "Student 2", "classes": second_classes, "assignments_by_class": second_groups},
        ]
        doc = work_doc.build_work_doc(students, today=TODAY)
        buckets = [
            sum(1 for item in student["items"] if item["bucket"] == "missing")
            for student in doc["students"]
        ]
        self.assertEqual(buckets, [3, 4])

        remote = {"doc": doc, "version": 1}
        with redirect_stdout(io.StringIO()) as out, mock.patch.object(
            scraper, "family_request", return_value=remote
        ):
            scraper.log_missing_readback("tok", students, [
                {"student_index": 1, "student_pos": 1, "classes": first_checks},
                {"student_index": 2, "student_pos": 2, "classes": second_checks},
            ])
        readback = out.getvalue()
        self.assertIn("missing readback: student 1 total bucket=3", readback)
        self.assertIn("missing readback: student 2 total bucket=4", readback)
        self.assertNotIn("::warning::", readback)
        for secret in ["Course", "Lab check", "s1", "s2", "Student"]:
            self.assertNotIn(secret, readback)

    def test_a_scored_page_is_not_treated_as_the_missing_list_when_the_count_is_zero(self):
        assignments = _parse([
            _row(1, "Lab check 1", DUE),
            _row(2, "Warmup sheet", DUE, "10 / 10"),
        ])
        html = (
            '<a href="Widgets/ClassSummary/RedirectToGradebook?Missing=1">'
            '<span class="MissingAssignment"></span></a>'
        )
        classes, groups = _physics(assignments, count=0, html=html)
        session = mock.Mock()
        session.get.return_value = _Response(
            200,
            _table([
                _row(1, "Lab check 1", DUE),
                _row(2, "Warmup sheet", DUE, "10 / 10"),
            ]),
            scraper.BASE_URL + "/student/GradebookDetails.aspx",
        )
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups, student_index=1)
        text = out.getvalue()
        self.assertTrue(all(row["aeries_missing"] is False for row in assignments))
        self.assertIn("listed page was not a missing list", text)
        self.assertIn("aeries_count=0 link_count=0 listed=2 flagged=0", text)
        self.assertNotIn("Physics", text)
        self.assertNotIn("Lab check", text)

    def test_fetch_cap_stops_further_missing_list_requests(self):
        html = LINK.replace(">4<", ">1<")
        classes = [
            {
                "period": n,
                "course_name": f"Course {n}",
                "missing_count": 1,
                "missing_assignments": html,
            }
            for n in range(1, 14)
        ]
        groups = []
        session = mock.Mock()
        session.get.return_value = _Response(
            200,
            _table([_row(1, "Lab check 1", DUE)]),
            scraper.BASE_URL + "/student/GradebookDetails.aspx",
        )
        with redirect_stdout(io.StringIO()) as out:
            scraper.apply_missing_flags(session, classes, groups, student_index=1)
        self.assertEqual(session.get.call_count, scraper.MAX_MISSING_LIST_FETCHES)
        self.assertIn(
            f"::warning::missing list fetch cap {scraper.MAX_MISSING_LIST_FETCHES}",
            out.getvalue(),
        )
        self.assertNotIn("Course", out.getvalue())
        self.assertNotIn("Lab check", out.getvalue())


class _Response:
    def __init__(self, status, text, url):
        self.status_code = status
        self.text = text
        self.url = url
        self.headers = {"content-type": "text/html"}


class SlotIdentityTests(unittest.TestCase):
    def test_header_name_confirms_the_slot(self):
        pages = ['<header><h1 class="StudentName">Student 1</h1></header>']
        student = {"sn": "s1", "name": "Student 1"}
        classes = [{"course_name": "Physics"}]
        prior = {"classes": [{"course_name": "Lab"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(scraper.slot_identity_ok(pages, student, classes, prior))
        self.assertNotIn("s1", out.getvalue())
        self.assertNotIn("Student 1", out.getvalue())

    def test_class_set_confirms_when_the_header_is_absent(self):
        student = {"sn": "s1", "name": "Student 1"}
        classes = [{"course_name": "Physics"}, {"course_name": "Lab"}]
        prior = {"classes": [{"course_name": "Lab"}, {"course_name": "Physics"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(scraper.slot_identity_ok(["<html></html>"], student, classes, prior))
        self.assertEqual(out.getvalue(), "")

    def test_an_unrelated_header_number_does_not_reject_a_matching_class_set(self):
        pages = ['<header><span class="student-id">s9</span></header>']
        student = {"sn": "s1", "name": "Student 1"}
        classes = [{"course_name": "Lab"}]
        prior = {"classes": [{"course_name": "Lab"}]}
        others = [{"sn": "s2", "name": "Student 2"}]
        other_priors = [{"classes": [{"course_name": "Art"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, other_priors
                )
            )
        text = out.getvalue()
        self.assertNotIn("s1", text)
        self.assertNotIn("s2", text)
        self.assertNotIn("s9", text)
        self.assertNotIn("Student 1", text)
        self.assertNotIn("Student 2", text)
        self.assertIn("selector=span.student-id", text)
        self.assertIn("location=ignored", text)
        self.assertIn("equals_expected=false", text)
        self.assertIn("equals_other=false", text)
        self.assertNotIn("student identity header did not match this slot", text)

    def test_no_header_and_a_different_class_set_fails(self):
        student = {"sn": "s1", "name": "Student 1"}
        classes = [{"course_name": "Physics"}]
        prior = {"classes": [{"course_name": "Lab"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(scraper.slot_identity_ok(["<p>portal</p>"], student, classes, prior))
        self.assertIn("student identity class set did not match this slot", out.getvalue())
        self.assertNotIn("Student 1", out.getvalue())
        self.assertNotIn("s1", out.getvalue())

    def _portal_header(self, active, backpack=""):
        hidden = ""
        if backpack:
            hidden = (
                '<input id="ctl00_MainContent_txtBackpackStudentID" '
                f'type="hidden" value="{backpack}" />'
            )
        return f"""
        <div class="dropdown-toggle" id="StudentNameDropDown">
          <div class="LeftSide">
            <span class="StudentName">{active}</span>
            <span class="SchoolName">Sample School</span>
          </div>
          <div id="StudentNameDropDownMenu">
            <a class="StudentNameDropDownOption">
              <span class="StudentName">Kid A</span>
            </a>
            <a class="StudentNameDropDownOption">
              <span class="StudentName">Kid B</span>
            </a>
          </div>
        </div>
        <div id="AeriesFullPageStudentName">
          <span class="StudentName">{active}</span>
          <span class="SchoolName">Sample School</span>
        </div>
        <div class="student-id-grade">Grade 9</div>
        {hidden}
        """

    def test_active_label_confirms_when_the_header_container_includes_the_school(self):
        pages = [self._portal_header("Kid A")]
        student = {"sn": "s1", "name": "Kid A"}
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(scraper.slot_identity_ok(pages, student, classes, prior))
        text = out.getvalue()
        self.assertNotIn("Kid A", text)
        self.assertNotIn("Kid B", text)
        self.assertNotIn("s1", text)
        self.assertNotIn("Sample School", text)
        self.assertNotIn("Grade 9", text)

    def test_other_kids_label_fails_even_when_the_class_set_matches(self):
        pages = [self._portal_header("Kid B")]
        student = {"sn": "s1", "name": "Kid A"}
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(scraper.slot_identity_ok(pages, student, classes, prior))
        text = out.getvalue()
        self.assertNotIn("Kid A", text)
        self.assertNotIn("Kid B", text)
        self.assertNotIn("s1", text)

    def test_menu_list_does_not_confirm_the_other_kid(self):
        pages = ["""
        <div id="StudentNameDropDownMenu">
          <a class="StudentNameDropDownOption"><span class="StudentName">Kid A</span></a>
          <a class="StudentNameDropDownOption"><span class="StudentName">Kid B</span></a>
        </div>
        """]
        student = {"sn": "s1", "name": "Kid A"}
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        others = [{"sn": "s2", "name": "Kid B"}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self.assertNotIn("Kid A", text)
        self.assertNotIn("Kid B", text)
        self.assertNotIn("s1", text)
        self.assertNotIn("s2", text)

    def test_grade_line_is_not_a_student_id(self):
        pages = ['<div class="student-id-grade">Grade 9</div>']
        student = {"sn": "s1", "name": "Kid A"}
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(scraper.slot_identity_ok(pages, student, classes, prior))
        self.assertNotIn("Grade 9", out.getvalue())
        self.assertNotIn("s1", out.getvalue())

    def test_backpack_id_for_the_other_kid_fails_even_when_the_label_matches(self):
        pages = [self._portal_header("Kid A", backpack="s2")]
        student = {"sn": "s1", "name": "Kid A"}
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        others = [{"sn": "s2", "name": "Kid B"}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self.assertNotIn("Kid A", text)
        self.assertNotIn("Kid B", text)
        self.assertNotIn("s1", text)
        self.assertNotIn("s2", text)
        self.assertIn("equals_other=true", text)
        self.assertIn("student identity header did not match this slot", text)

    def _aeries_header(self, active, sn="", pid="1002"):
        hidden_sn = ""
        if sn:
            hidden_sn = f'<input type="hidden" id="ctl00_SN" name="ctl00_SN" value="{sn}" />'
        return f"""
        <div id="AeriesFullPageStudentName">
          <div id="StudentNameDropDown" class="dropdown-toggle">
            <div class="LeftSide">
              <div class="StudentName">{active}</div>
              <div class="SchoolName">Sample School</div>
            </div>
            <div id="StudentNameDropDownMenu">
              <a class="StudentNameDropDownOption">
                <div class="StudentName">Kid Alpha</div>
              </a>
              <a class="StudentNameDropDownOption">
                <div class="StudentName">Kid Beta</div>
              </a>
            </div>
          </div>
        </div>
        <input type="hidden" id="ctl00_SC" name="ctl00_SC" value="0" />
        <input type="hidden" id="ctl00_PID" name="ctl00_PID" value="{pid}" />
        {hidden_sn}
        """

    def _kid(self, sn, name):
        return {"sn": sn, "name": name}

    def _assert_shape_is_private(self, text):
        for secret in (
            "Kid Alpha",
            "Kid Beta",
            "Kid Quin",
            "Alpha, Kid",
            "Alpha,  Kid",
            "Beta, Kid",
            "Other Label",
            "1001",
            "1002",
            "5555",
            "Sample School",
            "Class 1",
            "Class 2",
            "ctl00_SC",
            "ctl00_PID",
        ):
            self.assertNotIn(secret, text)

    def test_last_first_label_in_the_active_spot_passes(self):
        pages = [self._aeries_header("Alpha,  Kid")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        active = [line for line in text.splitlines() if "location=active" in line]
        self.assertTrue(active)
        self.assertTrue(any(
            "selector=div.StudentName" in line
            and "len=10" in line
            and "exact=false" in line
            and "normalized=true" in line
            and "other_kid=false" in line
            and "token_subset=true" in line
            for line in active
        ))
        self.assertIn("location=menu", text)
        self.assertNotIn("student identity header did not match this slot", text)
        self.assertNotIn("ctl00_SN", text)

    def test_a_single_token_label_does_not_confirm_the_slot(self):
        pages = [self._aeries_header("Alpha")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("normalized=false", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_first_middle_last_label_passes(self):
        pages = [self._aeries_header("Kid Quin Alpha")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        active = [line for line in text.splitlines() if "location=active" in line]
        self.assertTrue(any(
            "len=14" in line and "normalized=true" in line and "other_kid=false" in line
            for line in active
        ))

    def test_middle_name_in_last_first_order_passes(self):
        pages = [self._aeries_header("Alpha, Kid Quin")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("location=active", text)
        self.assertIn("normalized=true", text)
        self.assertIn("other_kid=false", text)

    def test_school_line_nested_in_the_name_is_not_part_of_the_label(self):
        pages = ["""
        <div id="AeriesFullPageStudentName">
          <div id="StudentNameDropDown">
            <div class="LeftSide">
              <div class="StudentName">Kid Alpha<div class="SchoolName">Sample School</div></div>
            </div>
          </div>
        </div>
        <input type="hidden" id="ctl00_PID" value="1002" />
        """]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        active = [line for line in text.splitlines() if "location=active" in line]
        self.assertTrue(any("len=9" in line and "exact=true" in line for line in active))

    def test_school_line_in_a_sibling_does_not_reject_the_active_label(self):
        pages = [self._aeries_header("Kid Alpha")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        active = [line for line in text.splitlines() if "location=active" in line]
        self.assertTrue(any("len=9" in line and "exact=true" in line for line in active))

    def test_other_kids_active_label_fails_when_the_class_set_matches(self):
        pages = [self._aeries_header("Beta, Kid")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("other_kid=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_other_kids_number_fails_when_the_label_matches(self):
        pages = [self._aeries_header("Kid Alpha", sn="1002", pid="5555")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("selector=input#ctl00_SN", text)
        self.assertIn("numeric=true", text)
        self.assertIn("equals_expected=false", text)
        self.assertIn("equals_other=true", text)
        self.assertIn("student identity header did not match this slot", text)

    def test_menu_only_names_fail_when_the_class_set_matches(self):
        pages = ["""
        <div id="StudentNameDropDownMenu">
          <a class="StudentNameDropDownOption"><div class="StudentName">Kid Alpha</div></a>
          <a class="StudentNameDropDownOption"><div class="StudentName">Kid Beta</div></a>
        </div>
        """]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("location=menu", text)
        self.assertNotIn("location=active", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_no_identity_falls_through_to_the_class_set(self):
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(
                    ["<html><body><p>portal</p></body></html>"],
                    student,
                    classes,
                    prior,
                    others,
                    other_priors,
                )
            )
        self.assertEqual(out.getvalue(), "")

    def test_a_stray_name_element_does_not_reject_the_active_label(self):
        pages = [self._aeries_header("Alpha, Kid") + '<div class="StudentName">Other Label</div>']
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Other Label", text)
        self.assertIn("location=active", text)
        self.assertIn("location=other", text)
        self.assertNotIn("student identity header did not match this slot", text)

    def test_this_kids_number_confirms_without_a_label(self):
        pages = ['<input type="hidden" id="ctl00_SN" value="1001" />']
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("selector=input#ctl00_SN", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("equals_other=false", text)

    def _today_shape(self, active, sn, span="80808080"):
        return f"""
        <div id="AeriesFullPageStudentName">
          <div id="StudentNameDropDown" class="dropdown-toggle">
            <div class="LeftSide">
              <div class="StudentName">{active}</div>
              <div class="SchoolName">Sample School</div>
            </div>
            <div id="StudentNameDropDownMenu">
              <a class="StudentNameDropDownOption">
                <label class="StudentName">Kid Alpha</label>
              </a>
              <a class="StudentNameDropDownOption">
                <label class="StudentName">Kid Beta</label>
              </a>
            </div>
          </div>
        </div>
        <input type="hidden" id="ctl00_SN" name="ctl00_SN" value="{sn}" />
        <span class="student-id">{span}</span>
        """

    def test_extra_tokens_pass_when_the_student_number_matches(self):
        pages = [self._today_shape("Kid Alpha, Jr", "1001")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Jr", text)
        self.assertNotIn("80808080", text)
        active = [line for line in text.splitlines() if "location=active" in line]
        self.assertTrue(any(
            "selector=div.StudentName" in line
            and "normalized=false" in line
            and "other_kid=false" in line
            and "token_subset=true" in line
            for line in active
        ))
        self.assertIn("selector=input#ctl00_SN", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("equals_other=false", text)
        self.assertIn("selector=span.student-id", text)
        self.assertIn("location=ignored", text)
        self.assertIn("equals_other=false", text)
        shape = [line for line in text.splitlines() if line.startswith("header-shape")]
        self.assertEqual(shape, [
            "header-shape page=0 selector=div.StudentName "
            "tokens=3 token_lens=3,5,2 "
            "classes=letter:3,space:1,letter:5,punct:1,space:1,letter:2 "
            "punct=9:comma"
        ])
        self.assertNotIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_extra_tokens_fail_when_the_number_is_the_other_kid(self):
        pages = [self._today_shape("Kid Alpha, Jr", "1002")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Jr", text)
        self.assertIn("equals_expected=false", text)
        self.assertIn("equals_other=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_matching_number_fails_when_the_label_is_the_other_kid(self):
        pages = [self._today_shape("Kid Beta, Jr", "1001")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Jr", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("other_kid=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_extra_tokens_without_a_number_do_not_fall_through_to_the_class_set(self):
        pages = [self._today_shape("Kid Alpha, Jr", "")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("normalized=false", text)
        self.assertIn("token_subset=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_an_unreadable_label_falls_through_to_the_class_set(self):
        pages = ["""
        <div id="AeriesFullPageStudentName">
          <div id="StudentNameDropDown">
            <div class="LeftSide"><div class="StudentName"></div></div>
          </div>
        </div>
        <span class="student-id">80808080</span>
        """]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, other_priors
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("80808080", text)
        self.assertIn("location=ignored", text)
        self.assertIn("equals_other=false", text)
        self.assertIn(
            "header-shape page=0 selector=div.StudentName "
            "tokens=0 token_lens=0 classes=empty punct=none",
            text,
        )
        self.assertNotIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_span_student_id_never_confirms_and_rejects_the_other_kid(self):
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        mismatch = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    ['<span class="student-id">1001</span>'],
                    student,
                    mismatch,
                    prior,
                    others,
                    other_priors,
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("location=ignored", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("equals_other=false", text)
        self.assertIn("student identity class set did not match this slot", text)
        self.assertNotIn("student identity header did not match this slot", text)
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    ['<span class="student-id">1002</span>'],
                    student,
                    prior["classes"],
                    prior,
                    others,
                    other_priors,
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("location=ignored", text)
        self.assertIn("equals_other=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_a_student_number_that_is_neither_kid_fails(self):
        pages = [self._aeries_header("Kid Alpha", sn="5555")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("equals_expected=false", text)
        self.assertIn("equals_other=false", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_a_label_that_matches_both_kids_fails(self):
        pages = [self._aeries_header("Kid Alpha")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Alpha, Kid")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self.assertNotIn("Kid Alpha", text)
        self.assertNotIn("1001", text)
        self.assertNotIn("1002", text)
        self.assertIn("other_kid=true", text)
        self.assertIn("student identity header did not match this slot", text)

    def test_other_kids_span_rejects_even_when_the_student_number_matches(self):
        pages = [self._today_shape("Kid Alpha", "1001", span="1002")]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, other_priors
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("equals_other=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_a_shared_class_set_does_not_confirm_an_unreadable_page(self):
        pages = ["""
        <div id="AeriesFullPageStudentName">
          <div class="StudentName"></div>
        </div>
        """]
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        shared = [{"classes": [{"course_name": "Class 1"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, shared
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("student identity class set did not match this slot", text)
        self.assertNotIn("student identity header did not match this slot", text)

    def test_a_missing_sibling_class_set_does_not_confirm_an_unreadable_page(self):
        pages = ['<div class="StudentName"></div>']
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("student identity class set did not match this slot", text)
        self.assertNotIn("student identity header did not match this slot", text)

    def test_an_unreadable_label_without_a_number_needs_a_unique_class_set(self):
        pages = ['<div id="AeriesFullPageStudentName"><div class="StudentName"></div></div>']
        student = self._kid("1001", "Kid Alpha")
        others = [self._kid("1002", "Kid Beta")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(pages, student, classes, prior, others, None)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertIn("tokens=0", text)
        self.assertIn("student identity class set did not match this slot", text)

    def test_a_label_that_contains_both_names_fails_without_a_number(self):
        pages = [self._aeries_header("Ann Lee Kim")]
        student = self._kid("1001", "Ann Lee")
        others = [self._kid("1002", "Ann Lee Kim")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, other_priors
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Ann Lee", text)
        self.assertNotIn("Kim", text)
        self.assertIn("other_kid=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_exact_longer_name_with_the_shorter_kids_number_is_rejected(self):
        pages = [self._aeries_header("Ann Lee Kim", sn="1001")]
        student = self._kid("1001", "Ann Lee")
        others = [self._kid("1002", "Ann Lee Kim")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, other_priors
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Ann Lee", text)
        self.assertNotIn("Kim", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("other_kid=true", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_normalized_exact_other_name_with_this_kids_number_is_rejected(self):
        pages = [self._aeries_header("Alpha, Kid", sn="1001")]
        student = self._kid("1001", "Kid")
        others = [self._kid("1002", "Kid Alpha")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, other_priors
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Kid Alpha", text)
        self.assertNotIn("Alpha, Kid", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("other_kid=true", text)
        self.assertIn("normalized=false", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_the_longer_kids_own_name_and_number_still_pass(self):
        pages = [self._aeries_header("Kid Quin Alpha", sn="1002")]
        student = self._kid("1002", "Kid Quin Alpha")
        others = [self._kid("1001", "Kid Alpha")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Kid Quin", text)
        self.assertNotIn("Kid Alpha", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("exact=true", text)
        self.assertNotIn("student identity header did not match this slot", text)

    def test_a_default_name_does_not_let_the_number_override_a_readable_label(self):
        pages = [self._aeries_header("Pat Example", sn="1001")]
        student = self._kid("1001", "Student 1")
        others = [self._kid("1002", "Student 2")]
        classes = [{"course_name": "Class 1"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        other_priors = [{"classes": [{"course_name": "Class 2"}]}]
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(
                scraper.slot_identity_ok(
                    pages, student, classes, prior, others, other_priors
                )
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Pat Example", text)
        self.assertNotIn("Student 1", text)
        self.assertNotIn("Student 2", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("normalized=false", text)
        self.assertIn("student identity header did not match this slot", text)
        self.assertNotIn("student identity class set did not match this slot", text)

    def test_a_default_name_accepts_the_strict_label(self):
        pages = [self._aeries_header("Student 1", sn="1001")]
        student = self._kid("1001", "Student 1")
        others = [self._kid("1002", "Student 2")]
        classes = [{"course_name": "Class 2"}]
        prior = {"classes": [{"course_name": "Class 1"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(
                scraper.slot_identity_ok(pages, student, classes, prior, others)
            )
        text = out.getvalue()
        self._assert_shape_is_private(text)
        self.assertNotIn("Student 1", text)
        self.assertNotIn("Student 2", text)
        self.assertIn("normalized=true", text)
        self.assertNotIn("student identity header did not match this slot", text)


if __name__ == "__main__":
    unittest.main()
