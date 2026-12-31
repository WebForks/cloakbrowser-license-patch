# Clean-room Chromium build pipeline

Target base: `ungoogled-chromium` `159.0.8154.58` on Linux x64 (proprietary
H.264/AAC enabled, Widevine EME hooks without bundled CDM, zero vendor license
runtime or telemetry).

## Hardware requirements

| Mode | CPU | RAM | Free disk |
|---|---|---|---|
| Standalone C++17 core tests + patch validator | Any (1+ cores) | 512 MiB | 100 MiB |
| Full Chromium `chrome` + `chromedriver` build | 8+ cores recommended | **>= 32 GiB** | **>= 120 GiB** |

## 1. Fast standalone verification (no Chromium checkout needed)

Compile and run the dependency-free C++17 core unit tests:

```bash
make -C cloakbrowser-open/chromium/src/components/cloakbrowser/tests test
```

Validate all 12 Chromium integration patches and pre-flight build inputs:

```bash
python3 cloakbrowser-open/chromium/patches/validate_patches.py
bash cloakbrowser-open/chromium/build/fetch-and-build.sh --check-only
```

## 2. Full Chromium source build (host)

```bash
bash cloakbrowser-open/chromium/build/fetch-and-build.sh \
  --work-dir /srv/chromium-work \
  --jobs "$(nproc)"
```

The script:
1. Clones `depot_tools` and checks out pinned Chromium `159.0.8154.58`.
2. Fetches `ungoogled-chromium` and runs pruning, upstream patches, and domain substitution.
3. Copies `chromium/src/components/cloakbrowser/` into `src/components/cloakbrowser/`.
4. Applies `chromium/patches/series` (`0001`–`0012`) in order.
5. Copies `chromium/build/args.gn` and `cloakbrowser_open/data/open-personas.json` into `out/Release/`.
6. Runs `gn gen out/Release` and `autoninja -C out/Release chrome chromedriver`.
7. Verifies zero `cloakbrowser.dev` references in the compiled binary and runs
   `cloakbrowser_open probe` and `cloakbrowser_open check-throttle`.

## 3. Reproducible Docker build container

```bash
docker build -f cloakbrowser-open/chromium/build/Dockerfile.build \
  -t cloakbrowser-chromium-builder .

# Pre-flight check inside the container:
docker run --rm -v "$PWD:/workspace" cloakbrowser-chromium-builder --check-only

# Full build (mount >= 120 GiB volume at /build-work):
docker run --rm \
  -v "$PWD:/workspace" \
  -v /srv/chromium-work:/build-work \
  cloakbrowser-chromium-builder --work-dir /build-work
```

## Files in this directory

* `args.gn` — Linux x64 release GN arguments (H.264/AAC, Widevine hooks, no Google API keys, `symbol_level = 0`, `enable_nacl = false`).
* `fetch-and-build.sh` — automated fetch, patch, compile, and post-build verification script (`--check-only` supported).
* `Dockerfile.build` — reproducible Debian Bookworm build environment with Chromium dependencies and `depot_tools`.
