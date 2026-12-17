"""Upcoming tab order: latest due date first, undated rows last."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

HTML = Path(__file__).resolve().parents[1].joinpath("index.html").read_text()


def _extract_functions(names):
    chunks = []
    for name in names:
        match = re.search(rf"^( *)function {name}\(.*?^\1\}}$", HTML, re.M | re.S)
        if not match:
            raise AssertionError(f"Could not find function {name} in index.html")
        chunks.append(match.group(0))
    return "\n".join(chunks)


def _sort_upcoming(items):
    script = (
        _extract_functions(["parseDate", "glanceParseDay", "sortUpcomingList"])
        + "\nconst items = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        + "const sorted = sortUpcomingList(items);\n"
        + "process.stdout.write(JSON.stringify({\n"
        + "  sorted: sorted.map((it) => it.title),\n"
        + "  input: items.map((it) => it.title),\n"
        + "}));\n"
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
class UpcomingSortTests(unittest.TestCase):
    def test_newest_due_date_first_and_undated_last(self):
        result = _sort_upcoming([
            {"title": "Early Quiz", "due_date": "12/15/2026"},
            {"title": "No Date Beta", "due_date": ""},
            {"title": "Late Project", "due_iso": "2026-12-22"},
            {"title": "Same Day A", "due_date": "12/18/2026"},
            {"title": "No Date Alpha", "due_iso": ""},
            {"title": "Same Day B", "due_date": "12/18/2026"},
            {"title": "Mid Lab", "due_date": "12/20/2026"},
        ])
        self.assertEqual(
            result["sorted"],
            [
                "Late Project",
                "Mid Lab",
                "Same Day A",
                "Same Day B",
                "Early Quiz",
                "No Date Alpha",
                "No Date Beta",
            ],
        )
        self.assertEqual(
            result["input"],
            [
                "Early Quiz",
                "No Date Beta",
                "Late Project",
                "Same Day A",
                "No Date Alpha",
                "Same Day B",
                "Mid Lab",
            ],
        )
