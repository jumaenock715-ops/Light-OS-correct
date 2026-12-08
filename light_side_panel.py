# SPDX-License-Identifier: Apache-2.0
"""Independent right-edge Quick Settings and notification surface."""
from __future__ import annotations
from datetime import datetime
import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Gtk
from gi.repository import Gtk4LayerShell as LayerShell


SLIDE_MS = 220


class SidePanel(Gtk.ApplicationWindow):
    def __init__(self, application, monitor, connector, settings, notifications, callbacks):
        super().__init__(application=application)
        self.closed_at = 0            # monotonic µs of the last close; lets the taskbar ignore its own toggle click
        self._was_active = False
        self._hide_source = None
        self.settings, self.notifications, self.callbacks = settings, notifications, callbacks
        self.set_title(f"Light OS Control Centre — {connector}")
        self.set_default_size(390, 820)
        self.set_size_request(350, 480)
        self.add_css_class("light-side-panel")
        LayerShell.init_for_window(self)
        LayerShell.set_namespace(self, "light-os-control-centre")
        LayerShell.set_layer(self, LayerShell.Layer.TOP)
        LayerShell.set_keyboard_mode(self, LayerShell.KeyboardMode.ON_DEMAND)
        if monitor is not None:
            LayerShell.set_monitor(self, monitor)
        for edge in (LayerShell.Edge.RIGHT, LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM):
            LayerShell.set_anchor(self, edge, True)
        LayerShell.set_margin(self, LayerShell.Edge.RIGHT, 12)
        LayerShell.set_margin(self, LayerShell.Edge.TOP, 12)
        LayerShell.set_margin(self, LayerShell.Edge.BOTTOM, 84)
        LayerShell.set_exclusive_zone(self, -1)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        root.add_css_class("side-panel-content")
        root.add_css_class("side-panel-surface")
        # The window itself is transparent; the slide-in animates the surface.
        self.revealer = Gtk.Revealer()
        self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_LEFT)
        self.revealer.set_transition_duration(SLIDE_MS)
        self.revealer.set_halign(Gtk.Align.END)
        self.revealer.set_hexpand(True)
        self.revealer.set_vexpand(True)
        self.revealer.set_child(root)
        self.set_child(self.revealer)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self.connect("notify::is-active", self._on_active_changed)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="Control Centre")
        title.add_css_class("title-label"); title.set_xalign(0); title.set_hexpand(True)
        header.append(title)
        close = Gtk.Button(label="×"); close.add_css_class("panel-button")
        close.connect("clicked", lambda *_: self.close_panel())
        header.append(close); root.append(header)

        tabs = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.quick_tab = Gtk.ToggleButton(label="Quick Settings")
        self.notifications_tab = Gtk.ToggleButton(label="Notifications")
        self.notifications_tab.set_group(self.quick_tab)
        self.quick_tab.connect("toggled", self._show_tab, True)
        self.notifications_tab.connect("toggled", self._show_tab, False)
        tabs.append(self.quick_tab); tabs.append(self.notifications_tab); root.append(tabs)
        self.quick_view = Gtk.ScrolledWindow()
        self.quick_view.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        quick_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.quick_view.set_child(quick_content)
        self.notifications_view = Gtk.ScrolledWindow()
        self.notifications_view.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.notification_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.notifications_view.set_child(self.notification_content)
        root.append(self.quick_view); root.append(self.notifications_view)

        network = self._expander("Network", "Wi-Fi and wireless connections")
        self.wifi_button = self._tile("Wi-Fi", lambda *_: callbacks["wifi"]())
        self.wifi_state = Gtk.Label(label="Checking network state…")
        self.wifi_state.add_css_class("muted-label")
        network_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        network_box.append(self.wifi_button); network_box.append(self.wifi_state)
        network.set_child(network_box); quick_content.append(network)

        bluetooth = self._expander("Bluetooth", "Nearby devices and connections")
        self.bluetooth_button = self._tile("Bluetooth", lambda *_: callbacks["bluetooth"]())
        self.bluetooth_state = Gtk.Label(label="Checking Bluetooth state…")
        self.bluetooth_state.add_css_class("muted-label")
        bluetooth_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        bluetooth_box.append(self.bluetooth_button); bluetooth_box.append(self.bluetooth_state)
        bluetooth.set_child(bluetooth_box); quick_content.append(bluetooth)

        sound = self._expander("Sound", "Output volume")
        sound_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        volume_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.volume_label = Gtk.Label(label="Volume"); self.volume_label.set_hexpand(True); self.volume_label.set_xalign(0)
        volume_row.append(self.volume_label)
        volume_row.append(self._tile("− 5%", lambda *_: callbacks["volume"]("down")))
        volume_row.append(self._tile("+ 5%", lambda *_: callbacks["volume"]("up")))
        sound_box.append(volume_row)
        self.mute_button = self._tile("Mute", lambda *_: callbacks["mute"]())
        sound_box.append(self.mute_button)
        sound.set_child(sound_box); quick_content.append(sound)

        appearance = self._expander("Appearance", "Theme and accent")
        appearance_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.theme_button = self._tile("Dark appearance", lambda *_: callbacks["toggle_theme"]())
        appearance_box.append(self.theme_button)
        swatches = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.swatches = {}
        from light_theme import ACCENT_PRESETS
        for name, color in ACCENT_PRESETS:
            swatch = Gtk.Button(label="●"); swatch.add_css_class("accent-swatch")
            swatch.set_tooltip_text(name)
            swatch.connect("clicked", lambda _b, c=color: callbacks["set_accent"](c))
            swatches.append(swatch); self.swatches[color] = swatch
        appearance_box.append(swatches); appearance.set_child(appearance_box)
        quick_content.append(appearance)

        alerts = self._expander("Notification alerts", "Control notification sounds")
        self.sound_switch = Gtk.Switch()
        self.sound_switch.set_halign(Gtk.Align.START)
        self.sound_switch.set_active(settings.notification_sounds)
        self.sound_switch.connect("notify::active", self._sound_changed)
        sound_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        sound_row.append(Gtk.Label(label="Notification sounds"))
        sound_row.append(self.sound_switch)
        alerts_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        alerts_box.append(sound_row)
        timeout_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        timeout_label = Gtk.Label(label="Banner duration")
        timeout_label.set_hexpand(True); timeout_label.set_xalign(0)
        timeout_row.append(timeout_label)
        self.timeout_spin = Gtk.SpinButton.new_with_range(1000, 60000, 1000)
        self.timeout_spin.set_digits(0)
        self.timeout_spin.set_value(settings.banner_timeout_ms)
        self.timeout_spin.connect("value-changed", self._timeout_changed)
        timeout_row.append(self.timeout_spin)
        alerts_box.append(timeout_row)
        alerts.set_child(alerts_box); quick_content.append(alerts)

        dnd = self._expander("Do Not Disturb", "Silence notification alerts")
        dnd_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.dnd_switch = Gtk.Switch()
        self.dnd_switch.set_halign(Gtk.Align.START)
        self.dnd_switch.set_active(settings.do_not_disturb)
        self.dnd_switch.connect("notify::active", self._dnd_changed)
        dnd_box.append(self.dnd_switch)
        self.critical_switch = Gtk.Switch()
        self.critical_switch.set_halign(Gtk.Align.START)
        self.critical_switch.set_active(settings.critical_bypass_dnd)
        self.critical_switch.connect("notify::active", self._critical_changed)
        critical_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        critical_row.append(Gtk.Label(label="Allow critical alerts"))
        critical_row.append(self.critical_switch)
        dnd_box.append(critical_row)
        dnd.set_child(dnd_box); quick_content.append(dnd)

        notifications_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        heading = Gtk.Label(label="Recent notifications")
        heading.add_css_class("section-label"); heading.set_xalign(0); heading.set_hexpand(True)
        notifications_header.append(heading)
        clear = Gtk.Button(label="Clear all"); clear.add_css_class("panel-button")
        clear.connect("clicked", lambda *_: callbacks["clear_notifications"]())
        notifications_header.append(clear); self.notification_content.append(notifications_header)
        self.notification_count = Gtk.Label(label="No notifications")
        self.notification_count.set_xalign(0); self.notification_count.add_css_class("muted-label")
        self.notification_content.append(self.notification_count)
        self.notification_groups = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.notification_content.append(self.notification_groups)
        notifications.subscribe(self.refresh_notifications)
        self.refresh_settings(); self.refresh_notifications()
        self.quick_tab.set_active(True)
        self.set_visible(False)

    # ---- open / close with slide animation -------------------------------
    def is_open(self) -> bool:
        return self.get_visible() and self.revealer.get_reveal_child()

    def open_panel(self) -> None:
        if self._hide_source is not None:
            GLib.source_remove(self._hide_source); self._hide_source = None
        self._was_active = False
        self.present()
        self.revealer.set_reveal_child(True)

    def close_panel(self) -> None:
        if not self.get_visible() or not self.revealer.get_reveal_child():
            return
        self.closed_at = GLib.get_monotonic_time()
        self.revealer.set_reveal_child(False)
        if self._hide_source is None:
            self._hide_source = GLib.timeout_add(SLIDE_MS + 40, self._finish_close)

    def _finish_close(self):
        self._hide_source = None
        if not self.revealer.get_reveal_child():
            self.set_visible(False)
        return GLib.SOURCE_REMOVE

    def toggle_panel(self) -> None:
        # A click on the taskbar button first deactivates (and so closes) this
        # panel; without this guard the same click would immediately reopen it.
        if self.is_open():
            self.close_panel()
        elif GLib.get_monotonic_time() - self.closed_at > 250_000:
            self.open_panel()

    def _on_active_changed(self, *_args) -> None:
        if self.is_active():
            self._was_active = True
        elif self._was_active and self.is_open():
            self.close_panel()   # clicking outside closes the Control Centre

    def _on_key(self, _controller, keyval, _keycode, _state) -> bool:
        if keyval == Gdk.KEY_Escape:
            self.close_panel(); return True
        return False

    def set_volume_state(self, percent, muted):
        if percent is None:
            self.volume_label.set_text("Volume unavailable")
            self.mute_button.set_sensitive(False); return
        self.mute_button.set_sensitive(True)
        self.volume_label.set_text(f"Volume  ·  {percent}%" + ("  (muted)" if muted else ""))
        self.mute_button.set_label("Unmute" if muted else "Mute")

    def _tile(self, label, callback):
        button = Gtk.Button(label=label); button.add_css_class("quick-tile")
        button.set_hexpand(True); button.connect("clicked", callback)
        return button

    def _expander(self, title, subtitle):
        expander = Gtk.Expander(label=title); expander.add_css_class("settings-expander")
        expander.set_tooltip_text(subtitle)
        return expander

    def _show_tab(self, button, quick):
        if not button.get_active(): return
        self.quick_view.set_visible(quick)
        self.notifications_view.set_visible(not quick)
        if not quick: self.refresh_notifications()

    def _dnd_changed(self, switch, _param):
        if not self.settings.set_do_not_disturb(switch.get_active()):
            switch.set_active(not switch.get_active())

    def _sound_changed(self, switch, _param):
        if not self.settings.set_notification_sounds(switch.get_active()):
            switch.set_active(not switch.get_active())

    def _timeout_changed(self, spin):
        if not self.settings.set_banner_timeout_ms(int(spin.get_value())):
            spin.set_value(self.settings.banner_timeout_ms)

    def _critical_changed(self, switch, _param):
        if not self.settings.set_critical_bypass_dnd(switch.get_active()):
            switch.set_active(not switch.get_active())

    def set_wifi_state(self, enabled, detail=""):
        if enabled is None:
            self.wifi_button.set_label("Wi-Fi unavailable"); self.wifi_button.set_sensitive(False)
            self.wifi_state.set_text(detail or "NetworkManager unavailable"); return
        self.wifi_button.set_label(f"Wi-Fi  ·  {'On' if enabled else 'Off'}")
        self.wifi_button.set_sensitive(True)
        self.wifi_state.set_text(detail or ("Wireless radio enabled" if enabled else "Wireless radio disabled"))

    def set_bluetooth_state(self, enabled, detail=""):
        if enabled is None:
            self.bluetooth_button.set_label("Bluetooth unavailable"); self.bluetooth_button.set_sensitive(False)
            self.bluetooth_state.set_text(detail or "BlueZ unavailable"); return
        self.bluetooth_button.set_label(f"Bluetooth  ·  {'On' if enabled else 'Off'}")
        self.bluetooth_button.set_sensitive(True)
        self.bluetooth_state.set_text(detail or ("Radio enabled" if enabled else "Radio disabled"))

    def refresh_settings(self):
        self.theme_button.set_label(f"Appearance  ·  {'Dark' if self.settings.dark_mode else 'Light'}")
        self.dnd_switch.set_active(self.settings.do_not_disturb)
        self.sound_switch.set_active(self.settings.notification_sounds)
        self.timeout_spin.set_value(self.settings.banner_timeout_ms)
        self.critical_switch.set_active(self.settings.critical_bypass_dnd)
        for color, button in self.swatches.items():
            if color == self.settings.accent_color: button.add_css_class("window-active")
            else: button.remove_css_class("window-active")

    def refresh_notifications(self):
        child = self.notification_groups.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling(); self.notification_groups.remove(child); child = nxt
        groups = self.notifications.grouped()
        total = sum(map(len, groups.values()))
        self.notification_count.set_text(
            f"{total} notification{'s' if total != 1 else ''}" +
            (" · Do Not Disturb is on" if self.settings.do_not_disturb else ""))
        if not total:
            empty = Gtk.Label(label="You're all caught up"); empty.add_css_class("empty-state")
            empty.set_margin_top(32); self.notification_groups.append(empty); return
        for app, items in groups.items():
            group = Gtk.Expander(label=f"{app}  ·  {len(items)}")
            group.add_css_class("notification-group"); group.set_expanded(True)
            rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            for item in items:
                card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
                card.add_css_class("notification-card")
                top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                title = Gtk.Label(label=item["summary"]); title.set_xalign(0)
                title.set_hexpand(True); title.set_wrap(True); title.add_css_class("notification-title")
                top.append(title)
                try:
                    created = datetime.fromisoformat(item["created"]).astimezone().strftime("%b %d · %H:%M")
                except (TypeError, ValueError):
                    created = item["created"]
                timestamp = Gtk.Label(label=created); timestamp.add_css_class("muted-label")
                top.append(timestamp)
                dismiss = Gtk.Button(label="×"); dismiss.add_css_class("panel-button")
                dismiss.set_tooltip_text("Dismiss notification")
                dismiss.connect("clicked", lambda _b, n=item["id"]: self.callbacks["close_notification"](n))
                top.append(dismiss); card.append(top)
                if item["body"]:
                    body = Gtk.Label(label=item["body"]); body.set_xalign(0)
                    body.set_wrap(True); body.add_css_class("notification-body"); card.append(body)
                actions = item.get("actions") or []
                if len(actions) >= 2:
                    action_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                    for index in range(0, len(actions) - 1, 2):
                        action_key, action_label = str(actions[index]), str(actions[index + 1])
                        action_button = Gtk.Button(label=action_label)
                        action_button.add_css_class("panel-button")
                        action_button.connect(
                            "clicked",
                            lambda _button, nid=item["id"], key=action_key:
                                self.callbacks["invoke_notification_action"](nid, key),
                        )
                        action_row.append(action_button)
                    card.append(action_row)
                rows.append(card)
            group.set_child(rows); self.notification_groups.append(group)
