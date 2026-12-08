# SPDX-License-Identifier: Apache-2.0
"""Client for light-ethereal-authd, used by Light Shell and the Ethereal shell.

Calls are blocking with a timeout; use ``call_async`` from a GTK main loop
(pass ``dispatch=lambda fn: GLib.idle_add(fn)``) so the UI never waits on I/O.
"""
from __future__ import annotations

import json
import os
import socket
import threading
from typing import Callable, Optional

DEFAULT_SOCKET = os.environ.get("LIGHT_ETHEREAL_SOCKET", "/run/light-os/ethereal.sock")


class EtherealClient:
    def __init__(self, path: str = DEFAULT_SOCKET,
                 dispatch: Optional[Callable[[Callable[[], None]], object]] = None):
        self.path = path
        self._dispatch = dispatch or (lambda fn: fn())

    def call(self, op: str, timeout: float = 60.0, **fields) -> dict:
        request = {"op": op, **fields}
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(timeout)
                connection.connect(self.path)
                connection.sendall((json.dumps(request) + "\n").encode("utf-8"))
                data = b""
                while not data.endswith(b"\n"):
                    chunk = connection.recv(4096)
                    if not chunk:
                        break
                    data += chunk
            reply = json.loads(data.decode("utf-8"))
            return reply if isinstance(reply, dict) else {"ok": False, "error": "bad_reply"}
        except (FileNotFoundError, ConnectionRefusedError):
            return {"ok": False, "error": "unavailable",
                    "message": "The Ethereal User service is not running."}
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": "unavailable", "message": f"Ethereal service error: {exc}"}

    def call_async(self, callback: Callable[[dict], None], op: str, timeout: float = 60.0, **fields) -> None:
        def work() -> None:
            reply = self.call(op, timeout, **fields)
            self._dispatch(lambda: callback(reply))
        threading.Thread(target=work, daemon=True).start()
