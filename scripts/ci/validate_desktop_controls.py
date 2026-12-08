#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Static acceptance checks for Light Shell's compositor controls."""
from pathlib import Path
import ast
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
source = (ROOT / "desktop/light-shell/light_shell.py").read_text(encoding="utf-8")
tree = ast.parse(source)
methods = {
    node.name
    for node in ast.walk(tree)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}
required = {"_refresh_windows", "_set_window_buttons", "_focus_window", "_switch_workspace"}
missing = required - methods
if missing:
    raise SystemExit(f"Missing Light Shell compositor methods: {', '.join(sorted(missing))}")
for fragment in (
    'window-active',
    '["wtype", "-M", "logo", "-k"',
):
    if fragment not in source:
        raise SystemExit(f"Missing expected wlroots command: {fragment}")

package_list = (ROOT / "build/live-build/amd64/config/package-lists/light-os.list.chroot").read_text(encoding="utf-8")
for package in ("wtype",):
    if not any(line.strip() == package for line in package_list.splitlines()):
        raise SystemExit(f"{package} is not included in the live image package list")

config = ET.parse(ROOT / "desktop/labwc/rc.xml").getroot()
desktops = config.find("desktops")
if desktops is None or desktops.get("number") != "4":
    raise SystemExit("labwc must configure exactly four workspaces")
configured_names = {
    node.text
    for node in desktops.findall("./names/name")
    if node.text
}
expected_workspace_names = {f"lightos-workspace-{number}" for number in range(1, 5)}
if configured_names != expected_workspace_names:
    raise SystemExit("labwc must define the four deterministic Light OS workspace names")
actions = {
    (node.get("name"), node.get("to"))
    for node in config.findall(".//action")
}
for action in (("GoToDesktop", "1"), ("GoToDesktop", "2"), ("GoToDesktop", "3"), ("GoToDesktop", "4"),
               ("SendToDesktop", "1"), ("SendToDesktop", "2"), ("SendToDesktop", "3"), ("SendToDesktop", "4")):
    if action not in actions:
        raise SystemExit(f"Missing labwc workspace action: {action}")

workspace_client = (ROOT / "desktop/light-shell/light-workspaces.c").read_text(encoding="utf-8")
for fragment in ("ext_workspace_manager_v1_interface", "ACTIVE_STATE", "workspace_id", "has_id", "print_json_string", "entry->has_id", "state.workspaces[i].state & ACTIVE_STATE", "lightos-workspace-",
                  "char *id;", "strdup(id)", "free(state.workspaces[i].id)"):
    if fragment not in workspace_client:
        raise SystemExit(f"Workspace state client is missing required protocol logic: {fragment}")
build_script = (ROOT / "scripts/build/build-amd64-live.sh").read_text(encoding="utf-8")
helper_build_script = (ROOT / "scripts/build/compile-wayland-helpers.sh").read_text(encoding="utf-8")
if "compile-wayland-helpers.sh" not in build_script:
    raise SystemExit("Live image build does not call the isolated helper compiler")
for fragment in ("wayland-scanner client-header", "light-workspaces.c", "light-toplevels.c", "-lwayland-client"):
    if fragment not in helper_build_script:
        raise SystemExit(f"Debian helper compiler is missing: {fragment}")
if "light-workspaces" not in source or "_refresh_workspaces" not in methods:
    raise SystemExit("Light Shell does not consume compositor workspace state")
for fragment in ("workspace-identities.json", "self.workspace_slots.get(identity_key, 0)",
                 "self.workspace_slots[identity_key] = slot", "json.loads(output)",
                 "configured:{name}", "protocol:{workspace_id}",
                 "Unknown, ID-less compositor workspaces"):
    if fragment not in source:
        raise SystemExit(f"Stable workspace identity handling is missing: {fragment}")
for number in range(1, 5):
    if f'"lightos-workspace-{number}": {number}' not in source:
        raise SystemExit(f"Missing deterministic workspace identity for slot {number}")
if "GLib.timeout_add_seconds(10, self._refresh_wifi)" not in source:
    raise SystemExit("Light Shell does not periodically refresh Wi-Fi state")

for fragment in ("_start_window_tracker", "_schedule_window_tracker_retry", "_retry_window_tracker", "window_tracker_retry_attempt", "window_tracker_retry_source", "GLib.timeout_add_seconds(", "self.windows: dict[str, dict]",
                 "self.windows[identity] = event", "self.windows.pop(identity, None)",
                 "def _on_window_tracker_io", "def _render_window_buttons",
                 "button.connect(\"clicked\", self._focus_window, identity)",
                 'tracker.stdin.write(f"focus {identity}'):
    if fragment not in source:
        raise SystemExit(f"Stable window identity integration is missing: {fragment}")
if '["wlrctl", "toplevel"' in source:
    raise SystemExit("Light Shell must not use wlrctl title/app_id matching for window focus")
theme = (ROOT / "desktop/light-shell/light_theme.py").read_text(encoding="utf-8")
for fragment in (
    "window.launcher-overlay .launcher-app-list",
    "window.launcher-overlay .launcher-app-button",
    "background: $field",
    "box-shadow: 0 18px 56px",
):
    if fragment not in theme:
        raise SystemExit(f"Light OS visual theme is missing required styling: {fragment}")
for fragment in (
    'app_list.add_css_class("launcher-app-list")',
    'row.add_css_class("launcher-app-row")',
    'button.add_css_class("launcher-app-button")',
):
    if fragment not in source:
        raise SystemExit(f"Launcher widgets are missing their theme classes: {fragment}")

side_panel = (ROOT / "desktop/light-shell/light_side_panel.py").read_text(encoding="utf-8")
for fragment in ("LayerShell.Edge.RIGHT", "LayerShell.Edge.TOP", "LayerShell.Edge.BOTTOM",
                 "def refresh_notifications", "notification_groups", "Do Not Disturb"):
    if fragment not in side_panel:
        raise SystemExit(f"Right-side Control Centre surface is incomplete: {fragment}")
notification_tests = (ROOT / "tests/test_light_notifications.py").read_text(encoding="utf-8")
for fragment in ("test_history_survives_session_restart", "test_replacement_and_dismissal_are_persisted", "test_clear_is_persisted", "test_limit_is_applied_to_persistent_history"):
    if fragment not in notification_tests:
        raise SystemExit(f"Persistent notification history test is missing: {fragment}")
notification_test = ROOT / "scripts/ci/test_notification_service.py"
if not notification_test.is_file() or "NOTIFICATION D-BUS TEST PASS" not in notification_test.read_text(encoding="utf-8"):
    raise SystemExit("Behavioral notification D-Bus service test is missing")
notification_service = (ROOT / "desktop/light-shell/light_notifications.py").read_text(encoding="utf-8")
for fragment in ("org.freedesktop.Notifications", "def _method_call", "def close_notification", "def clear", "sqlite3.connect", "default_history_path", "XDG_STATE_HOME", "notifications.sqlite3", "CREATE TABLE IF NOT EXISTS notifications", "close_storage"):
    if fragment not in notification_service:
        raise SystemExit(f"Session notification service is incomplete: {fragment}")

toplevel_client = (ROOT / "desktop/light-shell/light-toplevels.c").read_text(encoding="utf-8")
for fragment in ("zwlr_foreign_toplevel_manager_v1_interface", "next_id", "struct window_entry *windows;", "calloc(1, sizeof(*w))", "w->next = s->windows", "while (s.windows)", "free(w)",
                 "w->id = ++s->next_id",
                 "zwlr_foreign_toplevel_handle_v1_activate(w->handle, s->seat)",
                 "window_closed", "window_done", "ACTIVE_STATE", "MINIMIZED_STATE", "MAXIMIZED_STATE", "FULLSCREEN_STATE", "set_minimized", "unset_minimized", "set_maximized", "unset_maximized", "unset_fullscreen", "close"):
    if fragment not in toplevel_client:
        raise SystemExit(f"Stable foreign-toplevel client is missing: {fragment}")
for fragment in ('\\"minimized\\":%s', '\\"maximized\\":%s', '\\"fullscreen\\":%s',
                 'w->active = w->minimized = w->maximized = w->fullscreen = false'):
    if fragment not in toplevel_client:
        raise SystemExit(f"Window state reporting is missing: {fragment}")
for fragment in ('def _window_action', 'self._task_popover(button, entries)', 'def _send_to_tracker',
                 '("minimize", "Minimize", not bool(item.get("minimized")))',
                 '("restore", "Restore", can_restore)',
                 '("maximize", "Maximize", not bool(item.get("maximized") or item.get("fullscreen")))',
                 '("close", "Close", True)', 'item.set_sensitive(enabled)',
                 'tracker.stdin.write(f"{action} {identity}\\n")'):
    if fragment not in source:
        raise SystemExit(f"Window action UI is missing: {fragment}")

# Desktop design specification: taskbar, launcher and Control Centre behaviour.
for fragment in ("LayerShell.set_anchor(panel, LayerShell.Edge.BOTTOM, True)",   # centred continuous bar
                 "def _toggle_launcher", "def _on_launcher_backdrop", "Gdk.KEY_Escape",
                 "def _request_power", '"systemctl", "poweroff"', '"systemctl", "reboot"', '"systemctl", "suspend"',
                 "def _toggle_pin", "pinned-apps.json", "def _toggle_mute", "def _refresh_volume",
                 "Gtk.RevealerTransitionType.CROSSFADE"):
    if fragment not in source:
        raise SystemExit(f"Desktop design requirement missing from Light Shell: {fragment}")
if source.count("def do_shutdown") != 1:
    raise SystemExit("Light Shell must define do_shutdown exactly once (a duplicate skips cleanup)")
side_panel_design = (ROOT / "desktop/light-shell/light_side_panel.py").read_text(encoding="utf-8")
for fragment in ("SLIDE_LEFT", "def toggle_panel", "notify::is-active", "Gdk.KEY_Escape"):
    if fragment not in side_panel_design:
        raise SystemExit(f"Control Centre design requirement missing: {fragment}")

# Ethereal User (Android): separate session, gated entry, and no process termination on switch.
ethereal_files = ("desktop/ethereal/light-ethereal-session", "desktop/ethereal/light-ethereal-shell",
                  "desktop/ethereal/light-ethereal-ctl", "desktop/ethereal/light-ethereal-tty.service",
                  "desktop/ethereal/light-ethereal-authd.service", "desktop/ethereal/pam-light-ethereal",
                  "desktop/ethereal/labwc/rc.xml", "desktop/ethereal/labwc/autostart",
                  "desktop/ethereal/light-ethereal-session.sh",
                  "build/live-build/amd64/config/hooks/normal/0200-ethereal-user.hook.chroot")
for relative in ethereal_files:
    if not (ROOT / relative).is_file():
        raise SystemExit(f"Ethereal User file is missing: {relative}")
for relative in ethereal_files[:3] + ("desktop/ethereal/labwc/autostart",):
    if not (ROOT / relative).stat().st_mode & 0o111:
        raise SystemExit(f"Ethereal script is not executable: {relative}")
for relative in ("light_ethereal.py", "light_ethereal_auth.py", "light_ethereal_authd.py", "light_ethereal_client.py",
                 "light_ethereal_logind.py", "light_ethereal_model.py", "light_ethereal_unlock.py", "light_hostcmd.py"):
    if f"{relative}" not in build_script:
        raise SystemExit(f"The image build does not install {relative}")
for fragment in ("light-ethereal-tty.service", "light-ethereal-authd.service", "etc/pam.d/light-ethereal",
                 "light-ethereal-session.sh"):
    if fragment not in build_script:
        raise SystemExit(f"The image build does not install: {fragment}")
logind_source = (ROOT / "desktop/light-shell/light_ethereal_logind.py").read_text(encoding="utf-8")
auth_source = (ROOT / "desktop/light-shell/light_ethereal_auth.py").read_text(encoding="utf-8")
ethereal_shell_source = (ROOT / "desktop/light-shell/light_ethereal.py").read_text(encoding="utf-8")
for fragment in ('"loginctl", "activate"',):
    if fragment not in logind_source:
        raise SystemExit(f"Seat switching must use logind activation: {fragment}")
for name in ("_op_enter", "_op_leave"):
    start = auth_source.index(f"def {name}")
    body = auth_source[start:auth_source.index("    def ", start + 10)]
    if "terminate" in body or "kill" in body:
        raise SystemExit(f"{name} must never terminate a session")
if "terminate-session" in source or "loginctl" in source:
    raise SystemExit("Light Shell must not terminate sessions")
if "peer_username" not in (ROOT / "desktop/light-shell/light_ethereal_authd.py").read_text(encoding="utf-8"):
    raise SystemExit("The Ethereal gate must authorise by kernel-reported peer identity")
for fragment in ("_lock()", "consume_grant", "org.freedesktop.login1", "LayerShell.Layer.OVERLAY",
                 "SLIDE_UP", "Gtk.PolicyType.EXTERNAL", "nearest_page", "do_shutdown"):
    if fragment not in ethereal_shell_source:
        raise SystemExit(f"Ethereal shell requirement missing: {fragment}")
if "stop_runtime" in ethereal_shell_source or "session\", \"stop" in ethereal_shell_source:
    raise SystemExit("The Ethereal shell must not stop the Android runtime when it exits or switches")

protocol_xml = ROOT / "desktop/light-shell/protocols/wlr-foreign-toplevel-management-unstable-v1.xml"
if not protocol_xml.is_file():
    raise SystemExit("Vendored foreign-toplevel protocol XML is missing")

for fragment in ("entry->handle = NULL", "state.workspaces[i].handle != NULL"):
    if fragment not in workspace_client:
        raise SystemExit(f"Workspace proxy lifecycle is not guarded: {fragment}")
for fragment in ("struct output_entry", "struct group_entry", "group_output_enter",
                 "group_output_leave", "group_workspace_enter", "group_workspace_leave",
                 "wl_output_add_listener", "groups", "outputs",
                 "group", "output_name"):
    if fragment not in workspace_client:
        raise SystemExit(f"Workspace output association is missing: {fragment}")
for fragment in ("workspace_group_outputs", 'data.get("groups", [])',
                 'group.get("outputs", [])', "self.active_workspace_group",
                 "self.panel_records", "def _build_additional_panel",
                 "def _monitors_changed", "LayerShell.set_monitor",
                 "group_for_output", "active_by_group", '"workspace_buttons"',
                 '"quick_anchor": quick_button',
                 '"launcher": window', 'centering.set_center_widget(revealer)',
                 'LayerShell.set_anchor(window, edge, True)',
                 'record["quick"] = panel', 'SidePanel(', 'self.notification_service.start()', 'def _refresh_bluetooth',
                 'def _toggle_launcher', 'def _toggle_control_centre', 'def _build_launcher', 'def _build_quick_settings',
                 'def _sync_primary_panel_refs',
                 'record.get("launcher") is not None', 'record.get("quick") is not None'):

    if fragment not in source:
        raise SystemExit(f"Light Shell does not expose output-group scope: {fragment}")

toplevel_client = (ROOT / "desktop/light-shell/light-toplevels.c").read_text(encoding="utf-8")
for fragment in ("output_enter", "output_leave", "wl_output_interface", "wl_output_add_listener",
                 "global_name", "outputs", "emit_all_windows", "wl_output_destroy"):
    if fragment not in toplevel_client:
        raise SystemExit(f"Per-monitor window output tracking is missing: {fragment}")
for fragment in ('tuple(sorted(item.get("outputs", [])))', 'connector in item.get("outputs", [])',
                 "primary_connector", "panel_windows",
                 "Gtk.ScrolledWindow()", "window_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)",
                 "window_scroll.set_max_content_width(width)", "for item in panel_windows:",
                 'item.get("minimized"), item.get("maximized"), item.get("fullscreen")',
                 'state_description = ", ".join(state_names) if state_names else "Normal"'):
    if fragment not in source:
        raise SystemExit(f"Per-monitor taskbar filtering is missing: {fragment}")

for fragment in ("run_command(argv: list[str], callback", "GLib.timeout_add(50, poll_process)",
                 '["wpctl", "set-volume", "-l", "1.0"', "Gio.Subprocess.new",
                 "surface.close()", 'item.get("id"), item.get("app_id"), item.get("active")'):
    if fragment not in source:
        raise SystemExit(f"Light Shell responsiveness/lifecycle fix is missing: {fragment}")
if "subprocess.run(" in source:
    raise SystemExit("Light Shell must not synchronously run host commands on the GTK thread")
if "def _build_panel_surface(" not in source:
    raise SystemExit("Monitor panels must share one panel-surface builder")
if "def _refresh_window_titles(" not in source:
    raise SystemExit("Taskbar title changes must update existing window widgets")

# Verify uploaded live-session configuration is installed into the image.
session_dir = ROOT / "desktop/session"
autologin = (session_dir / "autologin.conf").read_text(encoding="utf-8")
profile = (session_dir / "light-session.sh").read_text(encoding="utf-8")
portals = (session_dir / "lightos-portals.conf").read_text(encoding="utf-8")
for fragment in ("ExecStart=", "--autologin light", "getty"):
    if fragment not in autologin:
        raise SystemExit(f"tty1 autologin configuration is incomplete: {fragment}")
for fragment in ('[ "$(tty 2>/dev/null)" = "/dev/tty1" ]', '[ "$(id -un)" = "light" ]',
                 '[ -z "${SSH_CONNECTION:-}" ]', "exec light-session"):
    if fragment not in profile:
        raise SystemExit(f"tty1 login-session guard is missing: {fragment}")
if "default=wlr;gtk" not in portals or "FileChooser=gtk" not in portals:
    raise SystemExit("Light OS portal backend preferences are incomplete")
for fragment in ("desktop/session/autologin.conf", "etc/systemd/system/getty@tty1.service.d/override.conf",
                 "desktop/session/light-session.sh", "etc/profile.d/light-session.sh",
                 "desktop/session/lightos-portals.conf", "usr/share/xdg-desktop-portal/portals.conf"):
    if fragment not in build_script:
        raise SystemExit(f"AMD64 image build does not install live-session integration: {fragment}")

smoke = ROOT / "scripts/ci/smoke_labwc.sh"
workflow = ROOT / ".github/workflows/smoke.yml"
if not smoke.is_file() or not workflow.is_file():
    raise SystemExit("Headless smoke test script or active GitHub Actions workflow is missing")
workflow_text = workflow.read_text(encoding="utf-8")
smoke_text = smoke.read_text(encoding="utf-8")
if "bash scripts/ci/smoke_labwc.sh" not in workflow_text:
    raise SystemExit("Headless smoke workflow does not execute the repository smoke script")
for fragment in ("LIGHT_OS_TEST_MODE=1", "LIGHT_OS_TEST_MARKER", "panel=constructed", "launcher=visible", "launcher-layout=centered-layer", "SCREENSHOT PASS", "SMOKE PASS"):
    if fragment not in smoke_text:
        raise SystemExit(f"Headless smoke test is missing its acceptance check: {fragment}")
for stray in ("smoke.yml", "smoke_labwc.sh", "autologin.conf", "light-session.sh", "lightos-portals.conf"):
    if (ROOT / stray).exists():
        raise SystemExit(f"Loose root-level integration file remains: {stray}")
if "fgets(" in toplevel_client or "read(STDIN_FILENO" not in toplevel_client:
    raise SystemExit("Window helper must use non-blocking-safe read() input, not fgets() after poll()")
if (ROOT / "workflows").exists():
    raise SystemExit("Misplaced root-level workflows/ folder remains; workflows belong in .github/workflows/")

if not (ROOT / "scripts/build/compile-wayland-helpers.sh").is_file():
    raise SystemExit("Debian-container Wayland helper compiler is missing")
if not (ROOT / "scripts/ci/test_window_tracker.py").is_file():
    raise SystemExit("Behavioral window tracker test is missing")
if "test_window_tracker.py" not in smoke_text or "panels=2" not in smoke_text:
    raise SystemExit("Headless smoke test does not exercise multi-monitor/window behavior")
if "dbus-update-activation-environment --systemd" not in (ROOT / "desktop/labwc/autostart").read_text(encoding="utf-8"):
    raise SystemExit("Labwc autostart does not import the Wayland activation environment")
license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
if "Apache License" not in license_text or "Version 2.0" not in license_text:
    raise SystemExit("Apache-2.0 license text is missing")
for path in (ROOT / "desktop/light-shell/light_shell.py", ROOT / "desktop/light-shell/light-toplevels.c",
             ROOT / "scripts/build/compile-wayland-helpers.sh", ROOT / "scripts/ci/test_window_tracker.py"):
    if "Apache-2.0" not in path.read_text(encoding="utf-8")[:180]:
        raise SystemExit(f"Missing SPDX license identifier: {path.relative_to(ROOT)}")
print("Light Shell window and workspace integration checks passed.")
