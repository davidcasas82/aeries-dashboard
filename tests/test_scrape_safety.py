import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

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


def _student(sn, name):
    return {
        "sn": sn,
        "name": name,
        "school_code": "0",
        "classes": [{"course_name": "Lab", "period": 1}],
        "assignments_by_class": [],
    }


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
        session = self._session(200, f"{scraper.BASE_URL}/student/Dashboard.aspx")
        self.assertTrue(scraper.switch_student(session, "0", "s1"))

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


if __name__ == "__main__":
    unittest.main()
