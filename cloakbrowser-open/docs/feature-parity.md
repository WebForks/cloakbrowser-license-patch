# Feature parity: vendor CloakBrowser 159 vs cloakbrowser-open

Legend: **Yes** = implemented and verified in this repo; **Partial** =
implemented with documented limits; **Source-ready (unlinked)** = clean-room
C++17 engine + patches + build pipeline implemented and unit-tested standalone,
awaiting full Chromium 159 build on a high-RAM build host; **Vendor binary** =
runtime browser execution currently uses the patched user-supplied 159 binary
until a clean-room Chromium binary is compiled.

| Feature | Vendor | cloakbrowser-open | Status |
|---|---|---|---|
| 108 source-level C++ fingerprint patches | Closed binary only; not in repo | Clean-room C++17 `chromium/src/components/cloakbrowser/` core (compiled & tested under GCC & Clang) + ordered `0001–0012` Chromium 159 patch series + `args.gn`/`fetch-and-build.sh`/`Dockerfile.build`; offline binary patch remains available until compiled on a >=32 GiB RAM build host | **Source-ready (unlinked)** + offline 159 patch |
| License gate removal, no license network / install_id | Requires key + online session | `patcher.py` hooks Start; verified no traffic/install_id; clean-room C++ core has no license gate at all | **Yes** |
| Offline persona-table decryption | Closed, server-wrapped key | Pure-Python AES-256-GCM + table loader/summary | **Yes** |
| Persona tables / calibration data | Proprietary encrypted blob | Clean-room `dataset_gen.py` + `data/open-personas.json` (schema v2: 11+ domains, 58 public GPUs with PCI IDs & WebGPU metadata, OS fonts/voices/OpenType textmetrics/media_devices/canvas/audio/battery/network/bluetooth) + coherence validator; zero vendor data bundled | **Yes** (clean-room open dataset) |
| Vendor header injection (`Sec-CloakBrowser`) | Sent to cloakbrowser.dev | Predicate patched to `xor eax,eax; ret`; verified absent; never present in clean-room C++ core | **Yes** |
| Refcount cleanup in Start hook | N/A (old patch leaked) | Jumps to original cleanup `0xEDC5E24` | **Yes** |
| Core identity switches (platform/version/brand/locale) | CLI flags | Managed in launcher/wrappers + all 32 `--fingerprint-*` switches in C++ `switches.cc` | **Yes** |
| Display/window/headless flags (screen/taskbar/DPR/window.chrome) | CLI flags | Screen pinning in launcher/Docker + full geometry resolver in `persona.py` & C++ `fingerprint_config.cc` | **Yes** |
| Hardware/storage/battery/network/bluetooth personas | CLI flags (159) | Modeled in open dataset v2 + C++ `fingerprint_config.cc` + pass-through flags | **Yes** |
| WebGL/WebGPU/canvas/audio/voices/media/font/textmetric patches | C++ in binary | Works live via patched 159 binary; clean-room C++17 implementations tested standalone in `components/cloakbrowser/` + patches `0006`–`0009` | **Source-ready (unlinked)** + offline 159 patch |
| Timezone, locale, search engine, 3P & portable cookies | CLI flags | `--timezone`, `--locale`, `--search-engine`, `--allow-3p-cookies`, `--portable-cookies` in Python/JS/.NET + C++ patch `0010` | **Yes** |
| WebRTC IP + proxy routing | CLI flags + wrapper proxy handling | Inline HTTP/HTTPS + SOCKS5 credential normalization, IPv6 brackets, bypass lists in Python/JS/.NET + C++ patch `0011` | **Yes** |
| Extension loading | wrapper `extension_paths` | `--extension` / `extension_paths` in Python/JS/.NET | **Yes** |
| Persistent per-profile seed | `.cloakbrowser-seed` 5-digit | Identical atomic 5-digit format across Python, JS/TS, .NET, Manager GUI, and Docker | **Yes** |
| Hardened background/telemetry flags | wrapper/Playwright defaults + manual | Built into Python, JS/TS, .NET, Manager GUI, Docker, and C++ patch `0012` | **Yes** |
| Humanization (`humanize=True`: mouse/typing/scroll) | Playwright/Puppeteer patch engine, isolated worlds, hit-target/actionability | Full sync & async Python (`human_playwright.py`), JS/TS Playwright + Puppeteer (`js/src/human/`), and .NET (`dotnet/.../Human/`) with CDP `Page.createIsolatedWorld`, hit-target/actionability checks, scroll-into-view, presets (`default`/`careful`), and `no_viewport=True` default | **Yes** |
| Multi-language wrappers | Python + JS + .NET (Playwright & Puppeteer) | Python (`wrapper.py`), JS/TS Playwright + Puppeteer (`js/` — Node 22+ test suite passing), .NET 8 C# (`dotnet/` + xUnit suite) — zero license/update/telemetry calls | **Yes** |
| GeoIP timezone/locale from proxy | Downloads GeoLite2 DB + echo services | Built-in zero-dependency pure-Python / pure-JS / pure-C# MaxMind `.mmdb` v2 readers (offline by default) + explicitly opt-in (`allow_network=True`) proxy-routed exit-IP resolution (HTTP & SOCKS5) and atomic MMDB download | **Yes** |
| Widevine CDM hint seeding | Linux hint file from sideloaded CDM | Implemented in Python, JS/TS, and .NET; never bundles/downloads proprietary CDM | **Yes** |
| Fingerprint probe / verification | CLI `info`, tests | `probe.py` CDP probe + `throttle.py` header check + unit tests | **Yes** |
| Docker recipe | Vendor wrapper Dockerfile (downloads binary) | Hardened Dockerfile/entrypoint/compose (per-profile seed, Windows/macOS fontconfig isolation with strong generic aliases, Xvfb screen pinning, noVNC/CDP) | **Yes** |
| CLI | `cloaktest`, `login`, `info` | `status`, `patch`, `revert`, `tables`, `seed`, `launch`, `probe`, `check-throttle`, `persona`, `human-plan`, `geoip`, `dataset`, `manager` | **Yes** |
| Manager GUI / profiles app | Separate vendor repo | Offline local web Manager GUI (`cloakbrowser-open manager`, `127.0.0.1:8765`, CSRF-protected, zero CDN/external URLs) for profile CRUD, seed reroll, persona preview, live launch/stop, binary patching, fingerprint probes, and GeoIP | **Yes** |
| Source-level browser build | Vendor distributes closed binaries | Reproducible `chromium/build/{args.gn,fetch-and-build.sh,Dockerfile.build}` + `.github/workflows/chromium-build.yml` (preflight verified; full Chromium link requires >=32 GiB RAM / >=120 GiB disk build host) | **Source-ready (unlinked)** |

## Bottom line

Every wrapper, runtime, humanization, multi-language SDK (Python, JS/TS
Playwright + Puppeteer, .NET 8), pure-stdlib GeoIP MMDB engine, offline Manager
GUI, clean-room 11-table open dataset, standalone C++17 fingerprint core, and
Chromium 159 integration patch series + build pipeline is now implemented in
this repository. The single remaining step to eliminate the supplied vendor
binary completely is executing `chromium/build/fetch-and-build.sh` on a
high-RAM build machine (>=32 GiB RAM, >=120 GiB disk) to check out upstream
Chromium `159.0.8154.58`, reconcile any upstream line-context drift in patches
`0001`–`0012`, and link the full `chrome` binary.
