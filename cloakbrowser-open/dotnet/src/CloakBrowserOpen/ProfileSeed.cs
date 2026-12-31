using System.Security.Cryptography;
using System.Text;

namespace CloakBrowserOpen;

/// <summary>
/// Persistent 5-digit profile seed management (<c>.cloakbrowser-seed</c>) matching
/// <c>cloakbrowser_open/profiles.py</c>.
/// </summary>
public static class ProfileSeed
{
    public const int SeedMin = 10000;
    public const int SeedMax = 99999;
    public const string SeedFileName = ".cloakbrowser-seed";

    /// <summary>Return true if <paramref name="text"/> is a 5-digit ASCII integer in 10000..99999.</summary>
    public static bool IsValidSeedText(string? text)
    {
        if (string.IsNullOrEmpty(text) || text.Length != 5)
        {
            return false;
        }
        foreach (char ch in text)
        {
            if (ch < '0' || ch > '9')
            {
                return false;
            }
        }
        int value = int.Parse(text, System.Globalization.CultureInfo.InvariantCulture);
        return value >= SeedMin && value <= SeedMax;
    }

    /// <summary>Read a persisted 5-digit seed from <c>&lt;profileDir&gt;/.cloakbrowser-seed</c>, or null if missing/invalid.</summary>
    public static int? ReadSeed(string profileDir)
    {
        string path = Path.Combine(profileDir, SeedFileName);
        try
        {
            if (!File.Exists(path))
            {
                return null;
            }
            string raw = File.ReadAllText(path, Encoding.ASCII).Trim();
            return IsValidSeedText(raw)
                ? int.Parse(raw, System.Globalization.CultureInfo.InvariantCulture)
                : null;
        }
        catch (IOException)
        {
            return null;
        }
        catch (UnauthorizedAccessException)
        {
            return null;
        }
    }

    /// <summary>Generate a cryptographically uniform 5-digit seed in 10000..99999.</summary>
    public static int GenerateSeed() => RandomNumberGenerator.GetInt32(SeedMin, SeedMax + 1);

    /// <summary>Atomically write a 5-digit seed to <c>&lt;profileDir&gt;/.cloakbrowser-seed</c>.</summary>
    public static string WriteSeed(string profileDir, int seed)
    {
        if (seed < SeedMin || seed > SeedMax)
        {
            throw new ArgumentOutOfRangeException(
                nameof(seed),
                seed,
                $"Seed must be in {SeedMin}..{SeedMax}.");
        }

        Directory.CreateDirectory(profileDir);
        string target = Path.Combine(profileDir, SeedFileName);
        string tmp = Path.Combine(profileDir, $"{SeedFileName}.{Guid.NewGuid():N}.tmp");
        byte[] payload = Encoding.ASCII.GetBytes($"{seed}\n");

        try
        {
            using (var fs = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                fs.Write(payload, 0, payload.Length);
                fs.Flush(flushToDisk: true);
            }
            File.Move(tmp, target, overwrite: true);
        }
        finally
        {
            try
            {
                if (File.Exists(tmp))
                {
                    File.Delete(tmp);
                }
            }
            catch (IOException)
            {
                // Best-effort cleanup of temp file.
            }
        }

        return target;
    }

    /// <summary>
    /// Resolve the fingerprint seed for <paramref name="profileDir"/>.
    /// An explicit seed is returned as-is without creating or modifying <c>.cloakbrowser-seed</c>.
    /// Otherwise the stored seed is reused, or a fresh 5-digit seed is generated and persisted.
    /// </summary>
    public static string ResolveSeed(string profileDir, string? explicitSeed = null)
    {
        if (!string.IsNullOrWhiteSpace(explicitSeed))
        {
            return explicitSeed.Trim();
        }

        int? stored = ReadSeed(profileDir);
        if (stored.HasValue)
        {
            return stored.Value.ToString(System.Globalization.CultureInfo.InvariantCulture);
        }

        int generated = GenerateSeed();
        WriteSeed(profileDir, generated);
        return generated.ToString(System.Globalization.CultureInfo.InvariantCulture);
    }
}
