# Reverse-engineering notes (how CloakBrowser 159 works)

This summarizes the binary/wrapper analysis used to build `cloakbrowser-open`.
Full local audit: `../../../Info/audit-2026-12-29.md` in the original
workspace (outside this repository).

## Binary foundation

* `ungoogled-chromium` `159.0.8154.58` base, stripped PIE ELF, branded
  `CloakBrowser 159.0.8154.58.4`; reduced UA `Chrome/159.0.0.0`.
* Proprietary H.264/AAC enabled; Widevine EME supported (CDM supplied by user).
* ~229 Google service domains replaced with `.qjz9zk` placeholders; residual
  live URLs only user-triggered (address-bar search, spellcheck dictionary, Web
  Store) plus standard CRL/OCSP/DoH/STUN lists.
* Original binary SHA-256:
  `c1fd17e239b88e6222c366157e415e669118d6a080b05dd79a792e95c8005be8`.
* Hardened patched SHA-256:
  `7239c73772d108906887117aa814f04b1b22c456fae2184ad64a0040619c7c62`.

## License runtime and persona-key handshake

* `LicenseRuntime::Start` (vaddr `0xEDC5E00`, file `0xEDC4E00`) sets
  `[this+0x122]=1`, reads `CLOAKBROWSER_LICENSE_KEY` / `~/.cloakbrowser/license.key`,
  sends `POST /api/license/session/start` to `cloakbrowser.dev` (failover
  `eu1.`/`us1.`), heartbeats every server-set interval, `/end` on clean exit.
  Failure calls `_exit` with 76/77/78/79.
* Request contains plaintext key, persistent `install_id` UUID
  (`~/.cloakbrowser/install_id`), per-launch `instance_id`, ephemeral X25519
  `k_pub`, platform/version.
* Server response includes signed token with `K_wrapped` (92 bytes: server
  ephemeral pubkey 32 + nonce 12 + encrypted key 32 + tag 16). `0xEDCA440`
  performs X25519 + HKDF (domain `cloakbrowser fp-table K v1|`) to recover the
  32-byte build key `K`.
* Success path moves `K` into `LicenseRuntime+0xB0` (`{ptr,size,capacity}`),
  calls `0xEDC0DC0(K, 32)` to AES-256-GCM-decrypt the 3.7 MB `.rodata` blob
  (nonce `0x2D66860`, data `0x2D6686C`, length `0x38B3CD`), and calls
  `0xEDC52D0` to set `[this+0xE0]=1` and unblock navigation.
* Renderer/child processes need `K` too: the browser forwards the `+0xB0` key
  vector via renderer preferences; children call decrypt at `0x9E6634A`,
  `0x12F4D7BA`, `0x14C316BD`, `0x14C32C03`.
* `CloakBrowserNavigationThrottle` predicate at `0xA7567B0` returns true only
  for `https://cloakbrowser.dev` and adds `Sec-CloakBrowser: 1`.

## The hardened 3-edit patch

1. Hook `LicenseRuntime::Start` at `0xEDC4E17` (after prologue) with
   `jmp 0x3F8EBC0` + NOPs.
2. Code cave at `0x3F8EBC0` (144 bytes of `0xCC` padding): saves `rdx`/`this`,
   allocates 0x30 bytes via `_Znwm`, copies key into `[this+0xB0]` vector,
   calls decrypt/resolve, sets `[this+0x121]=0x0101`, restores `rdx`, jumps to
   original cleanup `0xEDC5E24` to release both `scoped_refptr` args.
3. Patch throttle predicate at `0xA7567B0` to `xor eax,eax; ret`.

Result: no key read/write, no license/HTTP traffic, no install_id, tables
decrypt in browser+renderer, no vendor header, no refcount leak.

## Custom switches observed in the binary

31 `fingerprint*` switches plus inherited noise flags and license flags:

* Core: `--fingerprint`, `--fingerprint-platform`, `--fingerprint-platform-version`,
  `--fingerprint-brand`, `--fingerprint-brand-version`, `--fingerprint-locale`.
* Display/headless: `--fingerprint-screen-width`, `--fingerprint-screen-height`,
  `--fingerprint-taskbar-height`, `--fingerprint-display-dpr`,
  `--fingerprint-window-chrome`, `--fingerprint-headless`.
* Hardware: `--fingerprint-hardware-concurrency`, `--fingerprint-device-memory`,
  `--fingerprint-max-touch-points`, `--fingerprint-storage-quota`.
* GPU/canvas: `--fingerprint-gpu-vendor`, `--fingerprint-gpu-renderer`,
  `--fingerprint-noise`, plus `--spoof-webgl-info`,
  `--fingerprinting-canvas-image-data-noise`,
  `--fingerprinting-canvas-measuretext-noise`,
  `--fingerprinting-client-rects-noise`.
* Audio/media: `--fingerprint-sapi-voices`, plus `[fp-audio]` and
  `[fp-first-call]` timing (WebCodecs video encoder query / WebGPU adapter).
* Fonts: `--fingerprint-windows-font-metrics`.
* New in 159: `--fingerprint-battery`, `--fingerprint-network`,
  `--fingerprint-bluetooth`, `--fingerprint-display-dpr`, `[fp-adlist]`.
* Locale/search/cookies: `--fingerprint-timezone`, `--fingerprint-search-engine`,
  `--fingerprint-allow-3p-cookies`, `--fingerprint-portable-cookies`
  (cookie key `cloakbrowser-portable-cookie-key-v1`).
* WebRTC/proxy: `--fingerprint-webrtc-ip`, `--fingerprint-transparent-proxy`,
  `--fingerprint-transparent-proxy-dns` (159 adds SOCKS5).
* License: `--license-route`, `--license-through-proxy`.

## Wrapper layer (vendor repo, MIT)

* Python/JS/.NET wrappers around Playwright/Puppeteer; strips
  `--enable-automation`, `--enable-unsafe-swiftshader`; defaults no_viewport,
  start-maximized, ignore-gpu-blocklist (headed/Windows); persists 5-digit seed
  in `.cloakbrowser-seed`; passes credentialed proxies via `--proxy-server`;
  warns about missing Windows fonts.
* Humanize (`humanize=True`): full Playwright patch engine — isolated-world
  selector resolution, hit-target/actionability checks, Bezier cursor strokes
  with overshoot/correction, log-normal typing timing with rollover/mistypes/
  shift handling via CDP `Input.dispatchKeyEvent`, wheel scroll bursts, idle
  drift.
* Optional geoip: downloads GeoLite2-City.mmdb from a GitHub mirror and queries
  ipify/checkip/ifconfig for exit IP; optional Widevine hint seeding; license
  validation/download/update calls (skipped with `CLOAKBROWSER_BINARY_PATH`).
* Bundled `chromedriver` has stock `cdc_*` globals; prefer CDP.

## Detection gaps found during verification

* Headless Linux macOS persona reported `(pointer: none)`/`(hover: none)` —
  fixed in our launcher/Docker with `--blink-settings=...` (vendor binary did
  not); `(color-gamut: p3)` remains false headless.
* Font panics in Docker: missing Windows fonts leak Linux families; our
  Docker/fontconfig isolates Windows-only fonts when mounted and hides URW/
  crosextra aliases appropriately. Generic CSS family aliases must be pinned
  for both mounted and unmounted modes.
* Media device enumeration on headless Linux returned only `audiooutput`; our
  launcher adds `--use-fake-device-for-media-stream` (kinds exposed, labels
  empty until permission; no fake-ui auto-grant).
* Headed Xvfb 1920x1080 vs random persona screen mismatch — we pin
  `--fingerprint-screen-width/height` to the Xvfb size.
* Remaining ceilings: SwiftShader/headless tells, CDP/behavioral ML, Linux TCP
  stack fingerprint, vendor-fixed taskbar/canvas timing quirks, bundled
  chromedriver cdc_*.

## What is not reverse-engineered into source yet

The vendor's ~108 C++ patch implementations are not in the public repo; only
their switches, subsystems, and observed behavior are documented. The
decrypted calibration tables contain vendor-observed site-specific payloads and
measurements that should not be copied; an open dataset must be generated
independently. See `feature-parity.md` and `clean-room-roadmap.md`.
