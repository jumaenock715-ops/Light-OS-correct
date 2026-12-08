#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the live session notification service over D-Bus."""
import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
destination = "org.freedesktop.Notifications"
path = "/org/freedesktop/Notifications"
interface = "org.freedesktop.Notifications"

info = connection.call_sync(
    destination, path, interface, "GetServerInformation", None,
    GLib.VariantType.new("(ssss)"), Gio.DBusCallFlags.NONE, 3000, None
).unpack()
assert info[0] == "Light OS", info
capabilities = connection.call_sync(
    destination, path, interface, "GetCapabilities", None,
    GLib.VariantType.new("(as)"), Gio.DBusCallFlags.NONE, 3000, None
).unpack()[0]
assert "actions" in capabilities, capabilities

notification_id = connection.call_sync(
    destination, path, interface, "Notify",
    GLib.Variant("(susssasa{sv}i)", (
        "Light OS CI", 0, "", "Control Centre test",
        "A notification was delivered over the session bus", [], {}, -1
    )),
    GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 3000, None
).unpack()[0]
assert notification_id > 0, notification_id

connection.call_sync(
    destination, path, interface, "CloseNotification",
    GLib.Variant("(u)", (notification_id,)), GLib.VariantType.new("()"),
    Gio.DBusCallFlags.NONE, 3000, None
)
print("NOTIFICATION D-BUS TEST PASS")
