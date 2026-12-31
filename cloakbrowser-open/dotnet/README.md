# CloakBrowserOpen (.NET 8)

Clean-room, MIT-licensed .NET 8 (`net8.0`) Playwright wrapper for user-supplied
patched Chromium binaries.

- **Zero vendor binary downloads, zero license checks, zero telemetry or update pings.**
- **100% parity with `cloakbrowser_open` (Python) and `cloakbrowser-open` (JS/TS):**
  - Persistent 5-digit profile seed (`10000..99999`) written atomically to `.cloakbrowser-seed`.
  - Hardened Chromium flags (`--no-sandbox`, `--disable-dev-shm-usage`, `--disable-background-networking`, `--disable-component-update`, `--disable-sync`, `--blink-settings=...`, etc.).
  - HTTP/HTTPS + SOCKS5 inline credential normalization (preserving IPv6 brackets and reserved characters) with Playwright vs Chrome `--proxy-server` routing.
  - Windows-only `FONTCONFIG_FILE` with `binding="strong"` generic CSS aliases when real Windows fonts exist, plus macOS `crosextra` rejection.
  - Linux Widevine CDM hint seeding (`WidevineCdm/latest-component-updated-widevine-cdm`).
  - Deterministic SHA-256 open-dataset persona generator (`PersonaGenerator`).
  - Zero-dependency offline MaxMind DB v2 reader (`GeoIp.ResolveFromDb`) + explicit opt-in `GeoIp.ResolveExitIpAsync`.
  - Clean-room humanization (`HumanMouse`, `HumanKeyboard`, `HumanScroll`, CDP `IsolatedWorld`, `HumanPage`).

## Quick Start

```csharp
using CloakBrowserOpen;
using CloakBrowserOpen.Human;
using Microsoft.Playwright;

using var playwright = await Playwright.CreateAsync();

var options = new LaunchOptions
{
    BinaryPath = "/path/to/chrome", // or set CLOAKBROWSER_BINARY_PATH
    Platform = "windows",
    UserDataDir = "/tmp/cb-dotnet-profile",
    Proxy = "socks5://user:p@ss@127.0.0.1:1080",
    Timezone = "Europe/Berlin",
    Locale = "de-DE",
};

// Launch browser
await using var browser = await CloakLauncher.LaunchAsync(playwright, options);
var page = await browser.NewPageAsync();

// Wrap page with isolated-world humanization
await using var human = await CloakLauncher.HumanizeAsync(page, HumanPreset.Careful);
await human.ClickAsync("#submit");
await human.FillAsync("#email", "user@example.com");
await human.ScrollAsync(400);
```

## Build & Test

```bash
dotnet build CloakBrowserOpen.sln
dotnet test CloakBrowserOpen.sln
```

## License

MIT
