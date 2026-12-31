"""Fontconfig helpers used by the hardened launcher and Docker entrypoint.

When a real Windows font directory is available and the persona is Windows,
the browser is pointed at a Windows-only fontconfig file so Linux fallback
families are not enumerated. For macOS personas on Linux, the Office metric
clones (Carlito/Caladea) are hidden so only cross-platform families remain.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

WINDOWS_FONT_SUFFIXES = (".ttf", ".otf", ".ttc")


def has_windows_font_files(directory: str | Path, *, max_depth: int = 3) -> bool:
    """True if *directory* contains a real font file with a Windows extension."""
    root = Path(directory)
    if not root.is_dir():
        return False
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).parts) - base_depth
        if depth >= max_depth:
            dirnames[:] = []
        for name in filenames:
            if name.lower().endswith(WINDOWS_FONT_SUFFIXES):
                return True
    return False


def render_windows_fontconfig(windows_fonts_dir: str | Path, cache_dir: str | Path) -> str:
    """Fontconfig XML that exposes only *windows_fonts_dir* with generic aliases."""
    font_dir = str(Path(windows_fonts_dir).resolve())
    cache = str(Path(cache_dir).resolve())
    return f"""<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>{font_dir}</dir>
  <cachedir>{cache}</cachedir>
  <alias binding="strong">
    <family>sans</family>
    <prefer><family>Arial</family><family>Segoe UI</family><family>Tahoma</family></prefer>
  </alias>
  <alias binding="strong">
    <family>sans-serif</family>
    <prefer><family>Arial</family><family>Segoe UI</family><family>Tahoma</family></prefer>
  </alias>
  <alias binding="strong">
    <family>serif</family>
    <prefer><family>Times New Roman</family><family>Georgia</family><family>Cambria</family></prefer>
  </alias>
  <alias binding="strong">
    <family>mono</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>monospace</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>cursive</family>
    <prefer><family>Comic Sans MS</family></prefer>
  </alias>
  <alias binding="strong">
    <family>fantasy</family>
    <prefer><family>Impact</family></prefer>
  </alias>
  <alias binding="strong">
    <family>system</family>
    <prefer><family>Segoe UI</family><family>Tahoma</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>system-ui</family>
    <prefer><family>Segoe UI</family><family>Tahoma</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-sans-serif</family>
    <prefer><family>Segoe UI</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-serif</family>
    <prefer><family>Georgia</family><family>Times New Roman</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-monospace</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>emoji</family>
    <prefer><family>Segoe UI Emoji</family></prefer>
  </alias>
</fontconfig>
"""


def render_macos_fontconfig(cache_dir: str | Path) -> str:
    """Fontconfig XML that hides Windows Office metric clones on macOS personas."""
    cache = str(Path(cache_dir).resolve())
    return f"""<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>
  <cachedir>{cache}</cachedir>
  <selectfont>
    <rejectfont>
      <glob>/usr/share/fonts/truetype/crosextra/*</glob>
    </rejectfont>
  </selectfont>
</fontconfig>
"""


def write_fontconfig(content: str, path: str | Path | None = None) -> Path:
    if path is None:
        fd, tmp = tempfile.mkstemp(prefix="cloakbrowser-fonts-", suffix=".conf")
        os.close(fd)
        path = Path(tmp)
    else:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def setup_fontconfig_env(
    *,
    platform: str,
    windows_fonts_dir: str | Path | None = None,
    config_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
    run_fc_cache: bool = False,
) -> dict[str, str]:
    """Return environment overrides (possibly empty) for the browser process."""
    cache = Path(cache_dir) if cache_dir else Path(tempfile.gettempdir()) / "cloakbrowser-fontcache"
    if platform == "windows":
        if windows_fonts_dir and has_windows_font_files(windows_fonts_dir):
            conf = write_fontconfig(
                render_windows_fontconfig(windows_fonts_dir, cache), config_path
            )
            if run_fc_cache:
                try:
                    subprocess.run(
                        ["fc-cache", "-f"],
                        env={**os.environ, "FONTCONFIG_FILE": str(conf)},
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                        timeout=30,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
            return {"FONTCONFIG_FILE": str(conf)}
        return {}
    if platform == "macos":
        conf = write_fontconfig(render_macos_fontconfig(cache), config_path)
        return {"FONTCONFIG_FILE": str(conf)}
    return {}
