using CloakBrowserOpen.Human;
using Microsoft.Playwright;

namespace CloakBrowserOpen;

/// <summary>
/// Structured proxy settings accepted by <see cref="LaunchOptions.Proxy"/> and
/// <see cref="ProxyResolver"/>.
/// </summary>
public sealed record ProxySettings
{
    /// <summary>Proxy server URL (e.g. <c>http://proxy:8080</c> or <c>socks5://127.0.0.1:1080</c>).</summary>
    public required string Server { get; init; }

    /// <summary>Optional proxy authentication username.</summary>
    public string? Username { get; init; }

    /// <summary>Optional proxy authentication password.</summary>
    public string? Password { get; init; }

    /// <summary>Optional comma-separated proxy bypass list (e.g. <c>localhost,127.0.0.1,.internal</c>).</summary>
    public string? Bypass { get; init; }
}

/// <summary>
/// Launch configuration for <see cref="CloakLauncher"/>.
/// Contains zero vendor download, license, update, or telemetry settings.
/// </summary>
public class LaunchOptions
{
    /// <summary>
    /// Path to a user-supplied patched Chromium binary.
    /// Falls back to the <c>CLOAKBROWSER_BINARY_PATH</c> environment variable.
    /// </summary>
    public string? BinaryPath { get; set; }

    /// <summary>Run in headless mode (<c>--headless=new</c>, default <c>true</c>).</summary>
    public bool Headless { get; set; } = true;

    /// <summary>
    /// Proxy URL string (<c>http://user:pass@host:port</c>, <c>socks5://...</c>)
    /// or a <see cref="ProxySettings"/> instance.
    /// </summary>
    public object? Proxy { get; set; }

    /// <summary>Proxy bypass list used when <see cref="Proxy"/> is supplied as a URL string.</summary>
    public string? ProxyBypass { get; set; }

    /// <summary>Additional Chromium command-line arguments.</summary>
    public List<string>? Args { get; set; }

    /// <summary>Include hardened stealth and <c>--fingerprint*</c> arguments (default <c>true</c>).</summary>
    public bool StealthArgs { get; set; } = true;

    /// <summary>Target spoofed platform: <c>windows</c>, <c>macos</c>, or <c>linux</c> (default <c>windows</c>).</summary>
    public string Platform { get; set; } = "windows";

    /// <summary>Explicit fingerprint seed override (does not create or alter <c>.cloakbrowser-seed</c>).</summary>
    public string? Seed { get; set; }

    /// <summary>Optional profile directory (persists <c>.cloakbrowser-seed</c> and seeds Linux Widevine hint).</summary>
    public string? UserDataDir { get; set; }

    /// <summary>Directory containing real Windows font files (<c>.ttf</c>/<c>.otf</c>/<c>.ttc</c>).</summary>
    public string? WindowsFontsDir { get; set; }

    /// <summary>Optional cache directory for fontconfig cache and Widevine CDM lookup.</summary>
    public string? CacheDir { get; set; }

    /// <summary>Run <c>fc-cache -f</c> best-effort after writing Windows fontconfig (default <c>true</c>).</summary>
    public bool RunFcCache { get; set; } = true;

    /// <summary>Pass <c>--no-sandbox</c> (default <c>true</c>).</summary>
    public bool NoSandbox { get; set; } = true;

    /// <summary>Optional pinned screen width passed to <c>--fingerprint-screen-width</c>.</summary>
    public int? ScreenWidth { get; set; }

    /// <summary>Optional pinned screen height passed to <c>--fingerprint-screen-height</c>.</summary>
    public int? ScreenHeight { get; set; }

    /// <summary>IANA timezone passed via <c>--fingerprint-timezone</c>.</summary>
    public string? Timezone { get; set; }

    /// <summary>BCP-47 locale passed via <c>--lang</c> and <c>--fingerprint-locale</c>.</summary>
    public string? Locale { get; set; }

    /// <summary>
    /// Optional local MaxMind GeoLite2-City <c>.mmdb</c> path used to resolve
    /// missing <see cref="Timezone"/> and <see cref="Locale"/> offline (zero network calls).
    /// </summary>
    public string? GeoIpDb { get; set; }

    /// <summary>
    /// Optional explicit IP address for offline GeoIP resolution. Defaults to a
    /// literal-IP proxy host when omitted.
    /// </summary>
    public string? GeoIpIp { get; set; }

    /// <summary>Unpacked Chrome extension directories.</summary>
    public List<string>? ExtensionPaths { get; set; }

    /// <summary>WebRTC IP passed via <c>--fingerprint-webrtc-ip</c>.</summary>
    public string? WebRtcIp { get; set; }

    /// <summary>Search engine override passed via <c>--fingerprint-search-engine</c>.</summary>
    public string? SearchEngine { get; set; }

    /// <summary>Pass <c>--fingerprint-allow-3p-cookies</c>.</summary>
    public bool Allow3pCookies { get; set; }

    /// <summary>Pass <c>--fingerprint-portable-cookies</c>.</summary>
    public bool PortableCookies { get; set; }

    /// <summary>Optional CDP remote debugging port.</summary>
    public int? RemoteDebuggingPort { get; set; }

    /// <summary>Suppress <c>--start-maximized</c> in headed mode.</summary>
    public bool SuppressMaximize { get; set; }

    /// <summary>Extra environment variables merged into the browser process environment.</summary>
    public Dictionary<string, string>? Env { get; set; }

    /// <summary>Humanization preset used with <see cref="CloakLauncher.HumanizeAsync"/>.</summary>
    public HumanPreset HumanPreset { get; set; } = HumanPreset.Default;

    /// <summary>Optional custom <see cref="HumanConfig"/> override.</summary>
    public HumanConfig? HumanConfig { get; set; }

    /// <summary>Skip checking whether <see cref="BinaryPath"/> exists on disk (useful for dry-run inspection).</summary>
    public bool SkipBinaryCheck { get; set; }
}

/// <summary>
/// Options for <see cref="CloakLauncher.LaunchContextAsync"/> and
/// <see cref="CloakLauncher.BuildContextOptions"/>.
/// </summary>
public class LaunchContextOptions : LaunchOptions
{
    /// <summary>Custom user agent string for the browser context.</summary>
    public string? UserAgent { get; set; }

    /// <summary>Optional explicit viewport size. When null, viewport emulation is disabled.</summary>
    public (int Width, int Height)? Viewport { get; set; }

    /// <summary>Alias for <see cref="LaunchOptions.Timezone"/> routed via binary flags (never CDP).</summary>
    public string? TimezoneId { get; set; }

    /// <summary>Color scheme preference (<c>light</c>, <c>dark</c>, or <c>no-preference</c>).</summary>
    public string? ColorScheme { get; set; }

    /// <summary>Optional template for Playwright <see cref="BrowserNewContextOptions"/>.</summary>
    public BrowserNewContextOptions? ContextOptions { get; set; }
}

/// <summary>
/// Options for <see cref="CloakLauncher.LaunchPersistentContextAsync"/>.
/// </summary>
public class LaunchPersistentContextOptions : LaunchContextOptions
{
}
