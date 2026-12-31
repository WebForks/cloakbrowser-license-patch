# Architecture

`cloakbrowser-open` is a clean-room open-source toolkit for the CloakBrowser
`159.0.8154.58.4` Linux x64 binary workflow. It is split into independent,
testable pieces.

## 1. Target manifest and binary patcher

`cloakbrowser_open/data/target-159.0.8154.58.4.json` describes the exact
3-edit patch applied to a user-supplied `chrome` binary:

| Edit | File offset | Virtual address | Size | Original → Patched |
|---|---|---:|---:|---|
| `license_start_hook` | `0xEDC4E17` | `0xEDC5E17` | 13 | `80bf22010000000f8480000000` → `e9a48d1cf59090909090909090` |
| `license_start_code_cave` | `0x3F8DBC0` | `0x3F8EBC0` | 144 | `cc`×144 → stub + 32-byte key (see `data/stub159.s`) |
| `vendor_header_predicate` | `0xA7557B0` | `0xA7567B0` | 3 | `554889` → `31c0c3` |

Hashes:

* original: `c1fd17e239b88e6222c366157e415e669118d6a080b05dd79a792e95c8005be8`
* patched:  `7239c73772d108906887117aa814f04b1b22c456fae2184ad64a0040619c7c62`

The code cave stub (`cloakbrowser_open/data/stub159.s`) does:

1. saves `rdx` (the second `scoped_refptr` argument) in `r12` and `this` in `rbx`;
2. allocates 0x30 bytes with `_Znwm` (`0xd6c5d78`), copies the 32-byte build
   key into it, and stores the `{ptr, size=0x20, capacity=0x30}` vector at
   `[this+0xb0..0xc0]`;
3. calls `0xedc0dc0(key_ptr, 0x20)` to decrypt and load the persona tables in
   the browser process;
4. writes `word [this+0x121] = 0x0101` (`licensed=1`, `started=1`);
5. calls `0xedc52d0(this)` (sets `[this+0xe0]=1`, drains pending waiters);
6. restores `rdx` and jumps to `0xedc5e24`, the original early-return cleanup
   path that releases both `scoped_refptr` arguments (fixing the old patch's
   refcount leak).

Why `[this+0xb0]` matters: the browser forwards that key vector to
renderer/child processes through renderer preferences; each child calls the same
decrypt function (`0x9e6634a`, `0x12f4d7ba`, `0x14c316bd`, `0x14c32c03`). If
only the browser process decrypts, WebGL strings and speech voices remain
blank/empty in renderers.

The predicate patch at `0xA7567B0` returns false for every URL, so the vendor
navigation throttle never adds `Sec-CloakBrowser: 1` (which originally applied
only to `https://cloakbrowser.dev`).

`patcher.py` verifies the full original and patched SHA-256, verifies every
site's original bytes, creates a `.orig` backup, fsyncs writes, restores on
failure, and can detect/auto-upgrade the superseded 21-byte 159 patch from a
verified backup.

## 2. Persona table decryption

The 159 binary embeds a static AES-256-GCM blob in `.rodata`:

| Field | Offset / size |
|---|---|
| Nonce | `0x2d66860`, 12 bytes |
| Ciphertext + 16-byte GCM tag | `0x2d6686c`, `0x38b3cd` (3,716,045) bytes |
| Decrypted JSON | 3,716,029 bytes |
| Build-wide key `K` | `b7aa459e2aeebbbc5577944c1b46fbb4f44966444d00cbbbfe744deda61443fd` (not a license key) |

`cloakbrowser_open/aes_gcm.py` implements AES-256/GHASH in pure Python (with an
optional `cryptography` fast path). `tables.py` reads the blob from a
user-supplied binary, decrypts it, parses JSON, and validates the 11 top-level
tables: `apple`, `audio`, `canvas`, `fonts`, `intel`, `media_devices`, `nvidia`,
`textmetrics_macos`, `textmetrics_windows`, `voices_macos`, `voices_windows`.

No decrypted vendor persona data is stored in this repository. `tables`
writes JSON only when the caller passes `-o`.

## 3. Profiles, seeds, and hardened flags

`profiles.py`:

* stores a persistent per-profile 5-digit seed (`10000..99999`) in
  `<profile>/.cloakbrowser-seed` (same format as the vendor wrapper);
* an explicit `--seed` overrides without touching the file;
* builds flags that remove avoidable background/third-party calls:
  `--disable-spell-checking`, `--disable-background-networking`,
  `--disable-component-update`, `--disable-sync`, `--metrics-recording-only`,
  `--no-pings`, `--disable-client-side-phishing-detection`,
  `--disable-default-apps`, `--ignore-gpu-blocklist`,
  `--use-fake-device-for-media-stream`;
* adds `--blink-settings=availablePointerTypes=4,availableHoverTypes=2,primaryPointerType=4,primaryHoverType=2`
  so the macOS persona on headless Linux reports `pointer: fine`/`hover: hover`
  (instead of `pointer: none`/`hover: none`);
* adds `--use-fake-device-for-media-stream` so `enumerateDevices()` exposes
  `audioinput`/`videoinput`/`audiooutput` kinds with empty labels until
  permission (no `--use-fake-ui` auto-grant).

## 4. Font isolation

`fonts.py` mirrors the hardened Docker entrypoint:

* **Windows persona + mounted real fonts**: when `/usr/share/fonts/windows`
  (or `--windows-fonts`) contains `.ttf/.otf/.ttc` files, a Windows-only
  `FONTCONFIG_FILE` is generated with strong generic-family aliases:
  `sans`/`sans-serif` → Arial/Segoe UI/Tahoma; `serif` → Times New
  Roman/Georgia/Cambria; `mono`/`monospace` → Consolas/Courier New;
  `cursive` → Comic Sans MS; `fantasy` → Impact; `system`/`system-ui` →
  Segoe UI/Tahoma/Arial; `ui-*` variants; `emoji` → Segoe UI Emoji.
  Linux fallback families are then not enumerated at all.
* **macOS persona**: a fontconfig file rejects `/usr/share/fonts/truetype/crosextra/*`
  (Carlito/Caladea), hiding Windows Office metric clones while keeping
  cross-platform families.
* **No fonts mounted**: the Docker image keeps a minimal fallback set
  (Liberation, Carlito, Caladea, Noto Color Emoji), hides URW/ghostscript fonts
  with `rejectfont`, and maps generic CSS families to distinct Liberation/Noto
  families (no fake aliases for Verdana/Tahoma/Segoe UI that would create
  identical metrics and leak Windows names into macOS).

## 5. Docker runtime

`docker/Dockerfile` + `docker-entrypoint.sh` (built by
`scripts/build-image.sh`):

* per-profile seed persisted in `/profile/.cloakbrowser-seed`;
* headless CDP on 9223 with socat forwarding `0.0.0.0:9222 -> 127.0.0.1:9223`;
* `HEADLESS=0` launches Xvfb sized by `XVFB_SCREEN_WIDTH`/`XVFB_SCREEN_HEIGHT`
  (default 1920x1080) plus openbox, x11vnc, noVNC/websockify, and pins
  `--fingerprint-screen-width/height` to the same values so random seeds cannot
  claim a screen smaller than the maximized window;
* font isolation and missing-font warning scoped to `FINGERPRINT_PLATFORM=windows`;
* explicit command passthrough (`docker run ... image chromedriver ...`).

## 6. Verification helpers

* `probe.py` — optional CDP probe (`pip install .[probe]`), reports WebGL,
  voices, canvas, audio, textmetrics, media devices, media queries, fonts.
* `throttle.py` — local TLS intercepting proxy test against
  `https://cloakbrowser.dev/` confirming `Sec-CloakBrowser` is absent.
* `tests/` — stdlib `unittest` suite: AES-256-GCM NIST vectors, patcher state
  machine, manifest sanity, seed/flags/fontconfig, optional integration against
  a local binary.

## 7. Remaining detection surface

Even with everything here, these limits remain (documented for honesty):

* `(color-gamut: p3)` is false on headless Linux for the macOS persona;
  `--force-color-profile=display-p3` does not change it. Prefer Windows persona
  in headless mode.
* Real Windows glyph metrics/emoji appearance need a real Windows font mount;
  free fallback fonts are only metric-compatible for Arial/Times/Courier/
  Calibri/Cambria.
* SwiftShader/headless compositor tells, CDP/automation traffic, Linux TCP/IP
  fingerprint vs Windows, deterministic vendor canvas/timing quirks, and the
  bundled ChromeDriver `cdc_*` globals are outside this layer.
