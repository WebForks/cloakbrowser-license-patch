"""cloakbrowser-open: clean-room open-source toolkit for the CloakBrowser 159 workflow.

This package implements:
  * a reproducible offline binary patcher for a user-supplied 159.0.8154.58.4 binary;
  * a pure-Python AES-256-GCM decryptor for the embedded persona table;
  * an expanded clean-room 11-table open persona dataset and generator;
  * a hardened profile/seed/flag launcher with Windows/macOS fontconfig isolation;
  * Playwright sync/async wrappers with CDP isolated-world humanization;
  * a zero-dependency pure-Python MaxMind MMDB GeoIP engine (opt-in network helpers);
  * an offline local web Manager GUI for profiles, sessions, patching, and probes;
  * fingerprint-probe and header-injection verification helpers.

It contains no vendor binary, no decrypted vendor persona data, and no license keys.
"""

from .human_playwright import (
    CursorState,
    HumanPreset,
    humanize_browser,
    humanize_browser_async,
    humanize_context,
    humanize_context_async,
    humanize_page,
    humanize_page_async,
    resolve_human_config,
)
from .persona import generate_persona
from .wrapper import (
    build_launch_options,
    launch,
    launch_async,
    launch_context,
    launch_context_async,
    launch_persistent_context,
    launch_persistent_context_async,
)

__version__ = "0.3.0"
__all__ = [
    "__version__",
    "CursorState",
    "HumanPreset",
    "build_launch_options",
    "generate_persona",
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
