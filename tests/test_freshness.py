import json
import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = (ROOT / "index.html").read_text(encoding="utf-8")


def _extract_consts(source: str) -> str:
    lines = []
    for name in (
        "SCRAPE_SCHEDULE_UTC",
        "SCRAPE_WINDOW_START_UTC",
        "SCRAPE_GRACE_MS",
    ):
        m = re.search(rf"const\s+{name}\s*=\s*[\s\S]*?;", source)
        if not m:
            raise AssertionError(f"const {name} not found in index.html")
        lines.append(m.group(0))
    return "\n".join(lines)


def _extract_fn(source: str, name: str) -> str:
    m = re.search(rf"function\s+{re.escape(name)}\s*\(", source)
    if not m:
        raise AssertionError(f"function {name} not found in index.html")
    start = m.start()
    pdepth = 0
    i = source.index("(", start)
    while i < len(source):
        if source[i] == "(":
            pdepth += 1
        elif source[i] == ")":
            pdepth -= 1
            if pdepth == 0:
                break
        i += 1
    depth = 0
    i = source.index("{", i)
    while i < len(source):
        ch = source[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : i + 1]
        i += 1
    raise AssertionError(f"unterminated function {name}")


def _eval_freshness(data: dict, now_iso: str, student=None, tz: str | None = None) -> dict:
    snippet = "\n".join(
        [
            _extract_consts(INDEX_HTML),
            _extract_fn(INDEX_HTML, "esc"),
            _extract_fn(INDEX_HTML, "utcScheduleDayBounds"),
            _extract_fn(INDEX_HTML, "missedScheduledScrapes"),
            _extract_fn(INDEX_HTML, "metaLine"),
            _extract_fn(INDEX_HTML, "formatShortMonthDay"),
            _extract_fn(INDEX_HTML, "freshnessStatusView"),
            (
                f"const out = freshnessStatusView({json.dumps(data)}, "
                f"new Date({json.dumps(now_iso)}), {json.dumps(student)});"
            ),
            "console.log(JSON.stringify(out));",
        ]
    )
    env = dict(os.environ)
    if tz is not None:
        env["TZ"] = tz
    proc = subprocess.run(
        ["node", "-e", snippet],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return json.loads(proc.stdout.strip())


class FreshnessStatusViewTests(unittest.TestCase):
    def test_single_header_freshness_line_reused(self):
        self.assertEqual(INDEX_HTML.count('id="statusLine"'), 1)
        self.assertNotIn('id="staleBanner"', INDEX_HTML)
        self.assertIn("SCRAPE_SCHEDULE_UTC", INDEX_HTML)

    def test_first_run_worked_second_failed_is_fresh_winter_and_summer(self):
        # Winter (PST, -8): 09:07 UTC = 1:07 AM PT worked, 09:22 UTC failed; viewing at 11:05 UTC (3:05 AM PT)
        winter = _eval_freshness(
            {"last_updated": "2026-12-14T09:08:00Z", "summer_break": False},
            "2026-12-14T11:05:00Z",
        )
        self.assertEqual(winter["state"], "fresh")
        self.assertEqual(winter["lineClass"], "status fresh")
        self.assertIn("Aeries updated today, 1:08 AM PT", winter["text"])

        # Summer (PDT, -7): 09:07 UTC = 2:07 AM PT worked, 09:22 UTC failed; viewing at 11:05 UTC (4:05 AM PT)
        summer = _eval_freshness(
            {"last_updated": "2026-05-14T09:08:00Z", "summer_break": False},
            "2026-05-14T11:05:00Z",
        )
        self.assertEqual(summer["state"], "fresh")
        self.assertIn("Aeries updated today, 2:08 AM PT", summer["text"])

    def test_930pm_same_day_is_fresh(self):
        # Scrape succeeded at 09:25 UTC (1:25 AM PST); viewing at 9:30 PM PST (next UTC day 05:30Z) -> fresh!
        out = _eval_freshness(
            {"last_updated": "2026-12-14T09:25:00Z", "summer_break": False},
            "2026-12-15T05:30:00Z",
        )
        self.assertEqual(out["state"], "fresh")
        self.assertIn("Aeries updated today, 1:25 AM PT", out["text"])

    def test_inside_grace_window_is_still_fresh(self):
        # Yesterday 09:25Z; now is 10:40Z (before 09:22 + 90m = 10:52Z grace deadline) -> fresh
        out = _eval_freshness(
            {"last_updated": "2026-12-13T09:25:00Z", "summer_break": False},
            "2026-12-14T10:40:00Z",
        )
        self.assertEqual(out["state"], "fresh")

    def test_both_runs_failed_is_stale(self):
        # Yesterday 09:25Z; both 09:07Z and 09:22Z failed today; now is 11:00Z (past 10:52Z grace)
        out = _eval_freshness(
            {"last_updated": "2026-12-13T09:25:00Z", "summer_break": False},
            "2026-12-14T11:00:00Z",
        )
        self.assertEqual(out["state"], "stale")
        self.assertEqual(out["lineClass"], "status stale")
        self.assertEqual(out["dotClass"], "dot warn")
        self.assertEqual(out["text"], "Missed last night · updated Dec 13")
        self.assertIn("Overnight check missed", out["detail"])
        self.assertIn("Dec 13, 1:25 AM PT", out["detail"])

    def test_two_nights_missed_is_very_stale(self):
        out = _eval_freshness(
            {"last_updated": "2026-12-12T09:25:00Z", "summer_break": False},
            "2026-12-14T11:00:00Z",
        )
        self.assertEqual(out["state"], "very-stale")
        self.assertEqual(out["lineClass"], "status very-stale")
        self.assertEqual(out["dotClass"], "dot err")
        self.assertEqual(out["text"], "Not updated since Dec 12")
        self.assertIn("Not updated since Dec 12, 1:25 AM PT", out["detail"])

    def test_weekend_with_no_grade_changes_but_scrapes_running_is_fresh(self):
        out = _eval_freshness(
            {
                "last_updated": "2026-12-11T23:15:00Z",  # Fri Dec 11, 3:15 PM PST
                "last_scraped": "2026-12-13T09:08:00Z",  # Sun Dec 13, 09:08 UTC
                "summer_break": False,
            },
            "2026-12-14T02:00:00Z",  # Sun Dec 13, 6:00 PM PST
        )
        self.assertEqual(out["state"], "fresh")
        self.assertIn("Aeries updated Dec 11, 3:15 PM PT", out["text"])

    def test_result_does_not_change_with_browser_timezone(self):
        data = {"last_updated": "2026-12-13T09:25:00Z", "summer_break": False}
        now_iso = "2026-12-14T11:00:00Z"
        results = [
            _eval_freshness(data, now_iso, tz=tz)
            for tz in ("UTC", "America/Los_Angeles", "America/New_York", "Asia/Tokyo")
        ]
        for res in results:
            self.assertEqual(res["state"], "stale")
            self.assertEqual(res["text"], "Missed last night · updated Dec 13")
            self.assertEqual(res["detail"], results[0]["detail"])

    def test_per_student_freshness_kid_a_succeeds_kid_b_fails(self):
        # Global last_updated reflects Kid A's successful run at 09:08Z;
        # Kid B failed and kept yesterday's 09:24Z last_scraped.
        data = {
            "last_updated": "2026-12-14T09:08:00Z",
            "summer_break": False,
        }
        kid_a = {"sn": "1001", "name": "Student 1", "last_scraped": "2026-12-14T09:08:00Z"}
        kid_b = {"sn": "1002", "name": "Student 2", "last_scraped": "2026-12-13T09:24:00Z"}
        now_iso = "2026-12-14T15:00:00Z"

        out_a = _eval_freshness(data, now_iso, student=kid_a)
        out_b = _eval_freshness(data, now_iso, student=kid_b)

        self.assertEqual(out_a["state"], "fresh")
        self.assertIn("today, 1:08 AM PT", out_a["text"])
        self.assertEqual(out_b["state"], "stale")
        self.assertEqual(out_b["text"], "Missed last night · updated Dec 13")

    def test_summer_and_no_school_states(self):
        summer = _eval_freshness(
            {
                "last_updated": "2026-06-05T20:00:00Z",
                "summer_break": True,
                "school_session": {"active": False, "next_first_day": "2026-08-18"},
            },
            "2026-07-01T18:00:00Z",
        )
        self.assertEqual(summer["state"], "summer")
        self.assertEqual(summer["text"], "Summer break · back Aug 18")

        no_school = _eval_freshness(
            {
                "last_updated": "2026-12-19T20:00:00Z",
                "summer_break": False,
                "school_session": {"active": False, "next_first_day": "2027-01-05"},
            },
            "2026-12-26T18:00:00Z",
        )
        self.assertEqual(no_school["state"], "no-school")
        self.assertEqual(no_school["text"], "No school · back Jan 5")

    def test_missing_timestamp_in_session(self):
        out = _eval_freshness({"summer_break": False}, "2026-12-14T18:00:00Z")
        self.assertEqual(out["state"], "unknown")
        self.assertEqual(out["text"], "Update time unavailable")


if __name__ == "__main__":
    unittest.main()
