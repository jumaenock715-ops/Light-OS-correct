# SPDX-License-Identifier: Apache-2.0
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "light-shell"))
from light_theme import ACCENT_PRESETS, DEFAULT_ACCENT, build_css, normalize_accent  # noqa: E402


class ThemeTests(unittest.TestCase):
    def test_dark_and_light_differ(self):
        dark, light = build_css(True, DEFAULT_ACCENT), build_css(False, DEFAULT_ACCENT)
        self.assertIn("#f4f6fb", dark)
        self.assertIn("#1a2233", light)
        self.assertNotEqual(dark, light)

    def test_accent_is_applied(self):
        css = build_css(True, "#2ec4b6")
        self.assertIn("rgba(46,196,182,0.3)", css)
        self.assertNotIn("226,176,92", css)

    def test_invalid_accent_falls_back(self):
        self.assertEqual(normalize_accent("red"), DEFAULT_ACCENT)
        self.assertEqual(build_css(True, "nonsense"), build_css(True, DEFAULT_ACCENT))

    def test_no_unresolved_tokens_for_all_presets(self):
        for dark in (True, False):
            for _name, color in ACCENT_PRESETS:
                self.assertNotIn("$", build_css(dark, color))

    def test_light_mode_has_no_hard_coded_white_surfaces(self):
        light = build_css(False, DEFAULT_ACCENT)
        scroll_rule = next(line for line in light.splitlines() if ".launcher-app-scroll" in line)
        self.assertNotIn("255,255,255", scroll_rule)
        power_rule = next(line for line in light.splitlines() if line.startswith(".power-menu"))
        self.assertNotIn("255,255,255", power_rule)

    def test_design_components_are_styled_in_both_modes(self):
        for dark in (True, False):
            css = build_css(dark, DEFAULT_ACCENT)
            for selector in (".taskbar-launcher", ".task-running", ".panel-separator",
                             ".launcher-shortcut", ".power-menu", ".running-badge",
                             ".side-panel-surface", "window.light-side-panel"):
                self.assertIn(selector, css)

    def test_side_panel_surface_is_not_made_transparent(self):
        css = build_css(True, DEFAULT_ACCENT)
        rule = next(line for line in css.splitlines() if line.startswith(".side-panel-content"))
        self.assertNotIn("background", rule)


if __name__ == "__main__":
    unittest.main()
