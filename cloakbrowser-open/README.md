# cloakbrowser-open

A clean-room, MIT-licensed, open-source implementation of the offline patch and
runtime pieces discussed for the CloakBrowser `159.0.8154.58.4` Linux x64
workflow.

It is **not** a redistributed vendor binary and it contains no vendor license
keys, no decrypted vendor persona data, and no vendor telemetry endpoints.

## What is implemented

| Component | Path | What it does |
|---|---|---|
| Binary patcher | `cloakbrowser_open/patcher.py` | Verifies full original/patched SHA-256, applies the 3-edit 159 patch (Start hook, code cave + persona key vector, `Sec-CloakBrowser` predicate disable), auto-upgrades the old 21-byte 159 patch from `.orig`, supports revert. |
| Target manifest | `cloakbrowser_open/data/target-159.0.8154.58.4.json` | Machine-readable edits, offsets, bytes, hashes, and persona-table layout for 159.0.8154.58.4. |
| Pure-Python AES-256-GCM | `cloakbrowser_open/aes_gcm.py` | Dependency-free GCM decryption (optional `cryptography` fast path) to unlock the embedded persona table offline. |
| Persona tables | `cloakbrowser_open/tables.py` | Reads the static blob from a user-supplied binary, decrypts it, validates the 11-table schema, writes JSON or a summary. Does not bundle vendor data. |
| Font isolation | `cloakbrowser_open/fonts.py` | Generates Windows-only fontconfig with correct generic-family aliases (`sans`/`serif`/`mono`/`system-ui`/`ui-*`/`emoji`), and a macOS config that hides Office metric clones. |
| Profile/seed + flags | `cloakbrowser_open/profiles.py` | Persistent per-profile 5-digit seed in `.cloakbrowser-seed`, hardened Chromium flags (no background/third-party calls, pointer/hover fix, media-device kinds, no automation flags). |
| Launcher | `cloakbrowser_open/launcher.py` | Launches a patched Chrome binary with hardened flags, proxy/timezone/locale/extension/WebRTC options, Windows fonts dir, screen pinning; no vendor wrapper or license plumbing. |
| Wrapper bridge (Python) | `cloakbrowser_open/wrapper.py`, `human_playwright.py` | Sync & async Playwright wrappers (`build_launch_options`, `launch`/`launch_async`, `launch_context*`, `launch_persistent_context*`) with `humanize=True` (CDP isolated worlds, hit-target/actionability, scroll-into-view, presets) and zero license/update/telemetry calls. |
| JS/TS wrapper | `js/` | Node 22+ TypeScript/ESM Playwright & Puppeteer wrappers with CDP isolated-world humanization, pure-JS MMDB GeoIP, fontconfig isolation, proxy normalization, and `node --test` suite. |
| .NET 8 wrapper | `dotnet/` | Clean-room C# `CloakBrowserOpen` library + xUnit test suite covering Playwright launching, humanization, seed persistence, proxy normalization, fontconfig isolation, Widevine hints, and pure-C# MMDB GeoIP. |
| Open persona engine & dataset | `cloakbrowser_open/persona.py`, `dataset_gen.py`, `data/open-personas.json` | Deterministic coherent persona generator & clean-room schema v2 dataset (11+ domains, 58 public GPUs with PCI IDs & WebGPU metadata, OS fonts/voices/textmetrics/media_devices/canvas/audio/sensors) + coherence validator. |
| Human input primitives | `cloakbrowser_open/human.py`, `human_playwright.py` | Clean-room Bezier/Fitts mouse planner, log-normal typing with shift/mistype/rollover, wheel scroll bursts, `CDPHuman` dispatcher, and full Playwright sync/async Page/Locator/Context/Browser humanization. |
| Widevine helper | `cloakbrowser_open/widevine.py` | Seeds Linux Widevine CDM hint file when a user-supplied CDM directory is present; never bundles/downloads the CDM. |
| GeoIP engine | `cloakbrowser_open/geoip.py` | Zero-dependency built-in pure-Python MaxMind `.mmdb` v2 reader (IPv4 & IPv6) offline by default, plus explicitly opt-in (`allow_network=True`) proxy-routed exit-IP resolution (HTTP/SOCKS5) and atomic MMDB download. |
| Offline Manager GUI | `cloakbrowser_open/manager.py`, `data/manager_ui.html` | Self-contained local web dashboard (`127.0.0.1:8765`, CSRF-protected, zero external CDN URLs) for profile CRUD, seed rerolling, persona preview, live launch/stop, binary patching, fingerprint probes, and GeoIP lookups. |
| Fingerprint probe | `cloakbrowser_open/probe.py` | Optional CDP probe (`websockets`) for WebGL/voices/canvas/audio/media queries/fonts. |
| Header check | `cloakbrowser_open/throttle.py` | Local TLS intercepting proxy test confirming `Sec-CloakBrowser: 1` is not sent. |
| Docker runtime | `docker/` + `scripts/build-image.sh` | Hardened Dockerfile, entrypoint, compose recipe (per-profile seed, font isolation, Xvfb screen pinning, noVNC, CDP). |
| Clean-room Chromium engine & build | `chromium/` (`src/components/cloakbrowser/`, `patches/0001..0012`, `build/`) | Standalone-tested C++17 fingerprint core (`components/cloakbrowser/`), 12 validated Chromium 159 integration patches, `args.gn`, `fetch-and-build.sh`, `Dockerfile.build`, and GitHub Actions workflow. |
| Reverse-engineering docs | `docs/reverse-engineering.md`, `docs/persona-schema.md`, `docs/feature-parity.md` | Binary/wrapper analysis, full 11-table persona schema, and honest vendor-vs-open parity matrix. |
| Docs | `docs/architecture.md`, `docs/legal.md` | Architecture, verification results, remaining detection vectors, and legal/clean-room notes. |

## Quick start

Run from this directory (no installation required; `python3 -m cloakbrowser_open`):

```bash
# 1. Check a user-supplied original binary
python3 -m cloakbrowser_open status /path/to/chrome.orig

# 2. Patch it (writes /path/to/chrome.orig and .orig backup)
python3 -m cloakbrowser_open patch /path/to/chrome

# 3. Inspect/decrypt the embedded persona table offline
python3 -m cloakbrowser_open tables /path/to/chrome --summary-only
python3 -m cloakbrowser_open tables /path/to/chrome -o /tmp/persona.json

# 4. Launch with a persistent profile seed and hardened flags
python3 -m cloakbrowser_open launch /path/to/chrome \
  --profile /tmp/cb-profile --seed 42424 --platform windows \
  --proxy http://user:pass@proxy.example:8080 \
  --timezone Europe/Berlin --locale de-DE \
  --port 9222 --dry-run

# 5. Open persona / dataset / human-input / manager GUI demos
python3 -m cloakbrowser_open persona --seed 42424 --platform windows
python3 -m cloakbrowser_open dataset validate
python3 -m cloakbrowser_open human-plan --seed 1 --text "Hello!" --start 0,0 --end 400,240 --delta-y 300
python3 -m cloakbrowser_open manager --binary /path/to/chrome --port 8765

# 6. Optional verification (probe needs `pip install .[probe]`)
python3 -m cloakbrowser_open probe /path/to/chrome --seed 42424 --platform windows
python3 -m cloakbrowser_open check-throttle /path/to/chrome

# 7. Revert if needed
python3 -m cloakbrowser_open revert /path/to/chrome
```

Install as a package (`pip install .`) to get the `cloakbrowser-open` console
script. Run all test suites with:

```bash
python3 -m unittest discover -s tests -v              # Python suite
node --test js/test/wrapper.test.ts                   # JS/TS wrapper suite (Node 22+)
make -C chromium/src/components/cloakbrowser/tests test  # C++17 core suite
python3 chromium/patches/validate_patches.py          # Chromium patch series check
bash chromium/build/fetch-and-build.sh --check-only   # Source-build preflight
```

## Docker

```bash
./scripts/build-image.sh /path/to/cloakbrowser-linux-x64 cloakbrowser-open:159
docker run -d --name cloak -p 127.0.0.1:9222:9222 \
  -v cloak-profile:/profile cloakbrowser-open:159
```

See `docker/DOCKER.md` for headless CDP, headed noVNC, Windows font mounting,
and Compose usage.

## Current status and honest limitations

* **Implemented and verified:** offline binary patcher (full SHA-256 checks),
  pure-Python AES-256-GCM persona-table decryption, clean-room schema v2 open
  persona dataset (58 public GPUs, 11+ domains), hardened launcher/Docker with
  fontconfig isolation, full sync/async Python Playwright isolated-world
  humanization, Node/TS Playwright + Puppeteer wrappers (`js/`), .NET 8 C#
  wrapper (`dotnet/`), zero-dependency pure-Python/JS/C# MaxMind `.mmdb` GeoIP
  (plus opt-in proxy-routed exit-IP/MMDB fetch), offline local Manager GUI
  (`cloakbrowser-open manager`), standalone-tested C++17 `components/cloakbrowser/`
  core (GCC & Clang `-Wall -Wextra -Werror`), 12 validated Chromium 159
  integration patches (`0001`–`0012`), and reproducible source-build pipeline
  (`chromium/build/`).
* **Requires a high-RAM build host to finish source compilation:** linking full
  upstream Chromium `159.0.8154.58` requires ~60 GiB checkout + >=32 GiB RAM +
  >=120 GiB disk. Run `chromium/build/fetch-and-build.sh` (or trigger
  `.github/workflows/chromium-build.yml`) on a build machine to fetch Chromium,
  reconcile any upstream hunk context drift in `0001`–`0012`, and produce a
  fully open-source `chrome` binary with zero vendor binary dependency.
* **Remaining detection limits:** headless macOS `(color-gamut: p3)` stays
  `false`; exact Windows glyph/emoji rendering needs real mounted Windows
  fonts; SwiftShader/headless tells, CDP/behavioral signals, and Linux TCP/IP
  fingerprint remain general environment ceilings.

## Legal

Read `docs/legal.md`. In short: this repository is original MIT code; it does
not include the vendor binary or vendor persona data. The vendor's Binary
License restricts redistribution/reverse engineering/modification of their
binary; use this toolkit only with a binary you are legally allowed to modify,
or better, wait for the clean-room source patch series described in
`docs/clean-room-roadmap.md`. Nothing here is legal advice.
