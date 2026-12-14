import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = (ROOT / "index.html").read_text(encoding="utf-8")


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


def _eval_freshness(data: dict, now_iso: str) -> dict:
    snippet = "\n".join(
        [
            _extract_fn(INDEX_HTML, "esc"),
            _extract_fn(INDEX_HTML, "formatShortMonthDay"),
            _extract_fn(INDEX_HTML, "freshnessStatusView"),
            f"const out = freshnessStatusView({json.dumps(data)}, new Date({json.dumps(now_iso)}));",
            "console.log(JSON.stringify(out));",
        ]
    )
    proc = subprocess.run(
        ["node", "-e", snippet],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout.strip())


class FreshnessStatusViewTests(unittest.TestCase):
    def test_single_header_freshness_line_reused(self):
        self.assertEqual(INDEX_HTML.count('id="statusLine"'), 1)
        self.assertNotIn('id="staleBanner"', INDEX_HTML)

    def test_fresh_today_in_pacific_time(self):
        out = _eval_freshness(
            {"last_updated": "2026-12-14T22:48:00Z", "summer_break": False},
            "2026-12-14T23:30:00Z",
        )
        self.assertEqual(out["state"], "fresh")
        self.assertEqual(out["lineClass"], "status fresh")
        self.assertIn("Aeries updated today, 2:48 PM PT", out["text"])

    def test_fresh_prior_day_under_20_hours(self):
        out = _eval_freshness(
            {"last_updated": "2026-12-14T00:48:00Z", "summer_break": False},
            "2026-12-14T16:00:00Z",
        )
        self.assertEqual(out["state"], "fresh")
        self.assertIn("Aeries updated Dec 13, 4:48 PM PT", out["text"])

    def test_stale_when_overnight_scrape_missed(self):
        out = _eval_freshness(
            {"last_updated": "2026-12-13T16:00:00Z", "summer_break": False},
            "2026-12-14T18:00:00Z",
        )
        self.assertEqual(out["state"], "stale")
        self.assertEqual(out["lineClass"], "status stale")
        self.assertEqual(out["dotClass"], "dot warn")
        self.assertIn("Overnight check missed", out["text"])
        self.assertIn("Aeries updated Dec 13, 8:00 AM PT", out["text"])

    def test_very_stale_over_44_hours(self):
        out = _eval_freshness(
            {"last_updated": "2026-12-11T16:00:00Z", "summer_break": False},
            "2026-12-14T18:00:00Z",
        )
        self.assertEqual(out["state"], "very-stale")
        self.assertEqual(out["lineClass"], "status very-stale")
        self.assertEqual(out["dotClass"], "dot err")
        self.assertIn("Not updated since Dec 11, 8:00 AM PT", out["text"])
        self.assertIn("overnight check missed", out["text"])

    def test_summer_break_is_honest_and_never_stale(self):
        out = _eval_freshness(
            {
                "last_updated": "2026-06-05T20:00:00Z",
                "summer_break": True,
                "school_session": {
                    "active": False,
                    "last_day": "2026-06-05",
                    "next_first_day": "2026-08-18",
                },
            },
            "2026-07-01T18:00:00Z",
        )
        self.assertEqual(out["state"], "summer")
        self.assertEqual(out["lineClass"], "status paused")
        self.assertIn("Summer break", out["text"])
        self.assertIn("resumes Aug 18", out["text"])
        self.assertIn("updated Jun 5", out["text"])
        self.assertNotIn("missed", out["text"].lower())

    def test_no_school_pause_when_session_inactive(self):
        out = _eval_freshness(
            {
                "last_updated": "2026-12-19T20:00:00Z",
                "summer_break": False,
                "school_session": {
                    "active": False,
                    "reason": "Winter recess",
                    "next_first_day": "2027-01-05",
                },
            },
            "2026-12-26T18:00:00Z",
        )
        self.assertEqual(out["state"], "no-school")
        self.assertEqual(out["lineClass"], "status paused")
        self.assertIn("No school", out["text"])
        self.assertIn("resumes Jan 5", out["text"])
        self.assertIn("updated Dec 19", out["text"])

    def test_missing_timestamp_in_session(self):
        out = _eval_freshness({"summer_break": False}, "2026-12-14T18:00:00Z")
        self.assertEqual(out["state"], "unknown")
        self.assertIn("Aeries update time unavailable", out["text"])


if __name__ == "__main__":
    unittest.main()
