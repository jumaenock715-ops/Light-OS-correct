#!/usr/bin/python3
# SPDX-License-Identifier: Apache-2.0
"""Light OS panel, application launcher and host Quick Settings."""
from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from ctypes import CDLL

CDLL("libgtk4-layer-shell.so.0")
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango
from gi.repository import Gtk4LayerShell as LayerShell
from light_settings import SessionSettings
from light_theme import build_css
from light_notifications import NotificationCenter, NotificationService
from light_alerts import NotificationAlertRuntime
from light_side_panel import SidePanel
from light_ethereal_client import EtherealClient
from light_ethereal_unlock import PinSetupCard, UnlockCard


WORKSPACE_NAME_SLOTS = {
    "lightos-workspace-1": 1,
    "lightos-workspace-2": 2,
    "lightos-workspace-3": 3,
    "lightos-workspace-4": 4,
}


# Layout and motion tokens shared by every shell surface.
PANEL_HEIGHT = 68          # layer-shell exclusive zone: the bar itself
PANEL_MARGIN = 10          # gap between the floating bar and the screen edge
LAUNCHER_FADE_MS = 160
MAX_PINNED = 16
POWER_ACTIONS = {
    "poweroff": (["systemctl", "poweroff"], "Shut down", "Shut down this computer?"),
    "reboot": (["systemctl", "reboot"], "Restart", "Restart this computer?"),
    "suspend": (["systemctl", "suspend"], "Sleep", ""),
}


def app_key(value: str) -> str:
    """Normalise a desktop-file ID or Wayland app_id for matching."""
    value = (value or "").strip().casefold()
    return value[:-8] if value.endswith(".desktop") else value


def command_exists(name: str) -> bool:
    return shutil.which(name) is not None


def run_command(argv: list[str], callback, timeout: float = 4) -> None:
    """Run a host command without blocking GTK's main loop."""
    try:
        process = subprocess.Popen(argv, text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        callback(False, str(exc))
        return
    deadline = GLib.get_monotonic_time() + int(timeout * 1_000_000)

    def poll_process() -> bool:
        if process.poll() is None and GLib.get_monotonic_time() >= deadline:
            process.kill()
        if process.poll() is None:
            return GLib.SOURCE_CONTINUE
        stdout, stderr = process.communicate()
        if process.returncode == 0:
            callback(True, stdout.strip())
        else:
            callback(False, (stderr or stdout).strip() or
                     f"Command exited with status {process.returncode}")
        return GLib.SOURCE_REMOVE

    GLib.timeout_add(50, poll_process)


class LightShell(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id="org.lightos.LightShell", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.panel = self.launcher = self.quick = self.app_list = self.search = None
        self.settings = SessionSettings()
        self.notification_center = NotificationCenter()
        self.notification_center.do_not_disturb = self.settings.do_not_disturb
        self.notification_center.critical_bypass_dnd = self.settings.critical_bypass_dnd
        self.notification_service = NotificationService(self.notification_center)
        self.alert_runtime = None
        self.css_provider: Gtk.CssProvider | None = None
        self.launch_status = self.wifi_button = self.clock_label = None
        self.window_box = self.workspace_box = None
        self.workspace_buttons: dict[int, Gtk.Button] = {}
        self.panel_records: dict[str, dict] = {}
        self.monitor_model = None
        self.window_signature: tuple = ()
        self.window_widgets: dict[str, list[tuple]] = {}
        self.windows: dict[str, dict] = {}
        self.window_tracker = None
        self.window_tracker_watch = None
        self.window_tracker_buffer = ""
        self.window_tracker_retry_source = None
        self.window_tracker_retry_attempt = 0
        self.workspace_refresh_pending = False
        self.wifi_refresh_pending = False
        self.apps: list[Gio.AppInfo] = []
        self.recent_ids: list[str] = []
        self.view_mode = "apps"
        self.state_dir = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "light-os")
        self.recent_path = os.path.join(self.state_dir, "recent-apps.json")
        self.workspace_identity_path = os.path.join(self.state_dir, "workspace-identities.json")
        self.workspace_slots: dict[str, int] = {}
        self.workspace_group_outputs: dict[int, tuple[str, ...]] = {}
        self._load_workspace_identities()
        self.pinned_path = os.path.join(self.state_dir, "pinned-apps.json")
        self.pinned_ids: list[str] = []
        self.pinned_loaded = False
        self.app_by_key: dict[str, Gio.AppInfo] = {}
        self.task_popovers: list[Gtk.Popover] = []
        self.wifi_enabled = None          # None = unavailable
        self.volume_state: tuple = (None, False)   # (percent, muted)
        self.volume_refresh_pending = False
        self._load_pinned()
        # Ethereal User (Android). Entering needs a PIN or the Ethereal password; leaving either
        # session never stops it. See light_ethereal_auth.py for the policy.
        self.ethereal = EtherealClient(dispatch=lambda fn: GLib.idle_add(fn))
        self.ethereal_state: dict = {"available": False, "session": "none", "configured": False}

    def do_activate(self) -> None:
        if self.panel_records:
            for record in self.panel_records.values():
                record["panel"].present()
            return
        if not LayerShell.is_supported():
            print("Light Shell requires Wayland wlr-layer-shell support.", file=sys.stderr)
            self.quit()
            return
        self._install_css()
        self.alert_runtime = NotificationAlertRuntime(self, self.settings, self.notification_center,
                                                       self.notification_service, LayerShell)
        self.notification_service.start()
        display = Gdk.Display.get_default()
        self.monitor_model = display.get_monitors() if display is not None else None
        monitors = []
        if self.monitor_model is not None:
            monitors = [self.monitor_model.get_item(i) for i in range(self.monitor_model.get_n_items())]
        if not monitors:
            monitors = [None]
        self._build_panel(monitors[0])
        for monitor in monitors[1:]:
            self._build_additional_panel(monitor)
        self._build_launcher()
        self._build_quick_settings()
        for record in self.panel_records.values():
            record["panel"].present()
        if self.monitor_model is not None:
            self.monitor_model.connect("items-changed", self._monitors_changed)
        self._update_clock()
        GLib.timeout_add_seconds(15, self._update_clock)
        self._refresh_wifi()
        GLib.timeout_add_seconds(10, self._refresh_wifi)
        self._refresh_bluetooth()
        GLib.timeout_add_seconds(15, self._refresh_bluetooth)
        self._refresh_volume()
        GLib.timeout_add_seconds(5, self._refresh_volume)
        self._refresh_ethereal()
        GLib.timeout_add_seconds(5, self._refresh_ethereal)
        self._start_window_tracker()
        self._refresh_workspaces()
        GLib.timeout_add_seconds(2, self._refresh_workspaces)
        # CI uses the same production widgets and app discovery, but opens the
        # launcher automatically so its contents can be verified in a screenshot.
        if os.environ.get("LIGHT_OS_TEST_MODE") == "1":
            GLib.timeout_add(1800, self._open_launcher_for_test)

    def _open_launcher_for_test(self) -> bool:
        first = next(iter(self.panel_records.values()), None)
        if first is not None:
            self._open_launcher(first)
        marker = os.environ.get("LIGHT_OS_TEST_MARKER")
        if marker:
            try:
                with open(marker, "w", encoding="utf-8") as result:
                    result.write(f"panel=constructed\\nlauncher=visible\\nlauncher-layout=centered-layer\\nquick-panel=constructed\\nnotifications=constructed\\npanels={len(self.panel_records)}\\n")
            except OSError as exc:
                print(f"Could not write graphical test marker: {exc}", file=sys.stderr)
        return GLib.SOURCE_REMOVE

    def _install_css(self) -> None:
        self.css_provider = Gtk.CssProvider()
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, self.css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        self.settings.subscribe(self._on_setting_changed)
        self._apply_theme()

    def _apply_theme(self) -> None:
        if self.css_provider is not None:
            css = build_css(self.settings.dark_mode, self.settings.accent_color)
            self.css_provider.load_from_data(css.encode("utf-8"))

    def _on_setting_changed(self, key: str, _value) -> None:
        if key in ("darkMode", "accentColor", "doNotDisturb", "notificationSounds",
                   "bannerTimeoutMs", "criticalBypassDnd", "appNotifications"):
            if key == "doNotDisturb":
                self.notification_center.do_not_disturb = bool(_value)
                self.notification_center._changed()
                if self.alert_runtime is not None:
                    self.alert_runtime.on_dnd_changed(bool(_value))
            elif key == "criticalBypassDnd":
                self.notification_center.critical_bypass_dnd = bool(_value)
            if self.alert_runtime is not None:
                self.alert_runtime.on_setting_changed(key, _value)
            self._apply_theme()
            self._refresh_theme_controls()

    def _layer_window(self, window: Gtk.Window, namespace: str) -> None:
        LayerShell.init_for_window(window)
        LayerShell.set_namespace(window, namespace)
        LayerShell.set_layer(window, LayerShell.Layer.TOP)
        LayerShell.set_keyboard_mode(window, LayerShell.KeyboardMode.ON_DEMAND)

    def _build_panel(self, monitor=None) -> None:
        connector = monitor.get_connector() if monitor is not None else "default"
        if not connector:
            connector = f"monitor-{len(self.panel_records) + 1}"
        self._build_panel_surface(monitor, connector)

    def _build_additional_panel(self, monitor) -> None:
        connector = monitor.get_connector() or f"monitor-{len(self.panel_records) + 1}"
        if connector in self.panel_records:
            return
        self._build_panel_surface(monitor, connector)

    def _build_panel_surface(self, monitor, connector: str) -> None:
        """Build the single continuous, bottom-centred taskbar for one monitor."""
        panel = Gtk.ApplicationWindow(application=self)
        panel.set_title("Light Shell" if not self.panel_records else f"Light Shell — {connector}")
        panel.set_decorated(False)
        panel.set_default_size(1, 1)
        panel.add_css_class("light-panel")
        self._layer_window(panel, "light-shell-panel")
        if monitor is not None:
            LayerShell.set_monitor(panel, monitor)
        # Anchoring to the bottom edge alone lets the compositor centre a
        # content-sized bar horizontally; it floats PANEL_MARGIN above the edge.
        LayerShell.set_anchor(panel, LayerShell.Edge.BOTTOM, True)
        LayerShell.set_margin(panel, LayerShell.Edge.BOTTOM, PANEL_MARGIN)
        LayerShell.set_exclusive_zone(panel, PANEL_HEIGHT)

        record = {"panel": panel, "monitor": monitor, "connector": connector}
        surface = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        surface.add_css_class("panel-surface")
        panel.set_child(surface)

        def separator() -> Gtk.Separator:
            line = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)
            line.add_css_class("panel-separator")
            return line

        # A. Launcher icon
        launcher_button = Gtk.Button()
        launcher_button.set_child(Gtk.Image.new_from_icon_name("view-app-grid-symbolic"))
        launcher_button.add_css_class("panel-button")
        launcher_button.add_css_class("taskbar-launcher")
        launcher_button.set_tooltip_text(f"Applications · {connector}")
        launcher_button.connect("clicked", lambda *_: self._toggle_launcher(record))
        surface.append(launcher_button)
        surface.append(separator())

        # B. Pinned and running applications
        window_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        window_scroll = Gtk.ScrolledWindow()
        window_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        window_scroll.set_propagate_natural_width(True)
        window_scroll.set_min_content_width(96)
        width = 520
        if monitor is not None:
            width = max(260, int(monitor.get_geometry().width * 0.5))
        window_scroll.set_max_content_width(width)
        window_scroll.set_child(window_box)
        surface.append(window_scroll)
        surface.append(separator())

        # C. Ethereal User (Android): opens the credential gate, then switches seats.
        ethereal = Gtk.Button()
        ethereal.set_child(Gtk.Image.new_from_icon_name("phone-symbolic"))
        ethereal.add_css_class("panel-button")
        ethereal.connect("clicked", lambda *_: self._open_ethereal_gate(record))
        surface.append(ethereal)
        surface.append(separator())

        # D. System indicators, workspaces, clock and Control Centre
        wifi_icon = Gtk.Image.new_from_icon_name("network-wireless-symbolic")
        volume_icon = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        volume_label = Gtk.Label(label="")
        volume_label.add_css_class("muted-label")
        indicators = Gtk.Button()
        indicators.add_css_class("panel-button")
        indicators.add_css_class("indicator-button")
        indicators.set_tooltip_text("Network and sound")
        indicator_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for widget in (wifi_icon, volume_icon, volume_label):
            indicator_box.append(widget)
        indicators.set_child(indicator_box)
        indicators.connect("clicked", lambda *_: self._toggle_control_centre(record))
        surface.append(indicators)

        workspace_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        workspace_box.add_css_class("workspace-controls")
        workspace_buttons = {}
        for number in range(1, 5):
            button = Gtk.Button(label=str(number))
            button.add_css_class("panel-button")
            button.set_tooltip_text(f"Switch to workspace {number}")
            button.connect("clicked", self._switch_workspace, number)
            workspace_buttons[number] = button
            workspace_box.append(button)
        surface.append(workspace_box)

        clock = Gtk.Label(label="")
        clock.add_css_class("muted-label")
        clock.set_margin_start(6)
        clock.set_margin_end(4)
        surface.append(clock)

        quick_button = Gtk.Button()
        quick_button.set_child(Gtk.Image.new_from_icon_name("open-menu-symbolic"))
        quick_button.add_css_class("panel-button")
        quick_button.set_tooltip_text("Control Centre")
        quick_button.connect("clicked", lambda *_: self._toggle_control_centre(record))
        surface.append(quick_button)

        record.update({
            "workspace_buttons": workspace_buttons, "clock": clock,
            "window_box": window_box, "quick_anchor": quick_button,
            "wifi_icon": wifi_icon, "volume_icon": volume_icon,
            "volume_label": volume_label, "ethereal_button": ethereal,
        })
        self.panel_records[connector] = record
        if len(self.panel_records) == 1:
            self._sync_primary_panel_refs()

    def _monitors_changed(self, model, position, removed, added) -> None:
        present = {}
        for index in range(model.get_n_items()):
            monitor = model.get_item(index)
            connector = monitor.get_connector() or f"monitor-{index + 1}"
            present[connector] = monitor
        if not present:
            return   # keep the current surfaces until a monitor reappears
        self._unparent_task_popovers()
        for connector in list(self.panel_records):
            if connector not in present:
                record = self.panel_records.pop(connector)
                if record.get("launcher_open"):
                    record["launcher_open"] = False
                for key in ("launcher", "quick", "ethereal_gate"):
                    surface = record.get(key)
                    if surface is not None:
                        surface.close()
                record["panel"].close()
        created = False
        for connector, monitor in present.items():
            if connector not in self.panel_records:
                self._build_additional_panel(monitor)
                created = True
        if created:
            # One build of each surface covers every monitor that lacks one.
            self._build_launcher()
            self._build_quick_settings()
            for record in self.panel_records.values():
                record["panel"].present()
        self._sync_primary_panel_refs()
        self.window_signature = ()
        self._render_window_buttons()
        self._refresh_workspaces()
        self._update_clock()
        self._update_indicators()

    def _sync_primary_panel_refs(self) -> None:
        """Keep legacy shell-wide actions attached to a live panel after hotplug."""
        if not self.panel_records:
            self.panel = self.launcher = self.quick = None
            self.app_list = self.search = self.launch_status = None
            self.wifi_button = self.clock_label = None
            self.window_box = self.workspace_box = None
            self.workspace_buttons = {}
            return
        record = next(iter(self.panel_records.values()))
        self.panel = record["panel"]
        self.launcher = record.get("launcher")
        self.quick = record.get("quick")
        self.app_list = record.get("app_list")
        self.search = record.get("search")
        self.launch_status = record.get("launch_status")
        self.wifi_button = record.get("wifi_button")
        self.clock_label = record["clock"]
        self.window_box = record["window_box"]
        self.workspace_buttons = record["workspace_buttons"]

    def _build_launcher(self) -> None:
        """Build a true centred, monitor-local layer-shell launcher surface."""
        for record in self.panel_records.values():
            if record.get("launcher") is not None:
                continue
            window = Gtk.ApplicationWindow(application=self)
            window.set_title("Light OS Launcher")
            window.set_decorated(False)
            window.add_css_class("launcher-overlay")
            LayerShell.init_for_window(window)
            LayerShell.set_namespace(window, "light-shell-launcher")
            LayerShell.set_layer(window, LayerShell.Layer.TOP)
            if record.get("monitor") is not None:
                LayerShell.set_monitor(window, record["monitor"])
            for edge in (LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT,
                         LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM):
                LayerShell.set_anchor(window, edge, True)
            LayerShell.set_exclusive_zone(window, -1)
            LayerShell.set_keyboard_mode(window, LayerShell.KeyboardMode.ON_DEMAND)

            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            card.add_css_class("launcher-card")
            card.set_size_request(560, -1)
            card.set_halign(Gtk.Align.CENTER)
            card.set_valign(Gtk.Align.CENTER)

            # Header: title plus the built-in Settings and Power shortcuts,
            # which are system actions and never mixed into the app list.
            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            header.add_css_class("launcher-header")
            title = Gtk.Label(label="Light OS")
            title.set_xalign(0)
            title.set_hexpand(True)
            title.add_css_class("title-label")
            header.append(title)
            settings_button = Gtk.Button()
            settings_button.add_css_class("launcher-shortcut")
            settings_button.set_child(self._icon_label("preferences-system-symbolic", "Settings"))
            settings_button.connect("clicked", lambda *_: self._open_settings(record))
            header.append(settings_button)
            power_button = Gtk.Button()
            power_button.add_css_class("launcher-shortcut")
            power_button.set_child(self._icon_label("system-shutdown-symbolic", "Power"))
            power_button.connect("clicked", lambda *_: self._toggle_power_menu(record))
            header.append(power_button)
            card.append(header)

            # Power menu (hidden until requested). Shut down and Restart ask to confirm.
            power_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            power_box.add_css_class("power-menu")
            power_options = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            for kind in ("poweroff", "reboot", "suspend"):
                option = Gtk.Button(label=POWER_ACTIONS[kind][1])
                option.add_css_class("launcher-shortcut")
                option.set_hexpand(True)
                if kind == "poweroff":
                    option.add_css_class("power-danger")
                option.connect("clicked", lambda _b, k=kind: self._request_power(record, k))
                power_options.append(option)
            power_confirm = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            confirm_label = Gtk.Label(label="")
            confirm_label.set_xalign(0)
            confirm_label.set_hexpand(True)
            confirm_label.add_css_class("power-confirm-label")
            cancel = Gtk.Button(label="Cancel")
            cancel.add_css_class("launcher-shortcut")
            cancel.connect("clicked", lambda *_: self._cancel_power(record))
            confirm = Gtk.Button(label="Confirm")
            confirm.add_css_class("launcher-shortcut")
            confirm.add_css_class("power-danger")
            confirm.connect("clicked", lambda *_: self._confirm_power(record))
            for widget in (confirm_label, cancel, confirm):
                power_confirm.append(widget)
            power_box.append(power_options)
            power_box.append(power_confirm)
            power_box.set_visible(False)
            power_confirm.set_visible(False)
            card.append(power_box)

            search = Gtk.SearchEntry()
            search.add_css_class("launcher-search")
            search.set_placeholder_text("Search installed applications")
            search.connect("search-changed", self._render_apps)
            search.connect("activate", self._launch_first_match, record)
            card.append(search)

            recents_label = Gtk.Label(label="Recent")
            recents_label.set_xalign(0)
            recents_label.add_css_class("launcher-section-label")
            card.append(recents_label)
            recents_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            recents_box.set_homogeneous(True)
            card.append(recents_box)

            apps_label = Gtk.Label(label="Applications")
            apps_label.set_xalign(0)
            apps_label.add_css_class("launcher-section-label")
            card.append(apps_label)
            scroll = Gtk.ScrolledWindow()
            scroll.set_min_content_height(300)
            scroll.set_max_content_height(440)
            scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            scroll.add_css_class("launcher-app-scroll")
            app_list = Gtk.ListBox()
            app_list.add_css_class("launcher-app-list")
            app_list.set_selection_mode(Gtk.SelectionMode.NONE)
            scroll.set_child(app_list)
            card.append(scroll)
            status = Gtk.Label(label="Select an application to open it.")
            status.set_xalign(0)
            status.add_css_class("status-label")
            card.append(status)

            revealer = Gtk.Revealer()
            revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
            revealer.set_transition_duration(LAUNCHER_FADE_MS)
            revealer.set_halign(Gtk.Align.CENTER)
            revealer.set_valign(Gtk.Align.CENTER)
            revealer.set_child(card)
            centering = Gtk.CenterBox()
            centering.set_orientation(Gtk.Orientation.VERTICAL)
            centering.set_hexpand(True)
            centering.set_vexpand(True)
            centering.set_center_widget(revealer)
            window.set_child(centering)

            # Clicking anywhere outside the card closes the launcher.
            backdrop = Gtk.GestureClick()
            backdrop.connect("pressed", self._on_launcher_backdrop, record, centering, card)
            centering.add_controller(backdrop)
            # Escape clears a search first, then closes.
            keys = Gtk.EventControllerKey()
            keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", self._on_launcher_key, record)
            window.add_controller(keys)

            record.update({
                "launcher": window, "search": search, "app_list": app_list,
                "launch_status": status, "revealer": revealer,
                "recents_box": recents_box, "recents_label": recents_label,
                "apps_label": apps_label, "power_box": power_box,
                "power_options": power_options, "power_confirm": power_confirm,
                "power_confirm_label": confirm_label, "power_pending": None,
                "launcher_open": False, "hide_source": None,
            })
            if self.launcher is None:
                self.launcher, self.search, self.app_list = window, search, app_list
                self.launch_status = status
            window.set_visible(False)
        self._load_recents()
        self._populate_apps()

    def _icon_label(self, icon_name: str, text: str) -> Gtk.Box:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.append(Gtk.Image.new_from_icon_name(icon_name))
        box.append(Gtk.Label(label=text))
        return box

    # ---- launcher open / close ------------------------------------------
    def _toggle_launcher(self, record: dict) -> None:
        if record.get("launcher_open"):
            self._close_launcher(record)
        else:
            self._open_launcher(record)

    def _open_launcher(self, record: dict) -> None:
        window = record.get("launcher")
        if window is None:
            return
        if record.get("hide_source") is not None:
            GLib.source_remove(record["hide_source"])
            record["hide_source"] = None
        self._set_power_menu(record, False)
        record["search"].set_text("")
        self._render_apps()
        LayerShell.set_keyboard_mode(window, LayerShell.KeyboardMode.EXCLUSIVE)
        window.present()
        record["launcher_open"] = True
        record["revealer"].set_reveal_child(True)
        record["search"].grab_focus()

    def _close_launcher(self, record: dict) -> None:
        window = record.get("launcher")
        if window is None or not record.get("launcher_open"):
            return
        record["launcher_open"] = False
        record["revealer"].set_reveal_child(False)
        LayerShell.set_keyboard_mode(window, LayerShell.KeyboardMode.ON_DEMAND)
        if record.get("hide_source") is None:
            record["hide_source"] = GLib.timeout_add(
                LAUNCHER_FADE_MS + 40, self._hide_launcher_window, record)

    def _hide_launcher_window(self, record: dict) -> bool:
        record["hide_source"] = None
        if not record.get("launcher_open") and record.get("launcher") is not None:
            record["launcher"].set_visible(False)
        return GLib.SOURCE_REMOVE

    def _on_launcher_backdrop(self, _gesture, _n_press, x, y, record, centering, card) -> None:
        picked = centering.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked is None or not (picked is card or picked.is_ancestor(card)):
            self._close_launcher(record)

    def _on_launcher_key(self, _controller, keyval, _keycode, _state, record) -> bool:
        if keyval != Gdk.KEY_Escape:
            return False
        if record["power_box"].get_visible():
            self._set_power_menu(record, False)
        elif record["search"].get_text():
            record["search"].set_text("")
        else:
            self._close_launcher(record)
        return True

    # ---- Control Centre -------------------------------------------------
    def _toggle_control_centre(self, record: dict) -> None:
        panel = record.get("quick")
        if panel is not None:
            panel.toggle_panel()

    # ---- power and settings shortcuts ---------------------------------------
    def _set_power_menu(self, record: dict, show: bool) -> None:
        record["power_pending"] = None
        record["power_box"].set_visible(show)
        record["power_options"].set_visible(show)
        record["power_confirm"].set_visible(False)

    def _toggle_power_menu(self, record: dict) -> None:
        self._set_power_menu(record, not record["power_box"].get_visible())

    def _request_power(self, record: dict, kind: str) -> None:
        prompt = POWER_ACTIONS[kind][2]
        if not prompt:                      # Sleep is reversible: no confirmation
            self._run_power(record, kind)
            return
        record["power_pending"] = kind
        record["power_confirm_label"].set_text(prompt)
        record["power_options"].set_visible(False)
        record["power_confirm"].set_visible(True)

    def _cancel_power(self, record: dict) -> None:
        self._set_power_menu(record, True)

    def _confirm_power(self, record: dict) -> None:
        kind = record.get("power_pending")
        if kind in POWER_ACTIONS:
            self._run_power(record, kind)

    def _run_power(self, record: dict, kind: str) -> None:
        argv, caption, _prompt = POWER_ACTIONS[kind]
        if not command_exists(argv[0]):
            record["launch_status"].set_text(f"{caption} unavailable: {argv[0]} is not installed.")
            return
        self._set_power_menu(record, False)
        self._close_launcher(record)
        run_command(argv, lambda ok, error: None if ok else self._show_status(
            f"{caption} failed: {error}"), timeout=15)

    def _open_settings(self, record: dict) -> None:
        if not command_exists("light-os-settings"):
            record["launch_status"].set_text(
                "The Light OS Settings application is not installed in this build yet.")
            return
        try:
            Gio.Subprocess.new(["light-os-settings"], Gio.SubprocessFlags.NONE)
            self._close_launcher(record)
        except GLib.Error as exc:
            record["launch_status"].set_text(f"Could not open Settings: {exc.message}")

    def _load_recents(self) -> None:
        try:
            with open(self.recent_path, "r", encoding="utf-8") as source:
                data = json.load(source)
            if isinstance(data, list):
                self.recent_ids = [item for item in data if isinstance(item, str)][:12]
        except (OSError, json.JSONDecodeError):
            self.recent_ids = []

    def _save_recents(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.recent_path), exist_ok=True)
            temporary = self.recent_path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as target:
                json.dump(self.recent_ids[:12], target)
            os.replace(temporary, self.recent_path)
        except OSError as exc:
            print(f"Could not save Light OS recent applications: {exc}", file=sys.stderr)

    def _populate_apps(self) -> None:
        self.apps = sorted(
            (app for app in Gio.AppInfo.get_all() if app.should_show()),
            key=lambda app: app.get_display_name().casefold(),
        )
        # Map desktop IDs and StartupWMClass values to apps so running windows
        # (identified by Wayland app_id) can be matched to launchers and icons.
        self.app_by_key = {}
        for app in self.apps:
            keys = [app_key(app.get_id() or "")]
            if isinstance(app, Gio.DesktopAppInfo):
                keys.append(app_key(app.get_startup_wm_class() or ""))
            for key in keys:
                if key:
                    self.app_by_key.setdefault(key, app)
        if not self.pinned_loaded:
            # First run: pin the terminal if one is installed.
            if "foot.desktop" in {app.get_id() for app in self.apps}:
                self.pinned_ids = ["foot.desktop"]
            self.pinned_loaded = True
        self._render_apps()
        self.window_signature = ()
        self._render_window_buttons()

    def _clear_box(self, box) -> None:
        child = box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            box.remove(child)
            child = following

    def _make_app_button(self, app: Gio.AppInfo, record: dict, tile: bool, running: bool) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("launcher-app-button")
        line = Gtk.Box(orientation=Gtk.Orientation.VERTICAL if tile else Gtk.Orientation.HORIZONTAL,
                       spacing=6 if tile else 12)
        image = self._icon_image(app, "", 32 if tile else 24)
        line.append(image)
        name = app.get_display_name()
        label = Gtk.Label(label=name)
        if tile:
            label.set_max_width_chars(11)
            label.set_ellipsize(Pango.EllipsizeMode.END)
        else:
            label.set_xalign(0)
            label.set_hexpand(True)
        line.append(label)
        if running and not tile:
            badge = Gtk.Label(label="Running")
            badge.add_css_class("running-badge")
            line.append(badge)
        button.set_child(line)
        button.set_hexpand(True)
        pinned = (app.get_id() or "") in self.pinned_ids
        button.set_tooltip_text(("Pinned to taskbar · " if pinned else "") + "Right-click to "
                                + ("unpin from" if pinned else "pin to") + " the taskbar")
        if tile:
            button.connect("clicked", self._activate_app, app, record)
        else:
            button.connect("clicked", self._launch_app, app, record)
        right_click = Gtk.GestureClick()
        right_click.set_button(3)
        right_click.connect("pressed", lambda *_a, a=app: GLib.idle_add(self._toggle_pin, a.get_id()))
        button.add_controller(right_click)
        hold = Gtk.GestureLongPress()
        hold.connect("pressed", lambda *_a, a=app: GLib.idle_add(self._toggle_pin, a.get_id()))
        button.add_controller(hold)
        return button

    def _render_apps(self, *_args) -> None:
        if not self.panel_records:
            return
        by_id = {app.get_id(): app for app in self.apps if app.get_id()}
        running_keys = {self._window_key(item) for item in self.windows.values()}
        recent_apps = [by_id[app_id] for app_id in self.recent_ids if app_id in by_id][:5]
        for record in self.panel_records.values():
            app_list, search, status = record.get("app_list"), record.get("search"), record.get("launch_status")
            if app_list is None:
                continue
            self._clear_box(app_list)
            self._clear_box(record["recents_box"])
            query = search.get_text().strip().casefold()
            show_recents = bool(recent_apps) and not query
            record["recents_label"].set_visible(show_recents)
            record["recents_box"].set_visible(show_recents)
            record["apps_label"].set_text("Results" if query else "Applications")
            if show_recents:
                for app in recent_apps:
                    record["recents_box"].append(self._make_app_button(app, record, True, False))
            matches = 0
            for app in self.apps:
                if query and query not in app.get_display_name().casefold():
                    continue
                matches += 1
                row = Gtk.ListBoxRow()
                row.add_css_class("launcher-app-row")
                running = app_key(app.get_id() or "") in running_keys
                row.set_child(self._make_app_button(app, record, False, running))
                app_list.append(row)
            if query and not matches:
                status.set_text("No applications match that search.")
            else:
                status.set_text("Press Enter to open the first result." if query
                                else "Select an application to open it. Right-click to pin it.")

    def _launch_first_match(self, _entry, record: dict) -> None:
        query = record["search"].get_text().strip().casefold()
        if not query:
            return
        for app in self.apps:
            if query in app.get_display_name().casefold():
                self._launch_app(None, app, record)
                return

    # ---- Ethereal User (Android) -----------------------------------------------
    def _refresh_ethereal(self) -> bool:
        def received(reply: dict) -> None:
            self.ethereal_state = {
                "available": bool(reply.get("ok")),
                "session": reply.get("session", "none") if reply.get("ok") else "none",
                "configured": bool(reply.get("configured")) if reply.get("ok") else False,
            }
            self._update_ethereal_buttons()
        self.ethereal.call_async(received, "status", timeout=4)
        return True

    def _update_ethereal_buttons(self) -> None:
        state = self.ethereal_state
        if not state["available"]:
            tip, running = "Ethereal User (Android) — service not installed or not running", False
        elif state["session"] == "none":
            tip, running = "Ethereal User (Android) — requires your PIN", False
        else:
            tip, running = "Ethereal User (Android) — running in the background", True
        for record in self.panel_records.values():
            button = record.get("ethereal_button")
            if button is None:
                continue
            button.set_tooltip_text(tip)
            (button.add_css_class if running else button.remove_css_class)("task-running")
            (button.add_css_class if not state["available"] else button.remove_css_class)("indicator-off")

    def _ethereal_gate(self, record: dict) -> Gtk.ApplicationWindow:
        gate = record.get("ethereal_gate")
        if gate is not None:
            return gate
        gate = Gtk.ApplicationWindow(application=self)
        gate.set_title("Ethereal User")
        gate.set_decorated(False)
        gate.add_css_class("launcher-overlay")
        LayerShell.init_for_window(gate)
        LayerShell.set_namespace(gate, "light-shell-ethereal-gate")
        LayerShell.set_layer(gate, LayerShell.Layer.OVERLAY)
        if record.get("monitor") is not None:
            LayerShell.set_monitor(gate, record["monitor"])
        for edge in (LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT, LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM):
            LayerShell.set_anchor(gate, edge, True)
        LayerShell.set_exclusive_zone(gate, -1)
        LayerShell.set_keyboard_mode(gate, LayerShell.KeyboardMode.EXCLUSIVE)
        holder = Gtk.Box()
        holder.set_halign(Gtk.Align.CENTER)
        holder.set_valign(Gtk.Align.CENTER)
        centering = Gtk.CenterBox()
        centering.set_orientation(Gtk.Orientation.VERTICAL)
        centering.set_center_widget(holder)
        click = Gtk.GestureClick()
        def outside(_g, _n, x, y) -> None:
            picked = centering.pick(x, y, Gtk.PickFlags.DEFAULT)
            if picked is None or not (picked is holder or picked.is_ancestor(holder)):
                self._close_ethereal_gate(record)
        click.connect("pressed", outside)
        centering.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _c, k, *_: (self._close_ethereal_gate(record), True)[1]
                     if k == Gdk.KEY_Escape else False)
        gate.add_controller(keys)
        gate.set_child(centering)
        record["ethereal_gate"], record["ethereal_holder"] = gate, holder
        return gate

    def _show_gate_card(self, record: dict, card) -> None:
        holder = record["ethereal_holder"]
        old = holder.get_first_child()
        if old is not None:
            if hasattr(old, "stop"):
                old.stop()
            holder.remove(old)
        holder.append(card)
        record["ethereal_card"] = card

    def _close_ethereal_gate(self, record: dict) -> None:
        gate = record.get("ethereal_gate")
        if gate is None:
            return
        holder = record.get("ethereal_holder")
        old = holder.get_first_child() if holder is not None else None
        if old is not None and hasattr(old, "stop"):
            old.stop()
        gate.set_visible(False)

    def _open_ethereal_gate(self, record: dict) -> None:
        self._close_launcher(record)
        gate = self._ethereal_gate(record)
        notice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        notice.add_css_class("unlock-card")
        label = Gtk.Label(label="Contacting the Ethereal User service…")
        label.set_wrap(True)
        notice.append(label)
        self._show_gate_card(record, notice)
        gate.present()
        self.ethereal.call_async(lambda reply: self._gate_status(record, reply), "status", timeout=6)

    def _gate_status(self, record: dict, reply: dict) -> None:
        if not record["ethereal_gate"].get_visible():
            return
        if not reply.get("ok"):
            notice = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
            notice.add_css_class("unlock-card")
            text = Gtk.Label(label=reply.get("message") or "Ethereal User is not available.")
            text.set_wrap(True)
            close = Gtk.Button(label="Close")
            close.add_css_class("launcher-shortcut")
            close.connect("clicked", lambda *_: self._close_ethereal_gate(record))
            notice.append(text)
            notice.append(close)
            self._show_gate_card(record, notice)
            return
        if not reply.get("configured"):
            card = PinSetupCard("setup", lambda owner, pin: self._gate_setup(record, owner, pin),
                                on_cancel=lambda: self._close_ethereal_gate(record))
        else:
            running = reply.get("session") != "none"
            card = UnlockCard("Ethereal User",
                              "Android is running in the background. Enter your PIN to continue."
                              if running else "Enter your PIN to start Android.",
                              lambda kind, secret: self._gate_enter(record, kind, secret),
                              secondary=("Cancel", lambda: self._close_ethereal_gate(record)))
            if reply.get("retry_after"):
                card.start_lockout(reply["retry_after"])
        self._show_gate_card(record, card)

    def _gate_setup(self, record: dict, owner_password: str, pin: str) -> None:
        def done(reply: dict) -> None:
            if reply.get("ok"):
                self._gate_enter(record, "pin", pin)        # you just proved who you are: go straight in
            else:
                record["ethereal_card"].show_error(reply.get("message", "Could not set the PIN."))
        self.ethereal.call_async(done, "set_pin", timeout=20, pin=pin, owner_password=owner_password)

    def _gate_enter(self, record: dict, kind: str, secret: str) -> None:
        def done(reply: dict) -> None:
            card = record.get("ethereal_card")
            if reply.get("ok"):
                self._close_ethereal_gate(record)           # the seat has switched; Linux keeps running
                self._refresh_ethereal()
            elif card is not None and hasattr(card, "start_lockout") and reply.get("retry_after"):
                card.start_lockout(reply["retry_after"])
            elif card is not None:
                card.show_error(reply.get("message", "Could not open Ethereal User."))
        self.ethereal.call_async(done, "enter", timeout=90, kind=kind, secret=secret)

    def _start_app(self, app: Gio.AppInfo) -> str | None:
        """Launch an application and record it in Recents. Returns an error message or None."""
        try:
            app.launch([], None)
        except GLib.Error as exc:
            return exc.message
        app_id = app.get_id()
        if app_id:
            self.recent_ids = [item for item in self.recent_ids if item != app_id]
            self.recent_ids.insert(0, app_id)
            self.recent_ids = self.recent_ids[:12]
            self._save_recents()
        return None

    def _launch_app(self, _button, app: Gio.AppInfo, record: dict) -> None:
        error = self._start_app(app)
        if error:
            record["launch_status"].set_text(f"Could not start application: {error}")
            return
        record["launch_status"].set_text(f"Starting {app.get_display_name()}…")
        self._close_launcher(record)

    def _find_window_for_app(self, app: Gio.AppInfo) -> str | None:
        key = app_key(app.get_id() or "")
        matches = [item for item in self.windows.values() if self._window_key(item) == key]
        if not matches:
            return None
        matches.sort(key=lambda item: not bool(item.get("active")))
        return str(matches[0].get("id", ""))

    def _activate_app(self, _button, app: Gio.AppInfo, record: dict) -> None:
        """Recents: bring an already-running app forward, otherwise start it."""
        identity = self._find_window_for_app(app)
        if identity:
            action = "restore" if self.windows.get(identity, {}).get("minimized") else "focus"
            self._send_to_tracker(action, identity)
            self._close_launcher(record)
        else:
            self._launch_app(None, app, record)

    def _activate_pinned_app(self, _button, app: Gio.AppInfo) -> None:
        identity = self._find_window_for_app(app)
        if identity:
            self._focus_window(None, identity)
            return
        error = self._start_app(app)
        if error:
            self._show_status(f"Could not start {app.get_display_name()}: {error}")

    # ---- pinned applications ---------------------------------------------
    def _load_pinned(self) -> None:
        try:
            with open(self.pinned_path, "r", encoding="utf-8") as source:
                data = json.load(source)
            if isinstance(data, list):
                self.pinned_ids = [i for i in data if isinstance(i, str)][:MAX_PINNED]
                self.pinned_loaded = True
        except (OSError, json.JSONDecodeError):
            self.pinned_ids = []

    def _save_pinned(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.pinned_path), exist_ok=True)
            temporary = self.pinned_path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as target:
                json.dump(self.pinned_ids[:MAX_PINNED], target)
            os.replace(temporary, self.pinned_path)
        except OSError as exc:
            print(f"Could not save Light OS pinned applications: {exc}", file=sys.stderr)

    def _toggle_pin(self, app_id) -> bool:
        if app_id:
            if app_id in self.pinned_ids:
                self.pinned_ids.remove(app_id)
            elif len(self.pinned_ids) < MAX_PINNED:
                self.pinned_ids.append(app_id)
            self.pinned_loaded = True
            self._save_pinned()
            self.window_signature = ()
            self._render_window_buttons()
            self._render_apps()
        return GLib.SOURCE_REMOVE

    def _launch_terminal(self, *_args) -> None:
        if not command_exists("foot"):
            self._show_status("Terminal is not installed in this build.")
            return
        try:
            Gio.Subprocess.new(["foot"], Gio.SubprocessFlags.NONE)
        except GLib.Error as exc:
            self._show_status(f"Could not start terminal: {exc.message}")

    def _show_status(self, message: str) -> None:
        first = next(iter(self.panel_records.values()), None)
        if first is None:
            print(message, file=sys.stderr)
            return
        status = first.get("launch_status")
        if status is not None:
            status.set_text(message)
        self._open_launcher(first)
        if status is not None:
            status.set_text(message)   # _open_launcher re-renders and resets the hint

    def _switch_workspace(self, _button: Gtk.Button, number: int) -> None:
        # wtype emits an actual virtual-keyboard key press; wlrctl's "type"
        # command is intended for text entry and is not a reliable shortcut API.
        if not command_exists("wtype"):
            self._show_status("Workspace buttons require wtype; use Super+1–4 meanwhile.")
            return
        run_command(
            ["wtype", "-M", "logo", "-k", str(number), "-m", "logo"],
            lambda ok, error: None if ok else self._show_status(
                f"Could not switch to workspace {number}: {error}"
            ),
        )

    def _load_workspace_identities(self) -> None:
        """Load workspace identity keys to stable panel-slot assignments."""
        try:
            with open(self.workspace_identity_path, "r", encoding="utf-8") as source:
                data = json.load(source)
            if isinstance(data, dict):
                self.workspace_slots = {
                    workspace_id: slot
                    for workspace_id, slot in data.items()
                    if isinstance(workspace_id, str)
                    and isinstance(slot, int)
                    and not isinstance(slot, bool)
                    and 1 <= slot <= 4
                }
        except (OSError, json.JSONDecodeError):
            self.workspace_slots = {}

    def _save_workspace_identities(self) -> None:
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            temporary = self.workspace_identity_path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as target:
                json.dump(self.workspace_slots, target, indent=2, sort_keys=True)
                target.write("\n")
            os.replace(temporary, self.workspace_identity_path)
        except OSError as exc:
            print(f"Could not save Light OS workspace identities: {exc}", file=sys.stderr)

    def _refresh_workspaces(self) -> bool:
        """Refresh compositor workspace state without blocking GTK."""
        if not self.panel_records or self.workspace_refresh_pending or not command_exists("light-workspaces"):
            return True
        self.workspace_refresh_pending = True
        def completed(ok: bool, output: str) -> None:
            self.workspace_refresh_pending = False
            if ok:
                self._apply_workspace_data(output)
        run_command(["light-workspaces"], completed)
        return True

    def _apply_workspace_data(self, output: str) -> None:
        try:
            data = json.loads(output)
            workspaces, groups = data.get("workspaces", []), data.get("groups", [])
            if not isinstance(workspaces, list) or not isinstance(groups, list):
                return
            self.workspace_group_outputs = {
                index: tuple(name for name in group.get("outputs", []) if isinstance(name, str))
                for index, group in enumerate(groups)
                if isinstance(group, dict) and isinstance(group.get("outputs", []), list)
            }
        except (json.JSONDecodeError, AttributeError):
            return

        active_by_group: dict[int, int] = {}
        self.active_workspace_group = None
        identities_changed = False
        for workspace in workspaces:
            if not isinstance(workspace, dict):
                continue
            name = workspace.get("name", "")
            workspace_id = workspace.get("id")
            try:
                name_slot = int(name)
            except (TypeError, ValueError):
                name_slot = 0
            if workspace_id:
                identity_key = f"protocol:{workspace_id}"
            elif name in WORKSPACE_NAME_SLOTS:
                # Labwc 0.8.x does not publish ext-workspace IDs. These
                # explicit names are owned by our rc.xml and remain stable.
                identity_key = f"configured:{name}"
            else:
                identity_key = None

            if identity_key:
                slot = self.workspace_slots.get(identity_key, 0)
                if not slot:
                    configured_slot = WORKSPACE_NAME_SLOTS.get(name, name_slot)
                    if configured_slot in self.workspace_buttons:
                        slot = configured_slot
                        self.workspace_slots[identity_key] = slot
                        identities_changed = True
            else:
                # Unknown, ID-less compositor workspaces get only a
                # session-local numeric-name fallback.
                slot = name_slot
            group_index = workspace.get("group")
            if workspace.get("active") is True and isinstance(group_index, int):
                active_by_group[group_index] = slot
                self.active_workspace_group = group_index

        if identities_changed:
            self._save_workspace_identities()
        for connector, record in self.panel_records.items():
            group_for_output = next(
                (index for index, outputs in self.workspace_group_outputs.items()
                 if connector in outputs), None
            )
            panel_active = active_by_group.get(group_for_output, 0)
            buttons = record["workspace_buttons"]
            for number, button in buttons.items():
                if number == panel_active:
                    button.add_css_class("workspace-active")
                    outputs = self.workspace_group_outputs.get(group_for_output, ())
                    scope = ", ".join(outputs) if outputs else "compositor workspace group"
                    button.set_tooltip_text(f"Workspace {number} · Active · {scope}")
                else:
                    button.remove_css_class("workspace-active")
                    button.set_tooltip_text(
                        f"Workspace {number} · {connector} group" if group_for_output is not None
                        else f"Workspace {number} · output group unavailable"
                    )

    def do_shutdown(self) -> None:
        """Release every resource once; this was previously defined twice and the
        second definition silently skipped tracker and notification-service cleanup."""
        for attr in ("window_tracker_retry_source", "window_tracker_watch"):
            source = getattr(self, attr, None)
            if source is not None:
                GLib.source_remove(source)
                setattr(self, attr, None)
        if self.alert_runtime is not None:
            self.alert_runtime.shutdown()
            self.alert_runtime = None
        self.notification_service.stop()
        self.notification_center.close_storage()
        tracker = self.window_tracker
        self.window_tracker = None
        if tracker is not None and tracker.poll() is None:
            try:
                if tracker.stdin is not None:
                    tracker.stdin.close()
                tracker.terminate()
                tracker.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                tracker.kill()
        super().do_shutdown()

    def _start_window_tracker(self) -> None:
        """Start or schedule recovery of the persistent foreign-toplevel client."""
        if self.window_tracker is not None and self.window_tracker.poll() is None:
            return
        helper = shutil.which("light-toplevels")
        if helper is None:
            self._schedule_window_tracker_retry()
            return
        try:
            self.window_tracker = subprocess.Popen(
                [helper], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, bufsize=1,
            )
            self.window_tracker_buffer = ""
            self.window_tracker_watch = GLib.io_add_watch(
                self.window_tracker.stdout.fileno(),
                GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR,
                self._on_window_tracker_io,
            )
            self.window_tracker_retry_attempt = 0
        except OSError as exc:
            self.window_tracker = None
            self._show_status(f"Could not start window tracker: {exc}")
            self._schedule_window_tracker_retry()

    def _schedule_window_tracker_retry(self) -> None:
        """Retry with bounded backoff; never create parallel tracker processes."""
        if self.window_tracker_retry_source is not None:
            return
        delay = min(2 ** min(self.window_tracker_retry_attempt, 5), 30)
        self.window_tracker_retry_attempt += 1
        self.window_tracker_retry_source = GLib.timeout_add_seconds(
            delay, self._retry_window_tracker
        )

    def _retry_window_tracker(self) -> bool:
        self.window_tracker_retry_source = None
        self._start_window_tracker()
        return GLib.SOURCE_REMOVE

    def _on_window_tracker_io(self, fd: int, condition: GLib.IOCondition) -> bool:
        if condition & GLib.IO_IN:
            try:
                chunk = os.read(fd, 65536).decode("utf-8", errors="replace")
            except OSError:
                chunk = ""
            self.window_tracker_buffer += chunk
            while "\n" in self.window_tracker_buffer:
                line, self.window_tracker_buffer = self.window_tracker_buffer.split("\n", 1)
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                identity = str(event.get("id", ""))
                if event.get("event") == "window" and identity:
                    self.windows[identity] = event
                elif event.get("event") == "closed" and identity:
                    self.windows.pop(identity, None)
                elif event.get("event") in ("focus_error", "action_error"):
                    self._show_status("That window has already closed or is no longer controllable.")
                self._render_window_buttons()
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            tracker = self.window_tracker
            self.window_tracker = None
            self.window_tracker_watch = None
            if tracker is not None:
                for stream in (tracker.stdin, tracker.stdout):
                    if stream is not None:
                        stream.close()
            self.window_tracker_buffer = ""
            self.windows.clear()
            self.window_signature = ()
            self._render_window_buttons()
            self._schedule_window_tracker_retry()
            return False
        return True

    def _refresh_windows(self) -> bool:
        self._render_window_buttons()
        return True

    def _taskbar_signature(self, windows: list[dict]) -> tuple:
        return (tuple(self.pinned_ids), tuple(
            (item.get("id"), item.get("app_id"), item.get("active"),
             item.get("minimized"), item.get("maximized"), item.get("fullscreen"),
             tuple(sorted(item.get("outputs", []))) if isinstance(item.get("outputs"), list) else ())
            for item in windows
        ))

    def _render_window_buttons(self) -> None:
        windows = sorted(
            self.windows.values(),
            key=lambda item: (
                not bool(item.get("active")),
                (item.get("title") or "").casefold(),
                item.get("id", ""),
            ),
        )
        signature = self._taskbar_signature(windows)
        if signature != self.window_signature:
            self.window_signature = signature
            self._set_window_buttons(windows)
            if any(r.get("launcher_open") for r in self.panel_records.values()):
                self._render_apps()      # refresh the launcher's "Running" badges
        else:
            self._refresh_window_titles(windows)

    def _refresh_window_titles(self, windows: list[dict]) -> None:
        """Update labels and tooltips in place so open menus survive title changes."""
        for item in windows:
            identity = str(item.get("id", ""))
            title = item.get("title") or item.get("app_id") or "Untitled window"
            label = title if len(title) <= 18 else title[:17] + "…"
            state_names = [name for flag, name in (
                ("minimized", "Minimized"), ("maximized", "Maximized"),
                ("fullscreen", "Fullscreen")) if item.get(flag)]
            state_description = ", ".join(state_names) if state_names else "Normal"
            for button, label_widget in self.window_widgets.get(identity, []):
                if label_widget.get_label() != label:
                    label_widget.set_label(label)
                button.set_tooltip_text(
                    f"{title} · {item.get('app_id', '')} · Window {identity} · {state_description}")

    def _window_key(self, item: dict) -> str:
        app = self.app_by_key.get(app_key(item.get("app_id", "")))
        if app is not None and app.get_id():
            return app_key(app.get_id())
        return app_key(item.get("app_id", ""))

    def _icon_image(self, app, app_id: str, size: int = 22) -> Gtk.Image:
        display = Gdk.Display.get_default()
        theme = Gtk.IconTheme.get_for_display(display) if display is not None else None
        if app is not None and app.get_icon() is not None:
            image = Gtk.Image.new_from_gicon(app.get_icon())
        elif app_id and theme is not None and theme.has_icon(app_id):
            image = Gtk.Image.new_from_icon_name(app_id)
        else:
            image = Gtk.Image.new_from_icon_name("application-x-executable-symbolic")
        image.set_pixel_size(size)
        return image

    def _unparent_task_popovers(self) -> None:
        """Popovers are parented to taskbar buttons; detach them before those buttons go."""
        for popover in self.task_popovers:
            if popover.get_parent() is not None:
                popover.unparent()
        self.task_popovers = []

    def _task_popover(self, parent: Gtk.Widget, entries: list) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.add_css_class("task-menu")
        popover.set_has_arrow(False)
        popover.set_position(Gtk.PositionType.TOP)
        popover.set_parent(parent)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for caption, enabled, callback in entries:
            item = Gtk.Button(label=caption)
            item.add_css_class("panel-button")
            item.set_sensitive(enabled)
            item.connect("clicked", callback, popover)
            box.append(item)
        popover.set_child(box)
        self.task_popovers.append(popover)
        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.connect("pressed", lambda *_a: popover.popup())
        parent.add_controller(gesture)
        hold = Gtk.GestureLongPress()
        hold.connect("pressed", lambda *_a: popover.popup())
        parent.add_controller(hold)
        return popover

    def _pin_entry(self, app):
        """Menu entry that pins or unpins the given app, or None when it has no launcher."""
        if app is None or not app.get_id():
            return None
        app_id = app.get_id()
        caption = "Unpin from taskbar" if app_id in self.pinned_ids else "Pin to taskbar"
        def toggle(_b, popover, a=app_id):
            popover.popdown()
            GLib.idle_add(self._toggle_pin, a)
        return (caption, True, toggle)

    def _build_window_entry(self, item: dict) -> Gtk.Button:
        identity = str(item.get("id", ""))
        title = item.get("title") or item.get("app_id") or "Untitled window"
        app = self.app_by_key.get(app_key(item.get("app_id", "")))
        button = Gtk.Button()
        button.add_css_class("panel-button")
        button.add_css_class("task-entry")
        button.add_css_class("task-running")
        if item.get("active"):
            button.add_css_class("window-active")
        if item.get("minimized"):
            button.add_css_class("task-minimized")
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        content.append(self._icon_image(app, item.get("app_id", ""), 22))
        label = Gtk.Label(label=title if len(title) <= 18 else title[:17] + "…")
        content.append(label)
        button.set_child(content)
        state_names = [name for flag, name in (
            ("minimized", "Minimized"), ("maximized", "Maximized"),
            ("fullscreen", "Fullscreen")) if item.get(flag)]
        state_description = ", ".join(state_names) if state_names else "Normal"
        button.set_tooltip_text(
            f"{title} · {item.get('app_id', '')} · Window {identity} · {state_description}")
        button.connect("clicked", self._focus_window, identity)
        can_restore = bool(item.get("minimized") or item.get("maximized") or item.get("fullscreen"))
        entries = [
            (caption, enabled,
             lambda _b, popover, a=action: self._window_action(None, identity, a, popover))
            for action, caption, enabled in (
                ("minimize", "Minimize", not bool(item.get("minimized"))),
                ("restore", "Restore", can_restore),
                ("maximize", "Maximize", not bool(item.get("maximized") or item.get("fullscreen"))),
                ("close", "Close", True))
        ]
        pin = self._pin_entry(app)
        if pin is not None:
            entries.append(pin)
        self._task_popover(button, entries)
        self.window_widgets.setdefault(identity, []).append((button, label))
        return button

    def _build_pinned_entry(self, app: Gio.AppInfo) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("panel-button")
        button.add_css_class("task-entry")
        button.add_css_class("task-pinned")
        button.set_child(self._icon_image(app, "", 24))
        button.set_tooltip_text(f"{app.get_display_name()} · pinned")
        button.connect("clicked", self._activate_pinned_app, app)
        self._task_popover(button, [entry for entry in (self._pin_entry(app),) if entry is not None])
        return button

    def _set_window_buttons(self, windows: list[dict]) -> None:
        self.window_widgets = {}
        self.window_signature = self._taskbar_signature(windows)
        self._unparent_task_popovers()
        primary_connector = next(iter(self.panel_records), None)
        for connector, record in self.panel_records.items():
            box = record["window_box"]
            # Windows spanning outputs appear on each associated panel.
            # Until output membership arrives, show the window on the primary panel only.
            panel_windows = [
                item for item in windows
                if connector in item.get("outputs", [])
                or (not item.get("outputs") and connector == primary_connector)
            ]
            self._clear_box(box)
            used: set[str] = set()
            # Pinned apps first, in pin order: a running pinned app is represented
            # by its live window(s); otherwise by a launch button.
            for pinned_id in self.pinned_ids:
                key = app_key(pinned_id)
                matches = [item for item in panel_windows if self._window_key(item) == key]
                if matches:
                    for item in matches:
                        used.add(str(item.get("id", "")))
                        box.append(self._build_window_entry(item))
                else:
                    app = self.app_by_key.get(key)
                    if app is not None:
                        box.append(self._build_pinned_entry(app))
            for item in panel_windows:
                if str(item.get("id", "")) not in used:
                    box.append(self._build_window_entry(item))

    def _send_to_tracker(self, action: str, identity: str) -> bool:
        tracker = self.window_tracker
        if tracker is None or tracker.poll() is not None or tracker.stdin is None:
            self._show_status("Window controls unavailable: compositor tracker is not running.")
            return False
        try:
            tracker.stdin.write(f"{action} {identity}\n")
            tracker.stdin.flush()
            return True
        except (BrokenPipeError, OSError) as exc:
            self._show_status(f"Could not {action} window {identity}: {exc}")
            return False

    def _window_action(self, _button, identity: str, action: str, popover) -> None:
        if self._send_to_tracker(action, identity) and popover is not None:
            popover.popdown()

    def _focus_window(self, _button, identity: str) -> None:
        item = self.windows.get(identity, {})
        if item.get("minimized"):
            self._send_to_tracker("restore", identity)
            return
        if item.get("active"):
            self._send_to_tracker("minimize", identity)   # active entry toggles minimise
            return
        tracker = self.window_tracker
        if tracker is None or tracker.poll() is not None or tracker.stdin is None:
            self._show_status("Window switching unavailable: compositor tracker is not running.")
            return
        try:
            tracker.stdin.write(f"focus {identity}\n")
            tracker.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            self._show_status(f"Could not focus window {identity}: {exc}")

    def _build_quick_settings(self) -> None:
        """Create an independent right-edge Control Centre on each monitor."""
        for record in self.panel_records.values():
            if record.get("quick") is not None:
                continue
            callbacks = {
                "wifi": self._toggle_wifi,
                "bluetooth": self._toggle_bluetooth,
                "volume": self._change_volume_direction,
                "mute": self._toggle_mute,
                "toggle_theme": self._toggle_dark_mode,
                "set_accent": self._set_accent_value,
                "clear_notifications": self.notification_service.clear,
                "close_notification": self.notification_service.close_notification,
                "invoke_notification_action": self.notification_service.invoke_action,
            }
            panel = SidePanel(self, record.get("monitor"), record["connector"],
                              self.settings, self.notification_center, callbacks)
            record["quick"] = panel
            record["wifi_button"] = panel.wifi_button
            if self.quick is None:
                self.quick, self.wifi_button = panel, panel.wifi_button
        self._refresh_theme_controls()
        self._refresh_wifi()
        self._refresh_bluetooth()
        self._update_indicators()

    def _change_volume_direction(self, direction: str) -> None:
        self._change_volume(None, direction)

    def _set_accent_value(self, color: str) -> None:
        if not self.settings.set_accent_color(color):
            self._show_status("Could not save appearance settings.")

    def _refresh_bluetooth(self) -> bool:
        panels = [r["quick"] for r in self.panel_records.values() if r.get("quick") is not None]
        if not panels:
            return True
        if not command_exists("bluetoothctl"):
            for panel in panels:
                panel.set_bluetooth_state(None, "bluetoothctl is not installed")
            return True
        def completed(ok: bool, output: str) -> None:
            current = [r["quick"] for r in self.panel_records.values() if r.get("quick") is not None]
            if not ok:
                for panel in current:
                    panel.set_bluetooth_state(None, output or "Bluetooth service unavailable")
                return
            enabled = "Powered: yes" in output
            for panel in current:
                panel.set_bluetooth_state(enabled)
        run_command(["bluetoothctl", "show"], completed)
        return True

    def _toggle_bluetooth(self) -> None:
        def state_received(ok: bool, output: str) -> None:
            if not ok:
                self._show_status("Could not read Bluetooth state.")
                return
            target = "off" if "Powered: yes" in output else "on"
            run_command(["bluetoothctl", "power", target],
                        lambda success, _out: self._refresh_bluetooth() if success else
                        self._show_status("Could not change Bluetooth power state."))
        run_command(["bluetoothctl", "show"], state_received)

    def _refresh_theme_controls(self) -> None:
        for record in self.panel_records.values():
            panel = record.get("quick")
            if panel is not None:
                panel.refresh_settings()

    def _toggle_dark_mode(self, *_args) -> None:
        if not self.settings.set_dark_mode(not self.settings.dark_mode):
            self._show_status("Could not save appearance settings.")

    def _set_accent(self, _button: Gtk.Button, color: str) -> None:
        if not self.settings.set_accent_color(color):
            self._show_status("Could not save appearance settings.")

    def _refresh_wifi(self) -> bool:
        buttons = [r["quick"] for r in self.panel_records.values() if r.get("quick") is not None]
        if not buttons:
            return True
        if not command_exists("nmcli"):
            self.wifi_enabled = None
            for button in buttons:
                button.set_wifi_state(None, "nmcli is not installed")
            self._update_indicators()
            return True
        if self.wifi_refresh_pending:
            return True
        self.wifi_refresh_pending = True
        def completed(ok: bool, output: str) -> None:
            self.wifi_refresh_pending = False
            current = [r["quick"] for r in self.panel_records.values() if r.get("quick") is not None]
            if not ok:
                self.wifi_enabled = None
                for button in current:
                    button.set_wifi_state(None, "NetworkManager did not return Wi-Fi state")
                self._update_indicators()
                return
            enabled = output.strip().upper() == "ENABLED"
            self.wifi_enabled = enabled
            for button in current:
                button.set_wifi_state(enabled)
            self._update_indicators()
        run_command(["nmcli", "-t", "-f", "WIFI", "general"], completed)
        return True

    def _toggle_wifi(self, *_args) -> None:
        def state_received(ok: bool, state: str) -> None:
            if not ok:
                self._show_status("NetworkManager did not return Wi-Fi state.")
                return
            target = "off" if state.upper() == "ENABLED" else "on"
            def changed(change_ok: bool, _output: str) -> None:
                if not change_ok:
                    self._show_status("Could not change Wi-Fi. Check authorization and NetworkManager.")
                self._refresh_wifi()
            run_command(["nmcli", "radio", "wifi", target], changed)
        run_command(["nmcli", "-t", "-f", "WIFI", "general"], state_received)

    def _change_volume(self, _button: Gtk.Button, direction: str) -> None:
        if not command_exists("wpctl"):
            self._show_status("Volume unavailable: wpctl is not installed.")
            return
        delta = "5%+" if direction == "up" else "5%-"
        run_command(
            ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", delta],
            lambda ok, _output: self._refresh_volume() if ok else self._show_status(
                "Could not change volume. Check that PipeWire is running."
            ),
        )

    def _update_clock(self) -> bool:
        now = datetime.now().astimezone()
        value = now.strftime("%a  %H:%M")
        date_text = now.strftime("%A, %d %B %Y")
        for record in self.panel_records.values():
            record["clock"].set_text(value)
            record["clock"].set_tooltip_text(date_text)
        return True

    def _update_indicators(self) -> None:
        percent, muted = self.volume_state
        if self.wifi_enabled is None:
            wifi_icon, wifi_tip = "network-offline-symbolic", "Network unavailable"
        elif self.wifi_enabled:
            wifi_icon, wifi_tip = "network-wireless-symbolic", "Wi-Fi on"
        else:
            wifi_icon, wifi_tip = "network-wireless-disabled-symbolic", "Wi-Fi off"
        if percent is None:
            volume_icon, text = "audio-volume-muted-symbolic", ""
        elif muted or percent == 0:
            volume_icon, text = "audio-volume-muted-symbolic", "Muted" if muted else "0%"
        else:
            level = "low" if percent < 34 else "medium" if percent < 67 else "high"
            volume_icon, text = f"audio-volume-{level}-symbolic", f"{percent}%"
        for record in self.panel_records.values():
            if "wifi_icon" not in record:
                continue
            record["wifi_icon"].set_from_icon_name(wifi_icon)
            record["wifi_icon"].set_tooltip_text(wifi_tip)
            record["volume_icon"].set_from_icon_name(volume_icon)
            record["volume_label"].set_text(text)
            if self.wifi_enabled is False:
                record["wifi_icon"].add_css_class("indicator-off")
            else:
                record["wifi_icon"].remove_css_class("indicator-off")
        for record in self.panel_records.values():
            quick = record.get("quick")
            if quick is not None:
                quick.set_volume_state(percent, muted)

    def _refresh_volume(self) -> bool:
        if not self.panel_records:
            return True
        if not command_exists("wpctl"):
            self.volume_state = (None, False)
            self._update_indicators()
            return True
        if self.volume_refresh_pending:
            return True
        self.volume_refresh_pending = True
        def completed(ok: bool, output: str) -> None:
            self.volume_refresh_pending = False
            match = re.search(r"Volume:\s*([0-9.]+)", output) if ok else None
            if match:
                self.volume_state = (round(float(match.group(1)) * 100), "[MUTED]" in output)
            else:
                self.volume_state = (None, False)
            self._update_indicators()
        run_command(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], completed)
        return True

    def _toggle_mute(self, *_args) -> None:
        if not command_exists("wpctl"):
            self._show_status("Mute unavailable: wpctl is not installed.")
            return
        run_command(
            ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
            lambda ok, _output: self._refresh_volume() if ok else self._show_status(
                "Could not change mute. Check that PipeWire is running."))

def main() -> int:
    return LightShell().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
