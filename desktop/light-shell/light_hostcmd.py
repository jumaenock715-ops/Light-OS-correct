# SPDX-License-Identifier: Apache-2.0
"""Host-command and compositor-window helpers for the Ethereal shell.

Same non-blocking pattern as Light Shell: commands never block the GTK loop,
and window state comes from the persistent ``light-toplevels`` helper."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Callable, Optional

import gi
from gi.repository import GLib


def command_exists(name: str) -> bool:
    return shutil.which(name) is not None


def run_command(argv: list, callback: Callable[[bool, str], None], timeout: float = 4) -> None:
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
            callback(False, (stderr or stdout).strip() or f"Command exited with status {process.returncode}")
        return GLib.SOURCE_REMOVE

    GLib.timeout_add(50, poll_process)


class WindowTracker:
    """Wraps ``light-toplevels``: live window list plus focus/minimize/restore/close."""

    def __init__(self, on_change: Callable[[], None]):
        self.windows: dict = {}
        self._on_change = on_change
        self._process: Optional[subprocess.Popen] = None
        self._watch: Optional[int] = None
        self._retry: Optional[int] = None
        self._buffer = ""
        self._attempt = 0

    def start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        helper = shutil.which("light-toplevels")
        if helper is None:
            self._schedule_retry()
            return
        try:
            self._process = subprocess.Popen([helper], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, bufsize=1)
        except OSError:
            self._process = None
            self._schedule_retry()
            return
        self._buffer, self._attempt = "", 0
        self._watch = GLib.io_add_watch(self._process.stdout.fileno(),
                                        GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_io)

    def _schedule_retry(self) -> None:
        if self._retry is None:
            delay = min(2 ** min(self._attempt, 5), 30)
            self._attempt += 1
            self._retry = GLib.timeout_add_seconds(delay, self._retry_start)

    def _retry_start(self) -> bool:
        self._retry = None
        self.start()
        return GLib.SOURCE_REMOVE

    def _on_io(self, fd: int, condition) -> bool:
        if condition & GLib.IO_IN:
            try:
                self._buffer += os.read(fd, 65536).decode("utf-8", errors="replace")
            except OSError:
                pass
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                identity = str(event.get("id", ""))
                if event.get("event") == "window" and identity:
                    self.windows[identity] = event
                elif event.get("event") == "closed" and identity:
                    self.windows.pop(identity, None)
            self._on_change()
        if condition & (GLib.IO_HUP | GLib.IO_ERR):
            process, self._process, self._watch = self._process, None, None
            if process is not None:
                for stream in (process.stdin, process.stdout):
                    if stream is not None:
                        stream.close()
            self.windows.clear()
            self._on_change()
            self._schedule_retry()
            return False
        return True

    def send(self, action: str, identity: str) -> bool:
        process = self._process
        if process is None or process.poll() is not None or process.stdin is None:
            return False
        try:
            process.stdin.write(f"{action} {identity}\n")
            process.stdin.flush()
            return True
        except (BrokenPipeError, OSError):
            return False

    def stop(self) -> None:
        for source in (self._watch, self._retry):
            if source is not None:
                GLib.source_remove(source)
        self._watch = self._retry = None
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            try:
                if process.stdin is not None:
                    process.stdin.close()
                process.terminate()
                process.wait(timeout=2)
            except (OSError, subprocess.SubprocessError):
                process.kill()
