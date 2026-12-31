"""Playwright-compatible launch options and sync/async helpers (open-source wrapper parity).

This module does not import Playwright until a launch helper is called; the
core ``build_launch_options()`` can be used with any Playwright instance:

    opts = build_launch_options(binary="/path/to/chrome", headless=True)
    browser = pw.chromium.launch(**opts)

Or launch directly with optional humanization and local GeoIP resolution:

    browser = launch(pw, binary="/path/to/chrome", humanize=True)
    context = launch_context(pw, binary="/path/to/chrome", humanize=True)

No vendor download, license, update, or telemetry calls exist here.
"""

from __future__ import annotations

import ipaddress
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import quote, urlparse, urlunparse

from .fonts import setup_fontconfig_env
from .geoip import resolve_geoip_from_db
from .human import HumanConfig
from .human_playwright import (
    HumanPreset,
    humanize_browser,
    humanize_browser_async,
    humanize_context,
    humanize_context_async,
    humanize_page,
    humanize_page_async,
    resolve_human_config,
)
from .profiles import (
    build_chrome_args,
    generate_seed,
    normalize_proxy_url,
    resolve_seed,
)
from .widevine import seed_widevine_hint

IGNORE_DEFAULT_ARGS = ["--enable-automation", "--enable-unsafe-swiftshader"]

_VIEWPORT_UNSET = object()


def _extract_proxy_ip(proxy: str | dict[str, Any] | None) -> str | None:
    """Return the proxy hostname if it is a literal IP address, else None."""
    if proxy is None:
        return None
    server = str(proxy.get("server", "")) if isinstance(proxy, dict) else str(proxy)
    if not server:
        return None
    parsed = urlparse(server if "://" in server else f"http://{server}")
    host = parsed.hostname
    if not host:
        return None
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return None
    return host


def _proxy_args(proxy: str | dict[str, Any] | None) -> tuple[dict[str, Any], list[str]]:
    """Return (playwright_proxy_kwargs, extra_chrome_args).

    SOCKS proxies and proxies with credentials are passed directly to Chrome
    via --proxy-server (avoiding Playwright's CDP auth interceptor), matching
    the hardened behavior. Plain HTTP(S) proxies without credentials use
    Playwright's proxy dict.
    """
    if proxy is None:
        return {}, []
    if isinstance(proxy, dict):
        server = str(proxy.get("server", ""))
        username = str(proxy.get("username") or "")
        password = str(proxy.get("password") or "")
        bypass = proxy.get("bypass")
        scheme = server.lower().split("://", 1)[0]
        if scheme in ("socks5", "socks5h") or username:
            netloc = server
            if username:
                parsed = urlparse(server if "://" in server else f"http://{server}")
                user = quote(username, safe="")
                auth = f"{user}:{quote(password, safe='')}@" if password else f"{user}@"
                host = parsed.hostname or ""
                if ":" in host:
                    host = f"[{host}]"
                port = f":{parsed.port}" if parsed.port else ""
                netloc = urlunparse(
                    (parsed.scheme, f"{auth}{host}{port}", parsed.path, "", "", "")
                )
            args = [f"--proxy-server={netloc}"]
            if bypass:
                args.append(f"--proxy-bypass-list={bypass}")
            return {}, args
        return {"proxy": dict(proxy)}, []
    url = str(proxy)
    lower = url.lower()
    has_creds = "@" in url.split("://", 1)[-1]
    is_socks = lower.startswith(("socks5://", "socks5h://"))
    if has_creds or is_socks:
        return {}, [f"--proxy-server={normalize_proxy_url(url)}"]
    return {"proxy": {"server": url}}, []


def _resolve_geoip_launch_defaults(
    *,
    proxy: str | dict[str, Any] | None,
    timezone: str | None,
    locale: str | None,
    geoip_db: str | os.PathLike[str] | None,
    geoip_ip: str | None,
) -> tuple[str | None, str | None]:
    if geoip_db is not None or geoip_ip is not None:
        if geoip_db is None:
            raise ValueError("geoip_db must be provided when geoip_ip is set")
        ip_for_geoip = geoip_ip or _extract_proxy_ip(proxy)
        if not ip_for_geoip:
            raise ValueError(
                "geoip_ip is required when geoip_db is set and proxy host is not an IP address"
            )
        if timezone is None or locale is None:
            geo_tz, geo_locale = resolve_geoip_from_db(ip_for_geoip, geoip_db)
            if timezone is None and geo_tz:
                timezone = geo_tz
            if locale is None and geo_locale:
                locale = geo_locale
    return timezone, locale


def _effective_launch_kwargs(
    kwargs: Mapping[str, Any],
) -> tuple[dict[str, Any], str | None, str | None]:
    """Copy launch kwargs, promoting a top-level ``timezone_id`` alias and resolving GeoIP."""
    effective = dict(kwargs)
    if "timezone_id" in effective:
        tz_alias = effective.pop("timezone_id")
        if not effective.get("timezone") and tz_alias:
            effective["timezone"] = tz_alias
    timezone, locale = _resolve_geoip_launch_defaults(
        proxy=effective.get("proxy"),
        timezone=effective.get("timezone"),
        locale=effective.get("locale"),
        geoip_db=effective.get("geoip_db"),
        geoip_ip=effective.get("geoip_ip"),
    )
    if "geoip_db" in effective or "geoip_ip" in effective:
        effective.pop("geoip_db", None)
        effective.pop("geoip_ip", None)
        if timezone is not None:
            effective["timezone"] = timezone
        if locale is not None:
            effective["locale"] = locale
    return effective, timezone, locale


def _strip_binary_routed_context_options(
    options: dict[str, Any],
    *,
    timezone: str | None,
    locale: str | None,
) -> dict[str, Any]:
    """Strip context-level emulation for values already carried by binary flags."""
    if timezone:
        options.pop("timezone_id", None)
    if locale:
        options.pop("locale", None)
    return options


def _default_no_viewport(browser: Any) -> Any:
    """Default ``browser.new_context()`` / ``browser.new_page()`` to ``no_viewport=True``."""
    if getattr(browser, "_cloak_no_viewport_wrapped", False):
        return browser
    browser._cloak_no_viewport_wrapped = True
    if hasattr(browser, "new_context"):
        orig_new_context = browser.new_context

        def new_context(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            return orig_new_context(*args, **kwargs)

        browser.new_context = new_context
    if hasattr(browser, "new_page"):
        orig_new_page = browser.new_page

        def new_page(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            return orig_new_page(*args, **kwargs)

        browser.new_page = new_page
    return browser


def _default_no_viewport_async(browser: Any) -> Any:
    """Async variant of ``_default_no_viewport``."""
    if getattr(browser, "_cloak_no_viewport_wrapped", False):
        return browser
    browser._cloak_no_viewport_wrapped = True
    if hasattr(browser, "new_context"):
        orig_new_context = browser.new_context

        async def new_context(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            return await orig_new_context(*args, **kwargs)

        browser.new_context = new_context
    if hasattr(browser, "new_page"):
        orig_new_page = browser.new_page

        async def new_page(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            return await orig_new_page(*args, **kwargs)

        browser.new_page = new_page
    return browser


def _apply_viewport_kwargs(
    target: dict[str, Any],
    *,
    viewport: Any = _VIEWPORT_UNSET,
    no_viewport: bool | None = None,
) -> dict[str, Any]:
    if viewport is _VIEWPORT_UNSET:
        if no_viewport is None:
            if "viewport" not in target:
                target.setdefault("no_viewport", True)
        else:
            target["no_viewport"] = no_viewport
    elif viewport is None:
        target.pop("viewport", None)
        target["no_viewport"] = True
    else:
        target.pop("no_viewport", None)
        target["viewport"] = viewport
    return target


def build_launch_options(
    binary: str | os.PathLike[str],
    *,
    headless: bool = True,
    proxy: str | dict[str, Any] | None = None,
    args: list[str] | None = None,
    timezone: str | None = None,
    locale: str | None = None,
    extension_paths: list[str] | None = None,
    user_data_dir: str | os.PathLike[str] | None = None,
    seed: str | int | None = None,
    platform: str = "windows",
    windows_fonts_dir: str | os.PathLike[str] | None = None,
    persistent: bool = False,
    no_sandbox: bool = True,
    screen_width: int | None = None,
    screen_height: int | None = None,
    webrtc_ip: str | None = None,
    search_engine: str | None = None,
    allow_3p_cookies: bool = False,
    portable_cookies: bool = False,
    humanize: bool = False,
    human_preset: HumanPreset = "default",
    human_config: Mapping[str, Any] | HumanConfig | None = None,
    geoip_db: str | os.PathLike[str] | None = None,
    geoip_ip: str | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Build a Playwright ``chromium.launch(**opts)`` compatible dictionary.

    With *persistent* True (for ``launch_persistent_context``), the profile
    directory is not duplicated in Chrome args; Playwright supplies it.
    If *geoip_db* is supplied alongside *geoip_ip* (or a literal IP proxy host),
    missing *timezone* and *locale* are resolved locally from the MMDB file.
    Extra *kwargs* are passed through to Playwright.
    """
    if humanize or human_config is not None or human_preset != "default":
        resolve_human_config(human_preset, human_config)

    timezone, locale = _resolve_geoip_launch_defaults(
        proxy=proxy,
        timezone=timezone,
        locale=locale,
        geoip_db=geoip_db,
        geoip_ip=geoip_ip,
    )

    binary_path = Path(binary)
    if not binary_path.is_file():
        raise FileNotFoundError(f"binary not found: {binary_path}")
    profile = Path(user_data_dir) if user_data_dir else None
    if profile is not None:
        profile.mkdir(parents=True, exist_ok=True)
        resolved_seed = resolve_seed(profile, explicit=seed)
        seed_widevine_hint(profile, binary_path)
    else:
        resolved_seed = str(seed) if seed is not None and str(seed).strip() else str(generate_seed())
    proxy_kwargs, proxy_args = _proxy_args(proxy)
    chrome_args = build_chrome_args(
        binary_path,
        profile if profile is not None else Path(tempfile.gettempdir()) / "cb-ephemeral",
        resolved_seed,
        platform,
        headless=headless,
        no_sandbox=no_sandbox,
        screen_width=screen_width,
        screen_height=screen_height,
        extra_args=list(args or []) + proxy_args,
        timezone=timezone,
        locale=locale,
        extensions=extension_paths,
        webrtc_ip=webrtc_ip,
        search_engine=search_engine,
        allow_3p_cookies=allow_3p_cookies,
        portable_cookies=portable_cookies,
        include_user_data_dir=bool(profile is not None and not persistent),
    )
    # build_chrome_args appends the start URL; Playwright manages pages itself.
    chrome_args = chrome_args[:-1]
    env = dict(kwargs.pop("env", {}) or {})
    fonts_dir = windows_fonts_dir
    if fonts_dir is None and Path("/usr/share/fonts/windows").is_dir():
        fonts_dir = "/usr/share/fonts/windows"
    cache_dir = Path(tempfile.gettempdir()) / "cloakbrowser-fontcache"
    env.update(
        setup_fontconfig_env(
            platform=platform,
            windows_fonts_dir=fonts_dir,
            cache_dir=cache_dir,
            run_fc_cache=True,
        )
    )
    options: dict[str, Any] = {
        "executable_path": str(binary_path),
        "headless": headless,
        "args": chrome_args,
        "ignore_default_args": list(IGNORE_DEFAULT_ARGS),
        **proxy_kwargs,
        **kwargs,
    }
    if env:
        options["env"] = env
    return options


def launch(
    pw: Any,
    *,
    humanize: bool = False,
    human_preset: HumanPreset = "default",
    human_config: Mapping[str, Any] | HumanConfig | None = None,
    **kwargs: Any,
) -> Any:
    """Launch a sync Chromium browser with an already-started Playwright object."""
    options = build_launch_options(
        humanize=humanize,
        human_preset=human_preset,
        human_config=human_config,
        **kwargs,
    )
    browser = pw.chromium.launch(**options)
    _default_no_viewport(browser)
    if humanize:
        humanize_browser(browser, preset=human_preset, config=human_config)
    return browser


async def launch_async(
    pw: Any,
    *,
    humanize: bool = False,
    human_preset: HumanPreset = "default",
    human_config: Mapping[str, Any] | HumanConfig | None = None,
    **kwargs: Any,
) -> Any:
    """Launch an async Chromium browser with an already-started async Playwright object."""
    options = build_launch_options(
        humanize=humanize,
        human_preset=human_preset,
        human_config=human_config,
        **kwargs,
    )
    browser = await pw.chromium.launch(**options)
    _default_no_viewport_async(browser)
    if humanize:
        humanize_browser_async(browser, preset=human_preset, config=human_config)
    return browser


def launch_context(
    pw: Any,
    *,
    viewport: Any = _VIEWPORT_UNSET,
    no_viewport: bool | None = None,
    user_agent: str | None = None,
    color_scheme: str | None = None,
    context_options: Mapping[str, Any] | None = None,
    humanize: bool = False,
    human_preset: HumanPreset = "default",
    human_config: Mapping[str, Any] | HumanConfig | None = None,
    **kwargs: Any,
) -> Any:
    """Launch a browser and return a ``BrowserContext`` whose ``close()`` also closes the browser."""
    launch_kwargs, timezone, locale = _effective_launch_kwargs(kwargs)
    browser = launch(
        pw,
        humanize=humanize,
        human_preset=human_preset,
        human_config=human_config,
        **launch_kwargs,
    )
    ctx_kwargs: dict[str, Any] = dict(context_options or {})
    _strip_binary_routed_context_options(ctx_kwargs, timezone=timezone, locale=locale)
    if user_agent is not None:
        ctx_kwargs["user_agent"] = user_agent
    if color_scheme is not None:
        ctx_kwargs["color_scheme"] = color_scheme
    _apply_viewport_kwargs(ctx_kwargs, viewport=viewport, no_viewport=no_viewport)
    try:
        context = browser.new_context(**ctx_kwargs)
    except Exception:
        browser.close()
        raise

    if hasattr(context, "close"):
        orig_close = context.close

        def close_with_browser(*args: Any, **close_kwargs: Any) -> Any:
            try:
                return orig_close(*args, **close_kwargs)
            finally:
                browser.close()

        context.close = close_with_browser
    return context


async def launch_context_async(
    pw: Any,
    *,
    viewport: Any = _VIEWPORT_UNSET,
    no_viewport: bool | None = None,
    user_agent: str | None = None,
    color_scheme: str | None = None,
    context_options: Mapping[str, Any] | None = None,
    humanize: bool = False,
    human_preset: HumanPreset = "default",
    human_config: Mapping[str, Any] | HumanConfig | None = None,
    **kwargs: Any,
) -> Any:
    """Async counterpart to ``launch_context()``."""
    launch_kwargs, timezone, locale = _effective_launch_kwargs(kwargs)
    browser = await launch_async(
        pw,
        humanize=humanize,
        human_preset=human_preset,
        human_config=human_config,
        **launch_kwargs,
    )
    ctx_kwargs: dict[str, Any] = dict(context_options or {})
    _strip_binary_routed_context_options(ctx_kwargs, timezone=timezone, locale=locale)
    if user_agent is not None:
        ctx_kwargs["user_agent"] = user_agent
    if color_scheme is not None:
        ctx_kwargs["color_scheme"] = color_scheme
    _apply_viewport_kwargs(ctx_kwargs, viewport=viewport, no_viewport=no_viewport)
    try:
        context = await browser.new_context(**ctx_kwargs)
    except Exception:
        await browser.close()
        raise

    if hasattr(context, "close"):
        orig_close = context.close

        async def close_with_browser(*args: Any, **close_kwargs: Any) -> Any:
            try:
                return await orig_close(*args, **close_kwargs)
            finally:
                await browser.close()

        context.close = close_with_browser
    return context


def launch_persistent_context(
    pw: Any,
    user_data_dir: str | os.PathLike[str],
    *,
    viewport: Any = _VIEWPORT_UNSET,
    no_viewport: bool | None = None,
    context_options: Mapping[str, Any] | None = None,
    humanize: bool = False,
    human_preset: HumanPreset = "default",
    human_config: Mapping[str, Any] | HumanConfig | None = None,
    **kwargs: Any,
) -> Any:
    """Launch a persistent sync context (profile seed stored in *user_data_dir*)."""
    launch_kwargs, timezone, locale = _effective_launch_kwargs(kwargs)
    options = build_launch_options(
        user_data_dir=user_data_dir,
        persistent=True,
        humanize=humanize,
        human_preset=human_preset,
        human_config=human_config,
        **launch_kwargs,
    )
    if context_options:
        for key, value in context_options.items():
            if key not in options:
                options[key] = value
    _strip_binary_routed_context_options(options, timezone=timezone, locale=locale)
    _apply_viewport_kwargs(options, viewport=viewport, no_viewport=no_viewport)
    context = pw.chromium.launch_persistent_context(str(user_data_dir), **options)
    if humanize:
        humanize_context(context, preset=human_preset, config=human_config)
    return context


async def launch_persistent_context_async(
    pw: Any,
    user_data_dir: str | os.PathLike[str],
    *,
    viewport: Any = _VIEWPORT_UNSET,
    no_viewport: bool | None = None,
    context_options: Mapping[str, Any] | None = None,
    humanize: bool = False,
    human_preset: HumanPreset = "default",
    human_config: Mapping[str, Any] | HumanConfig | None = None,
    **kwargs: Any,
) -> Any:
    """Launch a persistent async context (profile seed stored in *user_data_dir*)."""
    launch_kwargs, timezone, locale = _effective_launch_kwargs(kwargs)
    options = build_launch_options(
        user_data_dir=user_data_dir,
        persistent=True,
        humanize=humanize,
        human_preset=human_preset,
        human_config=human_config,
        **launch_kwargs,
    )
    if context_options:
        for key, value in context_options.items():
            if key not in options:
                options[key] = value
    _strip_binary_routed_context_options(options, timezone=timezone, locale=locale)
    _apply_viewport_kwargs(options, viewport=viewport, no_viewport=no_viewport)
    context = await pw.chromium.launch_persistent_context(str(user_data_dir), **options)
    if humanize:
        humanize_context_async(context, preset=human_preset, config=human_config)
    return context


__all__ = [
    "HumanPreset",
    "IGNORE_DEFAULT_ARGS",
    "build_launch_options",
    "humanize_browser",
    "humanize_browser_async",
    "humanize_context",
    "humanize_context_async",
    "humanize_page",
    "humanize_page_async",
    "launch",
    "launch_async",
    "launch_context",
    "launch_context_async",
    "launch_persistent_context",
    "launch_persistent_context_async",
    "resolve_human_config",
]
