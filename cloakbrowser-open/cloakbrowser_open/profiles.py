"""Profile seed persistence and hardened Chromium argument construction."""

from __future__ import annotations

import os
import random
import uuid
from pathlib import Path
from urllib.parse import quote, unquote, urlparse, urlunparse

SEED_MIN = 10000
SEED_MAX = 99999
SEED_FILE = ".cloakbrowser-seed"

VALID_GPU_BACKENDS = ("gl", "vulkan")

DEFAULT_BLINK_SETTINGS = (
    "availablePointerTypes=4,availableHoverTypes=2,"
    "primaryPointerType=4,primaryHoverType=2"
)

STEALTH_FLAGS = (
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-spell-checking",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-sync",
    "--metrics-recording-only",
    "--no-pings",
    "--disable-client-side-phishing-detection",
    "--disable-default-apps",
    "--ignore-gpu-blocklist",
    "--use-fake-device-for-media-stream",
)


def detect_hardware_gpu(dri_dir: str | os.PathLike[str] = "/dev/dri") -> bool:
    """Return True if ``dri_dir`` exposes at least one readable render node."""
    dri = os.fspath(dri_dir)
    try:
        entries = os.listdir(dri)
    except OSError:
        return False
    for name in entries:
        if name.startswith("renderD"):
            entry = os.path.join(dri, name)
            if os.access(entry, os.R_OK):
                return True
    return False


def _valid_seed_text(text: str) -> bool:
    return text.isascii() and text.isdigit() and len(text) == 5 and SEED_MIN <= int(text) <= SEED_MAX


def read_seed(profile_dir: str | os.PathLike[str]) -> int | None:
    """Read a persisted 5-digit seed, returning None if missing/invalid."""
    path = Path(profile_dir) / SEED_FILE
    try:
        raw = path.read_text(encoding="ascii").strip()
    except (FileNotFoundError, OSError, UnicodeDecodeError):
        return None
    if _valid_seed_text(raw):
        return int(raw)
    return None


def generate_seed() -> int:
    return random.SystemRandom().randint(SEED_MIN, SEED_MAX)


def write_seed(profile_dir: str | os.PathLike[str], seed: int) -> Path:
    if not SEED_MIN <= seed <= SEED_MAX:
        raise ValueError(f"seed must be in {SEED_MIN}..{SEED_MAX}")
    profile = Path(profile_dir)
    profile.mkdir(parents=True, exist_ok=True)
    target = profile / SEED_FILE
    tmp = profile / f"{SEED_FILE}.{uuid.uuid4().hex}.tmp"
    data = f"{seed}\n"
    try:
        with open(tmp, "w", encoding="ascii", newline="\n") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
    return target


def resolve_seed(
    profile_dir: str | os.PathLike[str],
    *,
    explicit: str | int | None = None,
) -> str:
    """Return the fingerprint seed for a profile.

    An explicit seed is used as-is and does not create or alter the seed file.
    Otherwise the persisted seed is reused, or a fresh random seed is created.
    """
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    stored = read_seed(profile_dir)
    if stored is not None:
        return str(stored)
    seed = generate_seed()
    write_seed(profile_dir, seed)
    return str(seed)


def stealth_flags(seed: str, platform: str) -> list[str]:
    if platform not in ("windows", "macos", "linux"):
        raise ValueError(f"unsupported platform: {platform!r}")
    return [
        f"--fingerprint={seed}",
        f"--fingerprint-platform={platform}",
        *STEALTH_FLAGS,
        f"--blink-settings={DEFAULT_BLINK_SETTINGS}",
    ]


def normalize_proxy_url(proxy: str) -> str:
    """Normalize an HTTP/SOCKS proxy URL, preserving inline credentials.

    Credentials are decoded and re-encoded so Chromium's proxy URL parser does
    not truncate passwords containing reserved characters. Schemeless values
    default to ``http://``.
    """
    normalized = proxy if "://" in proxy else f"http://{proxy}"
    parsed = urlparse(normalized)
    try:
        _ = parsed.port
    except ValueError:
        return normalized
    if parsed.username is None and parsed.password is None:
        return normalized
    user = quote(unquote(parsed.username or ""), safe="") if parsed.username is not None else None
    password = (
        quote(unquote(parsed.password), safe="") if parsed.password is not None else None
    )
    netloc = parsed.hostname or ""
    if user is not None:
        netloc = f"{user}:{password}@{netloc}" if password is not None else f"{user}@{netloc}"
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(
        (parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment)
    )


def build_chrome_args(
    binary: str | os.PathLike[str],
    profile_dir: str | os.PathLike[str],
    seed: str,
    platform: str = "windows",
    *,
    headless: bool = True,
    no_sandbox: bool = True,
    remote_debugging_port: int | None = None,
    screen_width: int | None = None,
    screen_height: int | None = None,
    url: str = "about:blank",
    extra_args: list[str] | None = None,
    proxy: str | None = None,
    proxy_bypass: str | None = None,
    timezone: str | None = None,
    locale: str | None = None,
    extensions: list[str] | None = None,
    webrtc_ip: str | None = None,
    search_engine: str | None = None,
    allow_3p_cookies: bool = False,
    portable_cookies: bool = False,
    include_user_data_dir: bool = True,
    hardware_gpu: bool = False,
    gpu_backend: str = "gl",
) -> list[str]:
    """Build a hardened Chromium command line from scratch (no vendor wrapper)."""
    if gpu_backend not in VALID_GPU_BACKENDS:
        raise ValueError(
            f"unsupported gpu_backend: {gpu_backend!r} (expected one of {', '.join(VALID_GPU_BACKENDS)})"
        )
    args: list[str] = [str(binary)]
    if no_sandbox:
        args.append("--no-sandbox")
    args.append("--disable-dev-shm-usage")
    if include_user_data_dir:
        args.append(f"--user-data-dir={Path(profile_dir)}")
    args.extend(stealth_flags(seed, platform))
    if hardware_gpu:
        args.extend(["--use-gl=angle", f"--use-angle={gpu_backend}"])
    if headless:
        args.append("--headless=new")
    if remote_debugging_port is not None:
        args.append(f"--remote-debugging-port={int(remote_debugging_port)}")
    if screen_width is not None:
        args.append(f"--fingerprint-screen-width={int(screen_width)}")
    if screen_height is not None:
        args.append(f"--fingerprint-screen-height={int(screen_height)}")
    if timezone:
        args.append(f"--fingerprint-timezone={timezone}")
    if locale:
        args.extend([f"--lang={locale}", f"--fingerprint-locale={locale}"])
    if proxy:
        args.append(f"--proxy-server={normalize_proxy_url(proxy)}")
        if proxy_bypass:
            args.append(f"--proxy-bypass-list={proxy_bypass}")
    if extensions:
        paths = ",".join(str(Path(p).resolve()) for p in extensions)
        args.extend([f"--load-extension={paths}", f"--disable-extensions-except={paths}"])
    if webrtc_ip:
        args.append(f"--fingerprint-webrtc-ip={webrtc_ip}")
    if search_engine:
        args.append(f"--fingerprint-search-engine={search_engine}")
    if allow_3p_cookies:
        args.append("--fingerprint-allow-3p-cookies")
    if portable_cookies:
        args.append("--fingerprint-portable-cookies")
    if not headless:
        args.append("--start-maximized")
    if extra_args:
        args.extend(extra_args)
    args.append(url)
    return args
