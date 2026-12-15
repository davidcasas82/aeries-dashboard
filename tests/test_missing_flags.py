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
        self.assertEqual(out.getvalue(), "")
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

    def test_a_different_header_number_fails_even_when_the_class_set_matches(self):
        pages = ['<header><span class="student-id">s9</span></header>']
        student = {"sn": "s1", "name": "Student 1"}
        classes = [{"course_name": "Lab"}]
        prior = {"classes": [{"course_name": "Lab"}]}
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(scraper.slot_identity_ok(pages, student, classes, prior))
        text = out.getvalue()
        self.assertNotIn("s1", text)
        self.assertNotIn("s9", text)
        self.assertNotIn("Student 1", text)

    def test_no_header_and_a_different_class_set_fails(self):
        student = {"sn": "s1", "name": "Student 1"}
        classes = [{"course_name": "Physics"}]
        prior = {"classes": [{"course_name": "Lab"}]}
        self.assertFalse(scraper.slot_identity_ok(["<p>portal</p>"], student, classes, prior))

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
        self.assertFalse(scraper.slot_identity_ok(pages, student, classes, prior))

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
        with redirect_stdout(io.StringIO()) as out:
            self.assertFalse(scraper.slot_identity_ok(pages, student, classes, prior))
        text = out.getvalue()
        self.assertNotIn("Kid A", text)
        self.assertNotIn("s1", text)
        self.assertNotIn("s2", text)


if __name__ == "__main__":
    unittest.main()
