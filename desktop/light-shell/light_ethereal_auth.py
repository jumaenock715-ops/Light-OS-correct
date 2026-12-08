# SPDX-License-Identifier: Apache-2.0
"""Authentication and switching policy for the Ethereal User (Android) session.

This module is the testable core of ``light-ethereal-authd``, a small root
service. It exists because the Normal User cannot (and must not) read another
account's secrets or start another account's login session by itself.

Policy, in one place:
  * Entering Ethereal from Linux requires a PIN or the Ethereal account password.
  * Switching sessions NEVER stops either session. ``enter`` and ``leave`` only
    activate an existing logind session (or start Ethereal's if it has none).
    Only the explicit ``stop_session`` operation terminates Ethereal.
  * Failed attempts are rate limited and the limit survives daemon restarts.
  * The daemon authorises every request by the kernel-reported peer UID.

Wire protocol: one JSON object per line over a Unix socket; one request per
connection; the reply is one JSON object. Replies always contain ``ok``.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

PIN_MIN, PIN_MAX = 4, 12
MAX_FREE_FAILURES = 5
BASE_LOCKOUT_SECONDS = 30
MAX_LOCKOUT_SECONDS = 15 * 60
GRANT_SECONDS = 90
SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}

NORMAL_OPS = {"status", "enter", "leave", "set_pin"}
ETHEREAL_OPS = {"status", "leave", "consume_grant", "verify", "set_pin", "stop_session"}


# --------------------------------------------------------------------------
# PIN and lockout storage
# --------------------------------------------------------------------------
def valid_pin(pin) -> bool:
    return isinstance(pin, str) and pin.isascii() and pin.isdigit() and PIN_MIN <= len(pin) <= PIN_MAX


def _scrypt(pin: str, salt: bytes, params: dict) -> bytes:
    return hashlib.scrypt(pin.encode("ascii"), salt=salt, n=params["n"], r=params["r"],
                          p=params["p"], dklen=32, maxmem=64 * 1024 * 1024)


class CredentialStore:
    """PIN hash plus failure/lockout state, persisted as root-only JSON."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self._clock = clock
        self._data = {"pin": None, "failures": 0, "locked_until": 0.0}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        pin = data.get("pin")
        if isinstance(pin, dict) and all(k in pin for k in ("salt", "hash", "n", "r", "p")):
            self._data["pin"] = pin
        failures, until = data.get("failures"), data.get("locked_until")
        if isinstance(failures, int) and failures >= 0:
            self._data["failures"] = failures
        if isinstance(until, (int, float)):
            self._data["locked_until"] = float(until)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=".auth-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle)
            os.chmod(temporary, 0o600)
            os.replace(temporary, self.path)
        except OSError:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    # -- PIN ---------------------------------------------------------------
    def has_pin(self) -> bool:
        return self._data["pin"] is not None

    def set_pin(self, pin: str) -> None:
        if not valid_pin(pin):
            raise ValueError(f"The PIN must be {PIN_MIN}–{PIN_MAX} digits.")
        salt = secrets.token_bytes(16)
        self._data["pin"] = {"salt": salt.hex(), "hash": _scrypt(pin, salt, SCRYPT).hex(), **SCRYPT}
        self._data["failures"], self._data["locked_until"] = 0, 0.0
        self._save()

    def check_pin(self, pin) -> bool:
        record = self._data["pin"]
        if record is None or not isinstance(pin, str) or not pin.isascii() or not pin.isdigit() \
                or len(pin) > 64:
            return False
        expected = bytes.fromhex(record["hash"])
        actual = _scrypt(pin, bytes.fromhex(record["salt"]), record)
        return hmac.compare_digest(expected, actual)

    # -- lockout -------------------------------------------------------------
    def retry_after(self) -> int:
        remaining = self._data["locked_until"] - self._clock()
        return max(0, int(remaining + 0.999)) if remaining > 0 else 0

    def record_failure(self) -> None:
        self._data["failures"] += 1
        excess = self._data["failures"] - MAX_FREE_FAILURES
        if excess >= 0:
            delay = min(BASE_LOCKOUT_SECONDS * (2 ** excess), MAX_LOCKOUT_SECONDS)
            self._data["locked_until"] = self._clock() + delay
        self._save()

    def record_success(self) -> None:
        if self._data["failures"] or self._data["locked_until"]:
            self._data["failures"], self._data["locked_until"] = 0, 0.0
            self._save()


# --------------------------------------------------------------------------
# PAM (account password) — ctypes, no third-party dependency
# --------------------------------------------------------------------------
class PamAuthenticator:
    """Verify an account password through PAM. Used for the Ethereal account
    password and to confirm the owner's own password during first-time setup."""

    def __init__(self, service: str = "light-ethereal"):
        self.service = service

    def authenticate(self, user: str, password: str) -> bool:
        import ctypes
        import ctypes.util
        libpam_name = ctypes.util.find_library("pam")
        libc_name = ctypes.util.find_library("c")
        if not libpam_name or not libc_name:
            return False
        libpam, libc = ctypes.CDLL(libpam_name), ctypes.CDLL(libc_name)
        libc.calloc.restype = ctypes.c_void_p
        libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
        libc.strdup.restype = ctypes.c_void_p
        libc.strdup.argtypes = [ctypes.c_char_p]

        class Message(ctypes.Structure):
            _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]

        class Response(ctypes.Structure):
            _fields_ = [("resp", ctypes.c_void_p), ("resp_retcode", ctypes.c_int)]

        class Conv(ctypes.Structure):
            pass

        ConvFn = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.POINTER(Message)),
                                  ctypes.POINTER(ctypes.POINTER(Response)), ctypes.c_void_p)
        Conv._fields_ = [("conv", ConvFn), ("appdata_ptr", ctypes.c_void_p)]
        secret = password.encode("utf-8")

        def converse(count, messages, responses, _data):
            array = libc.calloc(count, ctypes.sizeof(Response))
            if not array:
                return 5  # PAM_BUF_ERR
            responses[0] = ctypes.cast(array, ctypes.POINTER(Response))
            for index in range(count):
                if messages[index].contents.msg_style in (1, 2):   # PROMPT_ECHO_OFF / ON
                    responses[0][index].resp = libc.strdup(secret)
            return 0

        callback = ConvFn(converse)
        handle = ctypes.c_void_p()
        libpam.pam_start.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(Conv),
                                     ctypes.POINTER(ctypes.c_void_p)]
        conversation = Conv(callback, None)
        if libpam.pam_start(self.service.encode(), user.encode(), ctypes.byref(conversation),
                            ctypes.byref(handle)) != 0:
            return False
        try:
            libpam.pam_authenticate.argtypes = [ctypes.c_void_p, ctypes.c_int]
            libpam.pam_acct_mgmt.argtypes = [ctypes.c_void_p, ctypes.c_int]
            return (libpam.pam_authenticate(handle, 0) == 0
                    and libpam.pam_acct_mgmt(handle, 0) == 0)
        finally:
            libpam.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
            libpam.pam_end(handle, 0)


# --------------------------------------------------------------------------
# The service
# --------------------------------------------------------------------------
def _error(code: str, message: str, **extra) -> dict:
    return {"ok": False, "error": code, "message": message, **extra}


class EtherealAuthService:
    """Pure request handler. ``sessions`` is a SessionController-like object,
    ``password_check(user, password)`` verifies an account password."""

    def __init__(self, store: CredentialStore, sessions, password_check: Callable[[str, str], bool],
                 normal_user: str = "light", ethereal_user: str = "ethereal",
                 monotonic: Callable[[], float] = time.monotonic):
        self.store, self.sessions, self._password_check = store, sessions, password_check
        self.normal_user, self.ethereal_user = normal_user, ethereal_user
        self._monotonic = monotonic
        self._grant_until = 0.0

    # -- helpers ---------------------------------------------------------------
    def _credential_ok(self, kind, secret) -> bool:
        if not isinstance(secret, str) or not secret:
            return False
        if kind == "pin":
            return self.store.check_pin(secret)
        if kind == "password":
            return bool(self._password_check(self.ethereal_user, secret))
        return False

    def _authenticate(self, request: dict) -> Optional[dict]:
        """Return an error reply, or None when the credential is valid."""
        wait = self.store.retry_after()
        if wait:
            return _error("locked", f"Too many attempts. Try again in {wait} s.", retry_after=wait)
        if self._credential_ok(request.get("kind"), request.get("secret")):
            self.store.record_success()
            return None
        self.store.record_failure()
        wait = self.store.retry_after()
        return _error("denied", "Incorrect PIN or password.", retry_after=wait)

    def _credentials_configured(self) -> bool:
        return self.store.has_pin()

    # -- dispatcher --------------------------------------------------------------
    def handle(self, request, peer_user: str) -> dict:
        if not isinstance(request, dict) or not isinstance(request.get("op"), str):
            return _error("bad_request", "Malformed request.")
        op = request["op"]
        if peer_user == self.normal_user:
            allowed = NORMAL_OPS
        elif peer_user == self.ethereal_user:
            allowed = ETHEREAL_OPS
        else:
            return _error("forbidden", "This account may not use Ethereal User services.")
        if op not in allowed:
            return _error("forbidden", f"Operation '{op}' is not permitted for this account.")
        handler = getattr(self, f"_op_{op}")
        try:
            return handler(request, peer_user)
        except Exception as exc:   # never let one bad request kill the daemon
            return _error("internal", f"{type(exc).__name__}: {exc}")

    # -- operations ----------------------------------------------------------------
    def _op_status(self, _request, _peer) -> dict:
        session = self.sessions.ethereal_session()
        return {"ok": True,
                "session": "none" if session is None else ("active" if session["active"] else "background"),
                "configured": self._credentials_configured(),
                "pin": self.store.has_pin(), "retry_after": self.store.retry_after()}

    def _op_enter(self, request, _peer) -> dict:
        if not self._credentials_configured():
            return _error("not_configured", "Set up an Ethereal PIN first.")
        failure = self._authenticate(request)
        if failure:
            return failure
        existing = self.sessions.ethereal_session()
        started = existing is None
        session = self.sessions.start_ethereal() if started else existing
        if session is None:
            return _error("start_failed", "The Ethereal session could not be started.")
        self._grant_until = self._monotonic() + GRANT_SECONDS
        if not self.sessions.activate(session["id"]):
            self._grant_until = 0.0
            return _error("switch_failed", "Could not switch to the Ethereal session.")
        return {"ok": True, "started": started}

    def _op_leave(self, _request, _peer) -> dict:
        session = self.sessions.normal_session()
        if session is None:
            return _error("no_session", "The Linux session was not found.")
        if not self.sessions.activate(session["id"]):
            return _error("switch_failed", "Could not switch to the Linux session.")
        return {"ok": True}

    def _op_consume_grant(self, _request, _peer) -> dict:
        granted = self._monotonic() < self._grant_until
        self._grant_until = 0.0
        return {"ok": True, "granted": granted}

    def _op_verify(self, request, _peer) -> dict:
        failure = self._authenticate(request)
        return failure or {"ok": True}

    def _op_set_pin(self, request, peer) -> dict:
        pin = request.get("pin")
        if not valid_pin(pin):
            return _error("bad_pin", f"The PIN must be {PIN_MIN}–{PIN_MAX} digits.")
        if self._credentials_configured():
            failure = self._authenticate(request.get("current") or {})
            if failure:
                return failure
        else:
            # First-time setup: prove the caller is the real account owner.
            wait = self.store.retry_after()
            if wait:
                return _error("locked", f"Too many attempts. Try again in {wait} s.", retry_after=wait)
            if not self._password_check(peer, request.get("owner_password") or ""):
                self.store.record_failure()
                return _error("denied", "Your account password was not accepted.",
                              retry_after=self.store.retry_after())
            self.store.record_success()
        self.store.set_pin(pin)
        return {"ok": True}

    def _op_stop_session(self, request, _peer) -> dict:
        failure = self._authenticate(request)
        if failure:
            return failure
        session = self.sessions.ethereal_session()
        if session is None:
            return {"ok": True, "stopped": False}
        normal = self.sessions.normal_session()
        if normal is not None and session["active"]:
            self.sessions.activate(normal["id"])    # land on Linux before ending Android
        return {"ok": bool(self.sessions.terminate(session["id"])), "stopped": True}
