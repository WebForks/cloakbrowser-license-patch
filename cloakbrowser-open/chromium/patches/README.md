# Clean-room Chromium integration patches

These patches wire upstream `ungoogled-chromium 159.0.8154.58` into the
dependency-free clean-room C++17 engine in `../src/components/cloakbrowser/`.
Keeping all persona generation, PRNG, JSON table parsing, and noise math inside
`//components/cloakbrowser` keeps each upstream diff minimal and easy to rebase
across Chromium milestones.

## Ordered patch series (`series`)

| # | Patch file | Subsystems | Integration summary |
|---|---|---|---|
| 0001 | `0001-switches-and-component-gn.patch` | `chrome/app`, `chrome/browser`, `content/browser`, `content/child` | Links `//components/cloakbrowser`, initializes `FingerprintConfig` early from CLI switches, propagates resolved switches to renderer children. |
| 0002 | `0002-persona-table-loader.patch` | `chrome/browser`, `content/browser/gpu`, `content/browser/utility` | Loads open JSON persona tables (`--fingerprint-tables` or `<exe_dir>/open-personas.json`) with fallback to `BuiltinDefaults()`, forwards switches to GPU/utility processes. |
| 0003 | `0003-ua-and-client-hints.patch` | `components/embedder_support`, `content/browser/client_hints`, `third_party/blink` | Rewrites reduced User-Agent, `navigator.platform`, `navigator.languages`, and `Sec-CH-UA*` headers coherently with persona. |
| 0004 | `0004-headless-window-display.patch` | `headless/lib/browser`, `third_party/blink/renderer/core/frame` | Sets `navigator.webdriver=false`, enables `window.chrome` and removes `HeadlessChrome` in headless mode, enforces coherent `screen.*`, `devicePixelRatio`, and `outer`/`inner` geometry. |
| 0005 | `0005-hardware-storage-sensors.patch` | `third_party/blink`, `storage/browser/quota` | Spoofs `hardwareConcurrency`, `deviceMemory`, `maxTouchPoints`, storage quota, `BatteryManager`, `NetworkInformation`, and `Bluetooth.getAvailability()`. |
| 0006 | `0006-gpu-webgl-webgpu.patch` | `third_party/blink/renderer/modules/webgl`, `modules/webgpu` | Returns coherent `WEBGL_debug_renderer_info` vendor/renderer, `MAX_TEXTURE_SIZE`, and WebGPU `GPUAdapterInfo` / adapter limits. |
| 0007 | `0007-canvas-and-rects-noise.patch` | `third_party/blink/renderer/modules/canvas`, `core/html/canvas`, `core/dom` | Applies deterministic seeded ±1 LSB RGBA noise to `getImageData`/`toDataURL` and deterministic sub-pixel adjustments to `getBoundingClientRect`/`getClientRects`. |
| 0008 | `0008-audio-voices-media-timing.patch` | `modules/webaudio`, `modules/speech`, `modules/mediastream`, `modules/webcodecs`, `modules/webgpu` | Applies `OfflineAudioContext` calibration, platform `speechSynthesis` voice catalog, deterministic `MediaDevices` IDs (preserving permission-gated labels), and one-shot first-call cold-start latency for WebCodecs & WebGPU. |
| 0009 | `0009-fonts-and-textmetrics.patch` | `platform/fonts`, `modules/canvas/canvas2d` | Applies platform font allowlist in `FontCache` (native when disabled) and platform width scaling + sub-pixel shaping in `measureText`. |
| 0010 | `0010-timezone-search-cookies-adlist.patch` | `core/timezone`, `components/search_engines`, `components/content_settings`, `components/os_crypt`, `components/subresource_filter` | Native ICU timezone override, default search engine override, 3P cookie toggle, portable cookie key (`cloakbrowser-open-portable-cookie-key-v1`), and local-only subresource filter rulesets. |
| 0011 | `0011-webrtc-and-transparent-proxy.patch` | `third_party/webrtc`, `services/network`, `net/dns` | Rewrites WebRTC ICE candidate IP (`--fingerprint-webrtc-ip`), wires transparent HTTP/SOCKS5 proxy config, and suppresses direct local DNS lookups when `--fingerprint-transparent-proxy-dns` is enabled. |
| 0012 | `0012-clean-defaults.patch` | `chrome/browser/spellchecker`, `components/component_updater`, `chrome/browser/sync` | Keeps clean offline defaults (no unsolicited spellcheck downloads, component-updater pings, or sync startup). |

## Validation

Run the patch series validator at any time (no Chromium checkout required):

```bash
python3 cloakbrowser-open/chromium/patches/validate_patches.py
```

The validator verifies:
1. `series` ordering and 1:1 correspondence with every `*.patch` file in this directory.
2. Strict unified diff syntax (`diff --git`, `--- a/...`, `+++ b/...`, and exact `@@ -old_start,old_count +new_start,new_count @@` hunk line counts).
3. Zero proprietary/vendor strings across the entire patch series and `chromium/src/components/cloakbrowser/`.

## Conventions

* No vendor code, encrypted tables, or license endpoints.
* Heavy logic lives in `chromium/src/components/cloakbrowser/`; upstream patches stay small and focused on wiring into `cloakbrowser::FingerprintConfig::Get()`.
* Every patch is independently revertible and documents its target Chromium revision, touched files, and verification bar.
