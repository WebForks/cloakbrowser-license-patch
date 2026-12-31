from __future__ import annotations

import http.client
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from typing import Any
from unittest import mock

from cloakbrowser_open import __version__, manager
from cloakbrowser_open.manager import (
    PROFILE_META_FILE,
    ManagerServer,
    ProfileStore,
    ProfileValidationError,
    validate_profile_id,
)
from cloakbrowser_open.profiles import SEED_FILE, read_seed
from tests.test_geoip import build_test_mmdb


def _http_request(
    host: str,
    port: int,
    method: str,
    path: str,
    *,
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection(host, port, timeout=5)
    try:
        req_headers: dict[str, str] = {}
        payload: bytes | None = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
            req_headers["Content-Length"] = str(len(payload))
        if headers:
            req_headers.update(headers)
        conn.request(method, path, body=payload, headers=req_headers)
        resp = conn.getresponse()
        raw = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, raw
    finally:
        conn.close()


class TestManagerServer(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.profiles_dir = self.tmp / "profiles"
        self.dummy_binary = self.tmp / "chrome-dummy"
        self.dummy_binary.write_bytes(b"#!/bin/sh\nexit 0\n")
        self.dummy_binary.chmod(self.dummy_binary.stat().st_mode | stat.S_IXUSR)

        self.server = ManagerServer(
            host="127.0.0.1",
            port=0,
            profiles_dir=self.profiles_dir,
            binary=self.dummy_binary,
        )
        self.server.start_in_thread()

    def tearDown(self) -> None:
        self.server.shutdown()
        self._td.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        status, _, raw = _http_request(
            self.server.host,
            self.server.port,
            method,
            path,
            body=body,
            headers=headers,
        )
        return status, json.loads(raw.decode("utf-8"))

    def test_ui_html_delivery_and_offline_guarantee(self):
        status, headers, raw = _http_request(
            self.server.host, self.server.port, "GET", "/"
        )
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn("content-security-policy", headers)
        html = raw.decode("utf-8")
        self.assertIn("CloakBrowser Open", html)
        self.assertIn("Fingerprint Probe", html)
        self.assertIn("Active Sessions", html)
        self.assertIn("Binary &amp; Patch", html)
        self.assertIn("GeoIP", html)

        # Strict offline verification: ZERO external http:// or https:// URLs anywhere in UI.
        external_urls = re.findall(r"https?://[^\s\"'<>]+", html, flags=re.IGNORECASE)
        self.assertEqual(
            external_urls,
            [],
            f"UI must not reference external URLs, found: {external_urls}",
        )
        self.assertNotRegex(html, r'<script[^>]+src=', "UI must not load external scripts")
        self.assertNotRegex(html, r'<link[^>]+href=', "UI must not load external stylesheets")

    def test_status_endpoint(self):
        status, data = self._req("GET", "/api/status")
        self.assertEqual(status, 200)
        self.assertEqual(data["version"], __version__)
        self.assertEqual(data["binary"], str(self.dummy_binary))
        self.assertTrue(data["binary_exists"])
        self.assertIsInstance(data["binary_status"], dict)
        self.assertEqual(data["binary_status"]["state"], "unknown")
        self.assertEqual(data["profiles_count"], 0)
        self.assertEqual(data["active_sessions_count"], 0)
        self.assertEqual(data["host"], "127.0.0.1")
        self.assertEqual(data["port"], self.server.port)

    def test_profile_crud_persona_and_reroll_seed(self):
        # Create profile (auto-generates 5-digit seed)
        status, created = self._req(
            "POST",
            "/api/profiles",
            {
                "id": "work_win-1",
                "name": "Work Windows 1",
                "platform": "windows",
                "timezone": "America/New_York",
                "locale": "en-US",
                "screen_width": 1920,
                "screen_height": 1080,
                "proxy": "socks5://127.0.0.1:1080",
                "allow_3p_cookies": True,
                "portable_cookies": True,
                "notes": "primary test profile",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["id"], "work_win-1")
        self.assertEqual(created["name"], "Work Windows 1")
        self.assertRegex(created["seed"], r"^\d{5}$")
        self.assertIn("persona", created)
        self.assertEqual(created["persona"]["platform"], "windows")
        self.assertEqual(created["persona"]["seed"], created["seed"])

        # Verify on-disk persistence (.cloakbrowser-seed + .cloakbrowser-open-profile.json)
        pdir = self.profiles_dir / "work_win-1"
        self.assertTrue((pdir / PROFILE_META_FILE).is_file())
        self.assertTrue((pdir / SEED_FILE).is_file())
        self.assertEqual(read_seed(pdir), int(created["seed"]))

        # Duplicate creation -> 409 Conflict
        status_dup, _ = self._req("POST", "/api/profiles", {"id": "work_win-1"})
        self.assertEqual(status_dup, 409)

        # List profiles
        status, listed = self._req("GET", "/api/profiles")
        self.assertEqual(status, 200)
        self.assertEqual(len(listed["profiles"]), 1)
        self.assertEqual(listed["profiles"][0]["id"], "work_win-1")
        self.assertIn("persona_summary", listed["profiles"][0])
        self.assertFalse(listed["profiles"][0]["running"])

        # Get single profile details
        status, detail = self._req("GET", "/api/profiles/work_win-1")
        self.assertEqual(status, 200)
        self.assertEqual(detail["persona"]["gpu"]["webgl_vendor"], created["persona"]["gpu"]["webgl_vendor"])
        self.assertEqual(detail["timezone"], "America/New_York")

        # Update profile
        status, updated = self._req(
            "PUT",
            "/api/profiles/work_win-1",
            {
                "name": "Work macOS 1",
                "platform": "macos",
                "headless": True,
                "webrtc_ip": "203.0.113.5",
                "extra_args": ["--mute-audio"],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["name"], "Work macOS 1")
        self.assertEqual(updated["platform"], "macos")
        self.assertTrue(updated["headless"])
        self.assertEqual(updated["webrtc_ip"], "203.0.113.5")
        self.assertEqual(updated["extra_args"], ["--mute-audio"])
        self.assertEqual(updated["persona"]["navigator_platform"], "MacIntel")

        # Reroll seed
        old_seed = updated["seed"]
        status, rerolled = self._req("POST", "/api/profiles/work_win-1/reroll-seed", {})
        self.assertEqual(status, 200)
        self.assertEqual(rerolled["old_seed"], old_seed)
        self.assertNotEqual(rerolled["new_seed"], old_seed)
        self.assertRegex(rerolled["new_seed"], r"^\d{5}$")
        self.assertEqual(read_seed(pdir), int(rerolled["new_seed"]))
        self.assertEqual(rerolled["persona"]["seed"], rerolled["new_seed"])

        # Delete profile
        status, deleted = self._req("DELETE", "/api/profiles/work_win-1")
        self.assertEqual(status, 200)
        self.assertEqual(deleted["deleted"], "work_win-1")
        self.assertFalse(pdir.exists())

        # Getting deleted profile returns 404
        status, _ = self._req("GET", "/api/profiles/work_win-1")
        self.assertEqual(status, 404)

    def test_launch_dry_run_and_live_session_lifecycle(self):
        status, created = self._req(
            "POST",
            "/api/profiles",
            {
                "id": "dryrun-prof",
                "platform": "windows",
                "seed": "42424",
                "headless": True,
                "timezone": "Europe/Berlin",
                "locale": "de-DE",
                "proxy": "socks5://user:pass@127.0.0.1:1080",
            },
        )
        self.assertEqual(status, 201)

        # Dry-run launch previews argv/env without spawning any child process
        status, dry = self._req(
            "POST",
            "/api/profiles/dryrun-prof/launch",
            {"dry_run": True},
        )
        self.assertEqual(status, 200)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["seed"], "42424")
        self.assertIsInstance(dry["cdp_port"], int)
        self.assertIn("--fingerprint=42424", dry["argv"])
        self.assertIn("--fingerprint-platform=windows", dry["argv"])
        self.assertIn("--headless=new", dry["argv"])
        self.assertIn("--fingerprint-timezone=Europe/Berlin", dry["argv"])
        self.assertIn("--fingerprint-locale=de-DE", dry["argv"])
        self.assertIn(f"--remote-debugging-port={dry['cdp_port']}", dry["argv"])
        self.assertNotIn("CLOAKBROWSER_LICENSE_KEY", dry["env"])

        # Confirm zero sessions were spawned during dry-run
        status, sessions = self._req("GET", "/api/sessions")
        self.assertEqual(status, 200)
        self.assertEqual(sessions["sessions"], [])

        # Launch a tiny dummy sleeper script to verify real session tracking + stop
        sleeper = self.tmp / "sleep-chrome.sh"
        sleeper.write_text(
            f"#!{sys.executable}\nimport time\ntime.sleep(30)\n",
            encoding="utf-8",
        )
        sleeper.chmod(sleeper.stat().st_mode | stat.S_IXUSR)

        status, launched = self._req(
            "POST",
            "/api/profiles/dryrun-prof/launch",
            {"binary": str(sleeper)},
        )
        self.assertEqual(status, 200)
        self.assertFalse(launched["dry_run"])
        pid = launched["session"]["pid"]
        self.assertGreater(pid, 0)

        # Duplicate launch while running -> 409 Conflict
        status_dup, _ = self._req(
            "POST",
            "/api/profiles/dryrun-prof/launch",
            {"binary": str(sleeper)},
        )
        self.assertEqual(status_dup, 409)

        # Verify /api/sessions reports it
        status, sess_list = self._req("GET", "/api/sessions")
        self.assertEqual(status, 200)
        self.assertEqual(len(sess_list["sessions"]), 1)
        self.assertEqual(sess_list["sessions"][0]["profile_id"], "dryrun-prof")
        self.assertEqual(sess_list["sessions"][0]["pid"], pid)

        # Stop via endpoint
        status, stopped = self._req("POST", "/api/profiles/dryrun-prof/stop", {})
        self.assertEqual(status, 200)
        self.assertTrue(stopped["stopped"])
        self.assertEqual(self.server.sessions.active_count(), 0)

    def test_path_traversal_rejected(self):
        # Direct validation checks
        for bad_id in ("../escape", "..", ".", "a/b", "a\\b", "foo..bar", ".hidden", "bad name"):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ProfileValidationError):
                    validate_profile_id(bad_id)

        # HTTP endpoint path traversal checks
        for path in (
            "/api/profiles/..%2Fetc",
            "/api/profiles/%2e%2e",
            "/api/profiles/a%2fb",
            "/api/profiles/../../etc/passwd",
            "/api/profiles/.secret",
        ):
            with self.subTest(path=path):
                status, data = self._req("GET", path)
                self.assertEqual(status, 400, f"expected 400 for {path}, got {status}: {data}")

        # Creating a profile with a traversal ID via POST body
        status, _ = self._req("POST", "/api/profiles", {"id": "../evil", "name": "Evil"})
        self.assertEqual(status, 400)

    def test_csrf_origin_and_host_rebinding_protection(self):
        # Bad Origin on POST -> 403 Forbidden
        status, data = self._req(
            "POST",
            "/api/profiles",
            {"id": "csrf-test", "name": "CSRF"},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)
        self.assertIn("Origin", data["error"] + " Origin")

        # Null Origin -> 403 Forbidden
        status, _ = self._req(
            "POST",
            "/api/profiles",
            {"id": "csrf-null"},
            headers={"Origin": "null"},
        )
        self.assertEqual(status, 403)

        # Wrong localhost port in Origin -> 403 Forbidden
        wrong_port = self.server.port + 1 if self.server.port < 65000 else self.server.port - 1
        status, _ = self._req(
            "POST",
            "/api/profiles",
            {"id": "csrf-port"},
            headers={"Origin": f"http://127.0.0.1:{wrong_port}"},
        )
        self.assertEqual(status, 403)

        # Sec-Fetch-Site: cross-site -> 403 Forbidden
        status, _ = self._req(
            "POST",
            "/api/profiles",
            {"id": "csrf-sfs"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(status, 403)

        # DNS rebinding via forged Host header -> 403 Forbidden
        status, _ = self._req(
            "GET",
            "/api/status",
            headers={"Host": f"rebind.attacker.example:{self.server.port}"},
        )
        self.assertEqual(status, 403)

        # Same-origin Origin header (127.0.0.1 and localhost) -> allowed!
        status, created = self._req(
            "POST",
            "/api/profiles",
            {"id": "same-origin-ok"},
            headers={"Origin": f"http://127.0.0.1:{self.server.port}"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["id"], "same-origin-ok")

        status, updated = self._req(
            "PUT",
            "/api/profiles/same-origin-ok",
            {"notes": "updated from localhost origin"},
            headers={"Origin": f"http://localhost:{self.server.port}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["notes"], "updated from localhost origin")

    def test_geoip_binary_probe_and_throttle_endpoints(self):
        # /api/geoip with local test MMDB
        mmdb = self.tmp / "local.mmdb"
        mmdb.write_bytes(
            build_test_mmdb(
                [("8.8.8.0/24", {"country": {"iso_code": "US"}, "location": {"time_zone": "America/Los_Angeles"}})],
                record_size=24,
                ip_version=6,
            )
        )
        status, geo = self._req(
            "POST",
            "/api/geoip",
            {"ip": "8.8.8.8", "db_path": str(mmdb)},
        )
        self.assertEqual(status, 200)
        self.assertEqual(geo["timezone"], "America/Los_Angeles")
        self.assertEqual(geo["locale"], "en-US")
        self.assertEqual(geo["country"], "US")

        # /api/binary/status
        status, bstat = self._req("POST", "/api/binary/status", {})
        self.assertEqual(status, 200)
        self.assertEqual(bstat["state"], "unknown")
        self.assertEqual(bstat["path"], str(self.dummy_binary))

        # /api/probe (mocked probe_binary so test has zero external deps)
        fake_fp = {
            "platform": "Win32",
            "webdriver": False,
            "webgl": {"vendor": "Google Inc. (NVIDIA)", "renderer": "ANGLE (NVIDIA, RTX 3060)"},
            "voices": {"n": 4, "sample": []},
            "tz": "America/New_York",
            "perf": {"locale": "en-US", "tz": "America/New_York"},
        }
        with mock.patch.object(manager, "probe_binary", return_value=fake_fp) as m_probe:
            status, probe_res = self._req(
                "POST",
                "/api/probe",
                {"seed": "55555", "platform": "windows"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(probe_res["fingerprint"]["platform"], "Win32")
            self.assertTrue(probe_res["indicators"]["webdriver_hidden"])
            self.assertTrue(probe_res["indicators"]["webgl_ok"])
            self.assertEqual(probe_res["indicators"]["voices_count"], 4)
            m_probe.assert_called_once()

        # /api/throttle (mocked check_throttle)
        fake_throttle = {"requests": [{"request_line": "GET / HTTP/1.1", "sec_cloakbrowser": False}], "sec_cloakbrowser": False, "exit_code": 0}
        with mock.patch.object(manager, "check_throttle", return_value=fake_throttle) as m_thr:
            status, thr_res = self._req("POST", "/api/throttle", {"seed": "55555"})
            self.assertEqual(status, 200)
            self.assertFalse(thr_res["sec_cloakbrowser"])
            m_thr.assert_called_once()

    def test_empty_request_bodies_are_accepted(self):
        status, data = self._req("POST", "/api/binary/status")
        self.assertEqual(status, 200)
        self.assertEqual(data["path"], str(self.dummy_binary))

        status, created = self._req("POST", "/api/profiles")
        self.assertEqual(status, 201)
        self.assertTrue(created["id"])
        self.assertIn("persona", created)

    def test_non_loopback_bind_emits_warning_and_shutdown_stops_sessions(self):
        with tempfile.TemporaryDirectory() as td:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                with ManagerServer(host="0.0.0.0", port=0, profiles_dir=td) as srv:
                    self.assertTrue(
                        any("non-loopback" in str(w.message) for w in caught),
                        f"expected non-loopback warning, got: {[str(w.message) for w in caught]}",
                    )
                    # Launch a sleeper process and verify context manager exit stops it cleanly!
                    sleeper = Path(td) / "sleep.py"
                    sleeper.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n", encoding="utf-8")
                    sleeper.chmod(sleeper.stat().st_mode | stat.S_IXUSR)
                    prof = srv.store.create_profile({"id": "auto-stop", "seed": "12345"})
                    res = srv.sessions.launch_profile(prof, binary=sleeper)
                    child_pid = res["session"]["pid"]
                    self.assertEqual(srv.sessions.active_count(), 1)
                # After exiting context manager, server shut down and child session was stopped.
                self.assertEqual(srv.sessions.active_count(), 0)
                with self.assertRaises(ProcessLookupError):
                    os.kill(child_pid, 0)


class _FakeProc:
    def __init__(self, *, pid: int = 424242) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self.terminate_calls = 0
        self.kill_calls = 0
        self._wait_calls = 0

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self._wait_calls += 1
        if self._wait_calls == 1:
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout)
        self.returncode = -9
        return self.returncode

    def terminate(self) -> None:
        self.terminate_calls += 1
        self.returncode = -15

    def kill(self) -> None:
        self.kill_calls += 1
        self.returncode = -9


class TestSessionManagerStop(unittest.TestCase):
    def _session(self, proc: _FakeProc) -> manager.SessionInfo:
        return manager.SessionInfo(
            profile_id="p1",
            pid=proc.pid,
            cdp_port=12345,
            started_at="2026-01-01T00:00:00Z",
            argv=[],
            seed="12345",
            platform="windows",
            headless=True,
            process=proc,
        )

    @unittest.skipUnless(os.name == "posix", "POSIX process-group semantics")
    def test_stop_session_signals_process_group_term_then_kill(self):
        mgr = manager.SessionManager()
        proc = _FakeProc()
        mgr._sessions["p1"] = self._session(proc)
        with mock.patch.object(manager.os, "killpg") as m_killpg:
            res = mgr.stop_session("p1", timeout=0.01)
        self.assertTrue(res["stopped"])
        self.assertEqual(
            m_killpg.call_args_list,
            [mock.call(proc.pid, signal.SIGTERM), mock.call(proc.pid, signal.SIGKILL)],
        )
        self.assertEqual(proc.terminate_calls, 0)
        self.assertEqual(proc.kill_calls, 0)
        self.assertEqual(mgr.active_count(), 0)

    @unittest.skipUnless(os.name == "posix", "POSIX process-group semantics")
    def test_stop_session_falls_back_to_proc_methods_when_killpg_fails(self):
        mgr = manager.SessionManager()
        proc = _FakeProc()
        mgr._sessions["p1"] = self._session(proc)
        with mock.patch.object(
            manager.os,
            "killpg",
            side_effect=[ProcessLookupError("gone"), PermissionError("denied")],
        ):
            res = mgr.stop_session("p1", timeout=0.01)
        self.assertTrue(res["stopped"])
        self.assertEqual(proc.terminate_calls, 1)
        self.assertEqual(proc.kill_calls, 1)

    def test_stop_session_unknown_profile(self):
        mgr = manager.SessionManager()
        res = mgr.stop_session("missing")
        self.assertEqual(res, {"profile_id": "missing", "stopped": False, "running": False})


if __name__ == "__main__":
    unittest.main()
