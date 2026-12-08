# SPDX-License-Identifier: Apache-2.0
"""Experimental Android provider adapter and session tracking for Light OS.

This Waydroid adapter is a development boundary, not the complete Ethereal User
Android environment or a production device-independent Android runtime.

The shell never runs runtime commands itself. Everything goes through an
AndroidRuntimeAdapter, which is asynchronous: operations return immediately and
results arrive as events. Events are delivered through `dispatch`, so a GTK
shell can pass `lambda fn: GLib.idle_add(fn)` to stay on the main loop.

Adapter events (listener signature: listener(event, **fields)):
  runtime_state_changed(state)             state: running | stopped | unavailable | unknown
  applications_changed()
  operation_finished(operation, target)
  operation_failed(operation, target, reason)
  lifecycle(package, state)                started | foreground | background | stopped | crashed
Providers must not infer `lifecycle` from CLI lifetime; Waydroid has no such API.
"""
from __future__ import annotations

import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Optional

Listener = Callable[..., None]


class AndroidRuntimeAdapter(ABC):
    def __init__(self, dispatch: Optional[Callable[[Callable[[], None]], object]] = None):
        self._listeners: list[Listener] = []
        self._dispatch = dispatch or (lambda fn: fn())

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def _emit(self, event: str, **fields) -> None:
        def deliver() -> None:
            for listener in list(self._listeners):
                listener(event, **fields)
        self._dispatch(deliver)

    @abstractmethod
    def is_available(self) -> bool: ...
    @abstractmethod
    def runtime_state(self) -> str: ...
    @abstractmethod
    def applications(self) -> list[dict]: ...
    @abstractmethod
    def refresh(self) -> None: ...
    @abstractmethod
    def start_runtime(self) -> None: ...
    @abstractmethod
    def stop_runtime(self) -> None: ...
    @abstractmethod
    def launch_package(self, package: str) -> None: ...
    @abstractmethod
    def install_apk(self, apk_path: str) -> None: ...
    @abstractmethod
    def remove_package(self, package: str) -> None: ...

    def package_for_window(self, app_id: str) -> Optional[str]:
        """Resolve a compositor app_id to a package name, or None. Never guess."""
        return None


def parse_status(text: str) -> str:
    """Map `waydroid status` output to a runtime state."""
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().lower()] = value.strip().upper()
    session = fields.get("session")
    if session == "RUNNING":
        return "running"
    if session == "STOPPED":
        return "stopped"
    return "unknown"


def parse_app_list(text: str) -> list[dict]:
    """Parse `waydroid app list`: blocks of `Name:` / `packageName:` / `categories:`."""
    apps: list[dict] = []
    current: dict = {}
    in_categories = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Name:"):
            if current.get("packageName"):
                apps.append(current)
            current = {"name": line[5:].strip()}
            in_categories = False
        elif line.startswith("packageName:"):
            current["packageName"] = line[12:].strip()
            in_categories = False
        elif line.startswith("categories:"):
            current["categories"] = []
            in_categories = True
        elif in_categories and current:
            current["categories"].append(line)
    if current.get("packageName"):
        apps.append(current)
    for app in apps:
        app.setdefault("name", app["packageName"])
    return apps


class WaydroidAdapter(AndroidRuntimeAdapter):
    WINDOW_PREFIX = "waydroid."  # believed from Waydroid multi-window mode; verify on a real session

    def __init__(self, binary: str = "waydroid", runner=None, dispatch=None,
                 timeout: float = 30.0):
        super().__init__(dispatch)
        self._binary = binary
        self._run = runner or self._subprocess_runner
        self._timeout = timeout
        self._state = "unknown"
        self._apps: list[dict] = []
        self._lock = threading.Lock()

    @staticmethod
    def _subprocess_runner(argv, timeout):
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, check=False)
        return proc.returncode, proc.stdout, proc.stderr

    # --- queries -------------------------------------------------------
    def is_available(self) -> bool:
        return shutil.which(self._binary) is not None

    def runtime_state(self) -> str:
        return self._state if self.is_available() else "unavailable"

    def applications(self) -> list[dict]:
        with self._lock:
            return [dict(app) for app in self._apps]

    def package_for_window(self, app_id: str) -> Optional[str]:
        if app_id and app_id.startswith(self.WINDOW_PREFIX) and len(app_id) > len(self.WINDOW_PREFIX):
            return app_id[len(self.WINDOW_PREFIX):]
        return None

    # --- operations (all asynchronous) --------------------------------
    def _background(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _command(self, argv: list[str]):
        try:
            return self._run([self._binary, *argv], self._timeout)
        except FileNotFoundError:
            return 127, "", "The waydroid command is not installed."
        except subprocess.TimeoutExpired:
            return 124, "", "The waydroid command timed out."
        except OSError as exc:
            return 126, "", str(exc)

    def _set_state(self, state: str) -> None:
        if state != self._state:
            self._state = state
            self._emit("runtime_state_changed", state=state)

    def _do_refresh(self) -> None:
        code, out, _err = self._command(["status"])
        self._set_state(parse_status(out) if code == 0 else "unknown")
        if self._state != "running":
            return
        code, out, _err = self._command(["app", "list"])
        if code != 0:
            return
        apps = parse_app_list(out)
        with self._lock:
            changed = apps != self._apps
            self._apps = apps
        if changed:
            self._emit("applications_changed")

    def refresh(self) -> None:
        self._background(self._do_refresh)

    def _run_operation(self, operation: str, target: str, argv: list[str],
                       then_refresh: bool = False) -> None:
        def work() -> None:
            code, out, err = self._command(argv)
            if code == 0:
                self._emit("operation_finished", operation=operation, target=target)
                if then_refresh:
                    self._do_refresh()
            else:
                reason = (err or out).strip() or f"waydroid exited with status {code}"
                self._emit("operation_failed", operation=operation, target=target, reason=reason)
        self._background(work)

    def launch_package(self, package: str) -> None:
        self._run_operation("launch", package, ["app", "launch", package])

    def install_apk(self, apk_path: str) -> None:
        self._run_operation("install", apk_path, ["app", "install", apk_path], then_refresh=True)

    def remove_package(self, package: str) -> None:
        self._run_operation("remove", package, ["app", "remove", package], then_refresh=True)

    def stop_runtime(self) -> None:
        self._run_operation("session-stop", "", ["session", "stop"], then_refresh=True)

    def start_runtime(self) -> None:
        # `waydroid session start` stays in the foreground for the whole session,
        # so it is spawned detached and readiness is polled instead.
        def work() -> None:
            try:
                subprocess.Popen([self._binary, "session", "start"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            except OSError as exc:
                self._emit("operation_failed", operation="session-start", target="",
                           reason=str(exc))
                return
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                time.sleep(1.5)
                self._do_refresh()
                if self._state == "running":
                    self._emit("operation_finished", operation="session-start", target="")
                    return
            self._emit("operation_failed", operation="session-start", target="",
                       reason="The Android session did not become ready within 45 seconds.")
        self._background(work)


@dataclass
class SessionRecord:
    package: str
    name: str
    state: str = "launch-requested"
    activity_state: str = "unknown"
    last_requested: str = ""
    detail: str = ""
    window_state: str = "unknown"
    windows: set = field(default_factory=set)
    active_windows: set = field(default_factory=set)

    def as_dict(self) -> dict:
        return {"package": self.package, "name": self.name, "state": self.state,
                "activity_state": self.activity_state, "last_requested": self.last_requested,
                "detail": self.detail, "window_state": self.window_state,
                "window_count": len(self.windows),
                "active_window_count": len(self.active_windows)}


class AndroidSessionManager:
    """Tracks launch requests separately from native processes.

    Activity state comes only from adapter lifecycle events; window state only
    from compositor window snapshots. A finished CLI command proves neither.
    """
    LIFECYCLE = {
        "started": ("activity-running", "The Android provider reported an active activity."),
        "foreground": ("activity-running", "The Android provider reported an active activity."),
        "background": ("activity-background", "The Android provider reported a background activity."),
        "stopped": ("activity-stopped", "The Android provider reported that the activity stopped."),
        "crashed": ("activity-crashed", "The Android provider reported an activity failure."),
    }

    def __init__(self, adapter: AndroidRuntimeAdapter):
        self.adapter = adapter
        self.records: dict[str, SessionRecord] = {}
        self._listeners: list[Callable[[str, Optional[SessionRecord]], None]] = []
        adapter.subscribe(self._on_adapter_event)

    def subscribe(self, listener) -> None:
        """listener(kind, record): kind is 'changed' or 'cleared'."""
        self._listeners.append(listener)

    def _notify(self, kind: str, record: Optional[SessionRecord] = None) -> None:
        for listener in list(self._listeners):
            listener(kind, record)

    def _set(self, record: SessionRecord, state: str, detail: str) -> None:
        record.state, record.detail = state, detail
        self._notify("changed", record)

    def launch(self, package: str, name: str) -> bool:
        """Queue a launch. Returns False only if the request is refused up front;
        later failures arrive as a record in state 'launch-failed'."""
        package, name = package.strip(), name.strip()
        reason = None
        if not package or not name:
            reason = "A package name and display name are required."
        elif not self.adapter.is_available():
            reason = "The Android runtime is not installed."
        elif self.adapter.runtime_state() == "stopped":
            reason = "The Android runtime is not running."
        record = self.records.get(package)
        if reason:
            if record is not None:
                self._set(record, "launch-failed", reason)
            return False
        if record is None:
            record = self.records[package] = SessionRecord(package, name)
        record.name = name
        record.last_requested = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._set(record, "launch-requested",
                  "Launch request queued; activity state is not yet known.")
        self.adapter.launch_package(package)
        return True

    def clear_history(self) -> None:
        if self.records:
            self.records.clear()
            self._notify("cleared")

    def _on_adapter_event(self, event: str, **f) -> None:
        if event == "operation_finished":
            record = self.records.get(f.get("target", ""))
            if f.get("operation") == "launch" and record and record.state == "launch-requested":
                self._set(record, "launch-command-completed",
                          "The Android runtime accepted the launch command. "
                          "This does not confirm activity state.")
        elif event == "operation_failed":
            record = self.records.get(f.get("target", ""))
            if record and f.get("operation") in ("launch", "session-start"):
                self._set(record, "launch-failed", f.get("reason", "The launch failed."))
        elif event == "lifecycle":
            record = self.records.get(f.get("package", ""))
            mapped = self.LIFECYCLE.get(f.get("state", ""))
            if record and mapped:
                record.activity_state = f["state"]
                self._set(record, *mapped)
        elif event == "runtime_state_changed" and f.get("state") == "stopped":
            for record in self.records.values():
                if record.state == "launch-failed":
                    continue
                record.activity_state = "unknown"
                record.windows.clear()
                record.active_windows.clear()
                record.window_state = "closed"
                self._set(record, "runtime-stopped",
                          "The Android session was stopped. Per-activity state is not available.")

    def update_windows(self, windows: list[dict]) -> None:
        """Feed the full compositor window list (dicts with id, app_id, active)."""
        seen: dict[str, dict[str, bool]] = {}
        for window in windows:
            package = self.adapter.package_for_window(window.get("app_id") or "")
            if package and window.get("id") is not None:
                seen.setdefault(package, {})[str(window["id"])] = bool(window.get("active"))
        for package, record in self.records.items():
            current = seen.get(package, {})
            ids = set(current)
            active = {wid for wid, is_active in current.items() if is_active}
            if not ids:
                new_state = "closed"
            elif active:
                new_state = "foreground"
            else:
                new_state = "background"
            if (ids, active, new_state) != (record.windows, record.active_windows, record.window_state):
                record.windows, record.active_windows, record.window_state = ids, active, new_state
                self._notify("changed", record)
