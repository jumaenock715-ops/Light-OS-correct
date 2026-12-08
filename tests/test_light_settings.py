# SPDX-License-Identifier: Apache-2.0
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "light-shell"))
from light_settings import SessionSettings  # noqa: E402


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "cfg" / "session.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_defaults_and_persistence(self):
        s = SessionSettings(self.path)
        self.assertEqual((s.dark_mode, s.accent_color, s.do_not_disturb), (True, "#e2b05c", False))
        self.assertTrue(s.set_dark_mode(False))
        self.assertTrue(s.set_accent_color("#FF8800"))
        again = SessionSettings(self.path)
        self.assertEqual((again.dark_mode, again.accent_color), (False, "#ff8800"))
        self.assertEqual(json.loads(self.path.read_text())["schemaVersion"], 3)

    def test_rejects_invalid(self):
        s = SessionSettings(self.path)
        self.assertFalse(s.set_accent_color("red"))
        self.assertFalse(s.set_accent_color("#12345"))
        self.assertFalse(s.set_dark_mode("yes"))
        self.assertEqual(s.accent_color, "#e2b05c")

    def test_corrupt_and_partial_files(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{not json")
        self.assertTrue(SessionSettings(self.path).dark_mode)
        self.path.write_text(json.dumps({"schemaVersion": 0, "darkMode": False, "accentColor": "bad"}))
        s = SessionSettings(self.path)
        self.assertEqual((s.dark_mode, s.accent_color, s.do_not_disturb), (False, "#e2b05c", False))

    def test_failed_write_leaves_state_unchanged(self):
        s = SessionSettings(self.path)
        self.path.parent.mkdir(parents=True)
        os.chmod(self.path.parent, 0o500)
        try:
            if os.access(self.path.parent, os.W_OK):
                self.skipTest("running as a user that ignores directory permissions")
            self.assertFalse(s.set_do_not_disturb(True))
            self.assertFalse(s.do_not_disturb)
        finally:
            os.chmod(self.path.parent, 0o700)

    def test_listener(self):
        s = SessionSettings(self.path)
        seen = []
        s.subscribe(lambda k, v: seen.append((k, v)))
        s.set_do_not_disturb(True)
        s.set_do_not_disturb(True)
        self.assertEqual(seen, [("doNotDisturb", True)])


if __name__ == "__main__":
    unittest.main()
