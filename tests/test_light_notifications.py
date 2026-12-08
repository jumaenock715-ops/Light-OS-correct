# SPDX-License-Identifier: Apache-2.0
import os
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "light-shell"))
from light_notifications import NotificationCenter, default_history_path


class NotificationCenterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "state" / "light-os" / "notifications.sqlite3"
        self.center = NotificationCenter(limit=3, path=self.db)
        self.events = []
        self.center.subscribe(lambda: self.events.append(len(self.center.records)))

    def tearDown(self):
        self.center.close_storage()
        self.temp.cleanup()

    def notify(self, app="Mail", summary="New message", replace=0):
        return self.center.notify(app, replace, "", summary, "Hello", [], {}, -1)

    def test_grouping(self):
        self.notify(); self.notify(summary="Second"); self.notify("Calendar", "Meeting")
        self.assertEqual([len(x) for x in self.center.grouped().values()], [1, 2])

    def test_replace(self):
        first = self.notify()
        self.assertEqual(self.notify(summary="Updated", replace=first), first)
        self.assertEqual(self.center.records[first]["summary"], "Updated")
        self.assertEqual(len(self.center.records), 1)

    def test_dismiss_and_clear(self):
        first = self.notify()
        self.assertTrue(self.center.close(first))
        self.assertFalse(self.center.close(first))
        self.notify(); self.notify("Calendar")
        self.assertEqual(len(self.center.clear()), 2)
        self.assertFalse(self.center.records)

    def test_history_limit(self):
        ids = [self.notify(summary=str(i)) for i in range(5)]
        self.assertEqual(len(self.center.records), 3)
        self.assertNotIn(ids[0], self.center.records)

    def test_listeners(self):
        self.notify()
        self.center.close(999)
        self.assertEqual(self.events, [1])

    def test_dnd_suppresses_normal_alerts_but_retains_history(self):
        self.center.do_not_disturb = True
        normal_id = self.center.notify("Mail", 0, "", "Quiet", "Retained", [], {}, -1)
        self.assertTrue(self.center.records[normal_id]["alert_suppressed"])
        self.assertIn(normal_id, self.center.records)
        critical_id = self.center.notify("System", 0, "", "Critical", "Urgent", [], {"urgency": 2}, -1)
        self.assertFalse(self.center.records[critical_id]["alert_suppressed"])

    def test_action_metadata_is_live_only(self):
        notification_id = self.center.notify("Mail", 0, "", "New mail", "Read",
            ["open", "Open", "archive", "Archive"], {}, -1)
        self.assertEqual(self.center.records[notification_id]["actions"],
            ["open", "Open", "archive", "Archive"])
        self.center.close_storage()
        restored = NotificationCenter(limit=3, path=self.db)
        try:
            self.assertEqual(restored.records[notification_id]["actions"], [])
        finally:
            restored.close_storage()


    def test_history_survives_session_restart(self):
        first = self.notify(summary="Keep this after logout")
        self.notify("Calendar", "Meeting reminder")
        self.center.close_storage()

        restored = NotificationCenter(limit=3, path=self.db)
        try:
            self.assertEqual(set(restored.records), {first, first + 1})
            self.assertEqual(restored.records[first]["summary"], "Keep this after logout")
            self.assertEqual(restored.records[first]["app"], "Mail")
            self.assertTrue(restored.records[first]["created"])
        finally:
            restored.close_storage()

    def test_replacement_and_dismissal_are_persisted(self):
        first = self.notify(summary="Original")
        self.notify(summary="Replaced", replace=first)
        self.center.close_storage()

        restored = NotificationCenter(limit=3, path=self.db)
        try:
            self.assertEqual(len(restored.records), 1)
            self.assertEqual(restored.records[first]["summary"], "Replaced")
            self.assertTrue(restored.close(first))
        finally:
            restored.close_storage()

        empty = NotificationCenter(limit=3, path=self.db)
        try:
            self.assertFalse(empty.records)
        finally:
            empty.close_storage()

    def test_clear_is_persisted(self):
        self.notify()
        self.notify("Calendar", "Meeting")
        self.center.clear()
        self.center.close_storage()
        restored = NotificationCenter(limit=3, path=self.db)
        try:
            self.assertFalse(restored.records)
        finally:
            restored.close_storage()

    def test_limit_is_applied_to_persistent_history(self):
        ids = [self.notify(summary=str(i)) for i in range(5)]
        self.center.close_storage()
        restored = NotificationCenter(limit=3, path=self.db)
        try:
            self.assertEqual(list(restored.records), ids[-3:])
        finally:
            restored.close_storage()

    def test_default_path_uses_xdg_state_home(self):
        with tempfile.TemporaryDirectory() as state_home:
            previous = os.environ.get("XDG_STATE_HOME")
            os.environ["XDG_STATE_HOME"] = state_home
            try:
                self.assertEqual(default_history_path(),
                                 Path(state_home) / "light-os" / "notifications.sqlite3")
            finally:
                if previous is None:
                    os.environ.pop("XDG_STATE_HOME", None)
                else:
                    os.environ["XDG_STATE_HOME"] = previous


if __name__ == "__main__":
    unittest.main()
