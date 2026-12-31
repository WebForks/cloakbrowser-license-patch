"""Widevine CDM hint-file seeding (Linux).

The browser supports Widevine EME but does not bundle the proprietary Google
CDM. If the user already placed a CDM directory (containing ``manifest.json``)
next to the binary, under ``CLOAKBROWSER_WIDEVINE_CDM`` or in
``~/.cloakbrowser-open/WidevineCdm``, seeding the early-startup hint file makes
the CDM usable on the first launch even when component updates are disabled.
"""

from __future__ import annotations

import json
import os
import platform
from pathlib import Path

HINT_FILENAME = "latest-component-updated-widevine-cdm"
ENV_CDM = "CLOAKBROWSER_WIDEVINE_CDM"
ENV_DISABLE = "CLOAKBROWSER_WIDEVINE"


def _disabled() -> bool:
    return os.environ.get(ENV_DISABLE, "").strip().lower() in ("0", "false", "off", "no")


def resolve_cdm_dir(
    binary_path: str | os.PathLike[str],
    *,
    cache_dir: str | os.PathLike[str] | None = None,
) -> Path | None:
    """Locate a user-supplied CDM directory (must contain ``manifest.json``)."""
    custom = os.environ.get(ENV_CDM)
    if custom is not None:
        if not custom.strip():
            return None
        candidate = Path(custom)
        return candidate.resolve() if (candidate / "manifest.json").is_file() else None
    candidates = [Path(os.fspath(binary_path)).parent / "WidevineCdm"]
    cache = Path(cache_dir) if cache_dir else Path.home() / ".cloakbrowser-open"
    candidates.append(cache / "WidevineCdm")
    for candidate in candidates:
        if (candidate / "manifest.json").is_file():
            return candidate.resolve()
    return None


def seed_widevine_hint(
    user_data_dir: str | os.PathLike[str],
    binary_path: str | os.PathLike[str],
    *,
    cache_dir: str | os.PathLike[str] | None = None,
) -> bool:
    """Write the Linux CDM hint file into *user_data_dir* if a CDM is present.

    Returns True when a hint file was written. Best-effort: failures never
    raise and never block a browser launch.
    """
    if platform.system() != "Linux" or _disabled():
        return False
    if not str(user_data_dir):
        return False
    try:
        cdm_dir = resolve_cdm_dir(binary_path, cache_dir=cache_dir)
        if cdm_dir is None:
            return False
        hint_dir = Path(user_data_dir) / "WidevineCdm"
        hint_dir.mkdir(parents=True, exist_ok=True)
        hint_file = hint_dir / HINT_FILENAME
        content = json.dumps({"Path": str(cdm_dir)}, separators=(",", ":"), ensure_ascii=False)
        hint_file.write_text(content, encoding="utf-8")
        return True
    except OSError:
        return False
