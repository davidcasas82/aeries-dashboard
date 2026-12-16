import io
import json
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scraper  # noqa: E402


STUDENTS = [
    {"sn": "s1", "name": "Student 1", "school_code": "0"},
    {"sn": "s2", "name": "Student 2", "school_code": "0"},
]

GRADEBOOK_HTML = """
<html><body>
<select id="dlGN">
<option value="a">1- Lab</option>
<option value="b">2- Art</option>
</select>
<input type="hidden" name="__VIEWSTATE" value="view" />
</body></html>
"""

GOOD_POST = "<div>" + ("x" * 520) + "</div>__VIEWSTATE|next|"


def _student(sn, name, course="Lab"):
    return {
        "sn": sn,
        "name": name,
        "school_code": "0",
        "classes": [{"course_name": course, "period": 1}],
        "assignments_by_class": [],
    }


CLASS_SUMMARY = [{
    "Period": 1,
    "CourseName": "Lab",
    "Percent": "",
    "CurrentMark": "",
}]

EARLY_GRADEBOOK_HTML = """
<html><body>
<select id="dlGN">
<option value="a" selected>1- Lab</option>
</select>
</body></html>
"""

NO_DROPDOWN_HTML = "<html><body><p>portal</p></body></html>"

SCHOOL_DAY = scraper.datetime(2026, 12, 14, 15, 0, tzinfo=scraper.PACIFIC)


def _active_page(sn):
    return f'<input id="txtBackpackStudentID" type="hidden" value="{sn}" />'


def _http_error(status):
    response = mock.Mock()
    response.status_code = status
    error = requests.HTTPError(f"http {status}")
    error.response = response
    return error


class _Portal:
    def __init__(
        self,
        summary=None,
        summary_type="application/json",
        gradebook_status=200,
        gradebook_html=EARLY_GRADEBOOK_HTML,
        gradebook_url=None,
        shown=None,
        switch_body=None,
        summary_for=None,
    ):
        self.summary = CLASS_SUMMARY if summary is None else summary
        self.summary_type = summary_type
        self.gradebook_status = gradebook_status
        self.gradebook_html = gradebook_html
        self.gradebook_url = gradebook_url or (
            f"{scraper.BASE_URL}/student/GradebookDetails.aspx"
        )
        self.shown = shown
        self.switch_body = switch_body
        self.summary_for = summary_for
        self.active = None
        self.session = mock.Mock()
        self.session.get.side_effect = self._get
        self.session.post.side_effect = self._post

    def _shown_sn(self, requested):
        if self.shown is None:
            return requested
        return self.shown.get(requested, requested)

    def _get(self, url, params=None, **kwargs):
        if "ChangeStudent" in url:
            requested = str((params or {}).get("SN") or "")
            self.active = requested
            if self.switch_body is not None:
                body = self.switch_body(requested)
            else:
                body = _active_page(self._shown_sn(requested))
            return _Response(
                200,
                body,
                f"{scraper.BASE_URL}/student/Dashboard.aspx",
            )
        if "GetClassSummary" in url:
            if "json" not in self.summary_type:
                return _Response(200, "<html></html>", url, self.summary_type)
            payload = self.summary_for(self.active) if self.summary_for else self.summary
            return _Response(200, json.dumps(payload), url, "application/json")
        if "GradebookSummary" in url:
            return _Response(200, "<html></html>", url)
        if "GradebookDetails" in url:
            return _Response(
                self.gradebook_status, self.gradebook_html, self.gradebook_url
            )
        if "Attendance" in url:
            return _Response(404, "", url)
        return _Response(404, "", url)

    def _post(self, url, data=None, **kwargs):
        return _Response(200, GOOD_POST, url)


def _prior(students):
    return {
        "last_updated": "2026-12-01T00:00:00+00:00",
        "district": "Tustin USD",
        "portal_url": "https://example.test",
        "students": students,
        "summer_break": False,
    }


class _Response:
    def __init__(self, status, text, url, content_type="text/html"):
        self.status_code = status
        self.text = text
        self.url = url
        self.headers = {"content-type": content_type}

    def json(self):
        return json.loads(self.text)


class RemotePriorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output_path = Path(self.tmp.name) / "grades_data.json"
        self.history_path = Path(self.tmp.name) / "grade_history.json"
        self.calls = []

        def fake(method, path, token, payload=None):
            self.calls.append((method, path, payload))
            if method == "GET" and path == "/v1/grades/latest":
                if self.latest_error is not None:
                    raise self.latest_error
                return self.latest_body
            if method == "GET" and path == "/v1/grades/history":
                return {"history": {"students": {}}}
            if method == "GET":
                return {"doc": {}, "version": 1}
            return {"version": 1}

        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1"),
            _student("s2", "Student 2"),
        ])}
        self.latest_error = None
        for patch in (
            mock.patch.object(scraper, "OUTPUT_FILE", self.output_path),
            mock.patch.object(scraper, "HISTORY_FILE", self.history_path),
            mock.patch.object(scraper, "family_data_configured", return_value=True),
            mock.patch.object(scraper, "family_unlock", return_value="token"),
            mock.patch.object(scraper, "family_request", side_effect=fake),
            mock.patch.object(scraper, "require_scrape_config"),
            mock.patch.object(scraper, "STUDENTS", STUDENTS),
            mock.patch.dict("os.environ", {"SKIP_CALENDAR_REFRESH": "1"}, clear=False),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def _grades_post(self):
        posts = [call for call in self.calls if call[0] == "POST" and call[1] == "/v1/grades"]
        self.assertEqual(len(posts), 1)
        return posts[0][2]["latest"]

    def test_summer_without_a_local_file_keeps_remote_students(self):
        with mock.patch.dict("os.environ", {"SUMMER_BREAK": "1"}):
            with redirect_stdout(io.StringIO()) as out:
                scraper.scrape_all()

        latest = self._grades_post()
        self.assertEqual(
            [student["sn"] for student in latest["students"]],
            ["s1", "s2"],
        )
        self.assertEqual(
            [student["name"] for student in latest["students"]],
            ["Student 1", "Student 2"],
        )
        self.assertTrue(latest["summer_break"])
        saved = json.loads(self.output_path.read_text())
        self.assertEqual([student["sn"] for student in saved["students"]], ["s1", "s2"])
        text = out.getvalue()
        self.assertNotIn("Student 1", text)
        self.assertNotIn("Student 2", text)
        self.assertNotIn("s1", text)
        self.assertNotIn("s2", text)

    def test_a_failed_student_keeps_the_remote_prior(self):
        self.latest_body = _prior([
            _student("s1", "Student 1"),
            _student("s2", "Student 2"),
        ])

        def explode(session, school_code, student_sn):
            raise scraper.ScrapeError("student switch returned the login page")

        with mock.patch.object(scraper, "login", return_value=object()), \
             mock.patch.object(scraper, "switch_student", side_effect=explode), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}):
            with redirect_stdout(io.StringIO()):
                with self.assertRaises(scraper.ScrapeError):
                    scraper.scrape_all()

        latest = self._grades_post()
        self.assertEqual(
            [student["sn"] for student in latest["students"]],
            ["s1", "s2"],
        )

    def test_every_student_failed_keeps_the_previous_last_updated(self):
        self.latest_body = _prior([
            _student("s1", "Student 1"),
            _student("s2", "Student 2"),
        ])

        def explode(session, school_code, student_sn):
            raise scraper.ScrapeError("student switch returned the login page")

        with mock.patch.object(scraper, "login", return_value=object()), \
             mock.patch.object(scraper, "switch_student", side_effect=explode), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}):
            with redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(scraper.ScrapeError):
                    scraper.scrape_all()

        self._assert_log_is_clean(out.getvalue())
        latest = self._grades_post()
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")
        self.assertEqual(
            [student["classes"][0]["course_name"] for student in latest["students"]],
            ["Lab", "Lab"],
        )
        saved = json.loads(self.output_path.read_text())
        self.assertEqual(saved["last_updated"], "2026-12-01T00:00:00+00:00")

    def test_summer_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = RuntimeError("down")
        with mock.patch.dict("os.environ", {"SUMMER_BREAK": "1"}):
            with redirect_stdout(io.StringIO()):
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        self.assertIn("latest unavailable", str(caught.exception))
        self.assertFalse(any(
            method == "POST" and path == "/v1/grades" for method, path, _ in self.calls
        ))
        self.assertFalse(self.output_path.exists())

    def test_a_failed_student_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = RuntimeError("down")

        def explode(session, school_code, student_sn):
            raise scraper.ScrapeError("student switch returned the login page")

        with mock.patch.object(scraper, "login", return_value=object()), \
             mock.patch.object(scraper, "switch_student", side_effect=explode), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}):
            with redirect_stdout(io.StringIO()):
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        self.assertIn("latest unavailable", str(caught.exception))
        self.assertFalse(any(
            method == "POST" and path == "/v1/grades" for method, path, _ in self.calls
        ))
        self.assertFalse(self.output_path.exists())

    def test_a_local_file_is_the_prior_and_latest_is_not_fetched(self):
        self.output_path.write_text(json.dumps(_prior([_student("s1", "Student 1")])))
        with mock.patch.dict("os.environ", {"SUMMER_BREAK": "1"}), \
             mock.patch.object(scraper, "login", return_value=mock.Mock()), \
             mock.patch.object(scraper, "switch_student", return_value=True), \
             mock.patch.object(scraper, "fetch_attendance", return_value=None):
            with redirect_stdout(io.StringIO()):
                scraper.scrape_all()

        latest = self._grades_post()
        self.assertEqual([student["sn"] for student in latest["students"]], ["s1"])
        self.assertFalse(any(path == "/v1/grades/latest" for _, path, _ in self.calls))

    def _assert_no_grades_post(self):
        self.assertFalse(any(
            method == "POST" and path == "/v1/grades" for method, path, _ in self.calls
        ))

    def _assert_log_is_clean(self, text):
        for token in ("Student 1", "Student 2", "s1", "s2"):
            self.assertIsNone(
                re.search(rf"(?<!\w){re.escape(token)}(?!\w)", text),
                token,
            )

    def _run_portal(self, portal):
        with mock.patch.object(scraper, "login", return_value=portal.session), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}), \
             mock.patch.object(scraper, "pacific_now", return_value=SCHOOL_DAY):
            with redirect_stdout(io.StringIO()) as out:
                scraper.scrape_all()
        return out.getvalue()

    def _run_portal_refuses(self, portal):
        existed = self.output_path.exists()
        before = self.output_path.read_text() if existed else None
        with mock.patch.object(scraper, "login", return_value=portal.session), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}), \
             mock.patch.object(scraper, "pacific_now", return_value=SCHOOL_DAY):
            with redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        self._assert_no_grades_post()
        self._assert_log_is_clean(out.getvalue())
        self.assertIn("latest unavailable", str(caught.exception))
        if existed:
            self.assertEqual(self.output_path.read_text(), before)
        else:
            self.assertFalse(self.output_path.exists())

    def test_gradebook_non_200_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = _http_error(503)
        portal = _Portal(gradebook_status=503, gradebook_html=NO_DROPDOWN_HTML)
        self._run_portal_refuses(portal)

    def test_gradebook_login_page_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = _http_error(503)
        portal = _Portal(
            gradebook_html=NO_DROPDOWN_HTML,
            gradebook_url=f"{scraper.BASE_URL}/student/LoginParent.aspx",
        )
        self._run_portal_refuses(portal)

    def test_missing_gradebook_dropdown_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = _http_error(503)
        portal = _Portal(gradebook_status=200, gradebook_html=NO_DROPDOWN_HTML)
        self._run_portal_refuses(portal)

    def test_non_json_class_summary_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = _http_error(503)
        portal = _Portal(summary_type="text/html", gradebook_html=NO_DROPDOWN_HTML)
        self._run_portal_refuses(portal)

    def test_no_classes_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = _http_error(503)
        portal = _Portal(summary=[], gradebook_html=NO_DROPDOWN_HTML)
        self._run_portal_refuses(portal)

    def test_zero_assignments_in_session_does_not_publish_when_latest_cannot_be_read(self):
        self.latest_error = _http_error(503)
        portal = _Portal()
        self._run_portal_refuses(portal)

    def test_latest_without_a_students_list_does_not_publish_an_empty_scrape(self):
        self.latest_body = {"latest": {"district": "Tustin USD"}}
        portal = _Portal(summary=[], gradebook_html=NO_DROPDOWN_HTML)
        self._run_portal_refuses(portal)

    def test_corrupt_local_file_falls_through_and_does_not_publish(self):
        self.output_path.write_text("{")
        self.latest_error = _http_error(503)
        portal = _Portal(summary=[], gradebook_html=NO_DROPDOWN_HTML)
        self._run_portal_refuses(portal)
        self.assertTrue(any(path == "/v1/grades/latest" for _, path, _ in self.calls))

    def test_non_object_local_file_falls_through_and_does_not_publish(self):
        self.output_path.write_text("[]")
        self.latest_error = _http_error(503)
        portal = _Portal(summary=[], gradebook_html=NO_DROPDOWN_HTML)
        self._run_portal_refuses(portal)
        self.assertTrue(any(path == "/v1/grades/latest" for _, path, _ in self.calls))

    def test_404_latest_still_publishes_a_first_run(self):
        self.latest_error = _http_error(404)
        text = self._run_portal(_Portal())
        self._assert_log_is_clean(text)
        latest = self._grades_post()
        self.assertEqual([student["sn"] for student in latest["students"]], ["s1", "s2"])
        self.assertEqual(latest["students"][0]["classes"][0]["course_name"], "Lab")
        self.assertEqual(scraper.assignment_count(latest["students"][0]), 0)

    def test_empty_early_term_class_still_publishes(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1"),
            _student("s2", "Student 2"),
        ])}
        text = self._run_portal(_Portal())
        self._assert_log_is_clean(text)
        latest = self._grades_post()
        self.assertEqual(
            [student["classes"][0]["course_name"] for student in latest["students"]],
            ["Lab", "Lab"],
        )
        self.assertEqual(scraper.assignment_count(latest["students"][0]), 0)
        self.assertEqual(scraper.assignment_count(latest["students"][1]), 0)

    def test_ignored_student_switch_does_not_save_the_other_student(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        portal = _Portal(shown={"s1": "s1", "s2": "s1"})
        text = self._run_portal(portal)
        self._assert_log_is_clean(text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s1"]["name"], "Student 1")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertEqual(by_sn["s2"]["name"], "Student 2")
        saved = json.loads(self.output_path.read_text())
        saved_by_sn = {student["sn"]: student for student in saved["students"]}
        self.assertEqual(saved_by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(saved_by_sn["s2"]["classes"][0]["course_name"], "Art")

    def test_a_temp_path_is_not_read_as_a_student_id(self):
        self._assert_log_is_clean("Data written to /tmp/tmp5s1oizfz\n")
        with self.assertRaises(AssertionError):
            self._assert_log_is_clean("active student s1\n")

    def _physics_summary(self, course, percent):
        return [{
            "Period": 1,
            "CourseName": course,
            "Percent": percent,
            "CurrentMark": "B",
            "NumMissingAssignments": 0,
            "MissingAssignments": "",
        }]

    def test_unconfirmed_switch_keeps_prior_when_the_second_check_fails(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        portal = _Portal(
            summary=self._physics_summary("Physics", "80"),
            switch_body=lambda requested: "<html><body><p>portal</p></body></html>",
        )
        with mock.patch.object(scraper, "login", return_value=portal.session), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}), \
             mock.patch.object(scraper, "pacific_now", return_value=SCHOOL_DAY):
            with redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        text = out.getvalue()
        self._assert_log_is_clean(text)
        self.assertIn("withheld older kid and younger kid", str(caught.exception))
        self.assertIn("student identity could not be confirmed", str(caught.exception))
        self.assertIn("::error::withheld older kid:", text)
        self.assertIn("::error::withheld younger kid:", text)
        self.assertIn("student identity could not be confirmed", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")

    def test_unconfirmed_switch_publishes_when_the_header_number_matches(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        portal = _Portal(
            summary=self._physics_summary("Physics", "80"),
            switch_body=lambda requested: (
                f'<input type="hidden" id="ctl00_SN" name="ctl00_SN" value="{requested}" />'
            ),
        )
        text = self._run_portal(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("student identity could not be confirmed", text)
        latest = self._grades_post()
        self.assertEqual(
            [student["classes"][0]["course_name"] for student in latest["students"]],
            ["Physics", "Physics"],
        )
        self.assertEqual(
            [student["classes"][0]["percent"] for student in latest["students"]],
            ["80", "80"],
        )

    def test_unconfirmed_switch_publishes_when_the_class_set_matches(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}

        def summary_for(sn):
            course = "Lab" if sn == "s1" else "Art"
            return self._physics_summary(course, "88")

        portal = _Portal(
            switch_body=lambda requested: "<html><body><p>portal</p></body></html>",
            summary_for=summary_for,
        )
        text = self._run_portal(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("student identity could not be confirmed", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s1"]["classes"][0]["percent"], "88")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertEqual(by_sn["s2"]["classes"][0]["percent"], "88")

    def test_unconfirmed_switch_trusts_the_gradebook_header(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        portal = _Portal(
            summary=self._physics_summary("Physics", "80"),
            gradebook_html=EARLY_GRADEBOOK_HTML.replace(
                "<html><body>",
                '<html><body><input type="hidden" id="ctl00_SN" name="ctl00_SN" value="s1" />',
            ),
            switch_body=lambda requested: "<html><body><p>portal</p></body></html>",
        )
        with mock.patch.object(scraper, "login", return_value=portal.session), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}), \
             mock.patch.object(scraper, "pacific_now", return_value=SCHOOL_DAY):
            with redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        text = out.getvalue()
        self._assert_log_is_clean(text)
        self.assertIn("withheld younger kid", str(caught.exception))
        self.assertNotIn("older kid", str(caught.exception))
        self.assertIn("::error::withheld younger kid:", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Physics")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertIn("student identity could not be confirmed", text)

    def test_extra_token_label_publishes_when_the_student_number_matches(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        configured = [
            {"sn": "s1", "name": "Kid Alpha", "school_code": "0"},
            {"sn": "s2", "name": "Kid Beta", "school_code": "0"},
        ]

        def switch_body(requested):
            label = "Kid Alpha, Jr" if requested == "s1" else "Kid Beta, Jr"
            return f"""
            <div id="AeriesFullPageStudentName">
              <div id="StudentNameDropDown">
                <div class="LeftSide"><div class="StudentName">{label}</div></div>
              </div>
            </div>
            <input type="hidden" id="ctl00_SN" name="ctl00_SN" value="{requested}" />
            <span class="student-id">80808080</span>
            """

        portal = _Portal(
            summary=self._physics_summary("Physics", "91"),
            switch_body=switch_body,
        )
        with mock.patch.object(scraper, "STUDENTS", configured):
            text = self._run_portal(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("Kid Alpha", text)
        self.assertNotIn("Kid Beta", text)
        self.assertNotIn("Jr", text)
        self.assertNotIn("80808080", text)
        self.assertIn("header-shape", text)
        self.assertIn("punct=9:comma", text)
        self.assertIn("token_lens=3,5,2", text)
        self.assertIn("location=ignored", text)
        self.assertNotIn("student identity could not be confirmed", text)
        latest = self._grades_post()
        self.assertEqual(
            [student["classes"][0]["course_name"] for student in latest["students"]],
            ["Physics", "Physics"],
        )
        self.assertEqual(
            [student["classes"][0]["percent"] for student in latest["students"]],
            ["91", "91"],
        )

    def test_span_student_id_does_not_publish_a_different_class_set(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        portal = _Portal(
            summary=self._physics_summary("Physics", "80"),
            switch_body=lambda requested: (
                f'<span class="student-id">{requested}</span>'
            ),
        )
        with mock.patch.object(scraper, "login", return_value=portal.session), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}), \
             mock.patch.object(scraper, "pacific_now", return_value=SCHOOL_DAY):
            with redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        text = out.getvalue()
        self._assert_log_is_clean(text)
        self.assertIn("withheld older kid and younger kid", str(caught.exception))
        self.assertIn("location=ignored", text)
        self.assertIn("equals_expected=true", text)
        self.assertIn("equals_other=false", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")

    def _scrape_fails(self, portal):
        with mock.patch.object(scraper, "login", return_value=portal.session), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}), \
             mock.patch.object(scraper, "pacific_now", return_value=SCHOOL_DAY):
            with redirect_stdout(io.StringIO()) as out:
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        return out.getvalue(), caught.exception

    def _own_courses(self, sn):
        return "Lab" if sn == "s1" else "Art"

    def test_other_kids_span_keeps_prior_when_the_class_set_matches(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}

        def switch_body(requested):
            other = "s2" if requested == "s1" else "s1"
            return f'<span class="student-id">{other}</span>'

        portal = _Portal(
            switch_body=switch_body,
            summary_for=lambda sn: self._physics_summary(self._own_courses(sn), "70"),
        )
        text, error = self._scrape_fails(portal)
        self._assert_log_is_clean(text)
        self.assertIn("withheld older kid and younger kid", str(error))
        self.assertIn("equals_other=true", text)
        self.assertIn("student identity header did not match this slot", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertNotEqual(by_sn["s1"]["classes"][0].get("percent"), "70")
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")

    def test_other_kids_label_keeps_prior_when_the_class_set_matches(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        configured = [
            {"sn": "s1", "name": "Kid Alpha", "school_code": "0"},
            {"sn": "s2", "name": "Kid Beta", "school_code": "0"},
        ]

        def switch_body(requested):
            label = "Kid Beta" if requested == "s1" else "Kid Alpha"
            return f"""
            <div id="AeriesFullPageStudentName">
              <div class="StudentName">{label}</div>
            </div>
            """

        portal = _Portal(
            switch_body=switch_body,
            summary_for=lambda sn: self._physics_summary(self._own_courses(sn), "70"),
        )
        with mock.patch.object(scraper, "STUDENTS", configured):
            text, error = self._scrape_fails(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("Kid Alpha", text)
        self.assertNotIn("Kid Beta", text)
        self.assertIn("withheld older kid and younger kid", str(error))
        self.assertIn("student identity header did not match this slot", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertNotEqual(by_sn["s1"]["classes"][0].get("percent"), "70")
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")

    def test_a_shared_class_set_keeps_prior_on_an_unreadable_page(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Lab"),
        ])}
        portal = _Portal(
            switch_body=lambda requested: (
                '<div id="AeriesFullPageStudentName"><div class="StudentName"></div></div>'
            ),
            summary=self._physics_summary("Lab", "70"),
        )
        text, error = self._scrape_fails(portal)
        self._assert_log_is_clean(text)
        self.assertIn("withheld older kid and younger kid", str(error))
        self.assertIn("student identity class set did not match this slot", text)
        self.assertNotIn("student identity header did not match this slot", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Lab")
        self.assertNotEqual(by_sn["s1"]["classes"][0].get("percent"), "70")
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")

    def test_an_overlapping_label_keeps_prior_when_the_class_set_matches(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        configured = [
            {"sn": "s1", "name": "Ann Lee", "school_code": "0"},
            {"sn": "s2", "name": "Ann Lee Kim", "school_code": "0"},
        ]

        def switch_body(requested):
            return """
            <div id="AeriesFullPageStudentName">
              <div class="StudentName">Ann Lee Kim</div>
            </div>
            """

        portal = _Portal(
            switch_body=switch_body,
            summary_for=lambda sn: self._physics_summary(self._own_courses(sn), "70"),
        )
        with mock.patch.object(scraper, "STUDENTS", configured):
            text, error = self._scrape_fails(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("Ann Lee", text)
        self.assertNotIn("Kim", text)
        self.assertIn("withheld older kid and younger kid", str(error))
        self.assertIn("other_kid=true", text)
        self.assertIn("student identity header did not match this slot", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertNotEqual(by_sn["s1"]["classes"][0].get("percent"), "70")
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")

    def test_exact_longer_name_with_the_shorter_kids_number_keeps_that_slot(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        configured = [
            {"sn": "s1", "name": "Kid Alpha", "school_code": "0"},
            {"sn": "s2", "name": "Kid Quin Alpha", "school_code": "0"},
        ]

        def switch_body(requested):
            return f"""
            <div id="AeriesFullPageStudentName">
              <div id="StudentNameDropDown">
                <div class="LeftSide"><div class="StudentName">Kid Quin Alpha</div></div>
              </div>
            </div>
            <input type="hidden" id="ctl00_SN" name="ctl00_SN" value="{requested}" />
            """

        portal = _Portal(
            switch_body=switch_body,
            summary_for=lambda sn: self._physics_summary("Physics", "70"),
        )
        with mock.patch.object(scraper, "STUDENTS", configured):
            text, error = self._scrape_fails(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("Kid Alpha", text)
        self.assertNotIn("Quin", text)
        self.assertIn("withheld older kid", str(error))
        self.assertNotIn("younger kid", str(error))
        self.assertIn("equals_expected=true", text)
        self.assertIn("other_kid=true", text)
        self.assertIn("student identity header did not match this slot", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertNotEqual(by_sn["s1"]["classes"][0].get("percent"), "70")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Physics")
        self.assertEqual(by_sn["s2"]["classes"][0]["percent"], "70")

    def test_a_default_name_keeps_prior_when_the_label_is_readable(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}

        def switch_body(requested):
            other = "Student 2" if requested == "s1" else "Student 1"
            return f"""
            <div id="AeriesFullPageStudentName">
              <div id="StudentNameDropDown">
                <div class="LeftSide"><div class="StudentName">Example Person</div></div>
                <div id="StudentNameDropDownMenu">
                  <label class="StudentName">{other}</label>
                </div>
              </div>
            </div>
            <input type="hidden" id="ctl00_SN" name="ctl00_SN" value="{requested}" />
            """

        portal = _Portal(
            switch_body=switch_body,
            summary_for=lambda sn: self._physics_summary(self._own_courses(sn), "70"),
        )
        text, error = self._scrape_fails(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("Example Person", text)
        self.assertIn("withheld older kid and younger kid", str(error))
        self.assertIn("equals_expected=true", text)
        self.assertIn("normalized=false", text)
        self.assertIn("student identity header did not match this slot", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertNotEqual(by_sn["s1"]["classes"][0].get("percent"), "70")
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")

    def test_an_identity_check_error_withholds_the_slot(self):
        self.latest_body = {"latest": _prior([
            _student("s1", "Student 1", "Lab"),
            _student("s2", "Student 2", "Art"),
        ])}
        portal = _Portal(switch_body=lambda requested: "<html><body><p>portal</p></body></html>")
        with mock.patch.object(scraper, "slot_identity_ok", side_effect=RuntimeError("boom")):
            text, error = self._scrape_fails(portal)
        self._assert_log_is_clean(text)
        self.assertNotIn("boom", text)
        self.assertIn("withheld older kid and younger kid", str(error))
        self.assertIn("::error::withheld older kid:", text)
        self.assertIn("::error::withheld younger kid:", text)
        latest = self._grades_post()
        by_sn = {student["sn"]: student for student in latest["students"]}
        self.assertEqual(by_sn["s1"]["classes"][0]["course_name"], "Lab")
        self.assertEqual(by_sn["s2"]["classes"][0]["course_name"], "Art")
        self.assertEqual(latest["last_updated"], "2026-12-01T00:00:00+00:00")


class SwitchStudentTests(unittest.TestCase):
    def _session(self, status, url, content_type="text/html", body="[]"):
        session = mock.Mock()
        session.get.return_value = _Response(status, body, url, content_type)
        return session

    def test_login_redirect_raises(self):
        session = self._session(200, f"{scraper.BASE_URL}/student/LoginParent.aspx?SN=s1")
        with self.assertRaises(scraper.ScrapeError) as caught:
            scraper.switch_student(session, "0", "s1")
        message = str(caught.exception)
        self.assertNotIn("s1", message)
        self.assertNotIn("Student", message)
        self.assertIn("login", message)

    def test_non_200_raises(self):
        session = self._session(503, f"{scraper.BASE_URL}/student/Dashboard.aspx")
        with self.assertRaises(scraper.ScrapeError) as caught:
            scraper.switch_student(session, "0", "s1")
        self.assertNotIn("s1", caught.exception.args[0])
        self.assertIn("503", str(caught.exception))

    def test_dashboard_url_returns(self):
        session = self._session(
            200,
            f"{scraper.BASE_URL}/student/Dashboard.aspx",
            body=_active_page("s1"),
        )
        self.assertTrue(scraper.switch_student(session, "0", "s1"))

    def test_page_for_a_different_student_raises(self):
        session = self._session(
            200,
            f"{scraper.BASE_URL}/student/Dashboard.aspx",
            body=_active_page("s1"),
        )
        with self.assertRaises(scraper.ScrapeError) as caught:
            scraper.switch_student(session, "0", "s2")
        message = str(caught.exception)
        self.assertNotIn("s1", message)
        self.assertNotIn("s2", message)
        self.assertNotIn("Student", message)

    def test_page_without_the_field_warns_and_continues(self):
        session = self._session(
            200,
            f"{scraper.BASE_URL}/student/Dashboard.aspx",
            body="<html></html>",
        )
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(scraper.switch_student(session, "0", "s1"))
        text = out.getvalue()
        self.assertIn(
            "::warning::student switch could not confirm the active student (field not on page)",
            text,
        )
        self.assertNotIn("s1", text)

    def test_prefixed_active_student_field_matches(self):
        session = self._session(
            200,
            f"{scraper.BASE_URL}/student/Dashboard.aspx",
            body=(
                '<input id="ctl00_MainContent_txtBackpackStudentID" '
                'type="hidden" value="s1" />'
            ),
        )
        with redirect_stdout(io.StringIO()) as out:
            self.assertTrue(scraper.switch_student(session, "0", "s1"))
        text = out.getvalue()
        self.assertNotIn("::warning::", text)
        self.assertNotIn("s1", text)

    def test_prefixed_field_for_a_different_student_raises(self):
        session = self._session(
            200,
            f"{scraper.BASE_URL}/student/Dashboard.aspx",
            body=(
                '<input id="ctl00_MainContent_txtBackpackStudentID" '
                'type="hidden" value="s1" />'
            ),
        )
        with redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(scraper.ScrapeError) as caught:
                scraper.switch_student(session, "0", "s2")
        message = str(caught.exception)
        self.assertIn("active student", message)
        self.assertNotIn("s1", message)
        self.assertNotIn("s2", message)
        self.assertNotIn("field not on page", out.getvalue())

    def test_class_summary_html_raises(self):
        session = self._session(
            200,
            f"{scraper.BASE_URL}/student/Widgets/ClassSummary/GetClassSummary",
            content_type="text/html",
            body="<html></html>",
        )
        with self.assertRaises(scraper.ScrapeError) as caught:
            scraper.fetch_class_summary(session)
        self.assertIn("JSON", str(caught.exception))

    def test_class_summary_login_redirect_raises(self):
        session = self._session(200, f"{scraper.BASE_URL}/student/LoginParent.aspx")
        with self.assertRaises(scraper.ScrapeError) as caught:
            scraper.fetch_class_summary(session)
        self.assertIn("login", str(caught.exception))

    def test_class_summary_non_200_raises(self):
        session = self._session(502, f"{scraper.BASE_URL}/student/Widgets/ClassSummary/GetClassSummary")
        with self.assertRaises(scraper.ScrapeError) as caught:
            scraper.fetch_class_summary(session)
        self.assertIn("502", str(caught.exception))

    def test_class_summary_json_returns_the_body(self):
        session = self._session(
            200,
            f"{scraper.BASE_URL}/student/Widgets/ClassSummary/GetClassSummary",
            content_type="application/json",
            body="[]",
        )
        session.get.return_value.json = lambda: []
        self.assertEqual(scraper.fetch_class_summary(session), [])


class GradebookPostbackTests(unittest.TestCase):
    def test_a_dropped_class_warns_retries_once_and_flags_partial(self):
        attempts = {}

        def post(url, data=None, **kwargs):
            value = (data or {}).get("ctl00$MainContent$subGBS$dlGN")
            attempts[value] = attempts.get(value, 0) + 1
            if value == "a" and attempts[value] == 1:
                return _Response(200, "short", url)
            if value == "b":
                return _Response(500, "x" * 800, url)
            return _Response(200, GOOD_POST, url)

        session = mock.Mock()
        session.get.return_value = _Response(
            200, GRADEBOOK_HTML, f"{scraper.BASE_URL}/student/GradebookDetails.aspx"
        )
        session.post.side_effect = post

        pages = []
        with redirect_stdout(io.StringIO()) as out:
            with self.assertRaises(scraper.ScrapeError) as caught:
                for page in scraper.iter_gradebook_class_pages(session):
                    pages.append(page["ordinal"])

        self.assertEqual(pages, [1])
        self.assertEqual(attempts, {"a": 2, "b": 2})
        self.assertIn("partial gradebook scrape", str(caught.exception))
        text = out.getvalue()
        self.assertIn("::warning::GradebookDetails postback failed for class 1/2", text)
        self.assertIn("::warning::GradebookDetails postback failed for class 2/2", text)
        self.assertIn("::warning::partial gradebook scrape: 1 class page(s) dropped", text)
        self.assertNotIn("Lab", text)
        self.assertNotIn("Art", text)

    def test_non_200_gradebook_raises(self):
        session = mock.Mock()
        session.get.return_value = _Response(
            503, "", f"{scraper.BASE_URL}/student/GradebookDetails.aspx"
        )
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(scraper.ScrapeError) as caught:
                list(scraper.iter_gradebook_class_pages(session, summary_listed_classes=True))
        self.assertIn("503", str(caught.exception))

    def test_login_gradebook_raises(self):
        session = mock.Mock()
        session.get.return_value = _Response(
            200, "<html></html>", f"{scraper.BASE_URL}/student/LoginParent.aspx"
        )
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(scraper.ScrapeError) as caught:
                list(scraper.iter_gradebook_class_pages(session, summary_listed_classes=True))
        self.assertIn("login", str(caught.exception).lower())

    def test_missing_dropdown_raises_when_the_summary_listed_classes(self):
        session = mock.Mock()
        session.get.return_value = _Response(
            200, NO_DROPDOWN_HTML, f"{scraper.BASE_URL}/student/GradebookDetails.aspx"
        )
        with redirect_stdout(io.StringIO()):
            with self.assertRaises(scraper.ScrapeError) as caught:
                list(scraper.iter_gradebook_class_pages(session, summary_listed_classes=True))
        self.assertIn("dropdown", str(caught.exception))

    def test_missing_dropdown_is_empty_when_the_summary_listed_nothing(self):
        session = mock.Mock()
        session.get.return_value = _Response(
            200, NO_DROPDOWN_HTML, f"{scraper.BASE_URL}/student/GradebookDetails.aspx"
        )
        with redirect_stdout(io.StringIO()):
            pages = list(scraper.iter_gradebook_class_pages(session, summary_listed_classes=False))
        self.assertEqual(pages, [])


class KidSecretTests(unittest.TestCase):
    COMPLETE = {
        "STUDENT_1_SN": "1001",
        "STUDENT_1_NAME": "Kid Alpha",
        "STUDENT_2_SN": "1002",
        "STUDENT_2_NAME": "Kid Beta",
    }
    STUDENTS = [
        {"sn": "1001", "name": "Kid Alpha", "school_code": "0"},
        {"sn": "1002", "name": "Kid Beta", "school_code": "0"},
    ]

    def _require(self, overrides=None, drop=()):
        env = dict(self.COMPLETE)
        if overrides:
            env.update(overrides)
        with mock.patch.dict(os.environ, env, clear=False):
            for key in drop:
                os.environ.pop(key, None)
            with mock.patch.object(scraper, "EMAIL", "parent@example.com"), \
                 mock.patch.object(scraper, "PASSWORD", "pw-example"), \
                 mock.patch.object(scraper, "STUDENTS", self.STUDENTS):
                scraper.require_scrape_config()

    def _assert_missing(self, message, overrides=None, drop=()):
        with self.assertRaises(scraper.ScrapeError) as caught:
            self._require(overrides, drop)
        text = str(caught.exception)
        self.assertEqual(text, message)
        for secret in (
            "1001",
            "1002",
            "Kid Alpha",
            "Kid Beta",
            "parent@example.com",
            "pw-example",
        ):
            self.assertNotIn(secret, text)
        return text

    def test_missing_student_1_name_fails_loudly(self):
        self._assert_missing(
            "missing name secret for student 1",
            drop=("STUDENT_1_NAME",),
        )

    def test_blank_student_1_name_fails_loudly(self):
        self._assert_missing(
            "missing name secret for student 1",
            overrides={"STUDENT_1_NAME": "   "},
        )

    def test_missing_student_1_number_fails_loudly(self):
        self._assert_missing(
            "missing student number secret for student 1",
            drop=("STUDENT_1_SN",),
        )

    def test_missing_student_2_name_fails_loudly(self):
        self._assert_missing(
            "missing name secret for student 2",
            overrides={"STUDENT_2_NAME": ""},
        )

    def test_missing_student_2_number_fails_loudly(self):
        self._assert_missing(
            "missing student number secret for student 2",
            drop=("STUDENT_2_SN",),
        )

    def test_blank_student_2_number_fails_loudly(self):
        self._assert_missing(
            "missing student number secret for student 2",
            overrides={"STUDENT_2_SN": " "},
        )

    def test_every_missing_kid_secret_is_named(self):
        self._assert_missing(
            "missing name secret for student 1 and student number secret for student 2",
            overrides={"STUDENT_1_NAME": "", "STUDENT_2_SN": ""},
        )

    def test_both_kids_configured_passes(self):
        self._require()

    def test_missing_other_kid_number_stops_before_the_other_kid_checks(self):
        env = dict(self.COMPLETE)
        env.pop("STUDENT_2_SN")
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("STUDENT_2_SN", None)
            with mock.patch.object(scraper, "EMAIL", "parent@example.com"), \
                 mock.patch.object(scraper, "PASSWORD", "pw-example"), \
                 mock.patch.object(scraper, "login") as login, \
                 mock.patch.object(scraper, "slot_identity_ok") as identity:
                with self.assertRaises(scraper.ScrapeError) as caught:
                    scraper.scrape_all()
        login.assert_not_called()
        identity.assert_not_called()
        text = str(caught.exception)
        self.assertEqual(text, "missing student number secret for student 2")
        for secret in ("1001", "1002", "Kid Alpha", "Kid Beta", "parent@example.com", "pw-example"):
            self.assertNotIn(secret, text)


if __name__ == "__main__":
    unittest.main()
