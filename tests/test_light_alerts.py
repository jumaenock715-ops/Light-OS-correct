# SPDX-License-Identifier: Apache-2.0
import sys
import unittest
from unittest.mock import patch
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "light-shell"))
from light_alerts import AlertAudio, AlertNotification, NotificationAlertPolicy


class Settings:
    do_not_disturb = False
    critical_bypass_dnd = True
    notification_sounds = True

    def __init__(self):
        self.preferences = {}

    def app_notification_prefs(self, app_key):
        return {"banner": True, "sound": True, **self.preferences.get(app_key, {})}


def make_notification(urgency=1, **overrides):
    values = dict(id=1, app_name="Mail", app_icon="", summary="Message", body="Hello",
                  actions=[], urgency=urgency, expire_timeout=-1, app_key="mail")
    values.update(overrides)
    return AlertNotification(**values)


class NotificationAlertPolicyTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings()
        self.policy = NotificationAlertPolicy(self.settings)

    def test_normal_alert_has_banner_and_sound(self):
        self.assertEqual(self.policy.decide(make_notification()), (True, True))

    def test_low_urgency_has_no_sound(self):
        self.assertEqual(self.policy.decide(make_notification(urgency=0)), (True, False))

    def test_dnd_suppresses_normal_banner_and_sound(self):
        self.settings.do_not_disturb = True
        self.assertEqual(self.policy.decide(make_notification()), (False, False))

    def test_critical_alert_bypasses_dnd_by_default(self):
        self.settings.do_not_disturb = True
        self.assertEqual(self.policy.decide(make_notification(urgency=2)), (True, True))

    def test_critical_bypass_can_be_disabled(self):
        self.settings.do_not_disturb = True
        self.settings.critical_bypass_dnd = False
        self.assertEqual(self.policy.decide(make_notification(urgency=2)), (False, False))

    def test_per_app_banner_and_sound_preferences(self):
        self.settings.preferences["mail"] = {"banner": False, "sound": False}
        self.assertEqual(self.policy.decide(make_notification()), (False, False))

    def test_suppress_sound_hint_and_global_setting(self):
        self.assertEqual(self.policy.decide(make_notification(suppress_sound=True)), (True, False))
        self.settings.notification_sounds = False
        self.assertEqual(self.policy.decide(make_notification()), (True, False))


class FakeProcess:
    pid = 43210

    def __init__(self):
        self.returncode = None
        self.waited = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.waited = True
        self.returncode = 0
        return 0


class AlertAudioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.sound_dir = Path(self.temp.name) / "sounds"
        self.sound_dir.mkdir()
        (self.sound_dir / "message.oga").write_bytes(b"audio")
        self.now = [10.0]
        self.audio = AlertAudio(
            sound_dir=str(self.sound_dir),
            player="pw-play",
            min_interval=1.0,
            max_concurrent=1,
            clock=lambda: self.now[0],
        )
        self.process = FakeProcess()
        self.which = lambda name: "/usr/bin/pw-play" if name == "pw-play" else None

    def tearDown(self):
        self.audio.shutdown()
        self.temp.cleanup()

    def test_only_resolves_named_sounds_inside_packaged_directory(self):
        self.assertEqual(self.audio.resolve(make_notification()), str(self.sound_dir / "message.oga"))
        self.assertIsNone(self.audio.resolve(make_notification(sound_name="../outside")))
        self.assertIsNone(self.audio.resolve(make_notification(sound_name="/tmp/other.wav")))

    def test_rejects_symlink_escape(self):
        outside = Path(self.temp.name) / "outside.oga"
        outside.write_bytes(b"outside")
        (self.sound_dir / "escape.oga").symlink_to(outside)
        self.assertIsNone(self.audio.resolve(make_notification(sound_name="escape")))

    def test_rate_limit_and_concurrency_limit(self):
        with patch("light_alerts.shutil.which", side_effect=self.which), \
             patch("light_alerts.subprocess.Popen", return_value=self.process) as popen:
            self.assertTrue(self.audio.play(make_notification()))
            self.assertFalse(self.audio.play(make_notification(id=2)))
            popen.assert_called_once()
            self.now[0] += 2.0
            self.assertFalse(self.audio.play(make_notification(id=3)))
            self.assertEqual(len(self.audio.processes), 1)

    def test_finished_player_is_reaped_before_next_alert(self):
        second = FakeProcess()
        second.pid = 43211
        with patch("light_alerts.shutil.which", side_effect=self.which), \
             patch("light_alerts.subprocess.Popen", side_effect=[self.process, second]):
            self.assertTrue(self.audio.play(make_notification()))
            self.process.returncode = 0
            self.now[0] += 2.0
            self.assertTrue(self.audio.play(make_notification(id=2)))
            self.assertNotIn(self.process.pid, self.audio.processes)
            self.assertIn(second.pid, self.audio.processes)

    def test_shutdown_stops_active_players(self):
        with patch("light_alerts.shutil.which", side_effect=self.which), \
             patch("light_alerts.subprocess.Popen", return_value=self.process), \
             patch("light_alerts.os.killpg") as killpg:
            self.assertTrue(self.audio.play(make_notification()))
            self.audio.shutdown()
            killpg.assert_called_once()
            self.assertTrue(self.process.waited)
            self.assertFalse(self.audio.processes)
            self.assertFalse(self.audio.play(make_notification()))


if __name__ == "__main__":
    unittest.main()
