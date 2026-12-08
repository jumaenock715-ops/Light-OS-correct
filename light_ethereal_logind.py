# SPDX-License-Identifier: Apache-2.0
"""logind session control for the Normal and Ethereal users.

Switching is done by *activating* the other user's existing logind session.
This is a seat/VT switch: neither session's processes are signalled, stopped
or frozen. ``terminate`` exists only for the explicit "stop Ethereal" action
and is never called from enter/leave.
"""
from __future__ import annotations

import json
import subprocess
import time
from typing import Callable, Optional

Runner = Callable[[list], tuple]   # argv -> (returncode, stdout)


def _default_runner(argv: list) -> tuple:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=20, check=False)
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError):
        return 127, ""


def parse_properties(text: str) -> dict:
    fields = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            fields[key.strip()] = value.strip()
    return fields


def parse_session_list(text: str) -> list:
    """Parse `loginctl list-sessions --output=json`."""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    return [item for item in data if isinstance(item, dict) and "session" in item] \
        if isinstance(data, list) else []


class SessionController:
    SHOW = ["-p", "Id", "-p", "Name", "-p", "Class", "-p", "Type", "-p", "Seat",
            "-p", "Active", "-p", "State", "-p", "Remote"]

    def __init__(self, normal_user: str = "light", ethereal_user: str = "ethereal",
                 unit: str = "light-ethereal-tty.service", runner: Optional[Runner] = None,
                 sleep: Callable[[float], None] = time.sleep, start_timeout: float = 30.0):
        self.normal_user, self.ethereal_user, self.unit = normal_user, ethereal_user, unit
        self._run = runner or _default_runner
        self._sleep, self._start_timeout = sleep, start_timeout

    def _sessions_for(self, user: str) -> list:
        code, out = self._run(["loginctl", "list-sessions", "--output=json", "--no-pager"])
        if code != 0:
            return []
        found = []
        for item in parse_session_list(out):
            if item.get("user") != user:
                continue
            code, shown = self._run(["loginctl", "show-session", str(item["session"]), *self.SHOW])
            if code != 0:
                continue
            props = parse_properties(shown)
            if props.get("Class") != "user" or props.get("Remote") == "yes" \
                    or props.get("State") == "closing" or props.get("Seat") != "seat0":
                continue
            found.append({"id": props.get("Id", str(item["session"])),
                          "active": props.get("Active") == "yes", "state": props.get("State", "")})
        return found

    @staticmethod
    def _best(sessions: list) -> Optional[dict]:
        return next(iter(sorted(sessions, key=lambda s: not s["active"])), None)

    def ethereal_session(self) -> Optional[dict]:
        return self._best(self._sessions_for(self.ethereal_user))

    def normal_session(self) -> Optional[dict]:
        return self._best(self._sessions_for(self.normal_user))

    def start_ethereal(self) -> Optional[dict]:
        """Start the Ethereal login (auto-login on its own VT) and wait for its session."""
        code, _ = self._run(["systemctl", "start", self.unit])
        if code != 0:
            return None
        deadline = time.monotonic() + self._start_timeout
        while time.monotonic() < deadline:
            session = self.ethereal_session()
            if session is not None:
                return session
            self._sleep(0.5)
        return None

    def activate(self, session_id: str) -> bool:
        return self._run(["loginctl", "activate", str(session_id)])[0] == 0

    def terminate(self, session_id: str) -> bool:
        return self._run(["loginctl", "terminate-session", str(session_id)])[0] == 0
