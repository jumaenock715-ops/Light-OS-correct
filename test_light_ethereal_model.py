# SPDX-License-Identifier: Apache-2.0
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "light-shell"))
import light_ethereal_model as m  # noqa: E402


class GridTests(unittest.TestCase):
    def test_wide_display_uses_single_bottom_row(self):
        columns, rows = m.grid_for_size(1280, 720)
        self.assertEqual(rows, 1)
        self.assertGreaterEqual(columns, 8)

    def test_portrait_phone_uses_multi_row_grid(self):
        columns, rows = m.grid_for_size(412, 915)
        self.assertEqual(columns, 4)
        self.assertGreaterEqual(rows, 5)

    def test_tiny_and_degenerate_sizes_are_safe(self):
        for size in ((0, 0), (1, 1), (200, 300), (5000, 5000)):
            columns, rows = m.grid_for_size(*size)
            self.assertGreaterEqual(columns, 3 if size[0] < 900 else 4)
            self.assertGreaterEqual(rows, 1)


class PagingTests(unittest.TestCase):
    def test_paginate(self):
        self.assertEqual(m.paginate(list(range(5)), 2), [[0, 1], [2, 3], [4]])
        self.assertEqual(m.paginate([], 3), [[]])
        with self.assertRaises(ValueError):
            m.paginate([1], 0)

    def test_snap_to_nearest_page(self):
        self.assertEqual(m.nearest_page(0, 800, 3), 0)
        self.assertEqual(m.nearest_page(399, 800, 3), 0)
        self.assertEqual(m.nearest_page(401, 800, 3), 1)
        self.assertEqual(m.nearest_page(5000, 800, 3), 2)
        self.assertEqual(m.nearest_page(-50, 800, 3), 0)
        self.assertEqual(m.nearest_page(100, 0, 3), 0)

    def test_step_is_clamped(self):
        self.assertEqual(m.page_after_scroll(0, -1, 3), 0)
        self.assertEqual(m.page_after_scroll(2, 1, 3), 2)
        self.assertEqual(m.page_after_scroll(1, 1, 3), 2)


class AppListTests(unittest.TestCase):
    APPS = [{"package": "c", "name": "Calendar"}, {"package": "a", "name": "Apple"},
            {"package": "b", "name": "banana"}, {"package": "d", "name": "Scalar"}]

    def test_saved_order_then_alphabetical(self):
        ordered = m.order_apps(self.APPS, ["d"])
        self.assertEqual([a["package"] for a in ordered], ["d", "a", "b", "c"])

    def test_search_prefers_prefix_matches(self):
        names = [a["name"] for a in m.filter_apps(self.APPS, "cal")]
        self.assertEqual(names, ["Calendar", "Scalar"])
        self.assertEqual(len(m.filter_apps(self.APPS, "  ")), 4)
        self.assertEqual(m.filter_apps(self.APPS, "zzz"), [])

    def test_move_app(self):
        self.assertEqual(m.move_app(["a", "b", "c"], "c", 0), ["c", "a", "b"])
        self.assertEqual(m.move_app(["a", "b"], "z", 99), ["a", "b", "z"])

    def test_normalise_deduplicates_and_skips_invalid(self):
        raw = [{"packageName": "p", "name": "P"}, {"packageName": "p", "name": "dup"},
               {"name": "no package"}, {"packageName": "q"}]
        self.assertEqual(m.normalise_apps(raw), [{"package": "p", "name": "P"}, {"package": "q", "name": "q"}])


class StoreTests(unittest.TestCase):
    def test_round_trip_and_dock_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = m.HomeLayoutStore(Path(tmp) / "h.json")
            store.order = ["a", "b"]
            for index in range(m.MAX_DOCK):
                self.assertTrue(store.toggle_dock(f"p{index}"))
            self.assertFalse(store.toggle_dock("overflow"))
            self.assertTrue(store.toggle_dock("p0"))     # unpin works when full
            reloaded = m.HomeLayoutStore(Path(tmp) / "h.json")
            self.assertEqual(reloaded.order, ["a", "b"])
            self.assertEqual(len(reloaded.dock), m.MAX_DOCK - 1)

    def test_corrupt_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "h.json"
            path.write_text('{"order": [1, 2]}')
            self.assertEqual(m.HomeLayoutStore(path).order, [])


class DeviceStateTests(unittest.TestCase):
    def test_battery_and_brightness_from_sysfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AC").mkdir()
            (root / "AC" / "type").write_text("Mains\n")
            (root / "BAT0").mkdir()
            for name, value in (("type", "Battery"), ("capacity", "46"), ("status", "Charging")):
                (root / "BAT0" / name).write_text(value + "\n")
            self.assertEqual(m.read_battery(root), (46, True))
            light = root / "bl"
            (light / "intel").mkdir(parents=True)
            (light / "intel" / "brightness").write_text("300\n")
            (light / "intel" / "max_brightness").write_text("1200\n")
            self.assertEqual(m.read_brightness(light), 25)

    def test_desktop_pc_has_no_battery_or_backlight(self):
        self.assertIsNone(m.read_battery(Path("/nonexistent")))
        self.assertIsNone(m.read_brightness(Path("/nonexistent")))

    def test_volume_parse(self):
        self.assertEqual(m.parse_wpctl_volume("Volume: 0.45"), (45, False))
        self.assertEqual(m.parse_wpctl_volume("Volume: 1.00 [MUTED]"), (100, True))
        self.assertIsNone(m.parse_wpctl_volume("nope"))

    def test_clock_format(self):
        self.assertEqual(m.format_clock(datetime(2026, 3, 3, 12, 26)), ("12:26 PM", "Tue, 3/3"))
        self.assertEqual(m.format_clock(datetime(2026, 3, 3, 0, 5))[0], "12:05 AM")


if __name__ == "__main__":
    unittest.main()
