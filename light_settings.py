# SPDX-License-Identifier: Apache-2.0
"""Persistent, schema-versioned session settings for Light OS."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Callable, Optional

SCHEMA_VERSION = 3
DEFAULTS = {
    "darkMode": True, "accentColor": "#e2b05c", "doNotDisturb": False,
    "notificationSounds": True, "bannerTimeoutMs": 5000,
    "criticalBypassDnd": True, "appNotifications": {},
}
_APP_PREF_KEYS = {"banner", "sound"}
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def default_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "light-os" / "session.json"


def _valid(key: str, value) -> bool:
    if key == "accentColor":
        return isinstance(value, str) and bool(_HEX.match(value))
    if key == "bannerTimeoutMs":
        return isinstance(value, int) and not isinstance(value, bool) and 1000 <= value <= 60000
    if key == "appNotifications":
        return isinstance(value, dict) and all(
            isinstance(app, str) and 0 < len(app) <= 128 and isinstance(prefs, dict)
            and set(prefs) <= _APP_PREF_KEYS and all(isinstance(v, bool) for v in prefs.values())
            for app, prefs in value.items())
    return isinstance(value, bool)


class SessionSettings:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else default_path()
        self._values = dict(DEFAULTS)
        self._listeners: list[Callable[[str, object], None]] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # missing or corrupt file: keep defaults
        if not isinstance(data, dict):
            return
        # Versions 0 and 1 lacked later keys; missing or invalid keys fall back to defaults.
        for key in DEFAULTS:
            if key in data and _valid(key, data[key]):
                self._values[key] = data[key].lower() if key == "accentColor" else data[key]

    def subscribe(self, listener: Callable[[str, object], None]) -> None:
        self._listeners.append(listener)

    def get(self, key: str):
        return self._values[key]

    @property
    def dark_mode(self) -> bool:
        return self._values["darkMode"]

    @property
    def accent_color(self) -> str:
        return self._values["accentColor"]

    @property
    def do_not_disturb(self) -> bool:
        return self._values["doNotDisturb"]

    @property
    def notification_sounds(self) -> bool:
        return self._values["notificationSounds"]

    @property
    def banner_timeout_ms(self) -> int:
        return self._values["bannerTimeoutMs"]

    @property
    def critical_bypass_dnd(self) -> bool:
        return self._values["criticalBypassDnd"]

    def app_notification_prefs(self, app_key: str) -> dict:
        prefs = {"banner": True, "sound": True}
        prefs.update(self._values["appNotifications"].get(app_key, {}))
        return prefs

    def _write(self, values: dict) -> bool:
        payload = {"schemaVersion": SCHEMA_VERSION, **values}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".session-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, indent=2)
                os.replace(tmp, self.path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError:
            return False
        return True

    def _set(self, key: str, value) -> bool:
        if not _valid(key, value):
            return False
        if key == "accentColor":
            value = value.lower()
        if self._values[key] == value:
            return True
        if not self._write({**self._values, key: value}):
            return False  # state only changes after a successful write
        self._values[key] = value
        for listener in list(self._listeners):
            listener(key, value)
        return True

    def set_dark_mode(self, enabled: bool) -> bool:
        return self._set("darkMode", enabled)

    def set_accent_color(self, color: str) -> bool:
        return self._set("accentColor", color)

    def set_do_not_disturb(self, enabled: bool) -> bool:
        return self._set("doNotDisturb", enabled)

    def set_notification_sounds(self, enabled: bool) -> bool:
        return self._set("notificationSounds", enabled)

    def set_banner_timeout_ms(self, milliseconds: int) -> bool:
        return self._set("bannerTimeoutMs", milliseconds)

    def set_critical_bypass_dnd(self, enabled: bool) -> bool:
        return self._set("criticalBypassDnd", enabled)

    def set_app_notification(self, app_key: str, banner=None, sound=None) -> bool:
        if not isinstance(app_key, str) or not app_key or len(app_key) > 128:
            return False
        prefs = dict(self._values["appNotifications"].get(app_key, {}))
        if banner is not None:
            prefs["banner"] = banner
        if sound is not None:
            prefs["sound"] = sound
        return self._set("appNotifications", {**self._values["appNotifications"], app_key: prefs})
