# CloakBrowser 159 — Clean-Room Open Toolkit & Offline License Patch

This repository provides two paths for using CloakBrowser `159.0.8154.58.4` on Linux x64:

1. **`cloakbrowser-open/`** — an MIT-licensed clean-room open-source toolkit:
   multi-language Playwright/Puppeteer wrappers in **Python**, **JavaScript/TypeScript**, and **.NET 8**;
   CDP isolated-world humanization (`humanize=True`); a deterministic schema v2 open persona dataset;
   zero-dependency pure-stdlib MaxMind `.mmdb` GeoIP; an offline local Manager GUI; a hardened Docker
   runtime with timezone alignment, Mesa 25 `/dev/dri` hardware Vulkan GPU passthrough, and
   Windows/macOS fontconfig isolation; plus a standalone-tested C++17 `components/cloakbrowser/` core
   and 12 zero-fuzz Chromium `159.0.8154.58` integration patches.
2. **`apply_license_patch.py` + `patch.json`** — a standalone offline binary patcher for users who
   still want to run the official CloakBrowser `159.0.8154.58.4` Linux x64 binary with online license
   checks, `install_id` tracking, the refcount leak, and `Sec-CloakBrowser: 1` header injection
   stripped out.

**Not included in this repository:** no vendor browser binary, no decrypted vendor persona tables,
and no license keys. The patcher operates on a `chrome` binary you supply; persona-table and
verification tools read a user-supplied binary at runtime and write decrypted data only when asked.

## Repository Layout

```text
.
├── README.md                  # Project overview, quick starts, and benchmarks
├── apply_license_patch.py     # Standalone zero-dep patcher for official CloakBrowser 159.0.8154.58.4
├── patch.json                 # Machine-readable manifest (offsets, bytes, SHA-256 hashes)
├── .github/workflows/         # CI for Python/JS/.NET/C++17/patches + Chromium source build
└── cloakbrowser-open/         # Clean-room MIT open-source toolkit, wrappers, Docker, & Chromium 159 patches
    ├── cloakbrowser_open/     # Python SDK, CLI, humanization, pure-Python MMDB GeoIP, Manager GUI, open dataset v2
    ├── js/                    # Node 22+ TypeScript/ESM Playwright & Puppeteer wrappers
    ├── dotnet/                # .NET 8 C# Playwright wrapper + xUnit suite
    ├── docker/                # Hardened Dockerfile, entrypoint (TZ, /dev/dri Mesa 25 Vulkan GPU, font isolation), compose
    ├── scripts/build-image.sh # Docker image builder
    ├── chromium/              # Standalone C++17 core + 12 zero-fuzz Chromium 159.0.8154.58 patches + build pipeline
    ├── docs/                  # Architecture, parity matrix, roadmap, schema, RE notes, legal
    └── tests/                 # 100 stdlib unittest tests
```

## Quick Start — `cloakbrowser-open` (Recommended)

Prerequisites: Python ≥ 3.10 (stdlib only; `pip install .[probe]` adds `websockets` for probing),
Node ≥ 22 for the JS/TS wrapper, .NET 8 for the C# wrapper.

### Python CLI

Run from `cloakbrowser-open/`:

```bash
cd cloakbrowser-open

# Inspect, patch, launch with a persistent per-profile seed and hardened flags
python3 -m cloakbrowser_open status /path/to/chrome
python3 -m cloakbrowser_open patch /path/to/chrome
python3 -m cloakbrowser_open launch /path/to/chrome \
  --profile /tmp/cb-profile --seed 42424 --platform windows \
  --proxy http://user:pass@proxy.example:8080 \
  --timezone America/New_York --locale en-US \
  --hardware-gpu auto --gpu-backend vulkan \
  --port 9222 --dry-run

# Persona, dataset, GeoIP, offline Manager GUI, and verification helpers
python3 -m cloakbrowser_open persona --seed 42424 --platform windows
python3 -m cloakbrowser_open dataset validate
python3 -m cloakbrowser_open geoip --ip 8.8.8.8 --db /path/to/GeoLite2-City.mmdb
python3 -m cloakbrowser_open manager --binary /path/to/chrome --port 8765
python3 -m cloakbrowser_open probe /path/to/chrome --seed 42424 --platform windows
python3 -m cloakbrowser_open check-throttle /path/to/chrome
```

`--hardware-gpu` accepts `off`, `on`, or `auto` (auto-detects `/dev/dri`); `--gpu-backend` accepts
`gl` or `vulkan`. `probe` requires `websockets` (`pip install .[probe]`).

### Python (Playwright)

```python
from playwright.sync_api import sync_playwright
from cloakbrowser_open import launch

with sync_playwright() as pw:
    browser = launch(
        pw,
        binary="/path/to/chrome",
        platform="windows",
        proxy="http://user:pass@proxy.example:8080",
        timezone="America/New_York",
        locale="en-US",
        humanize=True,
        human_preset="careful",
    )
    page = browser.contexts[0].pages[0] if browser.contexts and browser.contexts[0].pages else browser.new_page()
    page.goto("https://example.com")
```

`humanize=True` installs CDP isolated-world mouse/keyboard/scroll humanization with zero telemetry.

### JavaScript / TypeScript (Node 22+, Playwright & Puppeteer)

```ts
import { launch } from "cloakbrowser-open";

// Playwright
const browser = await launch({
  binaryPath: "/path/to/chrome",
  platform: "windows",
  proxy: "http://user:pass@proxy.example:8080",
  timezone: "America/New_York",
  locale: "en-US",
  humanize: true,
});
```

```ts
import { launch } from "cloakbrowser-open/puppeteer";

// Puppeteer
const browser = await launch({
  binaryPath: "/path/to/chrome",
  userDataDir: "/tmp/cb-pptr-profile",
  humanize: true,
});
```

### .NET 8 (Playwright)

```csharp
using CloakBrowserOpen;
using CloakBrowserOpen.Human;
using Microsoft.Playwright;

using var playwright = await Playwright.CreateAsync();

var options = new LaunchOptions
{
    BinaryPath = "/path/to/chrome", // or set CLOAKBROWSER_BINARY_PATH
    Platform = "windows",
    UserDataDir = "/tmp/cb-dotnet-profile",
    Proxy = "http://user:pass@proxy.example:8080",
    Timezone = "America/New_York",
    Locale = "en-US",
};

await using var browser = await CloakLauncher.LaunchAsync(playwright, options);
var page = await browser.NewPageAsync();

// Wrap page with isolated-world humanization
await using var human = await CloakLauncher.HumanizeAsync(page, HumanPreset.Careful);
await human.ClickAsync("#submit");
```

### Hardened Docker

From the repository root, patch your supplied binary and build `cloakbrowser-open:159`:

```bash
./cloakbrowser-open/scripts/build-image.sh /path/to/cloakbrowser-linux-x64
```

Run headless CDP with timezone alignment, optional `/dev/dri` hardware GPU passthrough, and optional
read-only Windows fonts:

```bash
docker run -d --name cloak \
  -p 127.0.0.1:9222:9222 \
  -v cloak-profile:/profile \
  -e TZ=America/New_York \
  --device /dev/dri:/dev/dri \
  -e HARDWARE_GPU=auto \
  -e GPU_BACKEND=vulkan \
  -v /path/to/Windows/Fonts:/usr/share/fonts/windows:ro \
  cloakbrowser-open:159
```

- **Timezone:** set `-e TZ=America/New_York` or `-e FINGERPRINT_TIMEZONE=America/New_York`
  (`FINGERPRINT_TIMEZONE` takes precedence) so the container clock, `Intl`, and
  `--fingerprint-timezone` all match your egress IP.
- **GPU:** `--device /dev/dri:/dev/dri` enables Mesa 25 RADV Vulkan (or GL) ANGLE rendering.
  `HARDWARE_GPU` is `auto` (default), `1`, or `0`; `GPU_BACKEND` is `vulkan` or `gl` (in headless
  mode the default `gl` automatically selects `vulkan`).
- **Windows fonts:** mounting real fonts read-only to `/usr/share/fonts/windows` switches fontconfig
  to a Windows-only config so Linux fallback families are hidden.
- **Headed noVNC:**

```bash
docker run -d --name cloak-vnc \
  -p 127.0.0.1:6080:6080 -p 127.0.0.1:9223:9222 \
  -v cloak-profile-vnc:/profile \
  -e HEADLESS=0 \
  cloakbrowser-open:159
# open http://127.0.0.1:6080/vnc.html
```

Full runtime details, Compose usage, Selenium/ChromeDriver notes, and security warnings are in
[`cloakbrowser-open/docker/DOCKER.md`](cloakbrowser-open/docker/DOCKER.md).

## Quick Start — Standalone Official Binary Patcher (`apply_license_patch.py`)

Target: official CloakBrowser **`159.0.8154.58.4` Linux x64 `chrome`**.

| | SHA-256 |
|---|---|
| Original | `c1fd17e239b88e6222c366157e415e669118d6a080b05dd79a792e95c8005be8` |
| Patched | `7239c73772d108906887117aa814f04b1b22c456fae2184ad64a0040619c7c62` |

The hardened patch is **3 edits / 160 bytes** (machine-readable manifest in
[`patch.json`](patch.json)):

1. **`LicenseRuntime::Start` hook** — file offset `0xEDC4E17` (vaddr `0xEDC5E17`), 13 bytes; jumps to
   the code cave after the original prologue.
2. **Code cave + persona key vector + cleanup fix** — file offset `0x3F8DBC0` (vaddr `0x3F8EBC0`),
   144 bytes; stores the 32-byte build-wide persona-table key vector at `LicenseRuntime+0xB0` for
   renderer forwarding, decrypts the persona tables, marks licensed/started, resolves table waiters,
   and jumps to the original cleanup path `0xEDC5E24` (fixing the old patch's scoped_refptr refcount
   leak). Stub assembly: [`cloakbrowser-open/cloakbrowser_open/data/stub159.s`](cloakbrowser-open/cloakbrowser_open/data/stub159.s).
3. **`Sec-CloakBrowser` predicate disable** — file offset `0xA7557B0` (vaddr `0xA7567B0`), 3 bytes
   (`xor eax, eax; ret`); no `Sec-CloakBrowser: 1` header is ever injected.

The patcher verifies the full original and patched SHA-256, creates a verified `<binary>.orig`
backup, and auto-upgrades the superseded 21-byte 159 patch from `.orig`.

```bash
# Inspect patch state without writing (via cloakbrowser-open)
(cd cloakbrowser-open && python3 -m cloakbrowser_open status /path/to/cloakbrowser-linux-x64/chrome)

# Apply the hardened patch (writes chrome.orig, verifies both SHA-256 values)
./apply_license_patch.py /path/to/cloakbrowser-linux-x64/chrome

# Revert from <binary>.orig
./apply_license_patch.py --revert /path/to/cloakbrowser-linux-x64/chrome

# Quick no-license smoke test
env -u CLOAKBROWSER_LICENSE_KEY /path/to/cloakbrowser-linux-x64/chrome \
  --headless=new --no-sandbox --disable-dev-shm-usage \
  --dump-dom 'data:text/html,<h1>ok</h1>'
```

Result: no license key or online session required, no `install_id` created, no requests to
`cloakbrowser.dev`, `eu1`, or `us1`, no header injection, and the encrypted persona tables are
decrypted in both browser and renderer processes.

## Clean-Room Chromium `159.0.8154.58` Source Build (`cloakbrowser-open/chromium/`)

- **`src/components/cloakbrowser/`** — dependency-free C++17 fingerprint core (switches, deterministic
  PRNG, persona-table JSON loader/store, thread-safe fingerprint config) and unit tests, compiled and
  tested under both **GCC and Clang** with `-Wall -Wextra -Werror`.
- **`patches/0001`–`0012`** — ordered Chromium integration patch series verified applying **12/12
  sequentially with 0 fuzz** against real Chromium `159.0.8154.58` and
  `ungoogled-chromium 159.0.8154.58-1`; `validate_patches.py` checks diff syntax, series ordering,
  and clean-room tokens.
- **`build/`** — `args.gn`, `fetch-and-build.sh`, `Dockerfile.build`, and build documentation.

```bash
./cloakbrowser-open/chromium/build/fetch-and-build.sh --check-only
```

`--check-only` runs the source-build preflight without fetching or compiling Chromium. Linking the
full Chromium binary requires a build host with **≥ 32 GiB RAM and ≥ 120 GiB disk** (or the
[`.github/workflows/chromium-build.yml`](.github/workflows/chromium-build.yml) workflow). Until that
binary is built, runtime browser execution uses the user-supplied patched 159 binary.

See [`cloakbrowser-open/chromium/README.md`](cloakbrowser-open/chromium/README.md) for the full
pipeline.

## Verified Bot-Detection Benchmark & Comparison vs Official CloakBrowser

Live results comparing official CloakBrowser (`chrome.orig` + vendor flags) with the patched 159
binary driven by `cloakbrowser-open`:

| Check | Official CloakBrowser (`chrome.orig` + vendor flags) | Patched 159 + `cloakbrowser-open` |
|---|---|---|
| Sannysoft | **31/31** | **31/31** |
| Rebrowser Bot Detector | **19 green / 1 yellow** (`headless` warning on macOS: `any-pointer: none`) | **0 red / 0 yellow** — isolated-world CDP + `CDPHuman` (naive `Runtime.enable` gave 2 red + 1 yellow) |
| DeviceAndBrowserInfo | **"You are human!", 0/22 flags** | **"You are human!", 0/22 flags** |
| BrowserScan | **17/17 Normal** | **17/17 Normal** |
| BrowserLeaks WebRTC / WebGL | **No Leak**; identical WebGL hashes (software SwiftShader in Docker) | **No Leak**; hardware Vulkan WebGL hash via `--device /dev/dri` (**0 SwiftShader warnings**) |
| CreepJS | **0% headless, 0% stealth, 0 lies**; 25% Win / 31% macOS `likeHeadless` | **0% headless, 0% stealth, 0 lies**; 25% `likeHeadless` on Windows (light theme + standard desktop Chrome 159 API gaps), drops to 19% on dark theme |
| Pixelscan | Bot check PASS; Location PASS on native (UTC fail in default Docker); Fingerprint `"Masking detected"` (same `/s/api/co` false positive) | **Browser / Location / Proxy / Bot check all PASS** when `TZ`/`FINGERPRINT_TIMEZONE` matches egress IP; Fingerprint `"Masking detected"` is Pixelscan's `/s/api/co` `osFontsStatus` server-side false positive (reproduced identically on genuine headed stock Chrome 159) |
| `mediaDevices` | 1 kind (`audiooutput`) | **3 kinds** (`audioinput`, `videoinput`, `audiooutput`) |
| Vendor tracking | Contacts `cloakbrowser.dev`, creates `install_id`, sends `Sec-CloakBrowser: 1`, consumes a license seat | **0 calls** to `cloakbrowser.dev`; no `install_id`, no `Sec-CloakBrowser: 1`, no license seat |

## Running Tests

From the repository root:

```bash
# Python — 100 stdlib unittest tests
(cd cloakbrowser-open && python3 -m unittest discover -s tests -v)

# JS/TS — 35 tests + TypeScript build (Node 22+)
(cd cloakbrowser-open/js && node --test test/wrapper.test.ts && npm run build)

# .NET 8 — 19 xUnit tests
(cd cloakbrowser-open/dotnet && dotnet test CloakBrowserOpen.sln)

# C++17 core — GCC & Clang -Wall -Wextra -Werror
make -C cloakbrowser-open/chromium/src/components/cloakbrowser/tests test

# Chromium patch validator
python3 cloakbrowser-open/chromium/patches/validate_patches.py

# Full Chromium source-build preflight
bash cloakbrowser-open/chromium/build/fetch-and-build.sh --check-only
```

## Documentation & Legal

- [`cloakbrowser-open/README.md`](cloakbrowser-open/README.md) — toolkit overview and component table
- [`cloakbrowser-open/docker/DOCKER.md`](cloakbrowser-open/docker/DOCKER.md) — Docker build/run, timezone, GPU, fonts, noVNC, Compose
- [`cloakbrowser-open/docs/feature-parity.md`](cloakbrowser-open/docs/feature-parity.md) — vendor-vs-open parity matrix
- [`cloakbrowser-open/docs/architecture.md`](cloakbrowser-open/docs/architecture.md) — patcher, table decryption, flags, fonts, Docker, detection limits
- [`cloakbrowser-open/docs/clean-room-roadmap.md`](cloakbrowser-open/docs/clean-room-roadmap.md) — path to a fully open-source Chromium build
- [`cloakbrowser-open/docs/persona-schema.md`](cloakbrowser-open/docs/persona-schema.md) — open schema v2 persona dataset
- [`cloakbrowser-open/docs/reverse-engineering.md`](cloakbrowser-open/docs/reverse-engineering.md) — binary and wrapper analysis
- [`cloakbrowser-open/docs/legal.md`](cloakbrowser-open/docs/legal.md) — legal and clean-room notes
- [`cloakbrowser-open/chromium/README.md`](cloakbrowser-open/chromium/README.md) — C++17 core, patches `0001`–`0012`, build pipeline

**Legal summary:** Original code in this repository is MIT-licensed. No vendor binary, vendor
license keys, decrypted vendor persona data, or vendor telemetry endpoints are included.
`apply_license_patch.py` modifies a proprietary binary you supply; the vendor's Binary License
restricts redistribution, reverse engineering, and modification of that binary, so use the patcher
only on a binary you are legally entitled to modify and do not redistribute patched binaries or
vendor assets. Read [`cloakbrowser-open/docs/legal.md`](cloakbrowser-open/docs/legal.md) before
modifying any proprietary binary. This project is not affiliated with or endorsed by CloakHQ, and
nothing here is legal advice.
