# Clean-room Chromium core, patches, and build pipeline

This directory contains the clean-room, open-source C++17 fingerprint engine,
ordered Chromium integration patch series, and reproducible source-build
pipeline targeting `ungoogled-chromium` `159.0.8154.58` (Linux x64). No vendor
binary, proprietary code, license gate, or encrypted persona table is used.

## Layout

```
chromium/
  src/components/cloakbrowser/   # Dependency-free C++17 engine + BUILD.gn + unit tests
    BUILD.gn
    switches.{h,cc}              # All 31 --fingerprint-* switches + --fingerprint-tables
    prng.{h,cc}                  # Domain-separated SplitMix64 + FNV-1a deterministic PRNG
    persona_tables.{h,cc}        # Recursive-descent JSON reader + runtime persona table store
    fingerprint_config.{h,cc}    # Thread-safe process singleton & rendering/sensor/network API
    tests/
      cloakbrowser_core_test.cc  # Comprehensive standalone C++17 unit test suite
      Makefile
  patches/
    series                       # Ordered quilt-style patch list (0001..0012)
    0001-switches-and-component-gn.patch
    ...
    0012-clean-defaults.patch
    validate_patches.py          # Strict unified-diff + clean-room token validator
    README.md
  build/
    args.gn                      # Release Linux x64 GN args (proprietary codecs, Widevine hooks)
    fetch-and-build.sh           # Automated fetch/patch/build/verify script (--check-only mode)
    Dockerfile.build             # Reproducible Debian Bookworm build container
    README.md
```

## Quick start: standalone C++17 core tests & patch validation

No Chromium checkout is required to compile and test `//components/cloakbrowser`
or validate the patch series:

```bash
# 1. Build and run C++17 unit tests (g++ or clang++)
make -C cloakbrowser-open/chromium/src/components/cloakbrowser/tests test

# 2. Validate unified diff syntax, series ordering, and zero vendor strings
python3 cloakbrowser-open/chromium/patches/validate_patches.py

# 3. Run build pipeline pre-flight checks
bash cloakbrowser-open/chromium/build/fetch-and-build.sh --check-only
```

## Full Chromium source build

Compiling full Chromium requires a Linux x64 host or runner with **>= 32 GiB RAM**
and **>= 120 GiB free disk**. See [`build/README.md`](build/README.md) for host,
Docker (`build/Dockerfile.build`), and GitHub Actions
(`.github/workflows/chromium-build.yml`) build instructions.

For architecture background and reverse-engineered switch coverage, see
[`../docs/reverse-engineering.md`](../docs/reverse-engineering.md),
[`../docs/persona-schema.md`](../docs/persona-schema.md), and
[`../docs/clean-room-roadmap.md`](../docs/clean-room-roadmap.md).
