"""Unit tests for Assignment sheet grade-impact matching and point formatting.

Runs index.html's real JS helpers under Node to verify:
- Matching uses Aeries assignment number or exact normalized title only.
- A Retake title never matches a non-retake title (even with identical score).
- Duplicate exact-title candidates tiebreak by assignment number, then category,
  then points/score — NOT move.date vs due_date — and return null if still
  ambiguous.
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
        "isRetakeTitle",
        "itemScoreText",
        "impactPointsPossible",
        "disambiguateImpactCandidates",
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
    def test_retake_with_same_score_never_matches_original_test(self):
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
        # Same score (38/50), Retake title -> must NOT match original "Unit 2 Test"
        got_retake = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Unit 2 Test Retake', points_earned: 38, points_possible: 50 })",
            doc,
        )
        self.assertIsNone(got_retake)

        # Reverse: original title must NOT match a "Retake" impact even with same score
        doc_retake_only = {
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
                                    "from_letter": "B",
                                    "from_percent": 84,
                                    "to_letter": "B+",
                                    "to_percent": 87,
                                    "impacts": [
                                        {"title": "Unit 2 Test Retake", "score": "38/50", "direction": "up", "points": "2.4"},
                                    ],
                                }
                            ],
                            "earlier": [],
                        }
                    ],
                }
            ]
        }
        got_orig = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Unit 2 Test', points_earned: 38, points_possible: 50 })",
            doc_retake_only,
        )
        self.assertIsNone(got_orig)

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
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Quiz 10', points_earned: 15, points_possible: 20 })",
            doc,
        )
        self.assertIsNone(got_q10)

        got_q1 = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'Physics', title: 'Quiz 1' })",
            doc,
        )
        self.assertIsNotNone(got_q1)
        self.assertEqual(got_q1["points"], "1.5 pts")

    def test_exact_aeries_number_matches_even_with_renamed_title(self):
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
                                        {"number": "14", "title": "Lab 6 Write-up (Honors)", "score": "24/25", "direction": "up", "points": "2.0"},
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
            "findAssignmentGradeImpact({ sn: '1' }, { number: '14', class_name: 'Biology', title: 'Lab 6 Write-up', points_earned: 24, points_possible: 25 })",
            doc,
        )
        self.assertIsNotNone(got)
        self.assertEqual(got["points"], "2.0 pts")

    def test_duplicate_exact_titles_tiebreak_by_number_category_points_not_move_date(self):
        doc = {
            "students": [
                {
                    "sn": "1",
                    "classes": [
                        {
                            "course": "History",
                            "recent": [
                                {
                                    "date": "2026-12-10",
                                    "when": "Thu, Dec 10",
                                    "from_letter": "B+",
                                    "from_percent": 88,
                                    "to_letter": "B",
                                    "to_percent": 86,
                                    "impacts": [
                                        {"title": "Chapter Review", "category": "Homework", "score": "10/10", "direction": "up", "points": "0.5"},
                                    ],
                                },
                                {
                                    "date": "2026-12-08",
                                    "when": "Tue, Dec 8",
                                    "from_letter": "A-",
                                    "from_percent": 90,
                                    "to_letter": "B+",
                                    "to_percent": 88,
                                    "impacts": [
                                        {"title": "Chapter Review", "category": "Quizzes", "score": "16/20", "direction": "down", "points": "2.0"},
                                    ],
                                },
                            ],
                            "earlier": [],
                        }
                    ],
                }
            ]
        }
        # Disambiguates by category even if due_date happens to equal the other move's date
        got_by_cat = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'History', title: 'Chapter Review', category: 'Quizzes', due_date: '2026-12-10' })",
            doc,
        )
        self.assertIsNotNone(got_by_cat)
        self.assertEqual(got_by_cat["points"], "2.0 pts")

        # Disambiguates by points/score when category is absent
        got_by_score = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'History', title: 'Chapter Review', points_earned: 10, points_possible: 10 })",
            doc,
        )
        self.assertIsNotNone(got_by_score)
        self.assertEqual(got_by_score["points"], "0.5 pts")

        # Still ambiguous when neither number, category, nor points distinguish them (even if due_date == move.date!) -> returns null
        got_ambiguous = _run_node(
            "findAssignmentGradeImpact({ sn: '1' }, { class_name: 'History', title: 'Chapter Review', due_date: '2026-12-10' })",
            doc,
        )
        self.assertIsNone(got_ambiguous)

    def test_format_impact_points_adds_pts_only_when_missing(self):
        self.assertEqual(_run_node("formatImpactPoints('3.0')", {}), "3.0 pts")
        self.assertEqual(_run_node("formatImpactPoints('3.0 pts')", {}), "3.0 pts")
        self.assertEqual(_run_node("formatImpactPoints('')", {}), "")


if __name__ == "__main__":
    unittest.main()
