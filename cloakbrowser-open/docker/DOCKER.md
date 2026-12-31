# Running the patched build in Docker

The image contains the patched `chrome` from this folder. No license key is needed and no
license server is contacted. `chrome.orig` is excluded from the build context.

## Build

```bash
./scripts/build-image.sh /path/to/cloakbrowser-linux-x64
# or: DOCKER=podman ./scripts/build-image.sh /path/to/cloakbrowser-linux-x64
```

`scripts/build-image.sh` patches `chrome` through
`python3 -m cloakbrowser_open patch`, temporarily copies `Dockerfile`,
`docker-entrypoint.sh`, and `.dockerignore` into that folder, builds with that
folder as the context, then removes the staged files. Direct equivalent (from
the repository root):

```bash
cp docker/Dockerfile docker/docker-entrypoint.sh docker/.dockerignore /path/to/cloakbrowser-linux-x64/
docker build --platform linux/amd64 -t cloakbrowser-open:159 /path/to/cloakbrowser-linux-x64
rm -f /path/to/cloakbrowser-linux-x64/Dockerfile /path/to/cloakbrowser-linux-x64/docker-entrypoint.sh /path/to/cloakbrowser-linux-x64/.dockerignore
```

`linux/amd64` only. Podman works the same way (`podman build ...`).

To verify the image runs without a license key:

```bash
docker run --rm cloakbrowser-open:159 \
  /opt/cloakbrowser/chrome --headless=new --no-sandbox \
  --dump-dom 'data:text/html,<h1>ok</h1>'
```

## Headless: CDP on port 9222 (default)

```bash
docker run -d --name cloak \
  -p 127.0.0.1:9222:9222 \
  -v cloak-profile:/profile \
  cloakbrowser-open:159
```

Connect with Playwright (preferred over ChromeDriver; see below):

```python
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
    page = browser.contexts[0].pages[0]
    page.goto("https://example.com")
    print(page.title())
```

Puppeteer: `puppeteer.connect({ browserURL: "http://127.0.0.1:9222" })`.

Configuration:

| Variable | Default | Meaning |
|---|---|---|
| `FINGERPRINT` | auto (persisted seed) | Optional explicit seed override. When unset/empty, a random 5-digit seed (10000-99999) is generated on first launch and stored in `/profile/.cloakbrowser-seed`, then reused. Stable across restarts with the `/profile` volume; delete the seed file or use a new volume for a new identity. |
| `FINGERPRINT_PLATFORM` | `windows` | `windows`, `macos`, or `linux` |
| `START_URL` | `about:blank` | Initial page |
| `TZ` | unset (UTC) | Container/Chrome IANA timezone (e.g. `America/New_York`). When set and not `UTC`/`Etc/UTC`, exported to Chrome and passed as `--fingerprint-timezone` so `Intl`, Blink/ICU, and `date` all match your egress/proxy IP timezone |
| `FINGERPRINT_TIMEZONE` | unset | Explicit timezone override (takes precedence over `TZ`); exported as `TZ` and passed as `--fingerprint-timezone` |
| `HARDWARE_GPU` | `auto` | `auto` = enable hardware ANGLE when a readable `/dev/dri/renderD*` node exists; `1` = force ANGLE flags; `0` = disable and use SwiftShader software WebGL |
| `GPU_BACKEND` | `gl` | `gl` = ANGLE OpenGL/EGL (headed/Xvfb mode); `vulkan` = ANGLE Vulkan via Mesa RADV. In headless mode the default `gl` automatically selects `vulkan` because ANGLE's GL/EGL backend cannot initialize without an X display |
| `PROFILE_DIR` | `/profile` | Profile directory (mount a volume); also holds `.cloakbrowser-seed` |
| `HEADLESS` | `1` | `1` = headless; `0` = headed Chrome in Xvfb/noVNC |
| `XVFB_SCREEN_WIDTH` / `XVFB_SCREEN_HEIGHT` | `1920` / `1080` | Framebuffer size for `HEADLESS=0`; the persona's `screen.width`/`screen.height` are pinned to the same values so a random seed can never make the maximized window larger than the claimed screen |
| `CHROME` | `/opt/cloakbrowser/chrome` | Browser binary to run (override mainly for testing/custom builds) |

The seed file uses the same name and format as the vendor wrappers (5 decimal digits plus
newline), so the same `/profile` keeps one identity across Docker and wrapper launches.

### Flags and background traffic

The entrypoint starts Chrome with:

```
--no-sandbox --disable-dev-shm-usage --user-data-dir="$PROFILE"
--no-first-run --no-default-browser-check
--fingerprint="$FP" --fingerprint-platform="$PLATFORM"
--fingerprint-timezone="<TZ>"   # when TZ or FINGERPRINT_TIMEZONE is set
--disable-spell-checking --disable-background-networking --disable-component-update
--disable-sync --metrics-recording-only --no-pings
--disable-client-side-phishing-detection --disable-default-apps --ignore-gpu-blocklist
--use-fake-device-for-media-stream
--blink-settings=availablePointerTypes=4,availableHoverTypes=2,primaryPointerType=4,primaryHoverType=2
--use-gl=angle --use-angle=gl        # headed/Xvfb with /dev/dri (vulkan in headless)
--use-angle=vulkan                   # headless with /dev/dri
--disable-gpu-compositing            # only when headed with GPU_BACKEND=vulkan
```

These suppress avoidable background/third-party requests (component updates, sync, spelling
downloads, pings, client-side phishing lookups, default apps) and make the profile look like a
normal persistent installation. `--ignore-gpu-blocklist` keeps GPU/WebGL available under
Docker/Xvfb. `--use-fake-device-for-media-stream` makes `enumerateDevices()` expose
`audioinput`/`videoinput`/`audiooutput` kinds (labels remain empty until permission, like a
real browser with a mic/camera; permission is not auto-granted). The `--blink-settings`
pointer/hover values fix the headless Linux `(pointer: none)` / `(hover: none)` media queries
so the `macos` persona reports a mouse (`pointer: fine`, `hover: hover`) like a real desktop.
This is not a network firewall: pages you open still make their own requests. If you pass an
explicit command (e.g. `chromedriver`), the entrypoint runs it as-is and these flags are not
added; pass them yourself. The timezone and hardware GPU flags are likewise only added to the
default Chrome launch path.

The image installs `tzdata` plus Mesa EGL/GLES/Vulkan (`libegl1`, `libegl-mesa0`, `libgles2`,
`libvulkan1`, `mesa-vulkan-drivers`) so mounted `/dev/dri` render nodes can drive hardware ANGLE
WebGL/WebGPU instead of SwiftShader. The Mesa userspace packages are taken from
`bookworm-backports` (Mesa 25) because bookworm's Mesa 22.3 cannot initialize newer AMD GPUs
(e.g. newer AMD/Intel GPUs), which would silently leave ANGLE on the Lavapipe software Vulkan
device.

## Timezone

Set `TZ` (or `FINGERPRINT_TIMEZONE`, which takes precedence) to the timezone of your
egress/proxy IP so the container clock, `Intl.DateTimeFormat().resolvedOptions().timeZone`,
and the fingerprint persona agree:

```bash
docker run -d --name cloak \
  -p 127.0.0.1:9222:9222 \
  -v cloak-profile:/profile \
  -e TZ=America/New_York \
  cloakbrowser-open:159
```

The entrypoint exports `TZ` and appends `--fingerprint-timezone="$TZ"` to Chrome. If neither
variable is set (or is `UTC`/`Etc/UTC`), the container defaults to UTC and prints a one-line
hint to stderr; set `TZ` to match your egress/proxy location.

## Hardware GPU (`/dev/dri`)

Pass the host GPU render nodes to use hardware ANGLE WebGL/WebGPU instead of SwiftShader:

```bash
docker run -d --name cloak \
  -p 127.0.0.1:9222:9222 \
  -v cloak-profile:/profile \
  --device /dev/dri:/dev/dri \
  cloakbrowser-open:159
```

With `HARDWARE_GPU=auto` (default), the entrypoint checks for a readable
`/dev/dri/renderD*` node and, when present, adds `--use-gl=angle --use-angle=...` and logs
`[cloakbrowser] hardware GPU enabled via /dev/dri (backend=...)`. `HARDWARE_GPU=1` forces the
ANGLE flags; `HARDWARE_GPU=0` disables them. `GPU_BACKEND=gl` uses ANGLE GL/EGL in headed/Xvfb
mode; in headless mode the default `gl` automatically selects `vulkan` because ANGLE's GL/EGL
backend cannot initialize without an X display. `GPU_BACKEND=vulkan` selects ANGLE Vulkan
(Mesa RADV) in either mode; in headed mode it also adds `--disable-gpu-compositing` and starts
Xvfb without GLX because Xvfb has no DRI3 for Vulkan window presentation. Default `gl` in
headed mode uses ANGLE GL through Xvfb's Mesa GLX, which is software-rendered; use
`GPU_BACKEND=vulkan` there if hardware-backed WebGL is required. Without an accessible render
node (or with `HARDWARE_GPU=0`) no ANGLE override is added, so Chrome keeps its SwiftShader
fallback.

## Windows fonts

The image ships a minimal free font set: Liberation (metric-compatible with Arial, Times New
Roman, and Courier New), Carlito (Calibri metrics), Caladea (Cambria metrics), and Noto Color
Emoji. Extra Linux-only font packages that anti-bot font probes commonly look for (DejaVu,
Unifont, FreeFont, IPA Gothic, WQY Zenhei, TLWG Loma) are intentionally not installed, and
the URW Base35 fonts pulled in as a transitive dependency of X11/ghostscript libraries are
hidden with fontconfig `rejectfont` rules. Unrelated Windows families (`Segoe UI`, `Consolas`,
`Tahoma`, `Verdana`, `Franklin Gothic`) are **not** fake-aliased onto Liberation/Carlito,
because aliasing distinct fonts onto the same underlying font causes identical-width metric
collisions (e.g. `Arial === Verdana === Tahoma`) and leaks Windows font names into `macos`
personas. When `FINGERPRINT_PLATFORM=macos`, the entrypoint also hides Carlito/Caladea so
Windows Office metric clones are not exposed.

For best stealth when spoofing Windows on Linux, copy the font files from `C:\Windows\Fonts`
in a licensed Windows installation into a directory on the host and mount it read-only:

```bash
docker run -d --name cloak \
  -p 127.0.0.1:9222:9222 \
  -v cloak-profile:/profile \
  -v /path/to/windows-fonts:/usr/share/fonts/windows:ro \
  cloakbrowser-open:159
```

In Docker Compose, uncomment the `/usr/share/fonts/windows:ro` volume line in
`docker-compose.yml`. The directory exists in the image (owned by the `browser` user), so it
can also be mounted read-only.

When `FINGERPRINT_PLATFORM=windows` and `/usr/share/fonts/windows` contains font files
(`.ttf`/`.otf`/`.ttc`), the entrypoint switches `FONTCONFIG_FILE` to a Windows-only
fontconfig configuration that scans **only** that directory, maps CSS generic families
(`sans-serif` → Arial, `serif` → Times New Roman, `monospace` → Consolas/Courier New,
`system-ui` → Segoe UI, `emoji` → Segoe UI Emoji, etc.), and runs `fc-cache -f`. That hides
the Linux fallback families (Liberation, Carlito, Caladea, Noto Color Emoji) from font
enumeration and matching while keeping standard Windows typography intact. It then checks for
`Segoe UI`, `Calibri`, and `Consolas`; if any are missing it prints a single note to stderr
(it never fails the launch). Check availability inside the container with:

```bash
docker exec cloak fc-list | grep -i "Segoe UI"
```

## Manual use: headed Chrome over noVNC

```bash
docker run -d --name cloak-vnc \
  -p 127.0.0.1:6080:6080 \
  -p 127.0.0.1:9223:9222 \
  -v cloak-profile-vnc:/profile \
  -e HEADLESS=0 \
  cloakbrowser-open:159
```

Open **http://127.0.0.1:6080/vnc.html** and click **Connect**. You get a full Chrome window
inside the container; click, type, search normally. CDP is available on host port `9223`
(`http://127.0.0.1:9223`) if you also want to automate it.

Use `HEADLESS=0` for hard targets: headed Chrome under Xvfb/Openbox looks and behaves more
like a normal desktop browser, and `--ignore-gpu-blocklist` keeps WebGL available. The
entrypoint sizes Xvfb from `XVFB_SCREEN_WIDTH`/`XVFB_SCREEN_HEIGHT` (default 1920x1080) and
passes matching `--fingerprint-screen-width`/`--fingerprint-screen-height` flags, so the
random seed's persona screen always matches the real framebuffer (no `outerWidth >
screen.width` contradiction).

The VNC session has no password. Keep the port bound to `127.0.0.1`; do not expose `6080`
publicly.

## Selenium / ChromeDriver

For stealth, prefer CDP/Playwright `connect_over_cdp` (above). The bundled ChromeDriver is
stock and injects the usual `cdc_*` globals into the page, which is an automation tell.

If you need WebDriver anyway:

```bash
docker run -d --name cloak-wd \
  -p 127.0.0.1:9515:9515 \
  cloakbrowser-open:159 \
  chromedriver --port=9515 --allowed-ips=
```

The empty `--allowed-ips=` allows the Docker bridge to reach it. Bind the published port to
`127.0.0.1`, or pass a specific allowlist instead.

The explicit `chromedriver` command bypasses the entrypoint's Chrome flags and profile seed,
so Selenium must supply its own options. Include `--no-sandbox` because the container runs
the browser without its sandbox, and pick a per-profile seed (10000-99999) instead of a
shared value:

```python
from selenium import webdriver
from selenium.webdriver.chrome.options import Options

options = Options()
options.add_argument("--headless=new")
options.add_argument("--no-sandbox")
options.add_argument("--disable-dev-shm-usage")
options.add_argument("--fingerprint=12345")  # your seed; keep it stable per profile
options.add_argument("--fingerprint-platform=windows")
options.add_argument("--disable-background-networking")
options.add_argument("--disable-component-update")
options.add_argument("--disable-sync")
options.add_argument("--no-pings")

driver = webdriver.Remote("http://127.0.0.1:9515", options=options)
driver.get("https://example.com")
print(driver.title)
driver.quit()
```

## Docker Compose

```bash
docker compose up -d cdp                 # headless CDP on 127.0.0.1:9222
docker compose --profile vnc up -d vnc   # noVNC on 127.0.0.1:6080
```

See `docker-compose.yml` for both services and volumes. No fixed fingerprint seed is set;
each service generates and persists its seed in its own `/profile` volume. Add `FINGERPRINT`
under `environment:` only if you intentionally want an explicit override. The compose file
also wires optional `TZ`, `FINGERPRINT_TIMEZONE`, `HARDWARE_GPU`, and `GPU_BACKEND` from your
shell environment; uncomment `devices: ["/dev/dri:/dev/dri"]` on a service to enable hardware
GPU passthrough.

## Notes

- CDP, WebDriver, and noVNC have no authentication. Bind them to `127.0.0.1` or put them behind
  a firewall/VPN.
- The browser runs with `--no-sandbox`. That is required for this container setup; do not browse
  untrusted sites with the same privileges as anything important.
- To update the browser, replace/patch `chrome`, then rebuild the image.
- Re-extracting the original tarball restores the unpatched binary; rerun
  `python3 -m cloakbrowser_open patch <path>/chrome` (or `scripts/build-image.sh`) before
  rebuilding.
