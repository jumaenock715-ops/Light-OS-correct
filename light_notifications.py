# SPDX-License-Identifier: Apache-2.0
"""Persistent notification history and freedesktop.org notification service."""
from __future__ import annotations

from datetime import datetime
import logging
import os
from pathlib import Path
import sqlite3
from typing import Callable

try:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib
except ImportError:
    Gio = GLib = None

LOG = logging.getLogger(__name__)


def default_history_path() -> Path:
    """Return the per-user XDG state location for notification history."""
    state_home = os.environ.get("XDG_STATE_HOME")
    base = Path(state_home).expanduser() if state_home else Path.home() / ".local" / "state"
    return base / "light-os" / "notifications.sqlite3"


class NotificationCenter:
    """Bounded notification history backed by a private, per-user SQLite DB."""

    def __init__(self, limit: int = 100, path: Path | str | None = None):
        if limit < 1:
            raise ValueError("notification history limit must be positive")
        self.limit = limit
        self.path = Path(path).expanduser() if path is not None else default_history_path()
        self.records: dict[int, dict] = {}
        self.listeners: list[Callable[[], None]] = []
        self.notification_listeners: list[Callable[[dict], None]] = []
        self._db: sqlite3.Connection | None = None
        self.storage_error: str | None = None
        self.do_not_disturb = False
        self.critical_bypass_dnd = True
        self._open_database()

    def _open_database(self) -> None:
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            try:
                os.chmod(self.path.parent, 0o700)
            except OSError:
                pass
            self._db = sqlite3.connect(self.path, timeout=5)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
            self._db.execute("""
                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    app TEXT NOT NULL,
                    icon TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    body TEXT NOT NULL,
                    created TEXT NOT NULL,
                    urgency INTEGER NOT NULL DEFAULT 1
                )
            """)
            self._db.execute(
                "CREATE INDEX IF NOT EXISTS notifications_created ON notifications(id DESC)"
            )
            self._db.commit()
            self._load_history()
        except (OSError, sqlite3.Error) as error:
            self.storage_error = str(error)
            LOG.warning("Notification history is not persistent: %s", error)
            if self._db is not None:
                self._db.close()
                self._db = None
            self.records.clear()

    def _load_history(self) -> None:
        if self._db is None:
            return
        rows = self._db.execute(
            "SELECT id, app, icon, summary, body, created, urgency "
            "FROM notifications ORDER BY id ASC"
        ).fetchall()
        self.records = {
            row[0]: {
                "id": row[0], "app": row[1], "icon": row[2],
                "summary": row[3], "body": row[4], "created": row[5],
                "urgency": row[6], "actions": [], "hints": {},
            }
            for row in rows
        }
        self._prune_memory()

    def _prune_memory(self) -> None:
        while len(self.records) > self.limit:
            self.records.pop(next(iter(self.records)))

    def subscribe(self, listener: Callable[[], None]) -> None:
        self.listeners.append(listener)

    def subscribe_notifications(self, listener: Callable[[dict], None]) -> None:
        self.notification_listeners.append(listener)

    def _changed(self) -> None:
        for listener in list(self.listeners):
            listener()

    @staticmethod
    def _hint(hints, key):
        value = hints.get(key, "") if isinstance(hints, dict) else ""
        return value.unpack() if hasattr(value, "unpack") else value

    @staticmethod
    def _urgency(hints) -> int:
        urgency = hints.get("urgency", 1)
        if hasattr(urgency, "unpack"):
            urgency = urgency.unpack()
        try:
            return max(0, min(2, int(urgency)))
        except (TypeError, ValueError):
            return 1

    def notify(self, app_name, replaces_id, app_icon, summary, body, actions, hints, expire_timeout):
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        record = {
            "app": str(app_name).strip() or "System",
            "icon": str(app_icon or ""),
            "summary": str(summary).strip() or "Notification",
            "body": str(body).strip(),
            "created": now,
            "urgency": self._urgency(hints),
            "alert_suppressed": bool(self.do_not_disturb and (self._urgency(hints) < 2 or not self.critical_bypass_dnd)),
            # Runtime-only protocol values are intentionally not serialized.
            "actions": list(actions),
            "hints": {},
            "expire_timeout": int(expire_timeout) if isinstance(expire_timeout, int) else -1,
            "desktop_entry": self._hint(hints, "desktop-entry"),
            "sound_name": self._hint(hints, "sound-name"),
            "sound_file": self._hint(hints, "sound-file"),
            "suppress_sound": self._hint(hints, "suppress-sound") is True,
        }
        existing_id = int(replaces_id) if replaces_id and int(replaces_id) in self.records else None
        if self._db is not None:
            try:
                with self._db:
                    if existing_id is not None:
                        self._db.execute(
                            "UPDATE notifications SET app=?, icon=?, summary=?, body=?, "
                            "created=?, urgency=? WHERE id=?",
                            (record["app"], record["icon"], record["summary"],
                             record["body"], now, record["urgency"], existing_id),
                        )
                        notification_id = existing_id
                    else:
                        cursor = self._db.execute(
                            "INSERT INTO notifications(app, icon, summary, body, created, urgency) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (record["app"], record["icon"], record["summary"],
                             record["body"], now, record["urgency"]),
                        )
                        notification_id = int(cursor.lastrowid)
                    self._db.execute(
                        "DELETE FROM notifications WHERE id NOT IN "
                        "(SELECT id FROM notifications ORDER BY id DESC LIMIT ?)",
                        (self.limit,),
                    )
            except sqlite3.Error as error:
                self.storage_error = str(error)
                LOG.error("Could not persist notification history: %s", error)
                # Do not report a notification as stored when its durable write failed.
                raise RuntimeError("Could not save notification history") from error
        else:
            notification_id = existing_id or (max(self.records, default=0) + 1)
        record["id"] = notification_id
        self.records[notification_id] = record
        self.records = dict(sorted(self.records.items()))
        self._prune_memory()
        self._changed()
        for listener in list(self.notification_listeners):
            listener(dict(record))
        return notification_id

    def close(self, notification_id: int) -> bool:
        if notification_id not in self.records:
            return False
        if self._db is not None:
            try:
                with self._db:
                    self._db.execute("DELETE FROM notifications WHERE id=?", (notification_id,))
            except sqlite3.Error as error:
                self.storage_error = str(error)
                LOG.error("Could not dismiss persisted notification: %s", error)
                return False
        self.records.pop(notification_id, None)
        self._changed()
        return True

    def clear(self) -> list[int]:
        removed = list(self.records)
        if not removed:
            return removed
        if self._db is not None:
            try:
                with self._db:
                    self._db.execute("DELETE FROM notifications")
            except sqlite3.Error as error:
                self.storage_error = str(error)
                LOG.error("Could not clear persisted notification history: %s", error)
                return []
        self.records.clear()
        self._changed()
        return removed

    def grouped(self) -> dict[str, list[dict]]:
        groups = {}
        for item in sorted(self.records.values(), key=lambda n: n["id"], reverse=True):
            groups.setdefault(item["app"], []).append(item)
        return groups

    def close_storage(self) -> None:
        """Close SQLite cleanly when the session is shutting down."""
        if self._db is not None:
            self._db.close()
            self._db = None


class NotificationService:
    XML = """<node><interface name="org.freedesktop.Notifications">
      <method name="GetCapabilities"><arg direction="out" type="as"/></method>
      <method name="Notify">
        <arg direction="in" type="s"/><arg direction="in" type="u"/>
        <arg direction="in" type="s"/><arg direction="in" type="s"/>
        <arg direction="in" type="s"/><arg direction="in" type="as"/>
        <arg direction="in" type="a{sv}"/><arg direction="in" type="i"/>
        <arg direction="out" type="u"/>
      </method>
      <method name="CloseNotification"><arg direction="in" type="u"/></method>
      <method name="GetServerInformation">
        <arg direction="out" type="s"/><arg direction="out" type="s"/>
        <arg direction="out" type="s"/><arg direction="out" type="s"/>
      </method>
      <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
      <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
    </interface></node>"""

    def __init__(self, center: NotificationCenter):
        self.center = center
        self.owner_id = 0
        self.connection = None
        self.registration_id = 0
        if Gio is None:
            raise RuntimeError("PyGObject is required to run the session notification service")
        self.interface = Gio.DBusNodeInfo.new_for_xml(self.XML).interfaces[0]

    def start(self):
        if not self.owner_id:
            self.owner_id = Gio.bus_own_name(
                Gio.BusType.SESSION, "org.freedesktop.Notifications",
                Gio.BusNameOwnerFlags.NONE, self._bus_acquired, None, self._name_lost)

    def _bus_acquired(self, connection, _name):
        self.connection = connection
        self.registration_id = connection.register_object(
            "/org/freedesktop/Notifications", self.interface,
            self._method_call, None, None)

    def _name_lost(self, _connection, _name):
        self.connection = None
        self.registration_id = 0

    def _emit_closed(self, notification_id, reason):
        if self.connection is not None:
            self.connection.emit_signal(
                None, "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications", "NotificationClosed",
                GLib.Variant("(uu)", (notification_id, reason)))

    def banner_closed(self, notification_id: int, reason: int) -> None:
        """Signal transient-banner completion without deleting persistent history."""
        if notification_id in self.center.records:
            self._emit_closed(notification_id, reason)

    def close_notification(self, notification_id, reason=2):
        if self.center.close(notification_id):
            self._emit_closed(notification_id, reason)

    def invoke_action(self, notification_id: int, action_key: str) -> bool:
        record = self.center.records.get(int(notification_id))
        if record is None or not action_key:
            return False
        valid_keys = {str(record["actions"][i]) for i in range(0, len(record["actions"]) - 1, 2)}
        if action_key not in valid_keys:
            return False
        if self.connection is not None:
            self.connection.emit_signal(
                None, "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications", "ActionInvoked",
                GLib.Variant("(us)", (int(notification_id), action_key)))
        return True

    def stop(self) -> None:
        if self.owner_id:
            Gio.bus_unown_name(self.owner_id)
            self.owner_id = 0
        if self.connection is not None and self.registration_id:
            try:
                self.connection.unregister_object(self.registration_id)
            except (GLib.Error, TypeError):
                pass
        self.connection = None
        self.registration_id = 0

    def clear(self):
        for notification_id in self.center.clear():
            self._emit_closed(notification_id, 2)

    def _method_call(self, *args):
        _connection, _sender, _path, _interface, method, parameters, invocation = args[:7]
        args = parameters.unpack()
        if method == "GetCapabilities":
            invocation.return_value(GLib.Variant("(as)", (["body", "actions"],)))
        elif method == "GetServerInformation":
            invocation.return_value(GLib.Variant(
                "(ssss)", ("Light OS", "Light OS Project", "1.0", "1.2")))
        elif method == "Notify":
            app, replaces, icon, summary, body, actions, hints, timeout = args
            notification_id = self.center.notify(
                app, replaces, icon, summary, body, actions, hints, timeout)
            invocation.return_value(GLib.Variant("(u)", (notification_id,)))
        elif method == "CloseNotification":
            self.close_notification(int(args[0]), 3)
            invocation.return_value(GLib.Variant("()", ()))
        else:
            invocation.return_dbus_error(
                "org.freedesktop.DBus.Error.UnknownMethod", f"Unknown method {method}")
