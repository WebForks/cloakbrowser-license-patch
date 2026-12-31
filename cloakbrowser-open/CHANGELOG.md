# Changelog

## 0.3.0 — 2026-12-30

- **Full Playwright humanization parity (`human_playwright.py`, `wrapper.py`):**
  sync and async `Browser`/`BrowserContext`/`Page`/`Locator` humanization using
  CDP `Page.createIsolatedWorld` (no main-world `Error.stack` leaks), smooth
  scroll-into-view, `elementFromPoint` hit-target/occlusion checks, actionability
  validation, presets (`default`, `careful`), `no_viewport=True` default, and
  `launch_async` / `launch_context*` / `launch_persistent_context_async`.
- **Clean-room open persona dataset v2 (`dataset_gen.py`, `data/open-personas.json`,
  `persona.py`):** deterministic generator and validator covering all 11+ table
  domains (58 public GPUs with PCI IDs & WebGPU metadata, OS font catalogs,
  voices, OpenType-ratio textmetrics, canvas/audio calibration, weighted
  `media_devices`, battery, network, bluetooth, storage quota, client hints);
  CLI `dataset generate|validate`.
- **Multi-language wrappers (`js/`, `dotnet/`):**
  - Node 22+ TypeScript/ESM Playwright + Puppeteer wrappers (`js/`) with
    CDP isolated-world humanization, pure-JS MMDB GeoIP, strong-alias fontconfig
    isolation, proxy normalization, Widevine hints, and comprehensive
    `node --test` suite.
  - Clean-room .NET 8 C# library (`dotnet/src/CloakBrowserOpen`) + xUnit suite.
- **Upgraded GeoIP (`geoip.py`):** zero-dependency built-in pure-Python
  MaxMind `.mmdb` v2 binary reader (IPv4 & IPv6), plus strictly opt-in
  (`allow_network=True`) proxy-routed exit-IP resolution (HTTP & SOCKS5) and
  atomic MMDB download; upgraded CLI `geoip`.
- **Offline local Manager GUI (`manager.py`, `data/manager_ui.html`):**
  zero-dependency `127.0.0.1` web UI & CSRF-protected REST API for profile CRUD,
  seed rerolling, persona inspection, live session launch/stop, binary patching,
  fingerprint probes, and GeoIP lookups; CLI `manager`.
- **Clean-room Chromium C++17 core & build pipeline (`chromium/`):**
  standalone-compiled & tested C++17 `components/cloakbrowser/` engine (GCC &
  Clang `-Wall -Wextra -Werror`), ordered `0001`–`0012` Chromium 159 integration
  patches + `validate_patches.py`, `args.gn`, `fetch-and-build.sh`,
  `Dockerfile.build`, and `.github/workflows/chromium-build.yml`.
- **Hardening pass across all 4 subsystems:** MMDB pointer-cycle and
  data-section bounds hardening; browser-platform keyboard shortcuts &
  main-frame navigation handling in humanization; binary-flag context option
  stripping across Python/JS/.NET; POSIX process-group cleanup in Manager GUI;
  and C++17 `GPUAdapterInfo` / selective direct-DNS suppression / GN dependency
  alignment in patches `0001`–`0012`.

## 0.2.0 — 2026-12-30

- Moved the project into the `cloakbrowser-license-patch` repository as the
  `cloakbrowser-open/` subfolder (workflow moved to the repo root `.github/`).
- Added open persona engine (`persona.py`, `data/open-personas.json`) and CLI
  `persona`; documented the full 11-table vendor schema in `docs/persona-schema.md`.
- Added clean-room human input module (`human.py`): mouse Bezier/Fitts planner,
  typing schedule with shift/mistype/rollover, wheel scroll planner, optional
  `CDPHuman` dispatcher; CLI `human-plan`.
- Added Playwright-compatible `wrapper.py` (`build_launch_options`, `launch`,
  `launch_persistent_context`), `widevine.py` hint seeding, `geoip.py` local
  MMDB lookup, and launcher/CLI options for proxy, timezone, locale,
  extensions, WebRTC IP, search engine, cookies, and Widevine CDM.
- Added reverse-engineering notes, feature-parity matrix, and expanded tests
  (36 tests, all passing with `CLOAKBROWSER_ORIG` set).

## 0.1.0 — 2026-12-30

Initial open-source clean-room toolkit extracted from the local 159 work:

- Reproducible 3-edit offline patcher for CloakBrowser 159.0.8154.58.4 with full
  SHA-256 verification, old-21-byte upgrade, and revert (`patcher.py`,
  `data/target-159.0.8154.58.4.json`, `data/stub159.s`).
- Pure-Python AES-256-GCM decryptor (verified against NIST vectors and the 159
  blob) and persona-table loader/summarizer (`aes_gcm.py`, `tables.py`).
- Profile seed persistence, hardened Chromium flags, Windows/macOS fontconfig
  isolation (`profiles.py`, `fonts.py`, `launcher.py`).
- CDP fingerprint probe and `Sec-CloakBrowser` header check (`probe.py`,
  `throttle.py`).
- Hardened Dockerfile/entrypoint/compose recipe and `scripts/build-image.sh`
  (per-profile seed, Windows font isolation, Xvfb screen pinning, media/pointer
  fixes, minimal fallback fonts).
- Clean-room Chromium patch-series roadmap/scaffold (`chromium/`, `docs/`),
  architecture and legal notes, and stdlib unit tests.
