# SPDX-License-Identifier: Apache-2.0
"""Ethereal Shell: the Android home environment of Light OS.

Runs inside the separate ``ethereal`` Linux account's own Wayland session (its
own VT). Android applications are Waydroid windows managed by this session's
compositor. Switching to or from the Normal User is a logind seat switch done
by light-ethereal-authd: it never stops or freezes processes in either session.

Surfaces: home (swipeable icon pages) · navigation bar · app drawer ·
quick settings · recents · lock screen.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from ctypes import CDLL

CDLL("libgtk4-layer-shell.so.0")
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk
from gi.repository import Gtk4LayerShell as LayerShell

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from light_android import AndroidSessionManager, WaydroidAdapter
from light_ethereal_client import EtherealClient
from light_ethereal_model import (HomeLayoutStore, filter_apps, format_clock, grid_for_size, move_app,
                                  nearest_page, normalise_apps, order_apps, page_after_scroll, paginate,
                                  parse_wpctl_volume, read_battery, read_brightness)
from light_ethereal_unlock import PinSetupCard, UnlockCard
from light_hostcmd import WindowTracker, command_exists, run_command
from light_settings import SessionSettings
from light_theme import build_css

NAV_HEIGHT = 52
FADE_MS = 160
SNAP_MS = 180


class EtherealShell(Gtk.Application):
    def __init__(self) -> None:
        super().__init__(application_id="org.lightos.EtherealShell", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.settings = SessionSettings()
        self.layout = HomeLayoutStore()
        self.client = EtherealClient(dispatch=lambda fn: GLib.idle_add(fn))
        self.adapter = WaydroidAdapter(dispatch=lambda fn: GLib.idle_add(fn))
        self.sessions = AndroidSessionManager(self.adapter)
        self.tracker = WindowTracker(self._windows_changed)
        self.css_provider = None
        self.apps: list = []
        self.icon_cache: dict = {}
        self.built = False
        self.locked = True
        self.session_active = None
        self.pages, self.page_index, self.page_size = [], 0, (0, 0)
        self._snap_source = self._scroll_source = None
        self._snapping = False
        self.status = {"wifi": None, "bluetooth": None, "volume": None, "airplane": None,
                       "saver": None, "wwan": None, "modem": False, "brightness": None, "battery": None}
        self.nav_signature = None

    # ------------------------------------------------------------------ startup
    def do_activate(self) -> None:
        if self.built:
            return
        self.built = True
        self.css_provider = Gtk.CssProvider()
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(display, self.css_provider,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._apply_theme()
        self.settings.subscribe(lambda key, _v: self._apply_theme() if key in ("darkMode", "accentColor") else None)
        self.adapter.subscribe(self._on_adapter_event)
        self._build_home()
        self._build_nav()
        self._build_drawer()
        self._build_quick_settings()
        self._build_recents()
        self._build_lock()
        self.tracker.start()
        self._lock()                                   # locked until a grant or the PIN proves otherwise
        self.client.call_async(self._on_initial_grant, "consume_grant", timeout=5)
        self._watch_logind()
        self.adapter.refresh()
        GLib.timeout_add_seconds(5, self._refresh_status)
        GLib.timeout_add_seconds(20, self._poll_runtime)
        GLib.timeout_add_seconds(1, self._tick_clock)
        GLib.timeout_add(500, self._check_home_size)
        self._refresh_status()
        self._tick_clock()

    def do_shutdown(self) -> None:
        for source in (self._snap_source, self._scroll_source):
            if source is not None:
                GLib.source_remove(source)
        self.tracker.stop()
        # Deliberately NOT stopping the Android runtime: it belongs to the container service.
        super().do_shutdown()

    def _apply_theme(self) -> None:
        if self.css_provider is not None:
            self.css_provider.load_from_data(build_css(self.settings.dark_mode, self.settings.accent_color).encode())

    def _layer(self, window, namespace, layer, anchors=(), exclusive=0, keyboard=None) -> None:
        window.set_decorated(False)
        LayerShell.init_for_window(window)
        LayerShell.set_namespace(window, namespace)
        LayerShell.set_layer(window, layer)
        for edge in anchors:
            LayerShell.set_anchor(window, edge, True)
        LayerShell.set_exclusive_zone(window, exclusive)
        LayerShell.set_keyboard_mode(window, keyboard or LayerShell.KeyboardMode.ON_DEMAND)

    # ------------------------------------------------------------- runtime / apps
    def _on_adapter_event(self, event: str, **fields) -> None:
        if event == "applications_changed":
            self._reload_apps()
        elif event == "runtime_state_changed":
            self._update_banner()
            if fields.get("state") == "running":
                self._reload_apps()
        elif event == "operation_failed":
            self._banner(f"{fields.get('operation', 'Operation')} failed: {fields.get('reason', '')}")

    def _poll_runtime(self) -> bool:
        self.adapter.refresh()
        return True

    def _reload_apps(self) -> None:
        self.apps = normalise_apps(self.adapter.applications())
        self._rebuild_home()
        self._rebuild_drawer()
        self._rebuild_nav()

    def _update_banner(self) -> None:
        state = self.adapter.runtime_state()
        if state == "running":
            self.banner.set_visible(False)
            return
        if state == "unavailable":
            text = "The Android runtime (Waydroid) is not installed on this system."
        elif state == "stopped":
            text = "Android is not running."
        else:
            text = "Checking the Android runtime…"
        self.banner_label.set_text(text)
        self.start_button.set_visible(state == "stopped")
        self.banner.set_visible(True)

    def _banner(self, text: str) -> None:
        self.banner_label.set_text(text)
        self.start_button.set_visible(False)
        self.banner.set_visible(True)

    def _launch(self, package: str, name: str) -> None:
        if self.adapter.runtime_state() != "running":
            self._update_banner()
            return
        if not self.sessions.launch(package, name):
            self._banner(self.sessions.records[package].detail if package in self.sessions.records
                         else "The application could not be started.")
        self._close_overlays()

    def _icon(self, package: str, size: int) -> Gtk.Image:
        key = package
        if key not in self.icon_cache:
            icon = None
            info = Gio.DesktopAppInfo.new(f"waydroid.{package}.desktop")
            if info is not None:
                icon = info.get_icon()
            self.icon_cache[key] = icon
        icon = self.icon_cache[key]
        image = Gtk.Image.new_from_gicon(icon) if icon else Gtk.Image.new_from_icon_name("application-x-executable")
        image.set_pixel_size(size)
        return image

    def _app_tile(self, app: dict, size: int = 56, menu: bool = True) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("ethereal-home-tile")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self._icon(app["package"], size))
        label = Gtk.Label(label=app["name"])
        label.set_max_width_chars(11)
        label.set_ellipsize(3)       # Pango.EllipsizeMode.END
        box.append(label)
        button.set_child(box)
        button.connect("clicked", lambda *_: self._launch(app["package"], app["name"]))
        if menu:
            def show_menu(*_args) -> None:
                # Created on demand and detached when closed, so no popover outlives its tile.
                popover = Gtk.Popover()
                popover.set_parent(button)
                popover.set_has_arrow(False)
                popover.connect("closed", lambda p: GLib.idle_add(lambda: (p.unparent(), False)[1]))
                items = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                docked = app["package"] in self.layout.dock
                for caption, callback in (
                    ("Remove from dock" if docked else "Add to dock", lambda: self._toggle_dock(app["package"])),
                    ("Move earlier", lambda: self._move(app["package"], -1)),
                    ("Move later", lambda: self._move(app["package"], 1)),
                ):
                    item = Gtk.Button(label=caption)
                    item.add_css_class("panel-button")
                    item.connect("clicked", lambda _b, cb=callback, p=popover: (p.popdown(), GLib.idle_add(cb)))
                    items.append(item)
                popover.set_child(items)
                popover.popup()
            for gesture in (Gtk.GestureClick(), Gtk.GestureLongPress()):
                if isinstance(gesture, Gtk.GestureClick):
                    gesture.set_button(3)
                gesture.connect("pressed", show_menu)
                button.add_controller(gesture)
        return button

    def _toggle_dock(self, package: str) -> bool:
        if not self.layout.toggle_dock(package):
            self._banner("The dock is full. Remove an app first.")
        self._rebuild_nav()
        self._rebuild_home()
        return GLib.SOURCE_REMOVE

    def _move(self, package: str, step: int) -> bool:
        ordered = [a["package"] for a in order_apps(self.apps, self.layout.order)]
        if package in ordered:
            index = ordered.index(package)
            self.layout.order = move_app(ordered, package, max(0, index + step))
            self.layout.save()
            self._rebuild_home()
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------------------ home
    def _build_home(self) -> None:
        self.home = Gtk.ApplicationWindow(application=self)
        self.home.set_title("Ethereal Home")
        self._layer(self.home, "light-ethereal-home", LayerShell.Layer.BOTTOM,
                    (LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT, LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM))
        overlay = Gtk.Overlay()
        wallpaper = Gtk.Box()
        wallpaper.add_css_class("ethereal-wallpaper")
        wallpaper.set_hexpand(True)
        wallpaper.set_vexpand(True)
        overlay.set_child(wallpaper)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        column.set_margin_bottom(26)
        spacer = Gtk.Box()
        spacer.set_vexpand(True)
        column.append(spacer)
        self.pager = Gtk.ScrolledWindow()
        self.pager.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self.pager.set_propagate_natural_height(True)
        self.pager.set_hexpand(True)
        self.pages_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.pager.set_child(self.pages_box)
        self.pager.get_hadjustment().connect("value-changed", self._on_hscroll)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", self._on_wheel)
        self.pager.add_controller(wheel)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_home_key)
        self.home.add_controller(keys)
        column.append(self.pager)
        self.dots = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.dots.set_halign(Gtk.Align.CENTER)
        column.append(self.dots)
        overlay.add_overlay(column)
        self.banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.banner.add_css_class("ethereal-banner")
        self.banner.set_halign(Gtk.Align.CENTER)
        self.banner.set_valign(Gtk.Align.START)
        self.banner.set_margin_top(24)
        self.banner_label = Gtk.Label(label="")
        self.banner.append(self.banner_label)
        self.start_button = Gtk.Button(label="Start Android")
        self.start_button.add_css_class("launcher-shortcut")
        self.start_button.connect("clicked", lambda *_: (self._banner("Starting Android…"), self.adapter.start_runtime()))
        self.banner.append(self.start_button)
        overlay.add_overlay(self.banner)
        self.home.set_child(overlay)
        self.home.present()
        self._update_banner()

    def _check_home_size(self) -> bool:
        size = (self.pager.get_width(), self.home.get_height())
        if size != self.page_size and size[0] > 0:
            self.page_size = size
            self._rebuild_home()
        return True

    def _rebuild_home(self) -> None:
        width, height = self.page_size
        if width <= 0:
            return
        columns, rows = grid_for_size(width, height)
        apps = order_apps(self.apps, self.layout.order)
        self.pages = paginate(apps, columns * rows)
        child = self.pages_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.pages_box.remove(child)
            child = following
        for page_apps in self.pages:
            grid = Gtk.Grid(row_spacing=10, column_spacing=6)
            grid.set_size_request(width, -1)
            grid.set_halign(Gtk.Align.CENTER)
            grid.set_column_homogeneous(True)
            for index, app in enumerate(page_apps):
                grid.attach(self._app_tile(app), index % columns, index // columns, 1, 1)
            self.pages_box.append(grid)
        self.page_index = max(0, min(self.page_index, len(self.pages) - 1))
        self._refresh_dots()
        GLib.idle_add(self._jump_to_page, self.page_index)

    def _refresh_dots(self) -> None:
        child = self.dots.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.dots.remove(child)
            child = following
        for index in range(len(self.pages)):
            dot = Gtk.Button(label="●")
            dot.add_css_class("flat")
            dot.add_css_class("ethereal-page-dot")
            if index == self.page_index:
                dot.add_css_class("current")
            dot.set_tooltip_text(f"Page {index + 1}")
            dot.connect("clicked", lambda _b, i=index: self._animate_to_page(i))
            self.dots.append(dot)
        self.dots.set_visible(len(self.pages) > 1)

    # swipe / wheel / keys: kinetic touch scrolling is native; we snap to pages afterwards
    def _on_hscroll(self, adjustment) -> None:
        if self._snapping or not self.pages:
            return
        if self._scroll_source is not None:
            GLib.source_remove(self._scroll_source)
        self._scroll_source = GLib.timeout_add(120, self._settle)

    def _settle(self) -> bool:
        self._scroll_source = None
        target = nearest_page(self.pager.get_hadjustment().get_value(), self.page_size[0], len(self.pages))
        self._animate_to_page(target)
        return GLib.SOURCE_REMOVE

    def _jump_to_page(self, index: int) -> bool:
        self._snapping = True
        self.pager.get_hadjustment().set_value(index * self.page_size[0])
        self._snapping = False
        return GLib.SOURCE_REMOVE

    def _animate_to_page(self, index: int) -> None:
        index = max(0, min(index, len(self.pages) - 1))
        self.page_index = index
        self._refresh_dots()
        adjustment = self.pager.get_hadjustment()
        start, end, steps = adjustment.get_value(), index * self.page_size[0], 12
        if self._snap_source is not None:
            GLib.source_remove(self._snap_source)
        counter = {"n": 0}

        def step() -> bool:
            counter["n"] += 1
            t = counter["n"] / steps
            eased = 1 - (1 - t) ** 3
            self._snapping = True
            adjustment.set_value(start + (end - start) * eased)
            self._snapping = False
            if counter["n"] >= steps:
                self._snap_source = None
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE
        self._snap_source = GLib.timeout_add(SNAP_MS // steps, step)

    def _on_wheel(self, _controller, _dx, dy) -> bool:
        if dy:
            self._animate_to_page(page_after_scroll(self.page_index, 1 if dy > 0 else -1, len(self.pages)))
        return True

    def _on_home_key(self, _controller, keyval, _code, _state) -> bool:
        if keyval == Gdk.KEY_Right:
            self._animate_to_page(page_after_scroll(self.page_index, 1, len(self.pages))); return True
        if keyval == Gdk.KEY_Left:
            self._animate_to_page(page_after_scroll(self.page_index, -1, len(self.pages))); return True
        return False

    # ------------------------------------------------------------------- nav bar
    def _build_nav(self) -> None:
        self.nav = Gtk.ApplicationWindow(application=self)
        self.nav.set_title("Ethereal Navigation")
        self.nav.add_css_class("ethereal-nav")
        self._layer(self.nav, "light-ethereal-nav", LayerShell.Layer.TOP,
                    (LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT, LayerShell.Edge.BOTTOM), NAV_HEIGHT)
        bar = Gtk.CenterBox()
        bar.add_css_class("ethereal-nav-bar")
        left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        for icon, tip, handler in (("view-list-symbolic", "Recents", self._toggle_recents),
                                   ("go-home-symbolic", "Home", self._go_home),
                                   ("go-previous-symbolic", "Back (sends Escape to the focused app)", self._go_back)):
            button = Gtk.Button()
            button.set_child(Gtk.Image.new_from_icon_name(icon))
            button.add_css_class("ethereal-nav-button")
            button.set_tooltip_text(tip)
            button.connect("clicked", lambda *_a, h=handler: h())
            left.append(button)
        bar.set_start_widget(left)
        self.nav_center = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bar.set_center_widget(self.nav_center)
        right = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        linux = Gtk.Button()
        linux.set_child(Gtk.Image.new_from_icon_name("computer-symbolic"))
        linux.add_css_class("ethereal-nav-button")
        linux.set_tooltip_text("Switch to Linux — Android keeps running")
        linux.connect("clicked", lambda *_: self._switch_to_linux())
        right.append(linux)
        tray = Gtk.Button()
        tray.add_css_class("ethereal-nav-button")
        tray_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.tray_wifi = Gtk.Image.new_from_icon_name("network-wireless-symbolic")
        self.tray_volume = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        self.tray_battery = Gtk.Label(label="")
        self.tray_battery.add_css_class("ethereal-tray-label")
        self.tray_clock = Gtk.Label(label="")
        self.tray_clock.add_css_class("ethereal-tray-label")
        for widget in (self.tray_wifi, self.tray_volume, self.tray_battery, self.tray_clock):
            tray_box.append(widget)
        tray.set_child(tray_box)
        tray.connect("clicked", lambda *_: self._toggle_quick_settings())
        right.append(tray)
        bar.set_end_widget(right)
        self.nav.set_child(bar)
        self.nav.present()

    def _rebuild_nav(self) -> None:
        windows = self._android_windows()
        signature = (tuple(self.layout.dock), tuple((w["id"], w["active"], w["package"]) for w in windows),
                     tuple(a["package"] for a in self.apps))
        if signature == self.nav_signature:
            return
        self.nav_signature = signature
        child = self.nav_center.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.nav_center.remove(child)
            child = following
        search = Gtk.Button()
        search.set_child(Gtk.Image.new_from_icon_name("system-search-symbolic"))
        search.add_css_class("ethereal-nav-button")
        search.set_tooltip_text("Search apps")
        search.connect("clicked", lambda *_: self._open_drawer(focus_search=True))
        drawer = Gtk.Button()
        drawer.set_child(Gtk.Image.new_from_icon_name("view-app-grid-symbolic"))
        drawer.add_css_class("ethereal-nav-button")
        drawer.set_tooltip_text("All apps")
        drawer.connect("clicked", lambda *_: self._toggle_drawer())
        self.nav_center.append(search)
        self.nav_center.append(drawer)
        by_package = {a["package"]: a for a in self.apps}
        running = {}
        for window in windows:
            running.setdefault(window["package"], []).append(window)
        shown = set()
        for package in self.layout.dock:
            app = by_package.get(package)
            if app is None:
                continue
            shown.add(package)
            self.nav_center.append(self._nav_app_button(app, running.get(package, [])))
        for package, wins in running.items():
            if package not in shown:
                app = by_package.get(package, {"package": package, "name": package})
                self.nav_center.append(self._nav_app_button(app, wins))

    def _nav_app_button(self, app: dict, windows: list) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("ethereal-nav-button")
        button.set_child(self._icon(app["package"], 24))
        button.set_tooltip_text(app["name"] + (" · running" if windows else ""))
        if any(w["active"] for w in windows):
            button.add_css_class("window-active")
        if windows:
            button.add_css_class("task-running")
            button.connect("clicked", lambda *_: self._toggle_window(windows[0]))
        else:
            button.connect("clicked", lambda *_: self._launch(app["package"], app["name"]))
        return button

    # window helpers --------------------------------------------------------------
    def _android_windows(self) -> list:
        found = []
        for identity, item in self.tracker.windows.items():
            package = self.adapter.package_for_window(item.get("app_id") or "")
            if package:
                found.append({"id": identity, "package": package, "title": item.get("title") or package,
                              "active": bool(item.get("active")), "minimized": bool(item.get("minimized"))})
        return sorted(found, key=lambda w: (w["package"], w["id"]))

    def _windows_changed(self) -> None:
        self.sessions.update_windows(
            [{"id": i, "app_id": w.get("app_id"), "active": w.get("active")} for i, w in self.tracker.windows.items()])
        self._rebuild_nav()
        if self.recents_window.get_visible():
            self._rebuild_recents()

    def _toggle_window(self, window: dict) -> None:
        if window["minimized"]:
            action = "restore"
        elif window["active"]:
            action = "minimize"
        else:
            action = "focus"
        self.tracker.send(action, window["id"])
        self._close_overlays()

    def _go_home(self) -> None:
        for window in self._android_windows():
            if not window["minimized"]:
                self.tracker.send("minimize", window["id"])
        self._close_overlays()
        self._animate_to_page(0)

    def _go_back(self) -> None:
        if command_exists("wtype"):
            run_command(["wtype", "-k", "Escape"], lambda ok, out: None if ok else self._banner(f"Back failed: {out}"))
        else:
            self._banner("Back needs the wtype tool, which is not installed.")

    def _tick_clock(self) -> bool:
        clock, date = format_clock(datetime.now().astimezone())
        self.tray_clock.set_text(f"{clock}  {date}")
        return True

    # ----------------------------------------------------------------- app drawer
    def _build_drawer(self) -> None:
        self.drawer = Gtk.ApplicationWindow(application=self)
        self.drawer.set_title("Ethereal Apps")
        self._layer(self.drawer, "light-ethereal-drawer", LayerShell.Layer.TOP,
                    (LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT, LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM))
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card.add_css_class("ethereal-drawer")
        card.set_size_request(720, -1)
        card.set_halign(Gtk.Align.CENTER)
        card.set_valign(Gtk.Align.CENTER)
        self.drawer_search = Gtk.SearchEntry()
        self.drawer_search.set_placeholder_text("Search Android apps")
        self.drawer_search.connect("search-changed", lambda *_: self._rebuild_drawer())
        self.drawer_search.connect("activate", self._drawer_first)
        card.append(self.drawer_search)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(380)
        scroll.set_max_content_height(520)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.drawer_flow = Gtk.FlowBox()
        self.drawer_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self.drawer_flow.set_max_children_per_line(8)
        self.drawer_flow.set_min_children_per_line(3)
        self.drawer_flow.set_homogeneous(True)
        scroll.set_child(self.drawer_flow)
        card.append(scroll)
        self.drawer_revealer = Gtk.Revealer()
        self.drawer_revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        self.drawer_revealer.set_transition_duration(FADE_MS)
        self.drawer_revealer.set_halign(Gtk.Align.CENTER)
        self.drawer_revealer.set_valign(Gtk.Align.CENTER)
        self.drawer_revealer.set_child(card)
        centre = Gtk.CenterBox()
        centre.set_orientation(Gtk.Orientation.VERTICAL)
        centre.set_center_widget(self.drawer_revealer)
        click = Gtk.GestureClick()
        click.connect("pressed", lambda _g, _n, x, y: self._backdrop(centre, card, x, y, self._close_drawer))
        centre.add_controller(click)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _c, k, *_: (self._close_drawer(), True)[1] if k == Gdk.KEY_Escape else False)
        self.drawer.add_controller(keys)
        self.drawer.set_child(centre)
        self.drawer.set_visible(False)

    @staticmethod
    def _backdrop(root, card, x, y, close) -> None:
        picked = root.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked is None or not (picked is card or picked.is_ancestor(card)):
            close()

    def _rebuild_drawer(self) -> None:
        child = self.drawer_flow.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.drawer_flow.remove(child)
            child = following
        apps = filter_apps(sorted(self.apps, key=lambda a: a["name"].casefold()), self.drawer_search.get_text())
        for app in apps:
            self.drawer_flow.append(self._app_tile(app, 48))

    def _drawer_first(self, *_args) -> None:
        apps = filter_apps(sorted(self.apps, key=lambda a: a["name"].casefold()), self.drawer_search.get_text())
        if apps:
            self._launch(apps[0]["package"], apps[0]["name"])

    def _open_drawer(self, focus_search: bool = False) -> None:
        self._close_overlays()
        self.drawer_search.set_text("")
        self._rebuild_drawer()
        LayerShell.set_keyboard_mode(self.drawer, LayerShell.KeyboardMode.EXCLUSIVE)
        self.drawer.present()
        self.drawer_revealer.set_reveal_child(True)
        self.drawer_search.grab_focus()

    def _close_drawer(self) -> None:
        if not self.drawer.get_visible():
            return
        self.drawer_revealer.set_reveal_child(False)
        GLib.timeout_add(FADE_MS + 40, lambda: (self.drawer.set_visible(False) if not self.drawer_revealer.get_reveal_child() else None, False)[1])

    def _toggle_drawer(self) -> None:
        if self.drawer.get_visible() and self.drawer_revealer.get_reveal_child():
            self._close_drawer()
        else:
            self._open_drawer()

    # ------------------------------------------------------------------- recents
    def _build_recents(self) -> None:
        self.recents_window = Gtk.ApplicationWindow(application=self)
        self.recents_window.set_title("Ethereal Recents")
        self._layer(self.recents_window, "light-ethereal-recents", LayerShell.Layer.TOP,
                    (LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT, LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM))
        self.recents_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("ethereal-drawer")
        card.set_size_request(480, -1)
        card.set_halign(Gtk.Align.CENTER)
        card.set_valign(Gtk.Align.CENTER)
        title = Gtk.Label(label="Recent apps")
        title.add_css_class("title-label")
        card.append(title)
        card.append(self.recents_list)
        centre = Gtk.CenterBox()
        centre.set_orientation(Gtk.Orientation.VERTICAL)
        centre.set_center_widget(card)
        click = Gtk.GestureClick()
        click.connect("pressed", lambda _g, _n, x, y: self._backdrop(centre, card, x, y,
                                                                      lambda: self.recents_window.set_visible(False)))
        centre.add_controller(click)
        self.recents_window.set_child(centre)
        self.recents_window.set_visible(False)

    def _rebuild_recents(self) -> None:
        child = self.recents_list.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.recents_list.remove(child)
            child = following
        windows = self._android_windows()
        if not windows:
            self.recents_list.append(Gtk.Label(label="No Android apps are open."))
        names = {a["package"]: a["name"] for a in self.apps}
        for window in windows:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            open_button = Gtk.Button()
            open_button.add_css_class("launcher-app-button")
            open_button.set_hexpand(True)
            line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            line.append(self._icon(window["package"], 28))
            label = Gtk.Label(label=f"{names.get(window['package'], window['package'])} — {window['title']}")
            label.set_xalign(0)
            label.set_hexpand(True)
            label.set_ellipsize(3)
            line.append(label)
            open_button.set_child(line)
            open_button.connect("clicked", lambda _b, w=window: self._toggle_window({**w, "active": False}))
            row.append(open_button)
            close = Gtk.Button(label="×")
            close.add_css_class("panel-button")
            close.set_tooltip_text("Close app window")
            close.connect("clicked", lambda _b, w=window: self.tracker.send("close", w["id"]))
            row.append(close)
            self.recents_list.append(row)

    def _toggle_recents(self) -> None:
        if self.recents_window.get_visible():
            self.recents_window.set_visible(False)
            return
        self._close_overlays()
        self._rebuild_recents()
        self.recents_window.present()

    def _close_overlays(self) -> None:
        self._close_drawer()
        self.recents_window.set_visible(False)
        if self.quick.get_visible():
            self._close_quick_settings()

    # ------------------------------------------------------------- quick settings
    def _build_quick_settings(self) -> None:
        self.quick = Gtk.ApplicationWindow(application=self)
        self.quick.set_title("Ethereal Quick Settings")
        self._layer(self.quick, "light-ethereal-quick", LayerShell.Layer.TOP,
                    (LayerShell.Edge.RIGHT, LayerShell.Edge.BOTTOM))
        LayerShell.set_margin(self.quick, LayerShell.Edge.RIGHT, 10)
        LayerShell.set_margin(self.quick, LayerShell.Edge.BOTTOM, NAV_HEIGHT + 8)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        panel.add_css_class("ethereal-drawer")
        panel.set_size_request(360, -1)
        wide = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        wide.set_homogeneous(True)
        self.qs_wifi = self._qs_tile("Wi-Fi", "network-wireless-symbolic", self._toggle_wifi, wide=True)
        self.qs_bluetooth = self._qs_tile("Bluetooth", "bluetooth-symbolic", self._toggle_bluetooth, wide=True)
        wide.append(self.qs_wifi)
        wide.append(self.qs_bluetooth)
        panel.append(wide)
        section = Gtk.Grid(row_spacing=8, column_spacing=8)
        section.add_css_class("ethereal-qs-section")
        section.set_column_homogeneous(True)
        self.qs_sound = self._qs_tile("Sound", "audio-volume-high-symbolic", self._toggle_mute)
        self.qs_data = self._qs_tile("Mobile data", "network-cellular-symbolic", self._toggle_wwan)
        self.qs_dark = self._qs_tile("Dark mode", "weather-clear-night-symbolic", self._toggle_dark)
        self.qs_airplane = self._qs_tile("Airplane", "airplane-mode-symbolic", self._toggle_airplane)
        self.qs_saver = self._qs_tile("Battery saver", "battery-level-20-symbolic", self._toggle_saver)
        self.qs_lock = self._qs_tile("Lock", "system-lock-screen-symbolic", self._lock)
        for index, tile in enumerate((self.qs_sound, self.qs_data, self.qs_dark, self.qs_airplane, self.qs_saver, self.qs_lock)):
            section.attach(tile, index % 3, index // 3, 1, 1)
        panel.append(section)
        self.brightness = self._slider("display-brightness-symbolic", self._on_brightness)
        self.volume = self._slider("audio-volume-high-symbolic", self._on_volume)
        panel.append(self.brightness[0])
        panel.append(self.volume[0])
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        for caption, handler in (("Switch to Linux", self._switch_to_linux), ("Change PIN", self._change_pin),
                                 ("Stop Android", self._stop_android)):
            button = Gtk.Button(label=caption)
            button.add_css_class("launcher-shortcut")
            button.set_hexpand(True)
            button.connect("clicked", lambda *_a, h=handler: h())
            footer.append(button)
        panel.append(footer)
        self.quick_revealer = Gtk.Revealer()
        self.quick_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.quick_revealer.set_transition_duration(FADE_MS + 60)
        self.quick_revealer.set_child(panel)
        self.quick.set_child(self.quick_revealer)
        self._quick_was_active = False
        self.quick.connect("notify::is-active", self._quick_active_changed)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", lambda _c, k, *_: (self._close_quick_settings(), True)[1] if k == Gdk.KEY_Escape else False)
        self.quick.add_controller(keys)
        self.quick.set_visible(False)
        self._quick_closed_at = 0

    def _qs_tile(self, label, icon, handler, wide=False) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("ethereal-qs-tile")
        if wide:
            button.add_css_class("ethereal-qs-wide")
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL if wide else Gtk.Orientation.VERTICAL, spacing=8)
        box.append(Gtk.Image.new_from_icon_name(icon))
        caption = Gtk.Label(label=label)
        box.append(caption)
        button.set_child(box)
        button.connect("clicked", lambda *_: handler())
        return button

    def _slider(self, icon, handler):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.add_css_class("ethereal-qs-section")
        row.append(Gtk.Image.new_from_icon_name(icon))
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 100, 1)
        scale.set_hexpand(True)
        scale.set_draw_value(False)
        handler_id = scale.connect("value-changed", lambda s: handler(int(s.get_value())))
        row.append(scale)
        return row, scale, handler_id

    def _set_tile(self, tile: Gtk.Button, state, detail: str = "") -> None:
        tile.set_sensitive(state is not None)
        if state:
            tile.add_css_class("on")
        else:
            tile.remove_css_class("on")
        tile.set_tooltip_text(detail or ("Unavailable" if state is None else ""))

    def _toggle_quick_settings(self) -> None:
        if self.quick.get_visible() and self.quick_revealer.get_reveal_child():
            self._close_quick_settings()
        elif GLib.get_monotonic_time() - self._quick_closed_at > 250_000:
            self._close_overlays()
            self._refresh_status()
            self._quick_was_active = False
            self.quick.present()
            self.quick_revealer.set_reveal_child(True)

    def _close_quick_settings(self) -> None:
        if not self.quick.get_visible():
            return
        self._quick_closed_at = GLib.get_monotonic_time()
        self.quick_revealer.set_reveal_child(False)
        GLib.timeout_add(FADE_MS + 100, lambda: (self.quick.set_visible(False) if not self.quick_revealer.get_reveal_child() else None, False)[1])

    def _quick_active_changed(self, *_args) -> None:
        if self.quick.is_active():
            self._quick_was_active = True
        elif self._quick_was_active and self.quick_revealer.get_reveal_child():
            self._close_quick_settings()       # click outside closes

    # real controls: every handler talks to the actual service ----------------------
    def _toggle_wifi(self) -> None:
        if self.status["wifi"] is None:
            return
        run_command(["nmcli", "radio", "wifi", "off" if self.status["wifi"] else "on"], lambda *_: self._refresh_status())

    def _toggle_bluetooth(self) -> None:
        if self.status["bluetooth"] is None:
            return
        run_command(["bluetoothctl", "power", "off" if self.status["bluetooth"] else "on"], lambda *_: self._refresh_status())

    def _toggle_mute(self) -> None:
        run_command(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"], lambda *_: self._refresh_status())

    def _toggle_wwan(self) -> None:
        if self.status["wwan"] is not None:
            run_command(["nmcli", "radio", "wwan", "off" if self.status["wwan"] else "on"], lambda *_: self._refresh_status())

    def _toggle_dark(self) -> None:
        self.settings.set_dark_mode(not self.settings.dark_mode)
        self._refresh_status()

    def _toggle_airplane(self) -> None:
        target = "on" if self.status["airplane"] else "off"       # leaving airplane mode turns radios on
        run_command(["nmcli", "radio", "all", target], lambda *_: None)
        if command_exists("bluetoothctl"):
            run_command(["bluetoothctl", "power", target], lambda *_: self._refresh_status())

    def _toggle_saver(self) -> None:
        if self.status["saver"] is not None:
            run_command(["powerprofilesctl", "set", "balanced" if self.status["saver"] else "power-saver"],
                        lambda *_: self._refresh_status())

    def _on_brightness(self, percent: int) -> None:
        run_command(["brightnessctl", "set", f"{percent}%"], lambda ok, out: None if ok else self._banner(f"Brightness: {out}"))

    def _on_volume(self, percent: int) -> None:
        run_command(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{percent}%"], lambda *_: None)

    def _refresh_status(self) -> bool:
        s = self.status
        s["battery"] = read_battery()
        s["brightness"] = read_brightness() if command_exists("brightnessctl") else None
        if self.brightness is not None:
            slider = self.brightness[1]
            slider.set_sensitive(s["brightness"] is not None)
            if s["brightness"] is not None:
                slider.handler_block(self.brightness[2])
                slider.set_value(s["brightness"])
                slider.unhandler_block(self.brightness[2])
        if s["battery"]:
            self.tray_battery.set_text(f"{'⚡' if s['battery'][1] else ''}{s['battery'][0]}%")
        else:
            self.tray_battery.set_text("")
        self._set_tile(self.qs_dark, self.settings.dark_mode)

        def wifi(ok, out):
            s["wifi"] = (out.strip() == "enabled") if ok else None
            self._set_tile(self.qs_wifi, s["wifi"], "Wi-Fi" if ok else "NetworkManager unavailable")
            self.tray_wifi.set_from_icon_name("network-wireless-symbolic" if s["wifi"] else "network-wireless-disabled-symbolic")
            self._update_airplane()
        if command_exists("nmcli"):
            run_command(["nmcli", "radio", "wifi"], wifi)
            run_command(["nmcli", "radio", "wwan"], self._wwan_result)
        else:
            wifi(False, "")
        def bluetooth(ok, out):
            s["bluetooth"] = ("Powered: yes" in out) if ok else None
            self._set_tile(self.qs_bluetooth, s["bluetooth"], "Bluetooth" if ok else "BlueZ unavailable")
            self._update_airplane()
        if command_exists("bluetoothctl"):
            run_command(["bluetoothctl", "show"], bluetooth)
        else:
            bluetooth(False, "")
        def volume(ok, out):
            parsed = parse_wpctl_volume(out) if ok else None
            s["volume"] = parsed
            self._set_tile(self.qs_sound, None if parsed is None else (not parsed[1]), "Mute / unmute")
            self.tray_volume.set_from_icon_name("audio-volume-muted-symbolic" if parsed is None or parsed[1] else "audio-volume-high-symbolic")
            if parsed is not None:
                self.volume[1].handler_block(self.volume[2])
                self.volume[1].set_value(max(1, min(100, parsed[0])))
                self.volume[1].handler_unblock(self.volume[2])
            self.volume[1].set_sensitive(parsed is not None)
        if command_exists("wpctl"):
            run_command(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], volume)
        else:
            volume(False, "")
        def saver(ok, out):
            s["saver"] = (out.strip() == "power-saver") if ok else None
            self._set_tile(self.qs_saver, s["saver"], "Power profile" if ok else "power-profiles-daemon unavailable")
        if command_exists("powerprofilesctl"):
            run_command(["powerprofilesctl", "get"], saver)
        else:
            saver(False, "")
        return True

    def _wwan_result(self, ok, out) -> None:
        # Mobile data is only offered when a modem exists; never faked on desktop PCs.
        if not ok or not command_exists("mmcli"):
            self.status["wwan"] = None
            self._set_tile(self.qs_data, None, "No mobile modem")
            return
        def modem(found, listing):
            has_modem = found and "/Modem/" in listing
            self.status["wwan"] = (out.strip() == "enabled") if has_modem else None
            self._set_tile(self.qs_data, self.status["wwan"], "Mobile data" if has_modem else "No mobile modem")
        run_command(["mmcli", "-L"], modem)

    def _update_airplane(self) -> None:
        wifi, bt = self.status["wifi"], self.status["bluetooth"]
        known = [v for v in (wifi, bt) if v is not None]
        self.status["airplane"] = (not any(known)) if known else None
        self._set_tile(self.qs_airplane, self.status["airplane"], "Airplane mode")

    # --------------------------------------------------------------- lock screen
    def _build_lock(self) -> None:
        self.lock_window = Gtk.ApplicationWindow(application=self)
        self.lock_window.set_title("Ethereal Lock")
        self._layer(self.lock_window, "light-ethereal-lock", LayerShell.Layer.OVERLAY,
                    (LayerShell.Edge.LEFT, LayerShell.Edge.RIGHT, LayerShell.Edge.TOP, LayerShell.Edge.BOTTOM),
                    exclusive=-1, keyboard=LayerShell.KeyboardMode.EXCLUSIVE)
        self.lock_window.add_css_class("ethereal-lock-backdrop")
        self.lock_holder = Gtk.Box()
        self.lock_holder.set_halign(Gtk.Align.CENTER)
        self.lock_holder.set_valign(Gtk.Align.CENTER)
        self.lock_window.set_child(self.lock_holder)
        self.lock_card = None
        self.lock_window.set_visible(False)

    def _show_card(self, card) -> None:
        old = self.lock_holder.get_first_child()
        if old is not None:
            if hasattr(old, "stop"):
                old.stop()
            self.lock_holder.remove(old)
        self.lock_holder.append(card)
        self.lock_window.present()

    def _lock(self) -> None:
        self.locked = True
        self._close_overlays()
        card = UnlockCard("Ethereal User", "Enter your PIN to continue.", self._on_lock_submit,
                          secondary=("Switch to Linux", self._switch_to_linux))
        self.lock_card = card
        self._show_card(card)

    def _unlock(self) -> None:
        self.locked = False
        old = self.lock_holder.get_first_child()
        if old is not None and hasattr(old, "stop"):
            old.stop()
        self.lock_window.set_visible(False)
        self.adapter.refresh()
        if self.adapter.runtime_state() == "stopped":
            self.adapter.start_runtime()

    def _on_lock_submit(self, kind: str, secret: str) -> None:
        self.client.call_async(self._on_lock_reply, "verify", timeout=20, kind=kind, secret=secret)

    def _on_lock_reply(self, reply: dict) -> None:
        if reply.get("ok"):
            self._unlock()
        elif reply.get("error") in ("locked", "denied") and reply.get("retry_after"):
            self.lock_card.start_lockout(reply["retry_after"])
        else:
            self.lock_card.show_error(reply.get("message") or "Could not verify your PIN.")

    def _on_initial_grant(self, reply: dict) -> None:
        if reply.get("ok") and reply.get("granted"):
            self._unlock()

    # logind: lock whenever this session leaves the foreground ------------------------
    def _watch_logind(self) -> None:
        try:
            proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None, "org.freedesktop.login1",
                "/org/freedesktop/login1/session/auto", "org.freedesktop.login1.Session", None)
        except GLib.Error:
            return                                # no logind: startup lock and manual lock still apply
        self._logind = proxy
        active = proxy.get_cached_property("Active")
        self.session_active = bool(active.get_boolean()) if active is not None else None
        proxy.connect("g-properties-changed", self._on_logind_props)

    def _on_logind_props(self, _proxy, changed, _invalidated) -> None:
        value = changed.lookup_value("Active", None)
        if value is None:
            return
        active = bool(value.get_boolean())
        if active == self.session_active:
            return
        self.session_active = active
        if not active:
            self._lock()                                           # leaving always locks
        elif self.locked:
            self.client.call_async(self._on_initial_grant, "consume_grant", timeout=5)   # PIN already entered in Linux?

    # ------------------------------------------------------- switching and account
    def _switch_to_linux(self) -> None:
        # Pure seat switch: Android and every Ethereal process keep running.
        self.client.call_async(lambda r: None if r.get("ok") else self._banner(r.get("message", "Could not switch to Linux.")),
                               "leave", timeout=20)

    def _change_pin(self) -> None:
        def submit(proof, pin):
            self.client.call_async(done, "set_pin", timeout=20, pin=pin,
                                   current={"kind": "pin" if proof.isdigit() else "password", "secret": proof})
        def done(reply):
            if reply.get("ok"):
                self.lock_window.set_visible(False)
                self._banner("PIN changed.")
            else:
                card.show_error(reply.get("message", "Could not change the PIN."))
        card = PinSetupCard("change", submit, on_cancel=lambda: self.lock_window.set_visible(False))
        self._close_quick_settings()
        self._show_card(card)

    def _stop_android(self) -> None:
        def submit(kind, secret):
            self.client.call_async(done, "stop_session", timeout=30, kind=kind, secret=secret)
        def done(reply):
            if reply.get("ok"):
                return                           # the session is ending; nothing more to draw
            if reply.get("retry_after"):
                card.start_lockout(reply["retry_after"])
            else:
                card.show_error(reply.get("message", "Could not stop the Ethereal session."))
        card = UnlockCard("Stop Android environment",
                          "This closes every Android app and the Ethereal session. Enter your PIN to confirm.",
                          submit, secondary=("Cancel", lambda: self.lock_window.set_visible(False)))
        self._close_quick_settings()
        self._show_card(card)


def main() -> int:
    return EtherealShell().run(sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
