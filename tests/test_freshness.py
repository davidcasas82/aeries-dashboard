import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML = (ROOT / "index.html").read_text(encoding="utf-8")


def _extract_consts(source: str) -> str:
    lines = []
    for name in (
        "SCRAPE_SCHEDULE_HOUR_PT",
        "SCRAPE_SCHEDULE_MINUTE_PT",
        "SCRAPE_GRACE_MS",
        "SCRAPE_EARLY_CUSHION_MS",
    ):
        m = re.search(rf"const\s+{name}\s*=\s*[^;]+;", source)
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


def _eval_freshness(data: dict, now_iso: str) -> dict:
    snippet = "\n".join(
        [
            _extract_consts(INDEX_HTML),
            _extract_fn(INDEX_HTML, "esc"),
            _extract_fn(INDEX_HTML, "pacificDateParts"),
            _extract_fn(INDEX_HTML, "shiftCalendarDay"),
            _extract_fn(INDEX_HTML, "pacificLocalWindowUtcMs"),
            _extract_fn(INDEX_HTML, "missedScheduledScrapes"),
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

    def test_930pm_same_day_is_fresh(self):
        # Scrape succeeded at 1:25 AM PST (09:25Z); viewing at 9:30 PM PST (next day 05:30Z) -> >20h old, still fresh!
        out = _eval_freshness(
            {"last_updated": "2026-12-14T09:25:00Z", "summer_break": False},
            "2026-12-15T05:30:00Z",
        )
        self.assertEqual(out["state"], "fresh")
        self.assertEqual(out["lineClass"], "status fresh")
        self.assertIn("Aeries updated today, 1:25 AM PT", out["text"])

    def test_230am_inside_grace_window_is_still_fresh(self):
        # Yesterday's 1:25 AM PST scrape; now is 2:30 AM PST (before 2:52 AM grace deadline) -> fresh
        out = _eval_freshness(
            {"last_updated": "2026-12-13T09:25:00Z", "summer_break": False},
            "2026-12-14T10:30:00Z",
        )
        self.assertEqual(out["state"], "fresh")

    def test_300am_after_missed_scrape_is_stale(self):
        # Yesterday's 1:25 AM PST scrape; today's 1:22 AM PST scrape missed; now is 3:00 AM PST (past 2:52 AM grace)
        out = _eval_freshness(
            {"last_updated": "2026-12-13T09:25:00Z", "summer_break": False},
            "2026-12-14T11:00:00Z",
        )
        self.assertEqual(out["state"], "stale")
        self.assertEqual(out["lineClass"], "status stale")
        self.assertEqual(out["dotClass"], "dot warn")
        self.assertIn("Overnight check missed", out["text"])
        self.assertIn("Aeries updated Dec 13, 1:25 AM PT", out["text"])

    def test_weekend_with_no_grade_changes_but_scrapes_running_is_fresh(self):
        # Friday Aeries update time, but Sunday 1:24 AM PST scrape completed cleanly -> fresh, label shows Aeries time
        out = _eval_freshness(
            {
                "last_updated": "2026-12-11T23:15:00Z",  # Fri Dec 11, 3:15 PM PST
                "last_scraped": "2026-12-13T09:24:00Z",  # Sun Dec 13, 1:24 AM PST
                "summer_break": False,
            },
            "2026-12-14T02:00:00Z",  # Sun Dec 13, 6:00 PM PST
        )
        self.assertEqual(out["state"], "fresh")
        self.assertIn("Aeries updated Dec 11, 3:15 PM PT", out["text"])

    def test_two_missed_scrapes_is_very_stale(self):
        # Last scrape Dec 12 1:25 AM PST; missed Dec 13 and Dec 14; now is Dec 14 3:00 AM PST
        out = _eval_freshness(
            {"last_updated": "2026-12-12T09:25:00Z", "summer_break": False},
            "2026-12-14T11:00:00Z",
        )
        self.assertEqual(out["state"], "very-stale")
        self.assertEqual(out["lineClass"], "status very-stale")
        self.assertEqual(out["dotClass"], "dot err")
        self.assertIn("Not updated since Dec 12, 1:25 AM PT", out["text"])
        self.assertIn("overnight check missed", out["text"])

    def test_dst_spring_forward_edge(self):
        # 2026-03-08: clocks jump 2:00 AM PST -> 3:00 AM PDT.
        # 1:22 AM PST = 09:22Z; +90m grace = 10:52Z = 3:52 AM PDT.
        # 1. Scrape missed on Mar 8; at 3:30 AM PDT (10:30Z, 68m after 1:22 AM PST) -> still fresh (in grace)
        in_grace = _eval_freshness(
            {"last_updated": "2026-03-07T09:25:00Z", "summer_break": False},
            "2026-03-08T10:30:00Z",
        )
        self.assertEqual(in_grace["state"], "fresh")

        # 2. At 4:00 AM PDT (11:00Z, 98m after 1:22 AM PST) -> stale
        after_grace = _eval_freshness(
            {"last_updated": "2026-03-07T09:25:00Z", "summer_break": False},
            "2026-03-08T11:00:00Z",
        )
        self.assertEqual(after_grace["state"], "stale")

        # 3. Scrape succeeded at 1:25 AM PST on Mar 8; at 9:30 PM PDT (Mar 9 04:30Z) -> fresh
        same_evening = _eval_freshness(
            {"last_updated": "2026-03-08T09:25:00Z", "summer_break": False},
            "2026-03-09T04:30:00Z",
        )
        self.assertEqual(same_evening["state"], "fresh")

    def test_dst_fall_back_edge(self):
        # 2026-11-01: 1:00-1:59 AM occurs twice (PDT 08:xxZ, then PST 09:xxZ).
        # 1. Scrape ran during first 1:22 AM (PDT, 08:25Z); at 3:00 AM PST (11:00Z) -> fresh
        first_occ = _eval_freshness(
            {"last_updated": "2026-11-01T08:25:00Z", "summer_break": False},
            "2026-11-01T11:00:00Z",
        )
        self.assertEqual(first_occ["state"], "fresh")

        # 2. Scrape missed on Nov 1; at 2:30 AM PST (10:30Z, inside 90m grace of 1:22 AM PST) -> still fresh
        in_grace = _eval_freshness(
            {"last_updated": "2026-10-31T08:25:00Z", "summer_break": False},
            "2026-11-01T10:30:00Z",
        )
        self.assertEqual(in_grace["state"], "fresh")

        # 3. At 3:00 AM PST (11:00Z, past 2:52 AM PST grace) -> stale
        after_grace = _eval_freshness(
            {"last_updated": "2026-10-31T08:25:00Z", "summer_break": False},
            "2026-11-01T11:00:00Z",
        )
        self.assertEqual(after_grace["state"], "stale")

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
