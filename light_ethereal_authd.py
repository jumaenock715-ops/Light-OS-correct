#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""light-ethereal-authd: root service that gates and performs Ethereal switching."""
from __future__ import annotations

import json
import os
import pwd
import socket
import socketserver
import struct
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from light_ethereal_auth import CredentialStore, EtherealAuthService, PamAuthenticator  # noqa: E402
from light_ethereal_logind import SessionController  # noqa: E402

SOCKET_PATH = os.environ.get("LIGHT_ETHEREAL_SOCKET", "/run/light-os/ethereal.sock")
STATE_PATH = os.environ.get("LIGHT_ETHEREAL_STATE", "/var/lib/light-os/ethereal-auth.json")
MAX_REQUEST_BYTES = 4096


def peer_username(connection: socket.socket) -> str:
    """The kernel-reported account of the connecting process (not client-claimed)."""
    raw = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", raw)
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return f"uid:{uid}"


class Handler(socketserver.StreamRequestHandler):
    service: EtherealAuthService = None      # set by main()
    lock = threading.Lock()                   # one operation at a time: sessions and lockout are shared state

    def handle(self) -> None:
        self.request.settimeout(10)
        try:
            line = self.rfile.readline(MAX_REQUEST_BYTES + 1)
            if len(line) > MAX_REQUEST_BYTES:
                reply = {"ok": False, "error": "bad_request", "message": "Request too large."}
            else:
                try:
                    request = json.loads(line.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    request = None
                with self.lock:
                    reply = self.service.handle(request, peer_username(self.request))
            self.wfile.write((json.dumps(reply) + "\n").encode("utf-8"))
        except (OSError, socket.timeout):
            pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def main() -> int:
    os.makedirs(os.path.dirname(SOCKET_PATH), exist_ok=True)
    try:
        os.unlink(SOCKET_PATH)
    except FileNotFoundError:
        pass
    Handler.service = EtherealAuthService(
        CredentialStore(STATE_PATH), SessionController(),
        PamAuthenticator("light-ethereal").authenticate)
    old_umask = os.umask(0o111)       # socket mode 0666: authorisation is by peer UID, not file mode
    try:
        server = Server(SOCKET_PATH, Handler)
    finally:
        os.umask(old_umask)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
