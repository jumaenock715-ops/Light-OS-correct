# SPDX-License-Identifier: Apache-2.0
"""Credential UI shared by Light Shell (entering Ethereal) and the Ethereal
shell (its lock screen): a touch-friendly PIN pad, a password alternative,
and the first-time PIN setup / change card."""
from __future__ import annotations

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

from light_ethereal_auth import PIN_MAX, PIN_MIN, valid_pin


def _title(text: str) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.add_css_class("title-label")
    label.add_css_class("unlock-title")
    return label


class UnlockCard(Gtk.Box):
    """PIN pad with a password alternative.

    ``on_submit(kind, secret)`` is called with kind 'pin' or 'password'. The caller
    reports back with ``show_error``, ``start_lockout`` or by closing the card."""

    def __init__(self, title: str, subtitle: str, on_submit, secondary=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.add_css_class("unlock-card")
        self.set_size_request(360, -1)
        self._on_submit = on_submit
        self._pin = ""
        self._busy = False
        self._lock_source = None
        self._lock_left = 0
        self._password_mode = False

        self.append(_title(title))
        sub = Gtk.Label(label=subtitle)
        sub.add_css_class("muted-label")
        sub.set_wrap(True)
        self.append(sub)
        self.dots = Gtk.Label(label="")
        self.dots.add_css_class("pin-dots")
        self.append(self.dots)
        self.password = Gtk.PasswordEntry()
        self.password.set_show_peek_icon(True)
        self.password.set_property("placeholder-text", "Ethereal account password")
        self.password.connect("activate", lambda *_: self._submit())
        self.password.set_visible(False)
        self.append(self.password)

        self.keypad = Gtk.Grid(row_spacing=8, column_spacing=8)
        self.keypad.set_halign(Gtk.Align.CENTER)
        keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "✓"]
        self._key_buttons = []
        for index, key in enumerate(keys):
            button = Gtk.Button(label=key)
            button.add_css_class("pin-key")
            button.set_size_request(78, 58)
            button.connect("clicked", self._on_key, key)
            self.keypad.attach(button, index % 3, index // 3, 1, 1)
            self._key_buttons.append(button)
        self.append(self.keypad)

        self.message = Gtk.Label(label="")
        self.message.add_css_class("status-label")
        self.message.set_wrap(True)
        self.append(self.message)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.mode_button = Gtk.Button(label="Use password")
        self.mode_button.add_css_class("launcher-shortcut")
        self.mode_button.set_hexpand(True)
        self.mode_button.connect("clicked", lambda *_: self._set_password_mode(not self._password_mode))
        row.append(self.mode_button)
        if secondary is not None:
            label, callback = secondary
            extra = Gtk.Button(label=label)
            extra.add_css_class("launcher-shortcut")
            extra.set_hexpand(True)
            extra.connect("clicked", lambda *_: callback())
            row.append(extra)
        self.append(row)

        keys_controller = Gtk.EventControllerKey()
        keys_controller.connect("key-pressed", self._on_physical_key)
        self.add_controller(keys_controller)
        self._refresh_dots()

    # -- input -----------------------------------------------------------------------
    def _on_key(self, _button, key: str) -> None:
        if self._busy or self._lock_left:
            return
        if key == "⌫":
            self._pin = self._pin[:-1]
        elif key == "✓":
            self._submit()
            return
        elif len(self._pin) < PIN_MAX:
            self._pin += key
        self.message.set_text("")
        self._refresh_dots()

    def _on_physical_key(self, _controller, keyval, _code, _state) -> bool:
        if self._password_mode or self._busy:
            return False
        char = Gdk.keyval_to_unicode(keyval)
        if keyval in (Gdk.KEY_BackSpace,):
            self._on_key(None, "⌫"); return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self._submit(); return True
        if 48 <= char <= 57:
            self._on_key(None, chr(char)); return True
        return False

    def _set_password_mode(self, enabled: bool) -> None:
        self._password_mode = enabled
        self.keypad.set_visible(not enabled)
        self.dots.set_visible(not enabled)
        self.password.set_visible(enabled)
        self.mode_button.set_label("Use PIN" if enabled else "Use password")
        self.message.set_text("")
        if enabled:
            self.password.grab_focus()

    def _submit(self) -> None:
        if self._busy or self._lock_left:
            return
        if self._password_mode:
            secret, kind = self.password.get_text(), "password"
            if not secret:
                return
        else:
            secret, kind = self._pin, "pin"
            if len(secret) < PIN_MIN:
                self.message.set_text(f"Enter at least {PIN_MIN} digits.")
                return
        self.set_busy(True)
        self._on_submit(kind, secret)

    def _refresh_dots(self) -> None:
        self.dots.set_text(" ".join("●" * len(self._pin)) if self._pin else "Enter PIN")

    # -- feedback from the caller ---------------------------------------------------
    def set_busy(self, busy: bool) -> None:
        self._busy = busy
        for widget in (*self._key_buttons, self.password, self.mode_button):
            widget.set_sensitive(not busy)
        if busy:
            self.message.set_text("Checking…")

    def reset_input(self) -> None:
        self._pin = ""
        self.password.set_text("")
        self._refresh_dots()

    def show_error(self, text: str) -> None:
        self.set_busy(False)
        self.reset_input()
        self.message.set_text(text)

    def start_lockout(self, seconds: int, text: str = "") -> None:
        self.set_busy(False)
        self.reset_input()
        self._lock_left = max(0, int(seconds))
        if self._lock_source is not None:
            GLib.source_remove(self._lock_source)
            self._lock_source = None
        if self._lock_left:
            self._tick()
            self._lock_source = GLib.timeout_add_seconds(1, self._tick)

    def _tick(self) -> bool:
        self.message.set_text(f"Too many attempts. Try again in {self._lock_left} s.")
        if self._lock_left <= 0:
            self.message.set_text("")
            self._lock_source = None
            return GLib.SOURCE_REMOVE
        self._lock_left -= 1
        return GLib.SOURCE_CONTINUE

    def stop(self) -> None:
        if self._lock_source is not None:
            GLib.source_remove(self._lock_source)
            self._lock_source = None


class PinSetupCard(Gtk.Box):
    """First-time setup (owner password + new PIN) or PIN change (current secret + new PIN).

    ``on_submit(proof, pin)``: ``proof`` is the owner password in setup mode and the
    current PIN/password in change mode; the caller builds the right request."""

    def __init__(self, mode: str, on_submit, on_cancel=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add_css_class("unlock-card")
        self.set_size_request(360, -1)
        self._on_submit = on_submit
        setup = mode == "setup"
        self.append(_title("Set up Ethereal User" if setup else "Change PIN"))
        blurb = Gtk.Label(label=("Choose a PIN for the Android environment. Confirm it is you with your "
                                 "Linux account password." if setup else
                                 "Enter your current PIN or password, then choose a new PIN."))
        blurb.add_css_class("muted-label")
        blurb.set_wrap(True)
        self.append(blurb)
        self.proof = Gtk.PasswordEntry()
        self.proof.set_show_peek_icon(True)
        self.proof.set_property("placeholder-text", "Your Linux account password" if setup
                                else "Current PIN or password")
        self.append(self.proof)
        self.new_pin = Gtk.PasswordEntry()
        self.new_pin.set_show_peek_icon(True)
        self.new_pin.set_property("placeholder-text", f"New PIN ({PIN_MIN}–{PIN_MAX} digits)")
        self.append(self.new_pin)
        self.confirm = Gtk.PasswordEntry()
        self.confirm.set_property("placeholder-text", "Repeat new PIN")
        self.confirm.connect("activate", lambda *_: self._submit())
        self.append(self.confirm)
        self.message = Gtk.Label(label="")
        self.message.add_css_class("status-label")
        self.message.set_wrap(True)
        self.append(self.message)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.save = Gtk.Button(label="Set PIN" if setup else "Change PIN")
        self.save.add_css_class("launcher-shortcut")
        self.save.set_hexpand(True)
        self.save.connect("clicked", lambda *_: self._submit())
        row.append(self.save)
        if on_cancel is not None:
            cancel = Gtk.Button(label="Cancel")
            cancel.add_css_class("launcher-shortcut")
            cancel.set_hexpand(True)
            cancel.connect("clicked", lambda *_: on_cancel())
            row.append(cancel)
        self.append(row)

    def _submit(self) -> None:
        pin, again, proof = self.new_pin.get_text(), self.confirm.get_text(), self.proof.get_text()
        if not proof:
            self.message.set_text("Enter your password first.")
        elif not valid_pin(pin):
            self.message.set_text(f"The PIN must be {PIN_MIN}–{PIN_MAX} digits.")
        elif pin != again:
            self.message.set_text("The two PINs do not match.")
        else:
            self.save.set_sensitive(False)
            self.message.set_text("Saving…")
            self._on_submit(proof, pin)

    def show_error(self, text: str) -> None:
        self.save.set_sensitive(True)
        self.message.set_text(text)
