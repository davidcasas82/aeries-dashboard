"""Unit tests for Assignment sheet grade-impact matching and point formatting.

Runs index.html's real JS helpers under Node to verify:
- Prefix/substring titles like "Quiz 1" vs "Quiz 10" and "Unit 2 Test" vs
  "Unit 2 Test Retake" do not cross-match.
- Exact normalized titles, assignment numbers, and unambiguous single-candidate
  loose matches (with score or due-date confirmation) resolve accurately.
- Live progress.py point strings without units ("3.0") get " pts" appended.
"""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parents[1].joinpath("index.html").read_text(encoding="utf-8")


def _extract_fn(name):
    m = re.search(rf"function {name}\b[^{{]*\{{", HTML)
    if not m:
        raise AssertionError(f"function {name} not found in index.html")
    i = m.end() - 1
    depth = 0
    while i < len(HTML):
        ch = HTML[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return HTML[m.start() : i + 1]
        i += 1
    raise AssertionError(f"unterminated function {name}")


HELPERS = "\n".join(
    _extract_fn(fn)
    for fn in (
        "normalizeName",
        "selectedStudent",
        "formatImpactPoints",
        "titleTokens",
        "tokenSubset",
        "itemScoreText",
        "findAssignmentGradeImpact",
    )
)


def _run_node(expr, progress_doc):
    script = (
        f"let progressDoc = {json.dumps(progress_doc)};\n"
        f"{HELPERS}\n"
        f"process.stdout.write(JSON.stringify({expr}));\n"
    )
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class AssignmentImpactMatchTests(unittest.TestCase):
    def test_prefix_titles_do_not_cross_match(self):
        doc = {
            "students": [
                {
                    "sn": "1",
                    "classes": [
                        {
                            "course": "Physics",
                            "recent": [
                                {
                                    "date": "2026-12-11",
                                    "when": "Fri, Dec 11",
                                    "from_letter": "B+",
                                    "from_percent": 87,
                                    "to_letter": "B",
                                    "to_percent": 84,
                                    "impacts": [
                                        {"title": "Quiz 1", "score": "15/20", "direction": "down", "points": "1.5"},
                                        {"title": "Unit 2 Test", "score": "38/50", "direction": "down", "points": "2.4"},
                                    ],
                                }
                            ],
                            "earlier": [],
                        }
                    ],
                }
            ]
        }
        # "Quiz 10" must NOT match "Quiz 1" (quiz10 contains quiz1)
        got_q10 = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Quiz 10', points_earned: 19, points_possible: 20 })",
            doc,
        )
        self.assertIsNone(got_q10)

        # "Unit 2 Test Retake" must NOT match "Unit 2 Test" when scores/dates differ or are absent
        got_retake = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Unit 2 Test Retake', points_earned: 46, points_possible: 50 })",
            doc,
        )
        self.assertIsNone(got_retake)

        got_retake_no_score = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Unit 2 Test Retake' })",
            doc,
        )
        self.assertIsNone(got_retake_no_score)

        # Exact matches still resolve and append " pts"
        got_q1 = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Quiz 1' })",
            doc,
        )
        self.assertIsNotNone(got_q1)
        self.assertEqual(got_q1["points"], "1.5 pts")

    def test_exact_match_wins_when_both_prefix_and_longer_title_exist(self):
        doc = {
            "students": [
                {
                    "sn": "1",
                    "classes": [
                        {
                            "course": "Physics",
                            "recent": [
                                {
                                    "date": "2026-12-11",
                                    "when": "Fri, Dec 11",
                                    "from_letter": "A-",
                                    "from_percent": 90,
                                    "to_letter": "B+",
                                    "to_percent": 88,
                                    "impacts": [
                                        {"title": "Quiz 1", "score": "14/20", "direction": "down", "points": "1.2"},
                                        {"title": "Quiz 10", "score": "19/20", "direction": "up", "points": "0.8"},
                                    ],
                                }
                            ],
                            "earlier": [],
                        }
                    ],
                }
            ]
        }
        got_q10 = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Quiz 10' })",
            doc,
        )
        self.assertIsNotNone(got_q10)
        self.assertEqual(got_q10["direction"], "up")
        self.assertEqual(got_q10["points"], "0.8 pts")

    def test_loose_match_requires_single_candidate_and_secondary_confirmation(self):
        doc = {
            "students": [
                {
                    "sn": "1",
                    "classes": [
                        {
                            "course": "Biology",
                            "recent": [
                                {
                                    "date": "2026-12-10",
                                    "when": "Thu, Dec 10",
                                    "from_letter": "B+",
                                    "from_percent": 89,
                                    "to_letter": "A-",
                                    "to_percent": 91,
                                    "impacts": [
                                        {"title": "Lab 6 Write-up (Honors)", "score": "24/25", "direction": "up", "points": "2.0"},
                                    ],
                                }
                            ],
                            "earlier": [],
                        }
                    ],
                }
            ]
        }
        got = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Biology', title: 'Lab 6 Write-up', points_earned: 24, points_possible: 25 })",
            doc,
        )
        self.assertIsNotNone(got)
        self.assertEqual(got["points"], "2.0 pts")

    def test_format_impact_points_adds_pts_only_when_missing(self):
        self.assertEqual(_run_node("formatImpactPoints('3.0')", {}), "3.0 pts")
        self.assertEqual(_run_node("formatImpactPoints('3.0 pts')", {}), "3.0 pts")
        self.assertEqual(_run_node("formatImpactPoints('')", {}), "")


if __name__ == "__main__":
    unittest.main()
