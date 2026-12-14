"""Class rows open the detail drawer, and that drawer links to inline class history."""

import re
import shutil
import subprocess
import unittest
from pathlib import Path
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "index.html").read_text()
STYLE_CSS = (ROOT / "style.css").read_text()


def _fn(name):
    match = re.search(rf"^( *)function {name}\(.*?^\1\}}$", HTML, re.M | re.S)
    if not match:
        raise AssertionError(name)
    return match.group(0)


class StandingDrawerSmokeTests(unittest.TestCase):
    def test_class_rows_carry_data_glance(self):
        button = re.search(r'<button type="button" class="class-card card.*?</button>', HTML, re.S)
        self.assertIsNotNone(button)
        markup = button.group(0)
        self.assertIn('data-glance="${esc(card.id)}"', markup)
        self.assertNotIn("data-progress", markup)
        self.assertIn("Open detail for", markup)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_drawer_renders_a_history_link(self):
        drawer = re.search(r'<aside class="glance-drawer".*?</aside>', HTML, re.S)
        self.assertIsNotNone(drawer)
        anchor = re.search(
            r'<a class="glance-history" id="glanceHistory"[^>]*>([^<]+)</a>',
            drawer.group(0),
        )
        self.assertIsNotNone(anchor)
        self.assertEqual(anchor.group(1), "Grade history →")
        self.assertIn("historyLink.href = standingHistoryHref(student, course);", HTML)
        script = (
            _fn("standingHistoryHref")
            + "\nprocess.stdout.write(standingHistoryHref({ sn: '9' }, 'Lab & Lecture'));\n"
        )
        done = subprocess.run(["node", "-e", script], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(
            done.stdout,
            "progress.html?student=9#" + quote("Lab & Lecture", safe=""),
        )


def _css_block(css, header):
    start = css.find(header)
    if start < 0:
        raise AssertionError(header)
    brace = css.find("{", start)
    depth = 0
    for i in range(brace, len(css)):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[brace + 1:i]
    raise AssertionError(f"unclosed {header}")


class MobileDrawerSheetTests(unittest.TestCase):
    def test_phone_sheet_is_one_tall_scroll_and_desktop_still_pins_the_header(self):
        mobile = _css_block(STYLE_CSS, "@media (max-width: 620px)")
        drawer = _css_block(mobile, ".glance-drawer{")
        self.assertIn("top: calc(env(safe-area-inset-top, 0px) + 12px);", drawer)
        self.assertIn("max-height: calc(100dvh - env(safe-area-inset-top, 0px) - 12px);", drawer)
        self.assertIn("overflow-y: auto;", drawer)
        self.assertNotIn("78vh", mobile)
        self.assertIn("display: contents;", _css_block(mobile, ".glance-drawer-top{"))
        self.assertIn("overflow: visible;", _css_block(mobile, ".glance-drawer-body{"))
        close = _css_block(mobile, ".glance-close{")
        self.assertIn("position: sticky;", close)
        self.assertIn("top: 0;", close)
        self.assertIn("grid-row: 1 / span 2;", close)
        self.assertNotIn("1 / -1", close)
        desktop_body = STYLE_CSS.split("@media (max-width: 620px)")[0]
        self.assertIn(".glance-drawer-body{overflow:auto;padding:28px 2px 8px}", desktop_body)
        self.assertIn("flex-shrink:0;", _css_block(desktop_body, ".glance-drawer-top{"))
        self.assertNotIn("position: sticky;", _css_block(desktop_body, ".glance-close{"))


class InlineProgressTests(unittest.TestCase):
    def test_help_tab_renders_inline_progress(self):
        self.assertIn('data-tab="help"', HTML)
        self.assertIn('id="inlineProgress"', HTML)
        self.assertIn("progressMarkup(progressDoc", HTML)
