"""Hardened launcher for a patched Chrome binary (no vendor wrapper needed)."""

from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .fonts import setup_fontconfig_env
from .profiles import build_chrome_args, detect_hardware_gpu, resolve_seed
from .widevine import seed_widevine_hint

DEFAULT_WINDOWS_FONTS = "/usr/share/fonts/windows"


@dataclass
class LaunchConfig:
    binary: str | os.PathLike[str]
    profile_dir: str | os.PathLike[str]
    platform: str = "windows"
    seed: str | int | None = None
    headless: bool = True
    no_sandbox: bool = True
    remote_debugging_port: int | None = None
    screen_width: int | None = None
    screen_height: int | None = None
    url: str = "about:blank"
    windows_fonts_dir: str | os.PathLike[str] | None = None
    proxy: str | None = None
    proxy_bypass: str | None = None
    timezone: str | None = None
    locale: str | None = None
    extensions: list[str] = field(default_factory=list)
    webrtc_ip: str | None = None
    search_engine: str | None = None
    allow_3p_cookies: bool = False
    portable_cookies: bool = False
    hardware_gpu: bool | str = False
    gpu_backend: str = "gl"
    extra_args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    extra_env: dict[str, str] = field(default_factory=dict)


def prepare_launch(config: LaunchConfig) -> tuple[list[str], dict[str, str], str]:
    """Build ``(args, env, seed)`` without starting the browser."""
    binary = Path(config.binary)
    if not binary.is_file():
        raise FileNotFoundError(f"binary not found: {binary}")
    profile = Path(config.profile_dir)
    profile.mkdir(parents=True, exist_ok=True)
    seed = resolve_seed(profile, explicit=config.seed)
    use_hw_gpu = detect_hardware_gpu() if config.hardware_gpu == "auto" else bool(config.hardware_gpu)
    args = build_chrome_args(
        binary,
        profile,
        seed,
        config.platform,
        headless=config.headless,
        no_sandbox=config.no_sandbox,
        remote_debugging_port=config.remote_debugging_port,
        screen_width=config.screen_width,
        screen_height=config.screen_height,
        url=config.url,
        extra_args=config.extra_args,
        proxy=config.proxy,
        proxy_bypass=config.proxy_bypass,
        timezone=config.timezone,
        locale=config.locale,
        extensions=config.extensions,
        webrtc_ip=config.webrtc_ip,
        search_engine=config.search_engine,
        allow_3p_cookies=config.allow_3p_cookies,
        portable_cookies=config.portable_cookies,
        hardware_gpu=use_hw_gpu,
        gpu_backend=config.gpu_backend,
    )
    seed_widevine_hint(profile, binary)
    env = dict(os.environ)
    explicit_env = {str(k): str(v) for k, v in config.env.items()}
    explicit_env.update({str(k): str(v) for k, v in config.extra_env.items()})
    if config.timezone and "TZ" not in explicit_env:
        env["TZ"] = config.timezone
    fonts_dir = config.windows_fonts_dir
    if fonts_dir is None and Path(DEFAULT_WINDOWS_FONTS).is_dir():
        fonts_dir = DEFAULT_WINDOWS_FONTS
    cache_dir = Path(tempfile.gettempdir()) / "cloakbrowser-fontcache"
    font_env = setup_fontconfig_env(
        platform=config.platform,
        windows_fonts_dir=fonts_dir,
        cache_dir=cache_dir,
        run_fc_cache=True,
    )
    env.update(font_env)
    env.update(explicit_env)
    return args, env, seed


def launch(config: LaunchConfig) -> int:
    """Start the browser and wait for it to exit; returns the exit code."""
    args, env, _ = prepare_launch(config)
    try:
        return subprocess.call(args, env=env)
    except KeyboardInterrupt:
        return 130
