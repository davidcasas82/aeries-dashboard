"""The grades POST carries today's history rows, plus a row that just lost its assignment list.

A failed history GET sends no history and does not publish progress.
"""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import scraper  # noqa: E402

TODAY = date(2026, 12, 8)
OLD_DAY = "2026-08-01"


def _snap(day, pct=90.0):
    return {"date": day, "classes": {"Lab": {"pct": pct}}}


class HistoryUploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.history_path = Path(self.tmp.name) / "grade_history.json"
        self.output_path = Path(self.tmp.name) / "grades_data.json"
        self.posts = []

        def fake(method, path, token, payload=None):
            if method == "GET" and path == "/v1/grades/history":
                raise RuntimeError("history unavailable")
            self.posts.append((method, path, payload))
            if method == "GET" and path == "/v1/grades/latest":
                return {"latest": {"students": []}}
            if method == "GET" and path == scraper.PROGRESS_DOC_PATH:
                return {"doc": {}, "version": 3}
            if method == "GET":
                return {"doc": {}}
            return {"version": 1}

        for patch in (
            mock.patch.object(scraper, "HISTORY_FILE", self.history_path),
            mock.patch.object(scraper, "OUTPUT_FILE", self.output_path),
            mock.patch.object(scraper, "family_data_configured", return_value=True),
            mock.patch.object(scraper, "family_unlock", return_value="token"),
            mock.patch.object(scraper, "family_request", side_effect=fake),
            mock.patch.object(scraper, "pacific_today", return_value=TODAY),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_upload_body_carries_only_todays_rows(self):
        history = {"students": {
            "s1": {"name": "", "snapshots": [_snap(OLD_DAY, 80), _snap(TODAY.isoformat(), 91)]},
            "s2": {"name": "", "snapshots": [_snap(OLD_DAY, 70)]},
        }}
        scraper.persist_grades({"students": []}, history)

        self.assertEqual(len(self.posts), 1)
        method, path, body = self.posts[0]
        self.assertEqual((method, path), ("POST", "/v1/grades"))
        self.assertEqual(set(body), {"latest", "history"})
        uploaded = body["history"]["students"]
        self.assertEqual(set(uploaded), {"s1"})
        self.assertEqual([snap["date"] for snap in uploaded["s1"]["snapshots"]], [TODAY.isoformat()])

        saved = json.loads(self.history_path.read_text())
        self.assertEqual(
            [snap["date"] for snap in saved["students"]["s1"]["snapshots"]],
            [OLD_DAY, TODAY.isoformat()],
        )
        self.assertEqual([snap["date"] for snap in saved["students"]["s2"]["snapshots"]], [OLD_DAY])
        self.assertEqual(
            [snap["date"] for snap in history["students"]["s1"]["snapshots"]],
            [OLD_DAY, TODAY.isoformat()],
        )
        self.assertNotIn("complete", saved)

    def test_failed_history_get_omits_history_from_the_upload(self):
        history = scraper.load_grade_history()
        self.assertFalse(history.complete)
        scraper.upsert_student_snapshot(history, "s1", "", _snap(TODAY.isoformat()))
        scraper.persist_grades({"students": []}, history)

        self.assertEqual(len(self.posts), 1)
        method, path, body = self.posts[0]
        self.assertEqual((method, path), ("POST", "/v1/grades"))
        self.assertEqual(set(body), {"latest"})
        self.assertNotIn("history", body)
        self.assertFalse(self.history_path.exists())
        self.assertEqual(history["students"]["s1"]["snapshots"][0]["date"], TODAY.isoformat())

    def test_a_complete_history_with_no_today_row_omits_history(self):
        history = {"students": {"s1": {"name": "", "snapshots": [_snap(OLD_DAY)]}}}
        scraper.persist_grades({"students": []}, history)
        self.assertNotIn("history", self.posts[0][2])
        saved = json.loads(self.history_path.read_text())
        self.assertEqual(saved["students"]["s1"]["snapshots"][0]["date"], OLD_DAY)

    def test_upload_includes_the_row_that_just_lost_its_assignment_list(self):
        just_aged = date.fromordinal(TODAY.toordinal() - (scraper.HISTORY_ITEM_DAYS + 1))
        still_listed = date.fromordinal(TODAY.toordinal() - scraper.HISTORY_ITEM_DAYS)
        history = {"students": {"s1": {"name": "", "snapshots": [
            _snap(OLD_DAY, 80),
            {
                "date": just_aged.isoformat(),
                "classes": {"Lab": {
                    "pct": 85,
                    "items": [{"title": "Old lab", "due": "2026-11-01", "state": "marked"}],
                    "scores": {"oldlab": [8, 10]},
                }},
            },
            {
                "date": still_listed.isoformat(),
                "classes": {"Lab": {
                    "pct": 88,
                    "items": [{"title": "Recent lab", "due": "2026-11-20", "state": "open"}],
                    "scores": {"recentlab": [9, 10]},
                }},
            },
        ]}}}
        scraper.upsert_student_snapshot(history, "s1", "", _snap(TODAY.isoformat(), 91))
        scraper.persist_grades({"students": []}, history)

        uploaded = self.posts[0][2]["history"]["students"]["s1"]["snapshots"]
        by_date = {snap["date"]: snap for snap in uploaded}
        self.assertEqual(set(by_date), {just_aged.isoformat(), TODAY.isoformat()})
        aged = by_date[just_aged.isoformat()]["classes"]["Lab"]
        self.assertNotIn("items", aged)
        self.assertEqual(aged["scores"], {"oldlab": [8, 10]})
        saved = json.loads(self.history_path.read_text())
        saved_rows = {snap["date"]: snap for snap in saved["students"]["s1"]["snapshots"]}
        self.assertNotIn("items", saved_rows[just_aged.isoformat()]["classes"]["Lab"])
        self.assertIn("items", saved_rows[still_listed.isoformat()]["classes"]["Lab"])
        self.assertNotIn(still_listed.isoformat(), by_date)
        self.assertNotIn(OLD_DAY, by_date)
        self.assertNotIn("_just_stripped", saved)

    def test_failed_history_get_does_not_put_progress(self):
        with mock.patch.object(scraper, "require_scrape_config"), \
             mock.patch.object(scraper, "is_summer_break", return_value=False), \
             mock.patch.object(scraper, "login", return_value=object()), \
             mock.patch.object(scraper.classroom, "fetch_classroom_exports", return_value={}), \
             mock.patch.object(scraper, "STUDENTS", []):
            scraper.scrape_all()

        progress_calls = [call for call in self.posts if call[1] == scraper.PROGRESS_DOC_PATH]
        self.assertEqual(progress_calls, [])
        grades = [call for call in self.posts if call[0] == "POST" and call[1] == "/v1/grades"]
        self.assertEqual(len(grades), 1)
        self.assertNotIn("history", grades[0][2])

    def test_publish_only_with_no_local_history_omits_history(self):
        self.output_path.write_text(json.dumps({"students": []}))
        scraper.publish_existing()
        body = self.posts[0][2]
        self.assertEqual((self.posts[0][0], self.posts[0][1]), ("POST", "/v1/grades"))
        self.assertEqual(set(body), {"latest"})
        self.assertNotIn("history", body)
        self.assertFalse(self.history_path.exists())

    def test_more_than_120_days_keeps_the_oldest_day(self):
        history = {"students": {}}
        start = date(2026, 1, 1)
        days = [date.fromordinal(start.toordinal() + i) for i in range(121)]
        for day in days:
            scraper.upsert_student_snapshot(history, "s1", "", _snap(day.isoformat()))
        snaps = history["students"]["s1"]["snapshots"]
        self.assertEqual(len(snaps), 121)
        self.assertGreater(len(snaps), 120)
        self.assertEqual(snaps[0]["date"], "2026-01-01")
        self.assertEqual(snaps[-1]["date"], days[-1].isoformat())


if __name__ == "__main__":
    unittest.main()
