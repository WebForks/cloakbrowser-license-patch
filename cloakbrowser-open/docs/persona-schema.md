# Persona table schema (reverse-engineered)

The 159.0.8154.58.4 binary embeds a static AES-256-GCM blob in `.rodata`:

* Nonce: `0x2d66860`, 12 bytes
* Ciphertext + 16-byte GCM tag: `0x2d6686c`, 3,716,045 bytes
* Decrypted JSON: 3,716,029 bytes
* Build-wide key (not a license key): see `cloakbrowser_open/data/target-159.0.8154.58.4.json`

`cloakbrowser_open/tables.py` decrypts and validates the table from a
user-supplied binary. **The decrypted vendor table is not included in this
repository.** This document records its structure so the clean-room Chromium
patch series and the open persona engine can implement compatible concepts with
independent data.

## Top-level keys

| Key | Type | Observed size/shape | Purpose |
|---|---|---|---|
| `apple` | list[str] | 20 | Apple GPU model names (e.g. M-series) used to build `ANGLE Metal Renderer: Apple <model>`. |
| `intel` | list[[str, str]] | 18 | Intel GPU `[model, device_id]` pairs for Windows D3D11 ANGLE renderer strings. |
| `nvidia` | list[[str, str]] | 41 | NVIDIA GPU `[model, device_id]` pairs for Windows D3D11 ANGLE renderer strings. |
| `voices_windows` | dict | `catalog` 61, `locales` 43, `profiles` 35 | SpeechSynthesis persona: `catalog` entries `[name, lang, local]`; `locales` entries `[lang, ...]`; `profiles` lists of catalog indices. |
| `voices_macos` | dict | same shape | macOS voice catalog/profiles (e.g. Samantha, Albert, Alice, Alva, Amélie). |
| `fonts` | dict | `linux` list, `macos` list, `macos_extras`, `windows`, `windows_extras` | Font enumeration lists/combinations per platform. |
| `textmetrics_windows` | dict | `fonts` 246, `rows` 374 | Font-name reference list + integer metric rows used to normalize `measureText`/DOM metrics. |
| `textmetrics_macos` | dict | `fonts`, `rows` | Same for macOS. |
| `canvas` | dict | `matchers`, `payloads`, `profiles` | Calibration payloads/tables for canvas/WebGL/text/readPixels probes and per-site overrides. |
| `audio` | dict | `buffers` (4), `rows` (4) | `OfflineAudioContext` calibration buffers (Apple/Fpjs/Hcaptcha/Turnstile variants) and row specs (`buffer`, `label`, `length`, `double_dest`). |
| `media_devices` | dict | `linux`, `macos`, `windows` | Label catalogs with weights/prefixes by device kind (`audioinput`, `audiooutput`, `videoinput`); macOS audio names grouped `air`/`pro`. |

## `fonts`

* `linux`: list of Linux font families (Ubuntu, DejaVu, Liberation, Noto, ...).
* `macos`: list of default macOS families.
* `macos_extras`: `combos` (`default`, `zh`, `zh-cn`, `zh/asia`), `groups`,
  `local_always`, `local_only`, `no_local`.
* `windows`: `modern` (124), `office_core` (11), `office_decorative` (82),
  `win11` (35), empty `third_party`/`misc_unseeded`.
* `windows_extras`: `bundles` (17), `packs` (12), `combos` (`core`, `full`,
  `none`), `pack_combos` per locale (`default`, `en`, `de`, `ar`, ...),
  `local_always`/`local_only`/`no_local`.
  This models which fonts are present for a seed, including Office packs and
  locale-specific font packs.

## `textmetrics_windows` / `textmetrics_macos`

`fonts` is a list of font names; `rows` is a list of integer arrays encoding
measured widths/ascent/descent for a set of probe strings. The vendor binary
uses this to make font-metric probes agree with the chosen platform even when
the underlying Linux host lacks the real font.

## `canvas`

* `matchers`: `api_version`, `ops` for named detector probes (Adscore,
  Akamai, BrowserScan, ...), `tables` (`canvas`, `image_data`, `path_canvas`,
  `read_pixels`).
* `payloads`: named byte/text blobs.
* `profiles`: `groups`, `overrides`, `sites` — per-site calibration overrides.

This is provenance-specific calibration data (observed detector scripts), which
an open-source dataset should regenerate independently rather than copy.

## `media_devices`

Per platform, catalogs of label entries with `weight` (windows audiooutput uses
`form` localized words + `suffix`, e.g. "Speakers" + "(Realtek(R) Audio)"),
plus `input_prefixes`/`output_prefixes`. macOS has `by_group.air` and
`by_group.pro` for audio names.

## Open persona dataset (this repo)

`cloakbrowser_open/data/open-personas.json` is an original, small public sample
dataset with coherent platform profiles:

* `user_agent`, `navigator_platform`, `major_version`
* `screens`, `taskbar_heights`, `dprs`, `hardware_concurrency`, `device_memory`
* `gpus` + `gpu_vendor_weights`
* `fonts`, `voices`, `locale_profiles`

`persona.py` hashes `(platform, seed, field)` with SHA-256 to select values
deterministically, keeping screen/taskbar/window geometry and platform strings
coherent. It is the reference generator for the clean-room Chromium patches and
can be replaced/extended with a larger curated open dataset.
