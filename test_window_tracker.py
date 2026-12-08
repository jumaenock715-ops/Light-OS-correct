#!/usr/bin/python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise window tracking and compositor actions against live GTK Wayland windows."""
import json
import os
import subprocess
import sys

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk

Gtk.init()
helper = subprocess.Popen(
    ["light-toplevels"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    stderr=subprocess.PIPE, bufsize=0,
)
os.set_blocking(helper.stdout.fileno(), False)
buffer = bytearray()
windows = {}
ids = {}
stage = "discover"
loop = GLib.MainLoop()
failed = False
first = Gtk.Window()
first.set_title("Light OS Test Window A")
first.set_default_size(320, 180)
second = Gtk.Window()
second.set_title("Light OS Test Window B")
second.set_default_size(320, 180)

def fail(message):
    global failed
    failed = True
    print(f"WINDOW TEST FAIL: {message}", file=sys.stderr)
    if loop.is_running():
        loop.quit()
    return GLib.SOURCE_REMOVE

def command(action, identity):
    helper.stdin.write(f"{action} {identity}\n".encode())
    helper.stdin.flush()

def rename_first():
    first.set_title("Light OS Test Window A Renamed")
    return GLib.SOURCE_REMOVE

def minimize_first():
    global stage
    identity = ids.get("Light OS Test Window A Renamed")
    if not identity:
        return fail("renamed window identity disappeared")
    stage = "minimize"
    command("minimize", identity)
    return GLib.SOURCE_REMOVE

def on_event(event):
    global stage
    if event.get("event") == "action_error":
        fail(f"compositor rejected {stage} action for {event.get('id')}")
        return
    if event.get("event") == "closed":
        if stage == "closing" and event.get("id") == ids.get("Light OS Test Window A Renamed"):
            print("WINDOW TEST PASS: two windows, title change, focus, minimize, restore, maximize, close")
            loop.quit()
        return
    if event.get("event") != "window":
        return
    identity = event.get("id")
    windows[identity] = event
    title = event.get("title", "")
    if title:
        ids[title] = identity
    a = ids.get("Light OS Test Window A Renamed")
    b = ids.get("Light OS Test Window B")
    if stage == "renaming" and a and b:
        stage = "focus"
        command("focus", b)
        GLib.timeout_add(350, minimize_first)
    elif stage == "minimize" and a and windows.get(a, {}).get("minimized"):
        stage = "restore-min"
        command("restore", a)
    elif stage == "restore-min" and a and not windows.get(a, {}).get("minimized"):
        stage = "maximize"
        command("maximize", b)
    elif stage == "maximize" and b and windows.get(b, {}).get("maximized"):
        stage = "restore-max"
        command("restore", b)
    elif stage == "restore-max" and b and not windows.get(b, {}).get("maximized"):
        stage = "closing"
        command("close", a)

def on_readable(fd, condition):
    if condition & (GLib.IO_HUP | GLib.IO_ERR):
        return fail("window tracker helper disconnected")
    try:
        chunk = os.read(fd, 8192)
    except BlockingIOError:
        return GLib.SOURCE_CONTINUE
    if not chunk:
        return fail("window tracker helper closed its output")
    buffer.extend(chunk)
    while b"\n" in buffer:
        line, _, remainder = buffer.partition(b"\n")
        buffer[:] = remainder
        try:
            on_event(json.loads(line))
        except (ValueError, UnicodeDecodeError) as exc:
            return fail(f"invalid helper JSON: {exc}")
    return GLib.SOURCE_CONTINUE

GLib.io_add_watch(helper.stdout.fileno(), GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, on_readable)
first.present()
second.present()
def wait_for_initial_windows():
    global stage
    if stage == "discover" and ids.get("Light OS Test Window A") and ids.get("Light OS Test Window B"):
        stage = "renaming"
        GLib.timeout_add(400, rename_first)
    return GLib.SOURCE_CONTINUE
GLib.timeout_add(100, wait_for_initial_windows)
GLib.timeout_add_seconds(25, lambda: fail(f"timed out during {stage}"))
try:
    loop.run()
finally:
    first.close()
    second.close()
    helper.terminate()
    try:
        helper.wait(timeout=2)
    except subprocess.TimeoutExpired:
        helper.kill()
        helper.wait()
if failed:
    raise SystemExit(1)
