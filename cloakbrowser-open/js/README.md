# cloakbrowser-open (JavaScript / TypeScript)

Clean-room, MIT-licensed Playwright and Puppeteer wrapper for user-supplied
stealth Chromium builds.

- **Zero required runtime dependencies** (uses Node.js built-ins only; `playwright-core` and `puppeteer-core` are optional peer dependencies).
- **Zero vendor telemetry, license checks, auto-downloads, or update pings.**
- **100% parity with `cloakbrowser_open` (Python):**
  - Persistent 5-digit profile seed in `.cloakbrowser-seed` (`10000..99999`, atomic write + `fsync`).
  - Hardened Chromium flags (`--disable-background-networking`, `--disable-component-update`, `--disable-sync`, `--blink-settings=...`, etc.).
  - HTTP/HTTPS + SOCKS5 inline credential normalization (including IPv6 brackets and reserved characters) and Playwright vs Chrome `--proxy-server` routing.
  - Windows-only `FONTCONFIG_FILE` with `binding="strong"` generic CSS aliases when real Windows fonts exist, plus macOS `crosextra` rejection.
  - Linux Widevine CDM hint seeding (`WidevineCdm/latest-component-updated-widevine-cdm`).
  - Deterministic SHA-256 open-dataset persona generator.
  - Pure-JS offline MaxMind DB (MMDB v2) GeoIP reader + explicit opt-in `resolveExitIp()`.
  - Human-like Bezier/Fitts mouse, log-normal keyboard with shift rollover & mistype, notched wheel scrolling, and CDP `Page.createIsolatedWorld` isolated-world patchers for both Playwright and Puppeteer.

## Usage

### Playwright

```ts
import { launch, launchPersistentContext, buildLaunchOptions } from "cloakbrowser-open";

// Option A: Launch via cloakbrowser-open (requires CLOAKBROWSER_BINARY_PATH or binaryPath)
const browser = await launch({
  binaryPath: "/path/to/chrome",
  platform: "windows",
  proxy: "socks5://user:p@ss@127.0.0.1:1080",
  timezone: "Europe/Berlin",
  locale: "de-DE",
  humanize: true,
});

// Option B: Persistent profile (persists .cloakbrowser-seed automatically)
const context = await launchPersistentContext({
  binaryPath: "/path/to/chrome",
  userDataDir: "/tmp/cb-profile",
  platform: "windows",
  humanize: true,
  humanPreset: "careful",
});

// Option C: Build raw options for your own Playwright instance
const opts = buildLaunchOptions({
  binaryPath: "/path/to/chrome",
  headless: true,
});
```

### Puppeteer

```ts
import { launch, buildPuppeteerOptions } from "cloakbrowser-open/puppeteer";

const browser = await launch({
  binaryPath: "/path/to/chrome",
  userDataDir: "/tmp/cb-pptr-profile",
  proxy: "http://user:pass@proxy.example:8080",
  humanize: true,
});
```

### Offline GeoIP (Zero Network Calls)

```ts
import { resolveGeoipFromDb } from "cloakbrowser-open";

const geo = resolveGeoipFromDb("8.8.8.8", "/path/to/GeoLite2-City.mmdb");
console.log(geo.timezone, geo.locale);
```

## Running Tests (Node 22+, Zero `npm install`)

```bash
node --test test/wrapper.test.ts
```

## License

MIT
