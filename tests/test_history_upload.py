"""The grades POST carries today's history rows only, and a failed history GET sends none."""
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
            if method == "GET":
                raise RuntimeError("history unavailable")
            self.posts.append((method, path, payload))
            return {}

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
