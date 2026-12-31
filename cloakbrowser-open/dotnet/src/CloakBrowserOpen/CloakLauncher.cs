using System.Globalization;
using CloakBrowserOpen.Human;
using Microsoft.Playwright;

namespace CloakBrowserOpen;

/// <summary>
/// Clean-room Playwright launcher and hardened Chromium CLI builder matching
/// <c>cloakbrowser_open/wrapper.py</c> and <c>cloakbrowser_open/profiles.py</c>.
///
/// Zero vendor binary downloads, zero license checks, and zero update/telemetry calls.
/// </summary>
public static class CloakLauncher
{
    public const string EnvBinaryPath = "CLOAKBROWSER_BINARY_PATH";

    public const string DefaultBlinkSettings =
        "availablePointerTypes=4,availableHoverTypes=2," +
        "primaryPointerType=4,primaryHoverType=2";

    public static readonly IReadOnlyList<string> IgnoreDefaultArgs =
    [
        "--enable-automation",
        "--enable-unsafe-swiftshader",
    ];

    public static readonly IReadOnlyList<string> HardenedChromeArgs =
    [
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-spell-checking",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-sync",
        "--metrics-recording-only",
        "--no-pings",
        "--disable-client-side-phishing-detection",
        "--disable-default-apps",
        "--ignore-gpu-blocklist",
        "--use-fake-device-for-media-stream",
    ];

    private static readonly HashSet<string> SupportedPlatforms =
        new(StringComparer.OrdinalIgnoreCase) { "windows", "macos", "linux" };

    /// <summary>
    /// Resolve a user-supplied patched Chromium binary from <paramref name="explicitBinary"/>
    /// or <c>CLOAKBROWSER_BINARY_PATH</c>. Never triggers downloads.
    /// </summary>
    public static string ResolveBinaryPath(
        string? explicitBinary = null,
        bool skipExistsCheck = false,
        Func<string, string?>? getEnv = null)
    {
        getEnv ??= Environment.GetEnvironmentVariable;
        string raw = (explicitBinary ?? getEnv(EnvBinaryPath) ?? string.Empty).Trim();
        if (string.IsNullOrEmpty(raw))
        {
            throw new InvalidOperationException(
                $"No Chromium binary path specified. Set LaunchOptions.BinaryPath or {EnvBinaryPath}. " +
                "CloakBrowserOpen never downloads vendor binaries automatically.");
        }

        string resolved = Path.GetFullPath(raw);
        if (!skipExistsCheck && !File.Exists(resolved))
        {
            throw new FileNotFoundException($"Chromium binary not found: {resolved}", resolved);
        }
        return resolved;
    }

    private static bool HasFlagPrefix(IReadOnlyList<string> args, string prefix)
    {
        foreach (string a in args)
        {
            if (a == prefix || a.StartsWith(prefix + "=", StringComparison.Ordinal))
            {
                return true;
            }
        }
        return false;
    }

    /// <summary>Build hardened Chromium CLI flags matching <c>cloakbrowser_open/profiles.py</c>.</summary>
    public static List<string> BuildChromeArgs(
        string seed,
        string platform = "windows",
        string? profileDir = null,
        bool includeUserDataDir = false,
        bool headless = true,
        bool noSandbox = true,
        bool stealthArgs = true,
        int? remoteDebuggingPort = null,
        int? screenWidth = null,
        int? screenHeight = null,
        string? proxy = null,
        string? proxyBypass = null,
        string? timezone = null,
        string? locale = null,
        IReadOnlyList<string>? extensionPaths = null,
        string? webrtcIp = null,
        string? searchEngine = null,
        bool allow3pCookies = false,
        bool portableCookies = false,
        bool suppressMaximize = false,
        IReadOnlyList<string>? extraArgs = null)
    {
        string normalizedPlatform = platform.ToLowerInvariant();
        if (!SupportedPlatforms.Contains(normalizedPlatform))
        {
            throw new ArgumentException($"Unsupported platform: '{platform}'.", nameof(platform));
        }

        IReadOnlyList<string> extra = extraArgs ?? Array.Empty<string>();
        var args = new List<string>(32);

        if (noSandbox)
        {
            args.Add("--no-sandbox");
        }
        args.Add("--disable-dev-shm-usage");

        if (includeUserDataDir && !string.IsNullOrWhiteSpace(profileDir))
        {
            args.Add($"--user-data-dir={Path.GetFullPath(profileDir)}");
        }

        if (stealthArgs)
        {
            if (!HasFlagPrefix(extra, "--fingerprint"))
            {
                args.Add($"--fingerprint={seed}");
            }
            if (!HasFlagPrefix(extra, "--fingerprint-platform"))
            {
                args.Add($"--fingerprint-platform={normalizedPlatform}");
            }
            foreach (string flag in HardenedChromeArgs)
            {
                if (!extra.Contains(flag))
                {
                    args.Add(flag);
                }
            }
            if (!HasFlagPrefix(extra, "--blink-settings"))
            {
                args.Add($"--blink-settings={DefaultBlinkSettings}");
            }
        }

        if (headless)
        {
            args.Add("--headless=new");
        }
        if (remoteDebuggingPort.HasValue)
        {
            args.Add(string.Create(CultureInfo.InvariantCulture, $"--remote-debugging-port={remoteDebuggingPort.Value}"));
        }
        if (screenWidth.HasValue)
        {
            args.Add(string.Create(CultureInfo.InvariantCulture, $"--fingerprint-screen-width={screenWidth.Value}"));
        }
        if (screenHeight.HasValue)
        {
            args.Add(string.Create(CultureInfo.InvariantCulture, $"--fingerprint-screen-height={screenHeight.Value}"));
        }
        if (!string.IsNullOrWhiteSpace(timezone))
        {
            args.Add($"--fingerprint-timezone={timezone}");
        }
        if (!string.IsNullOrWhiteSpace(locale))
        {
            args.Add($"--lang={locale}");
            args.Add($"--fingerprint-locale={locale}");
        }
        if (!string.IsNullOrWhiteSpace(proxy))
        {
            args.Add($"--proxy-server={ProxyResolver.NormalizeProxyUrl(proxy)}");
            if (!string.IsNullOrWhiteSpace(proxyBypass))
            {
                args.Add($"--proxy-bypass-list={proxyBypass}");
            }
        }
        if (extensionPaths is { Count: > 0 })
        {
            string joined = string.Join(",", extensionPaths.Select(Path.GetFullPath));
            args.Add($"--load-extension={joined}");
            args.Add($"--disable-extensions-except={joined}");
        }
        if (!string.IsNullOrWhiteSpace(webrtcIp))
        {
            args.Add($"--fingerprint-webrtc-ip={webrtcIp}");
        }
        if (!string.IsNullOrWhiteSpace(searchEngine))
        {
            args.Add($"--fingerprint-search-engine={searchEngine}");
        }
        if (allow3pCookies)
        {
            args.Add("--fingerprint-allow-3p-cookies");
        }
        if (portableCookies)
        {
            args.Add("--fingerprint-portable-cookies");
        }
        if (!headless && !suppressMaximize)
        {
            args.Add("--start-maximized");
        }
        if (extra.Count > 0)
        {
            args.AddRange(extra);
        }

        return args;
    }

    private static string? GetEffectiveTimezone(LaunchOptions options)
    {
        if (!string.IsNullOrWhiteSpace(options.Timezone))
        {
            return options.Timezone;
        }
        if (options is LaunchContextOptions contextOptions &&
            !string.IsNullOrWhiteSpace(contextOptions.TimezoneId))
        {
            return contextOptions.TimezoneId;
        }
        return options.Timezone;
    }

    private static string? ExtractLiteralProxyIp(object? proxy)
    {
        string? server;
        if (proxy is string raw)
        {
            server = raw.Trim();
        }
        else if (proxy is ProxySettings settings)
        {
            server = settings.Server.Trim();
        }
        else
        {
            return null;
        }
        if (string.IsNullOrEmpty(server))
        {
            return null;
        }
        string normalized = ProxyResolver.NormalizeProxyUrl(server);
        if (!Uri.TryCreate(normalized, UriKind.Absolute, out Uri? uri))
        {
            return null;
        }
        if (uri is null || string.IsNullOrEmpty(uri.Host))
        {
            return null;
        }
        string host = uri.Host;
        if (host.StartsWith('[') && host.EndsWith(']'))
        {
            host = host[1..^1];
        }
        return System.Net.IPAddress.TryParse(host, out _) ? host : null;
    }

    private static (string? Timezone, string? Locale) ResolveGeoIpOptions(LaunchOptions options)
    {
        string? timezone = GetEffectiveTimezone(options);
        string? locale = options.Locale;

        if (!string.IsNullOrWhiteSpace(options.GeoIpIp) &&
            string.IsNullOrWhiteSpace(options.GeoIpDb))
        {
            throw new ArgumentException(
                "GeoIpDb must be provided when GeoIpIp is set.",
                nameof(options));
        }

        if (!string.IsNullOrWhiteSpace(options.GeoIpDb))
        {
            bool needTimezone = string.IsNullOrWhiteSpace(timezone);
            bool needLocale = string.IsNullOrWhiteSpace(locale);
            if (needTimezone || needLocale)
            {
                string? ipForGeoIp = !string.IsNullOrWhiteSpace(options.GeoIpIp)
                    ? options.GeoIpIp!.Trim()
                    : ExtractLiteralProxyIp(options.Proxy);
                if (string.IsNullOrWhiteSpace(ipForGeoIp))
                {
                    throw new ArgumentException(
                        "GeoIpIp is required when GeoIpDb is set and the proxy host is not a literal IP address.",
                        nameof(options));
                }
                GeoIpResult geo = GeoIp.ResolveFromDb(ipForGeoIp!, options.GeoIpDb!);
                if (needTimezone && !string.IsNullOrWhiteSpace(geo.Timezone))
                {
                    timezone = geo.Timezone;
                }
                if (needLocale && !string.IsNullOrWhiteSpace(geo.Locale))
                {
                    locale = geo.Locale;
                }
            }
        }

        return (timezone, locale);
    }

    private static (string BinaryPath, List<string> Args, Proxy? PlaywrightProxy, Dictionary<string, string>? Env)
        PrepareCore(LaunchOptions options, bool persistent, bool suppressMaximizeOverride = false)
    {
        string binaryPath = ResolveBinaryPath(options.BinaryPath, options.SkipBinaryCheck);
        string? profileDir = string.IsNullOrWhiteSpace(options.UserDataDir)
            ? null
            : Path.GetFullPath(options.UserDataDir);

        string resolvedSeed;
        if (profileDir is not null)
        {
            Directory.CreateDirectory(profileDir);
            resolvedSeed = ProfileSeed.ResolveSeed(profileDir, options.Seed);
            Widevine.SeedWidevineHint(profileDir, binaryPath, options.CacheDir);
        }
        else if (!string.IsNullOrWhiteSpace(options.Seed))
        {
            resolvedSeed = options.Seed.Trim();
        }
        else
        {
            resolvedSeed = ProfileSeed.GenerateSeed().ToString(CultureInfo.InvariantCulture);
        }

        ResolvedProxy proxyResolution = ProxyResolver.Resolve(options.Proxy, options.ProxyBypass);
        var (timezone, locale) = ResolveGeoIpOptions(options);
        var extra = new List<string>();
        if (options.Args is not null)
        {
            extra.AddRange(options.Args);
        }
        extra.AddRange(proxyResolution.ChromeArgs);

        List<string> chromeArgs = BuildChromeArgs(
            seed: resolvedSeed,
            platform: options.Platform,
            profileDir: profileDir,
            includeUserDataDir: profileDir is not null && !persistent,
            headless: options.Headless,
            noSandbox: options.NoSandbox,
            stealthArgs: options.StealthArgs,
            remoteDebuggingPort: options.RemoteDebuggingPort,
            screenWidth: options.ScreenWidth,
            screenHeight: options.ScreenHeight,
            timezone: timezone,
            locale: locale,
            extensionPaths: options.ExtensionPaths,
            webrtcIp: options.WebRtcIp,
            searchEngine: options.SearchEngine,
            allow3pCookies: options.Allow3pCookies,
            portableCookies: options.PortableCookies,
            suppressMaximize: options.SuppressMaximize || suppressMaximizeOverride,
            extraArgs: extra);

        string? windowsFontsDir = options.WindowsFontsDir;
        if (windowsFontsDir is null && Directory.Exists(FontConfig.DefaultWindowsFontsDir))
        {
            windowsFontsDir = FontConfig.DefaultWindowsFontsDir;
        }
        string cacheDir = !string.IsNullOrWhiteSpace(options.CacheDir)
            ? Path.Combine(Path.GetFullPath(options.CacheDir), "fontcache")
            : Path.Combine(Path.GetTempPath(), "cloakbrowser-fontcache");

        Dictionary<string, string> fontEnv = FontConfig.SetupFontconfigEnv(
            platform: options.Platform,
            windowsFontsDir: windowsFontsDir,
            cacheDir: cacheDir,
            runFcCache: options.RunFcCache);

        Dictionary<string, string>? mergedEnv = null;
        if ((options.Env is { Count: > 0 }) || fontEnv.Count > 0)
        {
            mergedEnv = new Dictionary<string, string>();
            if (options.Env is not null)
            {
                foreach (var (k, v) in options.Env)
                {
                    mergedEnv[k] = v;
                }
            }
            foreach (var (k, v) in fontEnv)
            {
                mergedEnv[k] = v;
            }
        }

        return (binaryPath, chromeArgs, proxyResolution.PlaywrightProxy, mergedEnv);
    }

    /// <summary>
    /// Build hardened <see cref="BrowserTypeLaunchOptions"/> ready for
    /// <c>playwright.Chromium.LaunchAsync(opts)</c>.
    /// </summary>
    public static BrowserTypeLaunchOptions BuildLaunchOptions(LaunchOptions options)
    {
        ArgumentNullException.ThrowIfNull(options);
        var (binaryPath, chromeArgs, playwrightProxy, mergedEnv) = PrepareCore(options, persistent: false);
        return new BrowserTypeLaunchOptions
        {
            ExecutablePath = binaryPath,
            Headless = options.Headless,
            Args = chromeArgs,
            IgnoreDefaultArgs = IgnoreDefaultArgs,
            Proxy = playwrightProxy,
            Env = mergedEnv,
        };
    }

    /// <summary>
    /// Build hardened <see cref="BrowserTypeLaunchPersistentContextOptions"/> ready for
    /// <c>playwright.Chromium.LaunchPersistentContextAsync(userDataDir, opts)</c>.
    /// </summary>
    public static BrowserTypeLaunchPersistentContextOptions BuildPersistentContextOptions(
        LaunchPersistentContextOptions options)
    {
        ArgumentNullException.ThrowIfNull(options);
        if (string.IsNullOrWhiteSpace(options.UserDataDir))
        {
            throw new ArgumentException("UserDataDir is required for persistent context launches.", nameof(options));
        }

        var (binaryPath, chromeArgs, playwrightProxy, mergedEnv) =
            PrepareCore(options, persistent: true, suppressMaximizeOverride: options.Viewport.HasValue);

        ColorScheme? scheme = options.ColorScheme?.ToLowerInvariant() switch
        {
            "light" => ColorScheme.Light,
            "dark" => ColorScheme.Dark,
            "no-preference" => ColorScheme.NoPreference,
            _ => null,
        };

        return new BrowserTypeLaunchPersistentContextOptions
        {
            ExecutablePath = binaryPath,
            Headless = options.Headless,
            Args = chromeArgs,
            IgnoreDefaultArgs = IgnoreDefaultArgs,
            Proxy = playwrightProxy,
            Env = mergedEnv,
            UserAgent = options.UserAgent,
            ViewportSize = options.Viewport.HasValue
                ? new ViewportSize { Width = options.Viewport.Value.Width, Height = options.Viewport.Value.Height }
                : ViewportSize.NoViewport,
            ColorScheme = scheme,
        };
    }

    private static BrowserNewContextOptions CloneContextOptions(BrowserNewContextOptions source)
    {
        var copy = new BrowserNewContextOptions();
        foreach (System.Reflection.PropertyInfo property in typeof(BrowserNewContextOptions).GetProperties(
                     System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Instance))
        {
            if (!property.CanRead || !property.CanWrite || property.GetIndexParameters().Length != 0)
            {
                continue;
            }
            object? value = property.GetValue(source);
            if (value is not null)
            {
                property.SetValue(copy, value);
            }
        }
        return copy;
    }

    /// <summary>
    /// Build hardened <see cref="BrowserNewContextOptions"/> ready for
    /// <c>browser.NewContextAsync(opts)</c>. Defaults to <see cref="ViewportSize.NoViewport"/>
    /// when no explicit viewport is provided, and strips <see cref="BrowserNewContextOptions.Locale"/> /
    /// <see cref="BrowserNewContextOptions.TimezoneId"/> when those values are routed via CLI flags.
    /// </summary>
    public static BrowserNewContextOptions BuildContextOptions(LaunchContextOptions options)
    {
        ArgumentNullException.ThrowIfNull(options);

        string? timezone = GetEffectiveTimezone(options);
        bool geoIpRouting = !string.IsNullOrWhiteSpace(options.GeoIpDb);
        bool routeTimezoneViaFlags = !string.IsNullOrWhiteSpace(timezone) || geoIpRouting;
        bool routeLocaleViaFlags = !string.IsNullOrWhiteSpace(options.Locale) || geoIpRouting;

        BrowserNewContextOptions result = options.ContextOptions is not null
            ? CloneContextOptions(options.ContextOptions)
            : new BrowserNewContextOptions();

        if (routeTimezoneViaFlags)
        {
            result.TimezoneId = null;
        }
        if (routeLocaleViaFlags)
        {
            result.Locale = null;
        }
        if (options.UserAgent is not null)
        {
            result.UserAgent = options.UserAgent;
        }
        if (options.Viewport.HasValue)
        {
            result.ViewportSize = new ViewportSize
            {
                Width = options.Viewport.Value.Width,
                Height = options.Viewport.Value.Height,
            };
        }
        else if (result.ViewportSize is null)
        {
            result.ViewportSize = ViewportSize.NoViewport;
        }
        if (options.ColorScheme is not null)
        {
            ColorScheme? mapped = options.ColorScheme.ToLowerInvariant() switch
            {
                "light" => ColorScheme.Light,
                "dark" => ColorScheme.Dark,
                "no-preference" => ColorScheme.NoPreference,
                _ => null,
            };
            if (mapped is not null)
            {
                result.ColorScheme = mapped;
            }
        }
        return result;
    }

    /// <summary>Launch a stealth Chromium browser and create a hardened <see cref="IBrowserContext"/>.</summary>
    public static async Task<IBrowserContext> LaunchContextAsync(
        IPlaywright playwright,
        LaunchContextOptions options)
    {
        ArgumentNullException.ThrowIfNull(playwright);
        ArgumentNullException.ThrowIfNull(options);

        var (binaryPath, chromeArgs, playwrightProxy, mergedEnv) = PrepareCore(
            options,
            persistent: false,
            suppressMaximizeOverride: options.Viewport.HasValue);

        var launchOpts = new BrowserTypeLaunchOptions
        {
            ExecutablePath = binaryPath,
            Headless = options.Headless,
            Args = chromeArgs,
            IgnoreDefaultArgs = IgnoreDefaultArgs,
            Proxy = playwrightProxy,
            Env = mergedEnv,
        };

        IBrowser browser = await playwright.Chromium.LaunchAsync(launchOpts).ConfigureAwait(false);
        try
        {
            BrowserNewContextOptions contextOpts = BuildContextOptions(options);
            return await browser.NewContextAsync(contextOpts).ConfigureAwait(false);
        }
        catch
        {
            try
            {
                await browser.CloseAsync().ConfigureAwait(false);
            }
            catch
            {
                // Preserve the original context-creation exception.
            }
            throw;
        }
    }

    /// <summary>Launch a stealth Chromium <see cref="IBrowser"/> via Playwright.</summary>
    public static Task<IBrowser> LaunchAsync(IPlaywright playwright, LaunchOptions options)
    {
        ArgumentNullException.ThrowIfNull(playwright);
        BrowserTypeLaunchOptions launchOpts = BuildLaunchOptions(options);
        return playwright.Chromium.LaunchAsync(launchOpts);
    }

    /// <summary>Launch a persistent Chromium <see cref="IBrowserContext"/> via Playwright.</summary>
    public static Task<IBrowserContext> LaunchPersistentContextAsync(
        IPlaywright playwright,
        LaunchPersistentContextOptions options)
    {
        ArgumentNullException.ThrowIfNull(playwright);
        BrowserTypeLaunchPersistentContextOptions persistentOpts = BuildPersistentContextOptions(options);
        return playwright.Chromium.LaunchPersistentContextAsync(
            Path.GetFullPath(options.UserDataDir!),
            persistentOpts);
    }

    /// <summary>Wrap a Playwright <see cref="IPage"/> in an isolated-world <see cref="HumanPage"/>.</summary>
    public static Task<HumanPage> HumanizeAsync(
        IPage page,
        HumanPreset preset = HumanPreset.Default,
        HumanConfig? customConfig = null,
        int? rngSeed = null,
        double timeScale = 1.0,
        bool sleep = true)
    {
        ArgumentNullException.ThrowIfNull(page);
        var human = new HumanPage(page, preset, customConfig, rngSeed, timeScale, sleep);
        return Task.FromResult(human);
    }
}
