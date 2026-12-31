# Clean-room roadmap: from binary patch to a fully open-source browser

This repository implements the complete **offline patch and hardened runtime**
around a user-supplied CloakBrowser 159 binary (Phase 0), plus a source-ready
clean-room implementation built on open-source Chromium / ungoogled-chromium:
the C++17 `components/cloakbrowser/` core, schema v2 open persona dataset,
ordered `0001`–`0012` Chromium 159 integration patches, and reproducible build
pipeline (Phases 1–3). Compiling and linking the full browser binary on a
high-RAM build host is the remaining step; no proprietary binary or vendor
persona data is required by the clean-room path.

## Principles

* **No vendor code or data copied.** The vendor wrapper is MIT but the browser
  binary and persona table are proprietary. Implement patches from observed
  behavior/specifications and use independently sourced or generated persona
  data.
* **Stay inside upstream licenses.** Chromium is BSD-3-Clause;
  ungoogled-chromium's patch set has its own BSD-style license. New patches in
  this repository are MIT (or BSD-3-compatible).
* **Open data.** Do not ship the decrypted vendor table. Build a generator and
  dataset from public sources and reproducible measurements; keep provenance
  for every catalog.

## Target base

* Chromium / ungoogled-chromium `159.0.8154.58` (Linux x64 first; later macOS
  and Windows).
* Build with proprietary media codecs (H.264/AAC) enabled; Widevine CDM is
  supplied separately by the user, not bundled.
* Remove all vendor license/runtime endpoints; there is no license gate,
  heartbeat, install ID, or encrypted table.

## Scaffold layout (`chromium/`)

```
chromium/
  README.md
  src/components/cloakbrowser/   # standalone-tested C++17 core (GCC & Clang -Wall -Wextra -Werror)
  build/
    args.gn
    fetch-and-build.sh
    Dockerfile.build
    README.md                    # build args, toolchain, reproducible-build notes
  patches/
    series                       # ordered 0001–0012 patch list (quilt-style)
    validate_patches.py          # preflight validator (series/applicability/drift)
    README.md                    # clean-room patch specifications
    0001-...0012-...             # Chromium 159 integration patches
```

`chromium/patches/series` now lists the ordered `0001`–`0012` clean-room
Chromium 159 integration patches, alongside `validate_patches.py`, the
standalone-tested C++17 `chromium/src/components/cloakbrowser/` core (GCC &
Clang `-Wall -Wextra -Werror`), and `chromium/build/{args.gn,fetch-and-build.sh,
Dockerfile.build}` plus `.github/workflows/chromium-build.yml`. Each patch
applies after the ungoogled-chromium patch set against a pinned
`159.0.8154.58` checkout; any upstream hunk-context drift is reconciled when
the full build is executed.

## Patch specification areas (from the binary audit)

Implement in Blink/Content/Net/Chrome:

1. **Seed + persona selection**
   * `--fingerprint=<seed>` deterministic PRNG (document algorithm; avoid
     vendor-exact constants where they are fingerprintable).
   * `--fingerprint-platform` / `platform-version` / `brand` / `brand-version`
     / `locale`.
   * Persona tables loaded from an open JSON file (same 11-table schema as
     `docs/architecture.md` §2: GPU, voices, fonts, textmetrics, canvas, audio,
     media_devices).
2. **Navigation / client hints**
   * `navigator.userAgent`, `navigator.platform`, `navigator.languages`,
     `Sec-CH-UA*` headers (`content/browser/client_hints`).
   * Remove `HeadlessChrome`; reduce default UA; coherent brand/version.
3. **Window / display / headless**
   * `--fingerprint-screen-width/height/taskbar-height/display-dpr`,
     `--fingerprint-window-chrome`, `--fingerprint-headless`.
   * `window.chrome.{app,csi,loadTimes}` in `--headless=new`;
     `navigator.webdriver=false`; coherent `outer/inner` and `availHeight`.
4. **Hardware / quotas**
   * `hardwareConcurrency`, `deviceMemory`, `maxTouchPoints`,
     `StorageManager.estimate()` quota.
   * Battery, NetworkQuality, WebBluetooth personas
     (`--fingerprint-battery/network/bluetooth`).
5. **GPU / WebGL / WebGPU / canvas**
   * Vendor/renderer tables (open GPU list with PCI IDs), ANGLE strings,
     WebGPU adapter info consistency, max texture/extension limits.
   * Seeded noise for Canvas2D, OffscreenCanvas, `toDataURL`/`toBlob`,
     `getImageData`, `measureText`, `getClientRects`.
   * GPU-raster readback/compositor hooks if needed.
6. **Audio / timing / media / voices**
   * OfflineAudioContext calibration per platform; speechSynthesis voices from
     open catalog; media device labels/kinds; WebCodecs/WebGPU first-call
     cold-start timing simulation.
7. **Fonts / text metrics**
   * Windows/macOS font allowlist and shaping adjustments; keep real system
     font behavior native when no spoofing is requested.
   * Provide fontconfig isolation helper (already in `fonts.py`).
8. **Timezone / search / cookies / adblock**
   * Native Blink/ICU timezone override (`--fingerprint-timezone`) without CDP.
   * Search engine override, third-party cookies option, portable cookie key,
     subresource filter ruleset handling.
9. **WebRTC / proxy**
   * `--fingerprint-webrtc-ip`; transparent HTTP/SOCKS5 proxy + DNS through
     proxy (`network_service`, resolver config).
10. **Clean defaults**
    * Disable background networking/telemetry (ungoogled-chromium base),
      spellcheck downloads, component updates, sync by default in this build.
11. **Open persona dataset generator**
    * GPU catalog: public PCI ID/GPU name lists.
    * Font lists: OS documentation/default install sets.
    * Voices: platform voice catalogs from public docs; local service flags.
    * Text metrics/canvas/audio: generated from open fonts/toolchains or
      independently measured; never copy the vendor blob.
    * Deterministic validation script checks coherence across tables
      (GPU vendor ↔ WebGPU backend, font ↔ platform, voices ↔ locale, etc.).

## Phases

- **Phase 0 (done):** offline binary patcher, table decryptor, hardened
  launcher/wrappers (Python, JS/TS, .NET 8), pure-stdlib MMDB GeoIP, offline
  Manager GUI, fontconfig, Docker, probe/verifier suite.
- **Phase 1–3 (source-ready, unlinked):** standalone C++17
  `components/cloakbrowser/` core, schema v2 clean-room open dataset
  (`data/open-personas.json` / `dataset_gen.py`), ordered `0001`–`0012`
  Chromium 159 integration patches, and the `chromium/build/` pipeline are
  implemented and unit/preflight-verified. Compiling and linking full upstream
  Chromium `159.0.8154.58` requires executing
  `chromium/build/fetch-and-build.sh` on a >=32 GiB RAM / >=120 GiB disk build
  host and reconciling any upstream hunk context drift.
- **Phase 4 (next):** full-build detection regression suite, signed
  reproducible builds, macOS/Windows native builds.

## Test bar for every patch

* Unit/behavior tests in Chromium's test harness or a small `content_shell`
  probe page.
* Cross-check against `cloakbrowser_open.probe` output (same CLI/JSON) so the
  clean-room binary and offline-patched binary can be compared field-by-field.
* No vendor endpoints or license keys; `throttle.py` must pass trivially.
* Rebase notes per Chromium milestone; keep each patch small and documented.
