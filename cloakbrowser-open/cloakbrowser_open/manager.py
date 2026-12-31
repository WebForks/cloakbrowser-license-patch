"""Local Profile & Session Manager server (zero external dependencies).

Provides a localhost-bound REST API and offline single-file web UI for managing
isolated CloakBrowser profiles, persistent 5-digit fingerprint seeds, running
Chromium sessions with CDP tab inspection, offline binary patching, fingerprint
probing, throttle header checks, and local MMDB GeoIP lookups.
"""

from __future__ import annotations

import argparse
import datetime
import http.server
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
import uuid
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__
from .geoip import DEFAULT_MMDB_PATH, resolve_proxy_geo
from .launcher import LaunchConfig, prepare_launch
from .patcher import BACKUP_SUFFIX, Inspection, PatchError, apply_patch, inspect, revert_patch
from .persona import generate_persona, persona_summary
from .probe import probe_binary
from .profiles import (
    SEED_MAX,
    SEED_MIN,
    generate_seed,
    read_seed,
    write_seed,
)
from .throttle import check_throttle

PROFILE_META_FILE = ".cloakbrowser-open-profile.json"
DEFAULT_PROFILES_DIR = Path.home() / ".cloakbrowser-open" / "profiles"
UI_HTML_PATH = Path(__file__).resolve().parent / "data" / "manager_ui.html"

VALID_PLATFORMS = ("windows", "macos", "linux")
SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_REQUEST_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class ManagerError(RuntimeError):
    """Base error with an associated HTTP status code."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class ProfileValidationError(ManagerError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status=400)


class ProfileNotFoundError(ManagerError):
    def __init__(self, profile_id: str) -> None:
        super().__init__(f"profile not found: {profile_id!r}", status=404)


class ProfileConflictError(ManagerError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status=409)


def _utc_now_iso() -> str:
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def validate_profile_id(profile_id: str) -> str:
    """Strictly validate a profile slug (alphanumeric, ``-``, ``_``; no traversal)."""
    if not isinstance(profile_id, str) or not profile_id:
        raise ProfileValidationError("profile id must be a non-empty string")
    if (
        "/" in profile_id
        or "\\" in profile_id
        or "\x00" in profile_id
        or ".." in profile_id
        or not SLUG_RE.fullmatch(profile_id)
    ):
        raise ProfileValidationError(
            f"invalid profile id {profile_id!r}: use 1-64 ASCII letters, digits, '-' or '_'"
        )
    return profile_id


def slugify_name(name: str) -> str:
    """Convert a display name into a valid profile slug."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", name.strip().lower()).strip("-_")
    if not cleaned:
        raise ProfileValidationError("cannot derive a valid profile id from name")
    return validate_profile_id(cleaned[:64])


def _parse_seed(raw: Any) -> int:
    if isinstance(raw, bool):
        raise ProfileValidationError(f"seed must be an integer in {SEED_MIN}..{SEED_MAX}")
    try:
        value = int(str(raw).strip())
    except (ValueError, TypeError) as exc:
        raise ProfileValidationError(
            f"seed must be an integer in {SEED_MIN}..{SEED_MAX}"
        ) from exc
    if not SEED_MIN <= value <= SEED_MAX:
        raise ProfileValidationError(f"seed must be in {SEED_MIN}..{SEED_MAX}")
    return value


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None


def _opt_int(value: Any, field_name: str, *, min_val: int = 1, max_val: int = 65535) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ProfileValidationError(f"{field_name} must be an integer")
    try:
        n = int(value)
    except (ValueError, TypeError) as exc:
        raise ProfileValidationError(f"{field_name} must be an integer") from exc
    if not (min_val <= n <= max_val):
        raise ProfileValidationError(
            f"{field_name} must be between {min_val} and {max_val}"
        )
    return n


def _str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if not isinstance(value, list):
        raise ProfileValidationError(f"{field_name} must be a list of strings")
    result: list[str] = []
    for item in value:
        s = str(item).strip()
        if s:
            result.append(s)
    return result


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex}.tmp"
    encoded = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


class ProfileStore:
    """Persistent disk store for isolated CloakBrowser profiles."""

    def __init__(self, profiles_dir: str | os.PathLike[str] | None = None) -> None:
        self.profiles_dir = Path(profiles_dir or DEFAULT_PROFILES_DIR).expanduser().resolve()
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def profile_dir(self, profile_id: str) -> Path:
        slug = validate_profile_id(profile_id)
        candidate = (self.profiles_dir / slug).resolve()
        if candidate.parent != self.profiles_dir:
            raise ProfileValidationError(f"path traversal rejected for profile id {profile_id!r}")
        return candidate

    def _meta_path(self, profile_id: str) -> Path:
        return self.profile_dir(profile_id) / PROFILE_META_FILE

    def _normalize_profile_dict(
        self,
        slug: str,
        raw: dict[str, Any],
        *,
        existing: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        base = dict(existing or {})
        now = _utc_now_iso()

        name = _opt_str(raw.get("name")) if "name" in raw else base.get("name")
        if not name:
            name = slug

        platform = str(raw.get("platform", base.get("platform", "windows"))).strip().lower()
        if platform not in VALID_PLATFORMS:
            raise ProfileValidationError(
                f"unsupported platform {platform!r}: choose one of {', '.join(VALID_PLATFORMS)}"
            )

        if "seed" in raw and raw["seed"] is not None and str(raw["seed"]).strip() != "":
            seed_val = _parse_seed(raw["seed"])
        elif base.get("seed") is not None:
            seed_val = _parse_seed(base["seed"])
        else:
            seed_val = generate_seed()

        def pick_opt_str(key: str) -> str | None:
            if key in raw:
                return _opt_str(raw[key])
            return _opt_str(base.get(key))

        def pick_bool(key: str, default: bool = False) -> bool:
            if key in raw:
                val = raw[key]
                if isinstance(val, bool):
                    return val
                if isinstance(val, str):
                    return val.strip().lower() in ("1", "true", "yes", "on")
                return bool(val)
            return bool(base.get(key, default))

        screen_width = (
            _opt_int(raw["screen_width"], "screen_width", min_val=200, max_val=16384)
            if "screen_width" in raw
            else base.get("screen_width")
        )
        screen_height = (
            _opt_int(raw["screen_height"], "screen_height", min_val=200, max_val=16384)
            if "screen_height" in raw
            else base.get("screen_height")
        )

        extensions = (
            _str_list(raw["extensions"], "extensions")
            if "extensions" in raw
            else list(base.get("extensions") or [])
        )
        extra_args = (
            _str_list(raw["extra_args"], "extra_args")
            if "extra_args" in raw
            else list(base.get("extra_args") or [])
        )
        url = (
            _opt_str(raw["url"]) or "about:blank"
            if "url" in raw
            else (base.get("url") or "about:blank")
        )
        notes = (
            str(raw["notes"]) if "notes" in raw and raw["notes"] is not None else str(base.get("notes") or "")
        )

        return {
            "id": slug,
            "name": name,
            "platform": platform,
            "seed": str(seed_val),
            "headless": pick_bool("headless", False),
            "proxy": pick_opt_str("proxy"),
            "proxy_bypass": pick_opt_str("proxy_bypass"),
            "timezone": pick_opt_str("timezone"),
            "locale": pick_opt_str("locale"),
            "screen_width": screen_width,
            "screen_height": screen_height,
            "windows_fonts_dir": pick_opt_str("windows_fonts_dir"),
            "webrtc_ip": pick_opt_str("webrtc_ip"),
            "search_engine": pick_opt_str("search_engine"),
            "allow_3p_cookies": pick_bool("allow_3p_cookies", False),
            "portable_cookies": pick_bool("portable_cookies", False),
            "extensions": extensions,
            "extra_args": extra_args,
            "url": url,
            "notes": notes,
            "created_at": str(base.get("created_at") or now),
            "updated_at": now,
        }

    def _read_profile_unlocked(self, slug: str) -> dict[str, Any]:
        pdir = self.profile_dir(slug)
        meta_path = pdir / PROFILE_META_FILE
        if not meta_path.is_file():
            raise ProfileNotFoundError(slug)
        with open(meta_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ProfileValidationError(f"corrupt profile metadata for {slug!r}")
        data["id"] = slug
        disk_seed = read_seed(pdir)
        if disk_seed is not None:
            data["seed"] = str(disk_seed)
        data["profile_dir"] = str(pdir)
        return data

    def list_profiles(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self.profiles_dir.is_dir():
                return []
            profiles: list[dict[str, Any]] = []
            for entry in sorted(self.profiles_dir.iterdir(), key=lambda p: p.name.lower()):
                if not entry.is_dir() or not SLUG_RE.fullmatch(entry.name):
                    continue
                if not (entry / PROFILE_META_FILE).is_file():
                    continue
                try:
                    profiles.append(self._read_profile_unlocked(entry.name))
                except Exception:
                    continue
            return profiles

    def get_profile(self, profile_id: str) -> dict[str, Any]:
        slug = validate_profile_id(profile_id)
        with self._lock:
            return self._read_profile_unlocked(slug)

    def create_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ProfileValidationError("request body must be a JSON object")
        raw_id = payload.get("id") if "id" in payload else payload.get("slug")
        if raw_id is not None and str(raw_id).strip() != "":
            slug = validate_profile_id(str(raw_id).strip())
        elif payload.get("name"):
            slug = slugify_name(str(payload["name"]))
        else:
            slug = f"profile-{uuid.uuid4().hex[:8]}"

        with self._lock:
            pdir = self.profile_dir(slug)
            meta_path = pdir / PROFILE_META_FILE
            if meta_path.exists():
                raise ProfileConflictError(f"profile already exists: {slug!r}")
            record = self._normalize_profile_dict(slug, payload)
            pdir.mkdir(parents=True, exist_ok=True)
            write_seed(pdir, int(record["seed"]))
            _atomic_write_json(meta_path, record)
            return self._read_profile_unlocked(slug)

    def update_profile(self, profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ProfileValidationError("request body must be a JSON object")
        slug = validate_profile_id(profile_id)
        with self._lock:
            existing = self._read_profile_unlocked(slug)
            updated = self._normalize_profile_dict(slug, payload, existing=existing)
            pdir = self.profile_dir(slug)
            write_seed(pdir, int(updated["seed"]))
            _atomic_write_json(pdir / PROFILE_META_FILE, updated)
            return self._read_profile_unlocked(slug)

    def reroll_seed(self, profile_id: str) -> tuple[dict[str, Any], str]:
        slug = validate_profile_id(profile_id)
        with self._lock:
            existing = self._read_profile_unlocked(slug)
            old_seed = str(existing.get("seed") or "")
            new_seed = generate_seed()
            for _ in range(8):
                if str(new_seed) != old_seed:
                    break
                new_seed = generate_seed()
            updated = self._normalize_profile_dict(
                slug, {"seed": new_seed}, existing=existing
            )
            pdir = self.profile_dir(slug)
            write_seed(pdir, new_seed)
            _atomic_write_json(pdir / PROFILE_META_FILE, updated)
            return self._read_profile_unlocked(slug), old_seed

    def delete_profile(self, profile_id: str) -> None:
        slug = validate_profile_id(profile_id)
        with self._lock:
            pdir = self.profile_dir(slug)
            if not (pdir / PROFILE_META_FILE).is_file():
                raise ProfileNotFoundError(slug)
            shutil.rmtree(pdir)


@dataclass
class SessionInfo:
    profile_id: str
    pid: int
    cdp_port: int
    started_at: str
    argv: list[str]
    seed: str
    platform: str
    headless: bool
    process: subprocess.Popen[Any]

    def to_dict(self, *, tabs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        alive = self.process.poll() is None
        data: dict[str, Any] = {
            "profile_id": self.profile_id,
            "pid": self.pid,
            "cdp_port": self.cdp_port,
            "cdp_url": f"http://127.0.0.1:{self.cdp_port}",
            "started_at": self.started_at,
            "seed": self.seed,
            "platform": self.platform,
            "headless": self.headless,
            "running": alive,
            "argv": list(self.argv),
        }
        if tabs is not None:
            data["tabs"] = tabs
        return data


def _allocate_free_port(exclude: set[int]) -> int:
    for _ in range(32):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in exclude:
            return port
    raise RuntimeError("unable to allocate a free localhost CDP port")


def query_cdp_tabs(cdp_port: int, *, timeout: float = 0.75) -> list[dict[str, Any]]:
    """Fetch open CDP targets from ``http://127.0.0.1:<cdp_port>/json``."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{int(cdp_port)}/json", timeout=timeout) as resp:
            raw = json.loads(resp.read(1 << 20).decode("utf-8", errors="replace"))
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    tabs: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        tabs.append(
            {
                "id": item.get("id", ""),
                "type": item.get("type", ""),
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "webSocketDebuggerUrl": item.get("webSocketDebuggerUrl", ""),
            }
        )
    return tabs


class SessionManager:
    """Supervises launched Chromium child processes and tracks CDP ports."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, SessionInfo] = {}

    @staticmethod
    def _signal_process(proc: subprocess.Popen[Any], *, force: bool = False) -> None:
        """Signal the whole process group on POSIX, falling back to the leader."""
        if os.name == "posix":
            sig = signal.SIGKILL if force else signal.SIGTERM
            try:
                os.killpg(proc.pid, sig)
                return
            except (ProcessLookupError, PermissionError, OSError):
                pass
        try:
            if force:
                proc.kill()
            else:
                proc.terminate()
        except OSError:
            pass

    def _reap_locked(self) -> None:
        dead = [
            pid_key
            for pid_key, sess in self._sessions.items()
            if sess.process.poll() is not None
        ]
        for key in dead:
            self._sessions.pop(key, None)

    def get_session(
        self, profile_id: str, *, include_tabs: bool = False
    ) -> dict[str, Any] | None:
        with self._lock:
            self._reap_locked()
            sess = self._sessions.get(profile_id)
            if sess is None:
                return None
            cdp_port = sess.cdp_port
            snapshot = sess
        tabs = query_cdp_tabs(cdp_port) if include_tabs else None
        return snapshot.to_dict(tabs=tabs)

    def list_sessions(self, *, include_tabs: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            self._reap_locked()
            items = list(self._sessions.values())
        result: list[dict[str, Any]] = []
        for sess in items:
            tabs = query_cdp_tabs(sess.cdp_port) if include_tabs else None
            result.append(sess.to_dict(tabs=tabs))
        return result

    def active_count(self) -> int:
        with self._lock:
            self._reap_locked()
            return len(self._sessions)

    def launch_profile(
        self,
        profile: dict[str, Any],
        *,
        binary: str | os.PathLike[str],
        dry_run: bool = False,
        headless_override: bool | None = None,
        url_override: str | None = None,
        cdp_port: int | None = None,
    ) -> dict[str, Any]:
        profile_id = str(profile["id"])
        binary_path = Path(binary)
        if not binary_path.is_file():
            raise ManagerError(f"binary not found: {binary_path}", status=400)

        with self._lock:
            self._reap_locked()
            if not dry_run and profile_id in self._sessions:
                raise ProfileConflictError(
                    f"profile {profile_id!r} already has an active session (pid={self._sessions[profile_id].pid})"
                )
            used_ports = {s.cdp_port for s in self._sessions.values()}
            port = (
                int(cdp_port)
                if cdp_port is not None
                else _allocate_free_port(used_ports)
            )

            headless = (
                bool(headless_override)
                if headless_override is not None
                else bool(profile.get("headless", False))
            )
            url = url_override if url_override else str(profile.get("url") or "about:blank")

            config = LaunchConfig(
                binary=binary_path,
                profile_dir=Path(profile["profile_dir"]),
                platform=str(profile.get("platform") or "windows"),
                seed=str(profile["seed"]),
                headless=headless,
                no_sandbox=True,
                remote_debugging_port=port,
                screen_width=profile.get("screen_width"),
                screen_height=profile.get("screen_height"),
                url=url,
                windows_fonts_dir=profile.get("windows_fonts_dir"),
                proxy=profile.get("proxy"),
                proxy_bypass=profile.get("proxy_bypass"),
                timezone=profile.get("timezone"),
                locale=profile.get("locale"),
                extensions=list(profile.get("extensions") or []),
                webrtc_ip=profile.get("webrtc_ip"),
                search_engine=profile.get("search_engine"),
                allow_3p_cookies=bool(profile.get("allow_3p_cookies", False)),
                portable_cookies=bool(profile.get("portable_cookies", False)),
                extra_args=list(profile.get("extra_args") or []),
            )
            argv, env, seed = prepare_launch(config)
            env.pop("CLOAKBROWSER_LICENSE_KEY", None)

            if dry_run:
                return {
                    "dry_run": True,
                    "profile_id": profile_id,
                    "seed": seed,
                    "platform": config.platform,
                    "headless": headless,
                    "cdp_port": port,
                    "argv": argv,
                    "env": env,
                }

            proc = subprocess.Popen(
                argv,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            info = SessionInfo(
                profile_id=profile_id,
                pid=proc.pid,
                cdp_port=port,
                started_at=_utc_now_iso(),
                argv=argv,
                seed=seed,
                platform=config.platform,
                headless=headless,
                process=proc,
            )
            self._sessions[profile_id] = info
            return {
                "dry_run": False,
                "session": info.to_dict(tabs=[]),
            }

    def stop_session(self, profile_id: str, *, timeout: float = 5.0) -> dict[str, Any]:
        with self._lock:
            self._reap_locked()
            sess = self._sessions.pop(profile_id, None)
        if sess is None:
            return {
                "profile_id": profile_id,
                "stopped": False,
                "running": False,
            }
        proc = sess.process
        if proc.poll() is None:
            self._signal_process(proc, force=False)
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                self._signal_process(proc, force=True)
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
            except OSError:
                pass
        return {
            "profile_id": profile_id,
            "stopped": True,
            "running": False,
            "pid": sess.pid,
            "exit_code": proc.returncode,
        }

    def stop_all(self, *, timeout: float = 5.0) -> None:
        with self._lock:
            ids = list(self._sessions.keys())
        for pid_key in ids:
            self.stop_session(pid_key, timeout=timeout)


def _inspection_to_dict(result: Inspection) -> dict[str, Any]:
    backup = result.path.with_name(result.path.name + BACKUP_SUFFIX)
    return {
        "path": str(result.path),
        "sha256": result.sha256,
        "state": result.state,
        "ok": result.ok,
        "build": result.target.build if result.target else None,
        "reason": result.reason,
        "sites": list(result.sites),
        "backup_exists": backup.is_file(),
    }


def _extract_probe_indicators(fingerprint: dict[str, Any]) -> dict[str, Any]:
    webgl = fingerprint.get("webgl")
    webgl_vendor = webgl.get("vendor") if isinstance(webgl, dict) else None
    webgl_renderer = webgl.get("renderer") if isinstance(webgl, dict) else None
    webgl_ok = bool(
        webgl_renderer
        and isinstance(webgl_renderer, str)
        and "SwiftShader" not in webgl_renderer
    )
    voices = fingerprint.get("voices")
    voices_count = voices.get("n") if isinstance(voices, dict) else None
    webdriver = fingerprint.get("webdriver")
    perf = fingerprint.get("perf") if isinstance(fingerprint.get("perf"), dict) else {}
    return {
        "webdriver": webdriver,
        "webdriver_hidden": webdriver is False,
        "webgl_vendor": webgl_vendor,
        "webgl_renderer": webgl_renderer,
        "webgl_ok": webgl_ok,
        "webgpu": fingerprint.get("webgpu"),
        "voices_count": voices_count,
        "platform": fingerprint.get("platform"),
        "hardware_concurrency": fingerprint.get("hardwareConcurrency"),
        "device_memory": fingerprint.get("deviceMemory"),
        "timezone": fingerprint.get("tz") or perf.get("tz"),
        "locale": perf.get("locale"),
    }


class _ManagerHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[http.server.BaseHTTPRequestHandler],
        manager: ManagerServer,
    ) -> None:
        self.manager = manager
        super().__init__(server_address, handler_cls)


class _ManagerRequestHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _ManagerHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if self.server.manager.verbose:
            super().log_message(format, *args)

    # ------------------------------------------------------------------
    # Security validation (Host + Origin CSRF/DNS-rebinding protection)
    # ------------------------------------------------------------------

    def _allowed_hosts(self) -> set[str]:
        mgr = self.server.manager
        port = mgr.port
        hosts = {
            f"127.0.0.1:{port}",
            f"localhost:{port}",
            f"[::1]:{port}",
        }
        if port == 80:
            hosts.update({"127.0.0.1", "localhost", "[::1]"})
        bound = mgr.host
        if bound not in LOOPBACK_HOSTS and bound not in ("0.0.0.0", "::"):
            formatted = f"[{bound}]" if ":" in bound else bound
            hosts.add(f"{formatted}:{port}")
            if port == 80:
                hosts.add(formatted)
        return hosts

    def _allowed_origins(self) -> set[str]:
        mgr = self.server.manager
        port = mgr.port
        origins = {
            f"http://127.0.0.1:{port}",
            f"http://localhost:{port}",
            f"http://[::1]:{port}",
        }
        if port == 80:
            origins.update({"http://127.0.0.1", "http://localhost", "http://[::1]"})
        bound = mgr.host
        if bound not in LOOPBACK_HOSTS and bound not in ("0.0.0.0", "::"):
            formatted = f"[{bound}]" if ":" in bound else bound
            origins.add(f"http://{formatted}:{port}")
            if port == 80:
                origins.add(f"http://{formatted}")
        return origins

    def _check_security(self, *, mutating: bool) -> bool:
        host_header = (self.headers.get("Host") or "").strip().lower()
        mgr = self.server.manager
        if mgr.host in LOOPBACK_HOSTS:
            if host_header not in self._allowed_hosts():
                self._send_json(
                    403,
                    {"error": f"Forbidden: invalid Host header {host_header!r}"},
                )
                return False
        else:
            # Even when bound to 0.0.0.0, require a valid host header with matching port.
            if not host_header:
                self._send_json(403, {"error": "Forbidden: missing Host header"})
                return False
            parsed_host = urllib.parse.urlsplit(f"http://{host_header}")
            req_port = parsed_host.port or 80
            if req_port != mgr.port:
                self._send_json(
                    403,
                    {"error": f"Forbidden: Host port mismatch ({host_header!r})"},
                )
                return False

        if mutating:
            origin = self.headers.get("Origin")
            if origin is not None:
                norm_origin = origin.strip().rstrip("/").lower()
                if mgr.host in LOOPBACK_HOSTS:
                    if norm_origin not in self._allowed_origins():
                        self._send_json(
                            403,
                            {"error": f"Forbidden: cross-origin request rejected ({origin!r})"},
                        )
                        return False
                else:
                    expected_origin = f"http://{host_header}"
                    if (
                        norm_origin not in self._allowed_origins()
                        and norm_origin != expected_origin
                    ):
                        self._send_json(
                            403,
                            {"error": f"Forbidden: cross-origin request rejected ({origin!r})"},
                        )
                        return False

            sec_fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if sec_fetch_site == "cross-site":
                self._send_json(
                    403,
                    {"error": "Forbidden: cross-site request rejected"},
                )
                return False

        return True

    # ------------------------------------------------------------------
    # Response & body helpers
    # ------------------------------------------------------------------

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Connection", "close")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(
            status,
            body,
            "application/json; charset=utf-8",
            extra_headers={"Cache-Control": "no-store"},
        )

    def _read_json_body(self, *, optional: bool = False) -> dict[str, Any]:
        """Parse a JSON object body; missing or empty bodies yield ``{}``.

        ``optional`` is kept for callers that document an optional body; each
        endpoint validates any fields it genuinely requires.
        """
        _ = optional
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return {}
        try:
            length = int(length_header)
        except ValueError as exc:
            raise ManagerError("invalid Content-Length header", status=400) from exc
        if length < 0 or length > MAX_REQUEST_BODY_BYTES:
            raise ManagerError(
                f"request body exceeds limit ({MAX_REQUEST_BODY_BYTES} bytes)",
                status=413,
            )
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        if not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ManagerError(f"invalid JSON payload: {exc}", status=400) from exc
        if not isinstance(data, dict):
            raise ManagerError("JSON payload must be an object", status=400)
        return data

    # ------------------------------------------------------------------
    # Routing helpers
    # ------------------------------------------------------------------

    def _parse_profile_route(self, raw_path: str) -> tuple[str, str | None] | None:
        """Parse ``/api/profiles/<id>[/<action>]``, rejecting traversal attempts."""
        prefix = "/api/profiles/"
        if not raw_path.startswith(prefix):
            return None
        rest = raw_path[len(prefix) :]
        if not rest:
            return None
        parts = rest.split("/")
        if len(parts) == 1:
            profile_id = urllib.parse.unquote(parts[0])
            validate_profile_id(profile_id)
            return profile_id, None
        if len(parts) == 2 and parts[1] in ("reroll-seed", "launch", "stop"):
            profile_id = urllib.parse.unquote(parts[0])
            validate_profile_id(profile_id)
            return profile_id, parts[1]
        # Multi-segment paths under /api/profiles/ (e.g. ../etc/passwd) are traversal attempts.
        raise ProfileValidationError(f"invalid profile path: {raw_path!r}")

    def _enrich_profile(
        self,
        profile: dict[str, Any],
        *,
        full_persona: bool = False,
        include_tabs: bool = False,
    ) -> dict[str, Any]:
        mgr = self.server.manager
        out = dict(profile)
        session = mgr.sessions.get_session(profile["id"], include_tabs=include_tabs)
        out["running"] = session is not None
        out["session"] = session
        try:
            p = generate_persona(profile["seed"], profile["platform"])
            out["persona_summary"] = persona_summary(p)
            out["persona_preview"] = {
                "gpu": p["gpu"]["webgl_renderer"],
                "screen": f"{p['screen']['width']}x{p['screen']['height']}@{p['screen']['dpr']}",
                "locale": p["locale"],
                "timezone": p["timezone"],
                "hardware_concurrency": p["hardware_concurrency"],
                "device_memory": p["device_memory"],
            }
            if full_persona:
                out["persona"] = p
        except Exception as exc:
            out["persona_summary"] = f"persona unavailable: {exc}"
            if full_persona:
                out["persona"] = None
        return out

    def _resolve_binary(self, body: dict[str, Any]) -> Path:
        raw = _opt_str(body.get("binary")) or self.server.manager.binary
        if not raw:
            raise ManagerError(
                "no Chromium binary configured; supply 'binary' in request or start manager with --binary",
                status=400,
            )
        return Path(raw).expanduser()

    # ------------------------------------------------------------------
    # HTTP method dispatch
    # ------------------------------------------------------------------

    def do_GET(self) -> None:
        if not self._check_security(mutating=False):
            return
        self._dispatch("GET")

    def do_POST(self) -> None:
        if not self._check_security(mutating=True):
            return
        self._dispatch("POST")

    def do_PUT(self) -> None:
        if not self._check_security(mutating=True):
            return
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        if not self._check_security(mutating=True):
            return
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        raw_path = parsed.path
        mgr = self.server.manager

        try:
            if method == "GET" and raw_path in ("/", "/index.html"):
                html = UI_HTML_PATH.read_bytes()
                self._send_bytes(
                    200,
                    html,
                    "text/html; charset=utf-8",
                    extra_headers={
                        "Cache-Control": "no-store",
                        "Content-Security-Policy": (
                            "default-src 'self'; "
                            "script-src 'unsafe-inline'; "
                            "style-src 'unsafe-inline'; "
                            "img-src 'self' data:; "
                            "connect-src 'self'; "
                            "frame-ancestors 'none'"
                        ),
                    },
                )
                return

            if method == "GET" and raw_path == "/api/status":
                binary_status = None
                binary_exists = False
                if mgr.binary:
                    bpath = Path(mgr.binary)
                    binary_exists = bpath.is_file()
                    if binary_exists:
                        try:
                            binary_status = _inspection_to_dict(inspect(bpath))
                        except Exception as exc:  # noqa: BLE001
                            binary_status = {
                                "path": str(bpath),
                                "state": "error",
                                "ok": False,
                                "reason": str(exc),
                            }
                profiles = mgr.store.list_profiles()
                self._send_json(
                    200,
                    {
                        "version": __version__,
                        "host": mgr.host,
                        "port": mgr.port,
                        "binary": mgr.binary,
                        "binary_exists": binary_exists,
                        "binary_status": binary_status,
                        "profiles_dir": str(mgr.store.profiles_dir),
                        "profiles_count": len(profiles),
                        "active_sessions_count": mgr.sessions.active_count(),
                        "default_mmdb_path": mgr.mmdb_path or str(DEFAULT_MMDB_PATH),
                    },
                )
                return

            if raw_path == "/api/profiles":
                if method == "GET":
                    items = [
                        self._enrich_profile(p, full_persona=False, include_tabs=False)
                        for p in mgr.store.list_profiles()
                    ]
                    self._send_json(200, {"profiles": items})
                    return
                if method == "POST":
                    body = self._read_json_body()
                    created = mgr.store.create_profile(body)
                    self._send_json(
                        201,
                        self._enrich_profile(created, full_persona=True, include_tabs=False),
                    )
                    return

            if raw_path.startswith("/api/profiles/"):
                route = self._parse_profile_route(raw_path)
                if route is not None:
                    profile_id, action = route
                    if action is None:
                        if method == "GET":
                            prof = mgr.store.get_profile(profile_id)
                            self._send_json(
                                200,
                                self._enrich_profile(prof, full_persona=True, include_tabs=True),
                            )
                            return
                        if method == "PUT":
                            body = self._read_json_body()
                            updated = mgr.store.update_profile(profile_id, body)
                            self._send_json(
                                200,
                                self._enrich_profile(updated, full_persona=True, include_tabs=False),
                            )
                            return
                        if method == "DELETE":
                            # Verify profile exists before stopping/deleting.
                            mgr.store.get_profile(profile_id)
                            stop_res = mgr.sessions.stop_session(profile_id)
                            mgr.store.delete_profile(profile_id)
                            self._send_json(
                                200,
                                {
                                    "deleted": profile_id,
                                    "stopped_session": bool(stop_res.get("stopped")),
                                },
                            )
                            return
                    elif action == "reroll-seed" and method == "POST":
                        updated, old_seed = mgr.store.reroll_seed(profile_id)
                        enriched = self._enrich_profile(
                            updated, full_persona=True, include_tabs=False
                        )
                        enriched["old_seed"] = old_seed
                        enriched["new_seed"] = updated["seed"]
                        self._send_json(200, enriched)
                        return
                    elif action == "launch" and method == "POST":
                        prof = mgr.store.get_profile(profile_id)
                        body = self._read_json_body(optional=True)
                        binary = self._resolve_binary(body)
                        dry_run = bool(body.get("dry_run", False))
                        headless_override = (
                            bool(body["headless"])
                            if "headless" in body and body["headless"] is not None
                            else None
                        )
                        url_override = _opt_str(body.get("url"))
                        cdp_port = _opt_int(body.get("cdp_port"), "cdp_port")
                        result = mgr.sessions.launch_profile(
                            prof,
                            binary=binary,
                            dry_run=dry_run,
                            headless_override=headless_override,
                            url_override=url_override,
                            cdp_port=cdp_port,
                        )
                        self._send_json(200, result)
                        return
                    elif action == "stop" and method == "POST":
                        mgr.store.get_profile(profile_id)
                        result = mgr.sessions.stop_session(profile_id)
                        self._send_json(200, result)
                        return

            if method == "GET" and raw_path == "/api/sessions":
                self._send_json(
                    200, {"sessions": mgr.sessions.list_sessions(include_tabs=True)}
                )
                return

            if method == "POST" and raw_path == "/api/binary/status":
                body = self._read_json_body(optional=True)
                binary = self._resolve_binary(body)
                if body.get("save"):
                    mgr.binary = str(binary)
                result = inspect(binary)
                self._send_json(200, _inspection_to_dict(result))
                return

            if method == "POST" and raw_path == "/api/binary/patch":
                body = self._read_json_body(optional=True)
                binary = self._resolve_binary(body)
                force = bool(body.get("force", False))
                upgrade = bool(body.get("upgrade", True))
                result = apply_patch(binary, force=force, upgrade=upgrade)
                self._send_json(200, _inspection_to_dict(result))
                return

            if method == "POST" and raw_path == "/api/binary/revert":
                body = self._read_json_body(optional=True)
                binary = self._resolve_binary(body)
                sha = revert_patch(binary)
                info = _inspection_to_dict(inspect(binary))
                info["reverted_sha256"] = sha
                self._send_json(200, info)
                return

            if method == "POST" and raw_path == "/api/probe":
                body = self._read_json_body(optional=True)
                binary = self._resolve_binary(body)
                seed = str(body.get("seed") or "42424").strip()
                platform = str(body.get("platform") or "windows").strip().lower()
                if platform not in VALID_PLATFORMS:
                    raise ProfileValidationError(f"unsupported platform: {platform!r}")
                extra_args = _str_list(body.get("extra_args"), "extra_args")
                timeout = float(body.get("timeout") or 60.0)
                fingerprint = probe_binary(
                    binary,
                    seed=seed,
                    platform=platform,
                    extra_args=extra_args,
                    timeout=timeout,
                )
                self._send_json(
                    200,
                    {
                        "binary": str(binary),
                        "seed": seed,
                        "platform": platform,
                        "fingerprint": fingerprint,
                        "indicators": _extract_probe_indicators(fingerprint),
                    },
                )
                return

            if method == "POST" and raw_path == "/api/throttle":
                body = self._read_json_body(optional=True)
                binary = self._resolve_binary(body)
                seed = str(body.get("seed") or "42424").strip()
                platform = str(body.get("platform") or "windows").strip().lower()
                if platform not in VALID_PLATFORMS:
                    raise ProfileValidationError(f"unsupported platform: {platform!r}")
                timeout = float(body.get("timeout") or 30.0)
                result = check_throttle(
                    binary,
                    seed=seed,
                    platform=platform,
                    timeout=timeout,
                )
                self._send_json(200, result)
                return

            if method == "POST" and raw_path == "/api/geoip":
                body = self._read_json_body()
                ip = _opt_str(body.get("ip"))
                if not ip:
                    raise ManagerError("'ip' is required for local GeoIP lookup", status=400)
                db_path = (
                    _opt_str(body.get("db_path"))
                    or _opt_str(body.get("db"))
                    or mgr.mmdb_path
                    or str(DEFAULT_MMDB_PATH)
                )
                geo = resolve_proxy_geo(
                    ip=ip,
                    db_path=db_path,
                    allow_network=False,
                    allow_download=False,
                )
                geo["db_path"] = str(db_path)
                self._send_json(200, geo)
                return

            self._send_json(404, {"error": f"not found: {method} {raw_path}"})
        except ManagerError as exc:
            self._send_json(exc.status, {"error": str(exc)})
        except PatchError as exc:
            self._send_json(400, {"error": str(exc)})
        except FileNotFoundError as exc:
            self._send_json(404, {"error": str(exc)})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except RuntimeError as exc:
            self._send_json(500, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            self._send_json(500, {"error": f"internal server error: {exc}"})


class ManagerServer:
    """Local HTTP server hosting the CloakBrowser Profile & Session Manager."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8765,
        profiles_dir: str | os.PathLike[str] | None = None,
        binary: str | os.PathLike[str] | None = None,
        mmdb_path: str | os.PathLike[str] | None = None,
        verbose: bool = False,
    ) -> None:
        if host not in LOOPBACK_HOSTS:
            warnings.warn(
                f"ManagerServer bound to non-loopback address {host!r}; "
                "this exposes local browser profile management beyond localhost.",
                UserWarning,
                stacklevel=2,
            )
        self.store = ProfileStore(profiles_dir=profiles_dir)
        self.sessions = SessionManager()
        self.binary: str | None = str(Path(binary).expanduser()) if binary else None
        self.mmdb_path: str | None = (
            str(Path(mmdb_path).expanduser()) if mmdb_path else None
        )
        self.verbose = verbose
        self._requested_host = host
        self._httpd = _ManagerHTTPServer((host, int(port)), _ManagerRequestHandler, self)
        self._thread: threading.Thread | None = None
        self._closed = False
        self._close_lock = threading.Lock()

    @property
    def host(self) -> str:
        return str(self._httpd.server_address[0])

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    @property
    def url(self) -> str:
        h = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{h}:{self.port}"

    def start_in_thread(self, *, poll_interval: float = 0.05) -> threading.Thread:
        if self._thread is not None and self._thread.is_alive():
            return self._thread
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": poll_interval},
            daemon=True,
            name=f"cloakbrowser-manager-{self.port}",
        )
        self._thread.start()
        return self._thread

    def serve_forever(self, *, poll_interval: float = 0.2) -> None:
        try:
            self._httpd.serve_forever(poll_interval=poll_interval)
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
        try:
            self.sessions.stop_all()
        finally:
            try:
                self._httpd.shutdown()
            except Exception:
                pass
            try:
                self._httpd.server_close()
            except Exception:
                pass
            if self._thread is not None and self._thread is not threading.current_thread():
                self._thread.join(timeout=5.0)

    def close(self) -> None:
        self.shutdown()

    def __enter__(self) -> ManagerServer:
        self.start_in_thread()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.shutdown()


def serve_manager(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    profiles_dir: str | os.PathLike[str] | None = None,
    binary: str | os.PathLike[str] | None = None,
    mmdb_path: str | os.PathLike[str] | None = None,
    verbose: bool = False,
) -> None:
    """Start the ManagerServer and block until interrupted."""
    server = ManagerServer(
        host=host,
        port=port,
        profiles_dir=profiles_dir,
        binary=binary,
        mmdb_path=mmdb_path,
        verbose=verbose,
    )
    print(f"cloakbrowser-open manager listening on {server.url}", flush=True)
    server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cloakbrowser-open-manager",
        description="Local offline Profile & Session Manager GUI for cloakbrowser-open.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="bind port (default: 8765)")
    parser.add_argument("--profiles-dir", help="directory storing isolated browser profiles")
    parser.add_argument("--binary", help="default Chromium binary path")
    parser.add_argument("--mmdb", help="default local MaxMind MMDB path")
    parser.add_argument("--verbose", action="store_true", help="log HTTP requests to stderr")
    args = parser.parse_args(argv)
    serve_manager(
        host=args.host,
        port=args.port,
        profiles_dir=args.profiles_dir,
        binary=args.binary,
        mmdb_path=args.mmdb,
        verbose=args.verbose,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
