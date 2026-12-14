"""Unit tests for class-sheet assignment badge precedence: missing > graded > awaiting > upcoming."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parents[1].joinpath("index.html").read_text()

FUNCS = [
    "parseDate",
    "glanceParseDay",
    "daysFromToday",
    "isAeriesFlaggedMissing",
    "isTurnedInOnClassroom",
    "isTurnedIn",
    "glanceSubmitted",
    "scoreStatusCode",
    "getScoreClass",
    "assignmentScoreDisplay",
    "glanceWorkMissing",
    "glanceWorkDone",
    "glanceScoreMark",
    "glanceWorkDue",
    "glanceWorkBucket",
    "glanceWorkBadge",
]


def _extract_functions(names):
    chunks = []
    for name in names:
        match = re.search(rf"^( *)function {name}\(.*?^\1\}}$", HTML, re.M | re.S)
        if not match:
            raise AssertionError(f"Could not find function {name} in index.html")
        chunks.append(match.group(0))
    return "\n".join(chunks)


def _eval_badges(items, today_iso="2026-12-14"):
    script = (
        f"const TODAY = new Date({json.dumps(today_iso + 'T00:00:00')});\n"
        + _extract_functions(FUNCS)
        + "\nconst items = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        + "process.stdout.write(JSON.stringify(items.map((it) => glanceWorkBadge(it))));\n"
    )
    done = subprocess.run(
        ["node", "-e", script],
        input=json.dumps(items),
        capture_output=True,
        text=True,
    )
    if done.returncode:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class WorkBadgePrecedenceTests(unittest.TestCase):
    def test_precedence_missing_gt_graded_gt_awaiting_gt_upcoming(self):
        items = [
            # Missing beats awaiting & score marks (ungraded Aeries-flagged missing)
            {
                "name": "Problem Set 4.2",
                "due_date": "12/11/2026",
                "aeries_missing": True,
                "score_raw": "M",
                "points_possible": 15,
            },
            # Missing even when submitted in Classroom
            {
                "name": "Lab Sheet",
                "due_date": "12/11/2026",
                "aeries_missing": True,
                "classroom": {"state": "TURNED_IN"},
            },
            # Graded beats awaiting
            {
                "name": "Quiz 3",
                "due_date": "12/08/2026",
                "points_earned": 31,
                "points_possible": 50,
            },
            # Past due & ungraded -> Awaiting
            {
                "name": "Lab 5 Report",
                "due_date": "12/10/2026",
                "points_possible": 25,
            },
            # Turned in & ungraded -> Awaiting
            {
                "name": "Essay Draft",
                "due_date": "12/19/2026",
                "classroom": {"state": "TURNED_IN"},
            },
            # Future due & ungraded & not missing -> Upcoming (neutral, never awaiting)
            {
                "name": "Unit 4 Quiz",
                "due_date": "12/15/2026",
                "points_possible": 50,
            },
        ]
        got = _eval_badges(items)
        self.assertEqual(got[0], {"text": "Missing", "tone": "missing"})
        self.assertEqual(got[1], {"text": "Missing", "tone": "missing"})
        self.assertEqual(got[2]["tone"], "graded")
        self.assertIn("31", got[2]["text"])
        self.assertEqual(got[3], {"text": "Awaiting", "tone": "awaiting"})
        self.assertEqual(got[4], {"text": "Awaiting", "tone": "awaiting"})
        self.assertEqual(got[5], {"text": "Upcoming", "tone": "upcoming"})


if __name__ == "__main__":
    unittest.main()
