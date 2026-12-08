# SPDX-License-Identifier: Apache-2.0
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "light-shell"))
from light_android import (AndroidRuntimeAdapter, AndroidSessionManager,  # noqa: E402
                           WaydroidAdapter, parse_app_list, parse_status)


class FakeAdapter(AndroidRuntimeAdapter):
    def __init__(self, available=True, state="running"):
        super().__init__()
        self.available, self.state, self.launched = available, state, []
    def is_available(self): return self.available
    def runtime_state(self): return self.state
    def applications(self): return []
    def refresh(self): pass
    def start_runtime(self): pass
    def stop_runtime(self): pass
    def launch_package(self, package): self.launched.append(package)
    def install_apk(self, apk_path): pass
    def remove_package(self, package): pass
    def package_for_window(self, app_id):
        return app_id[9:] if app_id.startswith("waydroid.") else None


class ParsingTests(unittest.TestCase):
    def test_status(self):
        self.assertEqual(parse_status("Session:\tRUNNING\nContainer:\tRUNNING\n"), "running")
        self.assertEqual(parse_status("Session:\tSTOPPED\n"), "stopped")
        self.assertEqual(parse_status("garbage"), "unknown")

    def test_app_list(self):
        text = ("Name: Calculator\npackageName: com.calc\ncategories:\n\tLAUNCHER\n"
                "Name: Files\npackageName: com.files\n")
        apps = parse_app_list(text)
        self.assertEqual([a["packageName"] for a in apps], ["com.calc", "com.files"])
        self.assertEqual(apps[0]["categories"], ["LAUNCHER"])
        self.assertEqual(apps[1]["name"], "Files")

    def test_window_mapping(self):
        adapter = WaydroidAdapter(binary="definitely-not-installed")
        self.assertEqual(adapter.package_for_window("waydroid.com.calc"), "com.calc")
        self.assertIsNone(adapter.package_for_window("foot"))
        self.assertIsNone(adapter.package_for_window("waydroid."))
        self.assertEqual(adapter.runtime_state(), "unavailable")


class SessionManagerTests(unittest.TestCase):
    def setUp(self):
        self.adapter = FakeAdapter()
        self.manager = AndroidSessionManager(self.adapter)
        self.changes = []
        self.manager.subscribe(lambda kind, rec: self.changes.append((kind, rec.state if rec else None)))

    def test_launch_queues_without_claiming_activity(self):
        self.assertTrue(self.manager.launch("com.calc", "Calculator"))
        rec = self.manager.records["com.calc"]
        self.assertEqual((rec.state, rec.activity_state), ("launch-requested", "unknown"))
        self.assertEqual(self.adapter.launched, ["com.calc"])

    def test_command_completion_is_not_activity(self):
        self.manager.launch("com.calc", "Calculator")
        self.adapter._emit("operation_finished", operation="launch", target="com.calc")
        rec = self.manager.records["com.calc"]
        self.assertEqual((rec.state, rec.activity_state), ("launch-command-completed", "unknown"))

    def test_late_completion_does_not_regress_state(self):
        self.manager.launch("com.calc", "Calculator")
        self.adapter._emit("lifecycle", package="com.calc", state="foreground")
        self.adapter._emit("operation_finished", operation="launch", target="com.calc")
        self.assertEqual(self.manager.records["com.calc"].state, "activity-running")

    def test_failure_reported_once(self):
        self.manager.launch("com.calc", "Calculator")
        self.adapter._emit("operation_failed", operation="launch", target="com.calc", reason="boom")
        failed = [c for c in self.changes if c == ("changed", "launch-failed")]
        self.assertEqual(len(failed), 1)
        self.assertEqual(self.manager.records["com.calc"].detail, "boom")

    def test_refused_when_unavailable_or_stopped(self):
        self.adapter.available = False
        self.assertFalse(self.manager.launch("com.calc", "Calculator"))
        self.adapter.available, self.adapter.state = True, "stopped"
        self.assertFalse(self.manager.launch("com.calc", "Calculator"))
        self.assertFalse(self.manager.launch("  ", "x"))
        self.assertEqual(self.adapter.launched, [])

    def test_window_snapshots(self):
        self.manager.launch("com.calc", "Calculator")
        rec = self.manager.records["com.calc"]
        self.manager.update_windows([{"id": "1", "app_id": "waydroid.com.calc", "active": False},
                                     {"id": "2", "app_id": "foot", "active": True}])
        self.assertEqual((rec.window_state, len(rec.windows)), ("background", 1))
        self.manager.update_windows([{"id": "1", "app_id": "waydroid.com.calc", "active": True},
                                     {"id": "3", "app_id": "waydroid.com.calc", "active": False}])
        self.assertEqual((rec.window_state, len(rec.windows), len(rec.active_windows)),
                         ("foreground", 2, 1))
        self.manager.update_windows([])
        self.assertEqual(rec.window_state, "closed")

    def test_runtime_stop_resets_but_keeps_failures(self):
        self.manager.launch("com.a", "A")
        self.manager.launch("com.b", "B")
        self.adapter._emit("operation_failed", operation="launch", target="com.b", reason="x")
        self.manager.update_windows([{"id": "1", "app_id": "waydroid.com.a", "active": True}])
        self.adapter._emit("runtime_state_changed", state="stopped")
        self.assertEqual(self.manager.records["com.a"].state, "runtime-stopped")
        self.assertEqual(self.manager.records["com.a"].window_state, "closed")
        self.assertEqual(self.manager.records["com.b"].state, "launch-failed")

    def test_clear_history(self):
        self.manager.launch("com.calc", "Calculator")
        self.manager.clear_history()
        self.assertEqual(self.manager.records, {})
        self.assertIn(("cleared", None), self.changes)


if __name__ == "__main__":
    unittest.main()
