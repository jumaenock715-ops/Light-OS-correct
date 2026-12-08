# SPDX-License-Identifier: Apache-2.0
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "light-shell"))
import light_ethereal_auth as auth  # noqa: E402
from light_ethereal_client import EtherealClient  # noqa: E402
from light_ethereal_logind import SessionController, parse_session_list  # noqa: E402


class FakeSessions:
    """Records every call so tests can prove nothing is ever stopped by a switch."""
    def __init__(self):
        self.ethereal = None
        self.normal = {"id": "1", "active": True}
        self.calls = []
        self.fail_activate = False

    def ethereal_session(self): return dict(self.ethereal) if self.ethereal else None
    def normal_session(self): return dict(self.normal) if self.normal else None

    def start_ethereal(self):
        self.calls.append("start")
        self.ethereal = {"id": "2", "active": False}
        return dict(self.ethereal)

    def activate(self, session_id):
        self.calls.append(f"activate:{session_id}")
        if self.fail_activate:
            return False
        for s in (self.normal, self.ethereal):
            if s:
                s["active"] = s["id"] == session_id
        return True

    def terminate(self, session_id):
        self.calls.append(f"terminate:{session_id}")
        if self.ethereal and self.ethereal["id"] == session_id:
            self.ethereal = None
        return True


class ServiceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = [1000.0]
        self.store = auth.CredentialStore(Path(self.tmp.name) / "auth.json", clock=lambda: self.now[0])
        self.sessions = FakeSessions()
        self.passwords = {("light", "ownerpw"): True, ("ethereal", "etherealpw"): True}
        self.mono = [0.0]
        self.service = auth.EtherealAuthService(
            self.store, self.sessions, lambda u, p: self.passwords.get((u, p), False),
            monotonic=lambda: self.mono[0])

    def tearDown(self):
        self.tmp.cleanup()

    def setup_pin(self, pin="2468"):
        reply = self.service.handle({"op": "set_pin", "pin": pin, "owner_password": "ownerpw"}, "light")
        self.assertTrue(reply["ok"], reply)


class PinStoreTests(ServiceBase):
    def test_pin_validation(self):
        for bad in ("123", "1234567890123", "12a4", "", None, 1234, "١٢٣٤"):
            self.assertFalse(auth.valid_pin(bad), bad)
        self.assertTrue(auth.valid_pin("1234"))

    def test_pin_is_hashed_and_file_is_private(self):
        self.setup_pin("2468")
        raw = (Path(self.tmp.name) / "auth.json").read_text()
        self.assertNotIn("2468", raw)
        self.assertEqual(os.stat(Path(self.tmp.name) / "auth.json").st_mode & 0o777, 0o600)
        self.assertTrue(self.store.check_pin("2468"))
        self.assertFalse(self.store.check_pin("2469"))

    def test_lockout_grows_and_survives_restart(self):
        self.setup_pin()
        for _ in range(auth.MAX_FREE_FAILURES):
            self.store.record_failure()
        self.assertEqual(self.store.retry_after(), auth.BASE_LOCKOUT_SECONDS)
        reloaded = auth.CredentialStore(Path(self.tmp.name) / "auth.json", clock=lambda: self.now[0])
        self.assertEqual(reloaded.retry_after(), auth.BASE_LOCKOUT_SECONDS)
        self.now[0] += auth.BASE_LOCKOUT_SECONDS + 1
        self.assertEqual(self.store.retry_after(), 0)
        self.store.record_failure()
        self.assertEqual(self.store.retry_after(), auth.BASE_LOCKOUT_SECONDS * 2)

    def test_lockout_is_capped(self):
        for _ in range(60):
            self.store.record_failure()
        self.assertEqual(self.store.retry_after(), auth.MAX_LOCKOUT_SECONDS)

    def test_corrupt_state_file_falls_back_safely(self):
        path = Path(self.tmp.name) / "auth.json"
        path.write_text("{not json")
        store = auth.CredentialStore(path)
        self.assertFalse(store.has_pin())


class AuthorisationTests(ServiceBase):
    def test_unknown_accounts_and_bad_requests_are_refused(self):
        self.assertEqual(self.service.handle({"op": "status"}, "mallory")["error"], "forbidden")
        self.assertEqual(self.service.handle("nope", "light")["error"], "bad_request")
        self.assertEqual(self.service.handle({"op": 5}, "light")["error"], "bad_request")

    def test_operations_are_restricted_by_account(self):
        self.assertEqual(self.service.handle({"op": "consume_grant"}, "light")["error"], "forbidden")
        self.assertEqual(self.service.handle({"op": "stop_session"}, "light")["error"], "forbidden")
        self.assertEqual(self.service.handle({"op": "enter"}, "ethereal")["error"], "forbidden")
        self.assertEqual(self.service.handle({"op": "no_such_op"}, "light")["error"], "forbidden")


class SetupTests(ServiceBase):
    def test_enter_requires_setup(self):
        reply = self.service.handle({"op": "enter", "kind": "pin", "secret": "1234"}, "light")
        self.assertEqual(reply["error"], "not_configured")
        self.assertEqual(self.sessions.calls, [])

    def test_first_setup_needs_owner_password(self):
        reply = self.service.handle({"op": "set_pin", "pin": "2468", "owner_password": "wrong"}, "light")
        self.assertEqual(reply["error"], "denied")
        self.assertFalse(self.store.has_pin())
        self.setup_pin()
        self.assertTrue(self.store.has_pin())

    def test_changing_pin_needs_current_credential(self):
        self.setup_pin("2468")
        bad = self.service.handle({"op": "set_pin", "pin": "1357",
                                   "current": {"kind": "pin", "secret": "0000"}}, "ethereal")
        self.assertEqual(bad["error"], "denied")
        good = self.service.handle({"op": "set_pin", "pin": "1357",
                                    "current": {"kind": "pin", "secret": "2468"}}, "ethereal")
        self.assertTrue(good["ok"])
        self.assertTrue(self.store.check_pin("1357"))

    def test_invalid_new_pin_rejected(self):
        reply = self.service.handle({"op": "set_pin", "pin": "12", "owner_password": "ownerpw"}, "light")
        self.assertEqual(reply["error"], "bad_pin")


class SwitchingTests(ServiceBase):
    def setUp(self):
        super().setUp()
        self.setup_pin("2468")

    def enter(self, secret="2468", kind="pin"):
        return self.service.handle({"op": "enter", "kind": kind, "secret": secret}, "light")

    def test_enter_with_pin_starts_then_activates(self):
        reply = self.enter()
        self.assertEqual(reply, {"ok": True, "started": True})
        self.assertEqual(self.sessions.calls, ["start", "activate:2"])

    def test_enter_with_account_password(self):
        self.assertTrue(self.enter("etherealpw", "password")["ok"])

    def test_wrong_secret_never_touches_sessions(self):
        self.assertEqual(self.enter("0000")["error"], "denied")
        self.assertEqual(self.enter("", "pin")["error"], "denied")
        self.assertEqual(self.enter("2468", "magic")["error"], "denied")
        self.assertEqual(self.sessions.calls, [])

    def test_lockout_blocks_even_the_right_pin(self):
        for _ in range(auth.MAX_FREE_FAILURES):
            self.enter("0000")
        reply = self.enter("2468")
        self.assertEqual(reply["error"], "locked")
        self.assertGreater(reply["retry_after"], 0)
        self.assertEqual(self.sessions.calls, [])
        self.now[0] += 60
        self.assertTrue(self.enter("2468")["ok"])

    def test_existing_session_is_reused_not_restarted(self):
        self.enter()
        self.sessions.calls.clear()
        self.service.handle({"op": "leave"}, "ethereal")
        self.assertEqual(self.enter(), {"ok": True, "started": False})
        self.assertEqual(self.sessions.calls, ["activate:1", "activate:2"])

    def test_switching_never_terminates_either_session(self):
        for _ in range(5):
            self.enter()
            self.service.handle({"op": "leave"}, "ethereal")
            self.service.handle({"op": "leave"}, "light")
        self.assertFalse([c for c in self.sessions.calls if c.startswith("terminate")])
        self.assertIsNotNone(self.sessions.ethereal)
        self.assertIsNotNone(self.sessions.normal)

    def test_status_reports_background_session(self):
        self.assertEqual(self.service.handle({"op": "status"}, "light")["session"], "none")
        self.enter()
        self.assertEqual(self.service.handle({"op": "status"}, "light")["session"], "background"
                         if not self.sessions.ethereal["active"] else "active")
        self.service.handle({"op": "leave"}, "ethereal")
        self.assertEqual(self.service.handle({"op": "status"}, "light")["session"], "background")

    def test_failed_activation_reports_error_and_revokes_grant(self):
        self.sessions.fail_activate = True
        self.assertEqual(self.enter()["error"], "switch_failed")
        self.assertFalse(self.service.handle({"op": "consume_grant"}, "ethereal")["granted"])

    def test_grant_is_single_use_and_expires(self):
        self.enter()
        self.assertTrue(self.service.handle({"op": "consume_grant"}, "ethereal")["granted"])
        self.assertFalse(self.service.handle({"op": "consume_grant"}, "ethereal")["granted"])
        self.enter()
        self.mono[0] += auth.GRANT_SECONDS + 1
        self.assertFalse(self.service.handle({"op": "consume_grant"}, "ethereal")["granted"])

    def test_keyboard_vt_switch_has_no_grant_so_it_stays_locked(self):
        # Ctrl+Alt+F2 without authenticating: the Ethereal shell asks for a grant and gets none.
        self.assertFalse(self.service.handle({"op": "consume_grant"}, "ethereal")["granted"])

    def test_verify_uses_same_lockout(self):
        self.assertEqual(self.service.handle({"op": "verify", "kind": "pin", "secret": "0000"}, "ethereal")["error"], "denied")
        self.assertTrue(self.service.handle({"op": "verify", "kind": "pin", "secret": "2468"}, "ethereal")["ok"])

    def test_stop_session_requires_credential_and_lands_on_linux_first(self):
        self.enter()
        self.sessions.calls.clear()
        self.assertEqual(self.service.handle({"op": "stop_session", "kind": "pin", "secret": "bad"}, "ethereal")["error"], "denied")
        self.assertEqual(self.sessions.calls, [])
        self.assertTrue(self.service.handle({"op": "stop_session", "kind": "pin", "secret": "2468"}, "ethereal")["ok"])
        self.assertEqual(self.sessions.calls, ["activate:1", "terminate:2"])


class LogindTests(unittest.TestCase):
    LIST = json.dumps([{"session": "1", "uid": 1000, "user": "light", "seat": "seat0"},
                       {"session": "3", "uid": 1001, "user": "ethereal", "seat": "seat0"}])

    def runner(self, calls, shown, start_ok=True):
        def run(argv):
            calls.append(argv)
            if argv[:2] == ["loginctl", "list-sessions"]:
                return 0, self.LIST
            if argv[:2] == ["loginctl", "show-session"]:
                return 0, shown[argv[2]]
            if argv[:2] == ["systemctl", "start"]:
                return (0 if start_ok else 1), ""
            return 0, ""
        return run

    SHOWN = {"1": "Id=1\nName=light\nClass=user\nType=tty\nSeat=seat0\nActive=yes\nState=active\nRemote=no\n",
             "3": "Id=3\nName=ethereal\nClass=user\nType=tty\nSeat=seat0\nActive=no\nState=online\nRemote=no\n"}

    def test_finds_sessions_by_user(self):
        calls = []
        controller = SessionController(runner=self.runner(calls, self.SHOWN))
        self.assertEqual(controller.normal_session(), {"id": "1", "active": True, "state": "active"})
        self.assertEqual(controller.ethereal_session(), {"id": "3", "active": False, "state": "online"})

    def test_remote_and_closing_sessions_are_ignored(self):
        shown = dict(self.SHOWN)
        shown["3"] = shown["3"].replace("Remote=no", "Remote=yes")
        self.assertIsNone(SessionController(runner=self.runner([], shown)).ethereal_session())
        shown["3"] = self.SHOWN["3"].replace("State=online", "State=closing")
        self.assertIsNone(SessionController(runner=self.runner([], shown)).ethereal_session())

    def test_activate_is_a_pure_activation(self):
        calls = []
        SessionController(runner=self.runner(calls, self.SHOWN)).activate("3")
        self.assertEqual(calls, [["loginctl", "activate", "3"]])

    def test_start_failure_returns_none(self):
        controller = SessionController(runner=self.runner([], self.SHOWN, start_ok=False))
        self.assertIsNone(controller.start_ethereal())

    def test_malformed_list_is_empty(self):
        self.assertEqual(parse_session_list("nonsense"), [])
        self.assertEqual(parse_session_list('{"a":1}'), [])


class ClientServerTests(ServiceBase):
    """Real Unix-socket round trip through the daemon's handler class."""
    def test_round_trip(self):
        import socketserver
        import light_ethereal_authd as daemon
        path = os.path.join(self.tmp.name, "s.sock")
        daemon.Handler.service = self.service
        daemon.peer_username = lambda _conn: "light"
        server = daemon.Server(path, daemon.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            client = EtherealClient(path)
            self.assertEqual(client.call("status", timeout=5)["session"], "none")
            reply = client.call("set_pin", timeout=5, pin="2468", owner_password="ownerpw")
            self.assertTrue(reply["ok"])
            self.assertTrue(client.call("enter", timeout=5, kind="pin", secret="2468")["ok"])
            results = []
            done = threading.Event()
            client.call_async(lambda r: (results.append(r), done.set()), "status", timeout=5)
            self.assertTrue(done.wait(5))
            self.assertEqual(results[0]["ok"], True)
            # oversized / garbage input does not crash the daemon
            with socket.socket(socket.AF_UNIX) as raw:
                raw.connect(path)
                raw.sendall(b"x" * 9000 + b"\n")
                self.assertIn(b"bad_request", raw.recv(1000))
            self.assertEqual(client.call("status", timeout=5)["ok"], True)
        finally:
            server.shutdown()
            server.server_close()

    def test_missing_service_is_reported_not_raised(self):
        reply = EtherealClient("/nonexistent/socket").call("status", timeout=1)
        self.assertEqual((reply["ok"], reply["error"]), (False, "unavailable"))


if __name__ == "__main__":
    unittest.main()
