using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;

namespace CloakBrowserOpen;

/// <summary>
/// Linux Widevine CDM hint-file seeding matching <c>cloakbrowser_open/widevine.py</c>.
/// Never bundles or downloads the proprietary Google CDM.
/// </summary>
public static class Widevine
{
    public const string HintFileName = "latest-component-updated-widevine-cdm";
    public const string EnvCdm = "CLOAKBROWSER_WIDEVINE_CDM";
    public const string EnvDisable = "CLOAKBROWSER_WIDEVINE";

    private static readonly JsonSerializerOptions HintJsonOptions = new()
    {
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
        WriteIndented = false,
    };

    /// <summary>Return true when <c>CLOAKBROWSER_WIDEVINE</c> explicitly disables seeding.</summary>
    public static bool IsDisabled(Func<string, string?>? getEnv = null)
    {
        getEnv ??= Environment.GetEnvironmentVariable;
        string raw = (getEnv(EnvDisable) ?? string.Empty).Trim().ToLowerInvariant();
        return raw is "0" or "false" or "off" or "no";
    }

    /// <summary>Locate a user-supplied CDM directory containing <c>manifest.json</c>.</summary>
    public static string? ResolveCdmDir(
        string binaryPath,
        string? cacheDir = null,
        Func<string, string?>? getEnv = null)
    {
        getEnv ??= Environment.GetEnvironmentVariable;
        string? custom = getEnv(EnvCdm);
        if (custom is not null)
        {
            string trimmed = custom.Trim();
            if (string.IsNullOrEmpty(trimmed))
            {
                return null;
            }
            string candidate = Path.GetFullPath(trimmed);
            return File.Exists(Path.Combine(candidate, "manifest.json")) ? candidate : null;
        }

        string binaryDir = Path.GetDirectoryName(Path.GetFullPath(binaryPath)) ?? ".";
        string effectiveCache = !string.IsNullOrWhiteSpace(cacheDir)
            ? Path.GetFullPath(cacheDir)
            : Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                ".cloakbrowser-open");

        string[] candidates =
        [
            Path.Combine(binaryDir, "WidevineCdm"),
            Path.Combine(effectiveCache, "WidevineCdm"),
        ];

        foreach (string candidate in candidates)
        {
            if (File.Exists(Path.Combine(candidate, "manifest.json")))
            {
                return Path.GetFullPath(candidate);
            }
        }

        return null;
    }

    /// <summary>
    /// Best-effort write of <c>&lt;userDataDir&gt;/WidevineCdm/latest-component-updated-widevine-cdm</c>
    /// on Linux when a user-supplied CDM directory exists. Never throws.
    /// </summary>
    public static bool SeedWidevineHint(
        string userDataDir,
        string binaryPath,
        string? cacheDir = null,
        Func<string, string?>? getEnv = null,
        bool? isLinuxOverride = null)
    {
        bool isLinux = isLinuxOverride ?? OperatingSystem.IsLinux();
        if (!isLinux || IsDisabled(getEnv))
        {
            return false;
        }
        if (string.IsNullOrWhiteSpace(userDataDir))
        {
            return false;
        }

        try
        {
            string? cdmDir = ResolveCdmDir(binaryPath, cacheDir, getEnv);
            if (cdmDir is null)
            {
                return false;
            }

            string hintDir = Path.Combine(userDataDir, "WidevineCdm");
            Directory.CreateDirectory(hintDir);
            string hintFile = Path.Combine(hintDir, HintFileName);
            string payload = JsonSerializer.Serialize(
                new Dictionary<string, string> { ["Path"] = cdmDir },
                HintJsonOptions);
            File.WriteAllText(hintFile, payload, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));
            return true;
        }
        catch (IOException)
        {
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return false;
        }
    }
}
