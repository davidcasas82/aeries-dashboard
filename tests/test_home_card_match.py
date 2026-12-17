"""Home card counts use one course key on the card and the work-doc class name."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import class_match

HTML = Path(__file__).resolve().parents[1].joinpath("index.html").read_text(encoding="utf-8")


def _extract_fn(name):
    match = re.search(rf"function {name}\b[^{{]*\{{", HTML)
    if not match:
        raise AssertionError(f"function {name} not found in index.html")
    index = match.end() - 1
    depth = 0
    while index < len(HTML):
        ch = HTML[index]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return HTML[match.start() : index + 1]
        index += 1
    raise AssertionError(f"unterminated function {name}")


HELPERS = "\n".join(
    _extract_fn(name)
    for name in ("normalizeName", "courseMatchKey", "periodNumber", "workItemMatchesCard")
)


def _count(items, card):
    script = (
        HELPERS
        + "\nconst items = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        + f"const card = {json.dumps(card)};\n"
        + "const n = items.filter(it => it.bucket === 'missing' && workItemMatchesCard(it, card)).length;\n"
        + "process.stdout.write(String(n));\n"
    )
    done = subprocess.run(
        ["node", "-e", script],
        input=json.dumps(items),
        capture_output=True,
        text=True,
    )
    if done.returncode:
        raise AssertionError(done.stderr)
    return int(done.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class HomeCardCourseMatchTests(unittest.TestCase):
    def test_a_period_or_section_suffix_still_counts_on_the_card(self):
        items = [
            {"class_name": "Lab Course - Period 4", "bucket": "missing", "title": "Item 1"},
            {"class_name": "4- Lab Course", "bucket": "missing", "title": "Item 2"},
            {"class_name": "Lab Course (Section 2)", "bucket": "waiting", "title": "Item 3"},
            {"class_name": "Algebra 2", "bucket": "missing", "title": "Item 4"},
        ]
        card = {"course": "Lab Course"}
        self.assertEqual(_count(items, card), 2)
        self.assertEqual(_count(items, {"course": "Algebra 2"}), 1)
        self.assertEqual(_count(items, {"course": "Algebra"}), 0)
        self.assertEqual(class_match.course_match_key("Lab Course - Period 4"), class_match.course_match_key("Lab Course"))

    def test_different_periods_do_not_share_a_count(self):
        items = [
            {"class_name": "Lab Course - Period 4", "period": 4, "bucket": "missing"},
            {"class_name": "Lab Course", "period": 1, "bucket": "missing"},
        ]
        self.assertEqual(_count(items, {"course": "Lab Course", "period": 4}), 1)
        self.assertEqual(_count(items, {"course": "Lab Course", "period": 1}), 1)

    def test_javascript_key_matches_the_python_key(self):
        names = [
            "Lab Course",
            "4- Lab Course",
            "P4- Lab Course",
            "Lab Course - Period 4",
            "Period 4 - Lab Course",
            "Lab Course (Section 2)",
            "Algebra 2",
            "Algebra 2 - Period 3",
            "AP Lab Course",
        ]
        script = (
            HELPERS
            + "\nconst names = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
            + "process.stdout.write(JSON.stringify(names.map(courseMatchKey)));\n"
        )
        done = subprocess.run(
            ["node", "-e", script],
            input=json.dumps(names),
            capture_output=True,
            text=True,
        )
        if done.returncode:
            raise AssertionError(done.stderr)
        js_keys = json.loads(done.stdout)
        self.assertEqual(js_keys, [class_match.course_match_key(name) for name in names])


if __name__ == "__main__":
    unittest.main()
