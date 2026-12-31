using System.Diagnostics;
using System.Security;
using System.Text;

namespace CloakBrowserOpen;

/// <summary>
/// Fontconfig isolation helpers matching <c>cloakbrowser_open/fonts.py</c>.
/// Generates Windows-only <c>FONTCONFIG_FILE</c> XML with <c>binding="strong"</c>
/// generic CSS aliases when real Windows fonts exist, and a macOS config rejecting
/// Office metric clones (<c>crosextra</c>).
/// </summary>
public static class FontConfig
{
    public const string DefaultWindowsFontsDir = "/usr/share/fonts/windows";

    public static readonly IReadOnlyList<string> WindowsFontSuffixes =
        [".ttf", ".otf", ".ttc"];

    private static string EscapeXml(string value) =>
        SecurityElement.Escape(value) ?? value;

    /// <summary>
    /// Return true if <paramref name="directory"/> contains at least one
    /// <c>.ttf</c>, <c>.otf</c>, or <c>.ttc</c> file within <paramref name="maxDepth"/> levels.
    /// </summary>
    public static bool HasWindowsFontFiles(string directory, int maxDepth = 3)
    {
        if (string.IsNullOrWhiteSpace(directory) || !Directory.Exists(directory))
        {
            return false;
        }

        var stack = new Stack<(string Dir, int Depth)>();
        stack.Push((directory, 0));

        while (stack.Count > 0)
        {
            var (currentDir, depth) = stack.Pop();
            IEnumerable<string> files;
            try
            {
                files = Directory.EnumerateFiles(currentDir);
            }
            catch (IOException)
            {
                continue;
            }
            catch (UnauthorizedAccessException)
            {
                continue;
            }

            foreach (string file in files)
            {
                string ext = Path.GetExtension(file).ToLowerInvariant();
                if (ext is ".ttf" or ".otf" or ".ttc")
                {
                    return true;
                }
            }

            if (depth >= maxDepth)
            {
                continue;
            }

            IEnumerable<string> subDirs;
            try
            {
                subDirs = Directory.EnumerateDirectories(currentDir);
            }
            catch (IOException)
            {
                continue;
            }
            catch (UnauthorizedAccessException)
            {
                continue;
            }

            foreach (string sub in subDirs)
            {
                stack.Push((sub, depth + 1));
            }
        }

        return false;
    }

    /// <summary>
    /// Render Windows-only fontconfig XML exposing only <paramref name="windowsFontsDir"/>
    /// with <c>binding="strong"</c> generic CSS family aliases.
    /// </summary>
    public static string RenderWindowsFontconfig(string windowsFontsDir, string cacheDir)
    {
        string fontDir = EscapeXml(Path.GetFullPath(windowsFontsDir));
        string cache = EscapeXml(Path.GetFullPath(cacheDir));
        return $"""
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>{fontDir}</dir>
  <cachedir>{cache}</cachedir>
  <alias binding="strong">
    <family>sans</family>
    <prefer><family>Arial</family><family>Segoe UI</family><family>Tahoma</family></prefer>
  </alias>
  <alias binding="strong">
    <family>sans-serif</family>
    <prefer><family>Arial</family><family>Segoe UI</family><family>Tahoma</family></prefer>
  </alias>
  <alias binding="strong">
    <family>serif</family>
    <prefer><family>Times New Roman</family><family>Georgia</family><family>Cambria</family></prefer>
  </alias>
  <alias binding="strong">
    <family>mono</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>monospace</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>cursive</family>
    <prefer><family>Comic Sans MS</family></prefer>
  </alias>
  <alias binding="strong">
    <family>fantasy</family>
    <prefer><family>Impact</family></prefer>
  </alias>
  <alias binding="strong">
    <family>system</family>
    <prefer><family>Segoe UI</family><family>Tahoma</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>system-ui</family>
    <prefer><family>Segoe UI</family><family>Tahoma</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-sans-serif</family>
    <prefer><family>Segoe UI</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-serif</family>
    <prefer><family>Georgia</family><family>Times New Roman</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-monospace</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>emoji</family>
    <prefer><family>Segoe UI Emoji</family></prefer>
  </alias>
</fontconfig>

""";
    }

    /// <summary>
    /// Render macOS fontconfig XML rejecting Office metric clones (<c>crosextra</c>).
    /// </summary>
    public static string RenderMacosFontconfig(string cacheDir)
    {
        string cache = EscapeXml(Path.GetFullPath(cacheDir));
        return $"""
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>
  <cachedir>{cache}</cachedir>
  <selectfont>
    <rejectfont>
      <glob>/usr/share/fonts/truetype/crosextra/*</glob>
    </rejectfont>
  </selectfont>
</fontconfig>

""";
    }

    /// <summary>Write fontconfig XML to <paramref name="targetPath"/> or a unique temp file.</summary>
    public static string WriteFontconfig(string content, string? targetPath = null)
    {
        string outPath;
        if (!string.IsNullOrWhiteSpace(targetPath))
        {
            outPath = Path.GetFullPath(targetPath);
            string? dir = Path.GetDirectoryName(outPath);
            if (!string.IsNullOrEmpty(dir))
            {
                Directory.CreateDirectory(dir);
            }
        }
        else
        {
            outPath = Path.Combine(
                Path.GetTempPath(),
                $"cloakbrowser-fonts-{Guid.NewGuid():N}.conf");
        }

        File.WriteAllText(outPath, content, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));
        return outPath;
    }

    /// <summary>
    /// Return environment overrides (<c>FONTCONFIG_FILE</c>) for the browser process,
    /// or an empty dictionary if no override applies.
    /// </summary>
    public static Dictionary<string, string> SetupFontconfigEnv(
        string platform,
        string? windowsFontsDir = null,
        string? configPath = null,
        string? cacheDir = null,
        bool runFcCache = false)
    {
        string cache = !string.IsNullOrWhiteSpace(cacheDir)
            ? Path.GetFullPath(cacheDir)
            : Path.Combine(Path.GetTempPath(), "cloakbrowser-fontcache");

        if (string.Equals(platform, "windows", StringComparison.OrdinalIgnoreCase))
        {
            if (!string.IsNullOrWhiteSpace(windowsFontsDir) && HasWindowsFontFiles(windowsFontsDir))
            {
                string conf = WriteFontconfig(
                    RenderWindowsFontconfig(windowsFontsDir, cache),
                    configPath);
                if (runFcCache)
                {
                    TryRunFcCache(conf);
                }
                return new Dictionary<string, string> { ["FONTCONFIG_FILE"] = conf };
            }
            return new Dictionary<string, string>();
        }

        if (string.Equals(platform, "macos", StringComparison.OrdinalIgnoreCase))
        {
            string conf = WriteFontconfig(RenderMacosFontconfig(cache), configPath);
            return new Dictionary<string, string> { ["FONTCONFIG_FILE"] = conf };
        }

        return new Dictionary<string, string>();
    }

    private static void TryRunFcCache(string confPath)
    {
        try
        {
            var psi = new ProcessStartInfo
            {
                FileName = "fc-cache",
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
            };
            psi.ArgumentList.Add("-f");
            psi.Environment["FONTCONFIG_FILE"] = confPath;
            using var proc = Process.Start(psi);
            if (proc is not null && !proc.WaitForExit(30_000))
            {
                try { proc.Kill(entireProcessTree: true); } catch { /* ignore */ }
            }
        }
        catch
        {
            // Best-effort cache warm-up; Chromium will still read FONTCONFIG_FILE.
        }
    }
}
