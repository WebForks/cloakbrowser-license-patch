using System.Buffers.Binary;
using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace CloakBrowserOpen;

public sealed record PersonaScreen(
    int Width,
    int Height,
    int AvailWidth,
    int AvailHeight,
    int TaskbarHeight,
    double Dpr);

public sealed record PersonaWindow(
    int OuterWidth,
    int OuterHeight,
    int InnerWidth,
    int InnerHeight);

public sealed record PersonaGpu(
    string VendorKey,
    string Model,
    string WebglVendor,
    string WebglRenderer);

public sealed record PersonaWebGpu(
    string Vendor,
    string Architecture,
    int MaxTexture2D);

public sealed record PersonaVoice(
    string Name,
    string Lang,
    bool Local);

public sealed record Persona(
    string Seed,
    string Platform,
    string UserAgent,
    string NavigatorPlatform,
    IReadOnlyList<string> Languages,
    string Locale,
    string Timezone,
    PersonaScreen Screen,
    PersonaWindow Window,
    int HardwareConcurrency,
    int DeviceMemory,
    PersonaGpu Gpu,
    IReadOnlyList<string> Fonts,
    IReadOnlyList<PersonaVoice> Voices)
{
    /// <summary>Optional WebGPU adapter metadata; populated with vendor defaults when unavailable.</summary>
    public PersonaWebGpu WebGpu { get; init; } = new PersonaWebGpu("generic", "generic", 16384);
}

/// <summary>
/// Clean-room deterministic SHA-256 persona generator sharing the exact same
/// counter-mode SHA-256 stream PRNG and open sample dataset as the JS/TS package.
/// </summary>
public static class PersonaGenerator
{
    private sealed record LocaleProfileEntry(
        IReadOnlyList<string> Languages,
        string Timezone,
        string Locale);

    private sealed record GpuEntry(string Model, string? DeviceId, PersonaWebGpu? WebGpu = null);

    private sealed record PlatformDatasetEntry(
        string UserAgent,
        string NavigatorPlatform,
        IReadOnlyList<double[]> Screens,
        IReadOnlyList<int> TaskbarHeights,
        IReadOnlyList<double> Dprs,
        IReadOnlyList<int> HardwareConcurrency,
        IReadOnlyList<int> DeviceMemory,
        IReadOnlyDictionary<string, IReadOnlyList<GpuEntry>> Gpus,
        IReadOnlyDictionary<string, double> GpuVendorWeights,
        IReadOnlyList<string> Fonts,
        IReadOnlyList<PersonaVoice> Voices,
        IReadOnlyList<LocaleProfileEntry> LocaleProfiles);

    private sealed class Sha256Rng
    {
        private readonly byte[] _seedHash;
        private uint _counter;
        private byte[] _pool = Array.Empty<byte>();
        private int _offset;

        public Sha256Rng(string tag)
        {
            _seedHash = SHA256.HashData(Encoding.UTF8.GetBytes(tag));
        }

        private void Refill()
        {
            Span<byte> input = stackalloc byte[36];
            _seedHash.CopyTo(input);
            BinaryPrimitives.WriteUInt32BigEndian(input.Slice(32, 4), _counter);
            _counter += 1;
            _pool = SHA256.HashData(input);
            _offset = 0;
        }

        public uint NextUInt32()
        {
            if (_offset + 4 > _pool.Length)
            {
                Refill();
            }
            uint value = BinaryPrimitives.ReadUInt32BigEndian(_pool.AsSpan(_offset, 4));
            _offset += 4;
            return value;
        }

        public double NextFloat()
        {
            ulong hi = NextUInt32() >> 5; // 27 bits
            ulong lo = NextUInt32() >> 6; // 26 bits
            return ((hi * 67108864UL) + lo) / 9007199254740992.0;
        }

        public int NextInt(int min, int max)
        {
            long span = (long)max - min + 1;
            if (span <= 1)
            {
                return min;
            }
            ulong uSpan = (ulong)span;
            ulong limit = (0x1_0000_0000UL / uSpan) * uSpan;
            ulong r = NextUInt32();
            while (r >= limit)
            {
                r = NextUInt32();
            }
            return min + (int)(r % uSpan);
        }

        public T Choice<T>(IReadOnlyList<T> items)
        {
            if (items.Count == 0)
            {
                throw new InvalidOperationException("Cannot choose from an empty list.");
            }
            return items[NextInt(0, items.Count - 1)];
        }

        public List<T> Sample<T>(IReadOnlyList<T> items, int k)
        {
            var copy = new List<T>(items);
            int count = Math.Min(k, copy.Count);
            for (int i = 0; i < count; i++)
            {
                int j = NextInt(i, copy.Count - 1);
                (copy[i], copy[j]) = (copy[j], copy[i]);
            }
            return copy.GetRange(0, count);
        }
    }

    private static readonly Dictionary<string, PlatformDatasetEntry> BuiltinPlatforms = new()
    {
        ["windows"] = new PlatformDatasetEntry(
            UserAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
            NavigatorPlatform: "Win32",
            Screens: [[1920, 1080], [1920, 1200], [2560, 1440], [3440, 1440], [1600, 900], [1366, 768]],
            TaskbarHeights: [48],
            Dprs: [1.0],
            HardwareConcurrency: [4, 8, 12, 16, 20],
            DeviceMemory: [4, 8, 16, 32],
            Gpus: new Dictionary<string, IReadOnlyList<GpuEntry>>
            {
                ["intel"] =
                [
                    new("Intel(R) UHD Graphics 630", "0x00003E9B"),
                    new("Intel(R) UHD Graphics 620", "0x00005917"),
                    new("Intel(R) Iris(R) Xe Graphics", "0x00009A49"),
                    new("Intel(R) Arc(TM) Graphics", "0x00007D55"),
                ],
                ["nvidia"] =
                [
                    new("NVIDIA GeForce RTX 3060", "0x00002504"),
                    new("NVIDIA GeForce RTX 3080", "0x0000220A"),
                    new("NVIDIA GeForce GTX 1660 SUPER", "0x000021C4"),
                    new("NVIDIA GeForce RTX 4070", "0x00002786"),
                ],
            },
            GpuVendorWeights: new Dictionary<string, double> { ["intel"] = 0.62, ["nvidia"] = 0.38 },
            Fonts:
            [
                "Arial", "Arial Black", "Arial Narrow", "Bahnschrift", "Calibri",
                "Calibri Light", "Cambria", "Cambria Math", "Candara", "Comic Sans MS",
                "Consolas", "Constantia", "Corbel", "Courier New", "Ebrima",
                "Franklin Gothic Medium", "Gabriola", "Gadugi", "Georgia", "Impact",
                "Ink Free", "Javanese Text", "Leelawadee UI", "Lucida Console",
                "Marlett", "Microsoft Sans Serif", "Mongolian Baiti", "MS Gothic",
                "MS UI Gothic", "MV Boli", "Myanmar Text", "Nirmala UI",
                "Palatino Linotype", "Segoe UI", "Segoe UI Emoji", "Segoe UI Historic",
                "Segoe UI Symbol", "Sitka", "Sylfaen", "Symbol", "Tahoma",
                "Times New Roman", "Trebuchet MS", "Verdana", "Webdings", "Wingdings",
            ],
            Voices:
            [
                new("Microsoft David - English (United States)", "en-US", true),
                new("Microsoft Mark - English (United States)", "en-US", true),
                new("Microsoft Zira - English (United States)", "en-US", true),
                new("Microsoft Hazel - English (United Kingdom)", "en-GB", true),
                new("Microsoft Julie - French (France)", "fr-FR", true),
                new("Microsoft Stefan - German (Germany)", "de-DE", true),
                new("Microsoft Haruka - Japanese (Japan)", "ja-JP", true),
            ],
            LocaleProfiles:
            [
                new(["en-US", "en"], "America/Los_Angeles", "en-US"),
                new(["en-US", "en"], "America/New_York", "en-US"),
                new(["en-GB", "en"], "Europe/London", "en-GB"),
                new(["de-DE", "de", "en"], "Europe/Berlin", "de-DE"),
            ]),
        ["macos"] = new PlatformDatasetEntry(
            UserAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
            NavigatorPlatform: "MacIntel",
            Screens: [[1440, 900, 2], [1512, 982, 2], [1728, 1117, 2], [2560, 1440, 1], [2560, 1600, 2]],
            TaskbarHeights: [30],
            Dprs: [2.0],
            HardwareConcurrency: [8, 10, 12, 18],
            DeviceMemory: [8, 16, 32],
            Gpus: new Dictionary<string, IReadOnlyList<GpuEntry>>
            {
                ["apple"] =
                [
                    new("M1 Pro", null), new("M1 Max", null), new("M2", null), new("M2 Pro", null),
                    new("M3", null), new("M3 Pro", null), new("M4", null), new("M5", null),
                ],
            },
            GpuVendorWeights: new Dictionary<string, double> { ["apple"] = 1.0 },
            Fonts:
            [
                "American Typewriter", "Andale Mono", "Apple Chancery", "Apple Color Emoji",
                "Apple SD Gothic Neo", "Arial", "Arial Black", "Arial Hebrew", "Arial Narrow",
                "Avenir", "Avenir Next", "Brush Script MT", "Chalkboard", "Comic Sans MS",
                "Copperplate", "Courier", "Courier New", "Didot", "Futura", "Geneva",
                "Georgia", "Helvetica", "Helvetica Neue", "Herculanum", "Impact",
                "Lucida Grande", "Menlo", "Monaco", "Optima", "Palatino", "Papyrus",
                "SF Pro Display", "SF Pro Text", "SF Mono", "Tahoma", "Times",
                "Times New Roman", "Trebuchet MS", "Verdana",
            ],
            Voices:
            [
                new("Samantha", "en-US", true),
                new("Albert", "en-US", true),
                new("Alice", "it-IT", true),
                new("Alva", "sv-SE", true),
                new("Amélie", "fr-CA", true),
                new("Daniel", "en-GB", true),
                new("Kyoko", "ja-JP", true),
            ],
            LocaleProfiles:
            [
                new(["en-US", "en"], "America/Los_Angeles", "en-US"),
                new(["en-US", "en"], "America/New_York", "en-US"),
                new(["en-GB", "en"], "Europe/London", "en-GB"),
                new(["de-DE", "de", "en"], "Europe/Berlin", "de-DE"),
            ]),
        ["linux"] = new PlatformDatasetEntry(
            UserAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
            NavigatorPlatform: "Linux x86_64",
            Screens: [[1920, 1080], [2560, 1440], [3840, 2160], [1600, 900]],
            TaskbarHeights: [0],
            Dprs: [1.0],
            HardwareConcurrency: [4, 8, 12, 16],
            DeviceMemory: [4, 8, 16],
            Gpus: new Dictionary<string, IReadOnlyList<GpuEntry>>
            {
                ["intel"] =
                [
                    new("Intel(R) UHD Graphics 630", "0x00003E9B"),
                    new("Intel(R) Iris(R) Xe Graphics", "0x00009A49"),
                ],
                ["nvidia"] =
                [
                    new("NVIDIA GeForce RTX 3060", "0x00002504"),
                    new("NVIDIA GeForce GTX 1660 SUPER", "0x000021C4"),
                ],
            },
            GpuVendorWeights: new Dictionary<string, double> { ["intel"] = 0.5, ["nvidia"] = 0.5 },
            Fonts:
            [
                "DejaVu Sans", "DejaVu Sans Mono", "DejaVu Serif", "Liberation Sans",
                "Liberation Mono", "Liberation Serif", "Noto Color Emoji", "Noto Sans",
                "Noto Sans Mono", "Ubuntu", "Ubuntu Mono",
            ],
            Voices:
            [
                new("English (America)", "en-US", true),
                new("English (Britain)", "en-GB", true),
            ],
            LocaleProfiles:
            [
                new(["en-US", "en"], "America/Los_Angeles", "en-US"),
                new(["en-GB", "en"], "Europe/London", "en-GB"),
            ]),
    };

    private static Dictionary<string, PlatformDatasetEntry> LoadDatasetFile(string datasetPath)
    {
        using var doc = JsonDocument.Parse(File.ReadAllText(datasetPath, Encoding.UTF8));
        JsonElement root = doc.RootElement;
        int schemaVersion = root.TryGetProperty("schema_version", out var sv) ? sv.GetInt32() : -1;
        if (schemaVersion is not (1 or 2))
        {
            throw new InvalidDataException($"Unsupported open persona dataset schema: {schemaVersion}.");
        }

        var result = new Dictionary<string, PlatformDatasetEntry>(StringComparer.OrdinalIgnoreCase);
        foreach (var prop in root.GetProperty("platforms").EnumerateObject())
        {
            JsonElement p = prop.Value;
            var screens = p.GetProperty("screens").EnumerateArray()
                .Select(arr => arr.EnumerateArray().Select(n => n.GetDouble()).ToArray())
                .ToList();
            var taskbars = p.GetProperty("taskbar_heights").EnumerateArray().Select(n => n.GetInt32()).ToList();
            var dprs = p.GetProperty("dprs").EnumerateArray().Select(n => n.GetDouble()).ToList();
            var hcs = p.GetProperty("hardware_concurrency").EnumerateArray().Select(n => n.GetInt32()).ToList();
            var mems = p.GetProperty("device_memory").EnumerateArray().Select(n => n.GetInt32()).ToList();

            var gpus = new Dictionary<string, IReadOnlyList<GpuEntry>>();
            foreach (var gProp in p.GetProperty("gpus").EnumerateObject())
            {
                var list = new List<GpuEntry>();
                foreach (var item in gProp.Value.EnumerateArray())
                {
                    if (item.ValueKind == JsonValueKind.String)
                    {
                        list.Add(new GpuEntry(item.GetString()!, null));
                    }
                    else if (item.ValueKind == JsonValueKind.Object)
                    {
                        string model = item.GetProperty("model").GetString()!;
                        string? devId = item.TryGetProperty("device_id", out var dElem) && dElem.ValueKind == JsonValueKind.String
                            ? dElem.GetString()
                            : null;
                        list.Add(new GpuEntry(model, devId, ParseWebGpu(item)));
                    }
                    else
                    {
                        string model = item[0].GetString()!;
                        string? devId = item.GetArrayLength() > 1 ? item[1].GetString() : null;
                        list.Add(new GpuEntry(model, devId));
                    }
                }
                gpus[gProp.Name] = list;
            }

            var weights = new Dictionary<string, double>();
            if (p.TryGetProperty("gpu_vendor_weights", out var wElem))
            {
                foreach (var wProp in wElem.EnumerateObject())
                {
                    weights[wProp.Name] = wProp.Value.GetDouble();
                }
            }
            else
            {
                foreach (string key in gpus.Keys)
                {
                    weights[key] = 1.0;
                }
            }

            var fonts = p.GetProperty("fonts").EnumerateArray().Select(e => e.GetString()!).ToList();
            var voices = p.GetProperty("voices").EnumerateArray()
                .Select(v => new PersonaVoice(
                    v.GetProperty("name").GetString()!,
                    v.GetProperty("lang").GetString()!,
                    v.GetProperty("local").GetBoolean()))
                .ToList();
            var locales = p.GetProperty("locale_profiles").EnumerateArray()
                .Select(lp => new LocaleProfileEntry(
                    lp.GetProperty("languages").EnumerateArray().Select(l => l.GetString()!).ToList(),
                    lp.GetProperty("timezone").GetString()!,
                    lp.GetProperty("locale").GetString()!))
                .ToList();

            result[prop.Name] = new PlatformDatasetEntry(
                p.GetProperty("user_agent").GetString()!,
                p.GetProperty("navigator_platform").GetString()!,
                screens,
                taskbars,
                dprs,
                hcs,
                mems,
                gpus,
                weights,
                fonts,
                voices,
                locales);
        }

        return result;
    }

    private static Sha256Rng FieldRng(string seed, string platform, string field) =>
        new($"cloakbrowser-open|{platform}|{seed}|{field}");

    private static PersonaWebGpu? ParseWebGpu(JsonElement item)
    {
        if (!item.TryGetProperty("webgpu", out JsonElement wgElem) ||
            wgElem.ValueKind != JsonValueKind.Object)
        {
            return null;
        }
        if (!wgElem.TryGetProperty("vendor", out JsonElement vendorElem) ||
            vendorElem.ValueKind != JsonValueKind.String ||
            !wgElem.TryGetProperty("architecture", out JsonElement archElem) ||
            archElem.ValueKind != JsonValueKind.String ||
            !wgElem.TryGetProperty("max_texture_2d", out JsonElement maxElem) ||
            maxElem.ValueKind != JsonValueKind.Number ||
            !maxElem.TryGetInt32(out int maxTexture2D))
        {
            return null;
        }
        string? vendor = vendorElem.GetString();
        string? architecture = archElem.GetString();
        if (string.IsNullOrWhiteSpace(vendor) || string.IsNullOrWhiteSpace(architecture))
        {
            return null;
        }
        return new PersonaWebGpu(vendor!, architecture!, maxTexture2D);
    }

    private static PersonaWebGpu DefaultWebGpu(string vendorKey)
    {
        string normalizedVendor = vendorKey.ToLowerInvariant();
        (string Vendor, string Architecture, int MaxTexture2D) defaults = normalizedVendor switch
        {
            "intel" => ("intel", "gen-12lp", 16384),
            "nvidia" => ("nvidia", "ampere", 32768),
            "amd" => ("amd", "rdna-2", 16384),
            "apple" => ("apple", "metal-3", 16384),
            _ => (normalizedVendor, "generic", 16384),
        };
        return new PersonaWebGpu(defaults.Vendor, defaults.Architecture, defaults.MaxTexture2D);
    }

    private static string WeightedChoice(Sha256Rng rng, IReadOnlyDictionary<string, double> weights)
    {
        double total = weights.Values.Sum();
        double point = rng.NextFloat() * total;
        double acc = 0.0;
        string? firstKey = null;
        foreach (var (key, weight) in weights)
        {
            firstKey ??= key;
            acc += weight;
            if (point <= acc)
            {
                return key;
            }
        }
        return firstKey ?? throw new InvalidOperationException("Empty GPU vendor weights.");
    }

    /// <summary>Generate a deterministic coherent persona for <paramref name="seed"/> and <paramref name="platform"/>.</summary>
    public static Persona GeneratePersona(int seed, string platform = "windows", string? datasetPath = null) =>
        GeneratePersona(seed.ToString(CultureInfo.InvariantCulture), platform, datasetPath);

    /// <summary>Generate a deterministic coherent persona for <paramref name="seed"/> and <paramref name="platform"/>.</summary>
    public static Persona GeneratePersona(string seed, string platform = "windows", string? datasetPath = null)
    {
        string normalizedPlatform = platform.ToLowerInvariant();
        IReadOnlyDictionary<string, PlatformDatasetEntry> platforms =
            !string.IsNullOrWhiteSpace(datasetPath)
                ? LoadDatasetFile(datasetPath)
                : BuiltinPlatforms;

        if (!platforms.TryGetValue(normalizedPlatform, out PlatformDatasetEntry? p))
        {
            throw new ArgumentException($"Unsupported platform: '{platform}'.", nameof(platform));
        }

        var localeProfile = FieldRng(seed, normalizedPlatform, "locale").Choice(p.LocaleProfiles);
        double[] screenEntry = FieldRng(seed, normalizedPlatform, "screen").Choice(p.Screens);
        int width = (int)screenEntry[0];
        int height = (int)screenEntry[1];
        double dpr = screenEntry.Length >= 3
            ? screenEntry[2]
            : FieldRng(seed, normalizedPlatform, "dpr").Choice(p.Dprs);

        int taskbar = FieldRng(seed, normalizedPlatform, "taskbar").Choice(p.TaskbarHeights);
        int hc = FieldRng(seed, normalizedPlatform, "hc").Choice(p.HardwareConcurrency);
        int memory = FieldRng(seed, normalizedPlatform, "memory").Choice(p.DeviceMemory);

        string vendorKey = WeightedChoice(
            FieldRng(seed, normalizedPlatform, "gpu-vendor"),
            p.GpuVendorWeights);
        GpuEntry gpuEntry = FieldRng(seed, normalizedPlatform, "gpu-model").Choice(p.Gpus[vendorKey]);
        PersonaWebGpu webGpu = gpuEntry.WebGpu ?? DefaultWebGpu(vendorKey);

        string webglVendor;
        string webglRenderer;
        if (vendorKey == "apple")
        {
            webglRenderer = $"ANGLE (Apple, ANGLE Metal Renderer: Apple {gpuEntry.Model}, Unspecified Version)";
            webglVendor = "Google Inc. (Apple)";
        }
        else if (normalizedPlatform == "windows")
        {
            string label = vendorKey switch
            {
                "intel" => "Intel",
                "nvidia" => "NVIDIA",
                "amd" => "AMD",
                _ => vendorKey.ToUpperInvariant(),
            };
            string devPart = !string.IsNullOrEmpty(gpuEntry.DeviceId) ? $" ({gpuEntry.DeviceId})" : string.Empty;
            webglRenderer = $"ANGLE ({label}, {gpuEntry.Model}{devPart} Direct3D11 vs_5_0 ps_5_0, D3D11)";
            webglVendor = $"Google Inc. ({label})";
        }
        else if (vendorKey == "nvidia")
        {
            webglRenderer = $"ANGLE (NVIDIA Corporation, {gpuEntry.Model}/PCIe/SSE2, OpenGL ES 3.2)";
            webglVendor = "Google Inc. (NVIDIA Corporation)";
        }
        else if (vendorKey == "amd")
        {
            webglRenderer = $"ANGLE (AMD, {gpuEntry.Model} (radeonsi, LLVM 18.1.8, DRM 3.57), OpenGL 4.6)";
            webglVendor = "Google Inc. (AMD)";
        }
        else
        {
            webglRenderer = $"ANGLE (Intel, Mesa {gpuEntry.Model}, OpenGL 4.6)";
            webglVendor = "Google Inc. (Intel)";
        }

        var fontsRng = FieldRng(seed, normalizedPlatform, "fonts");
        var fonts = new List<string>(p.Fonts);
        int maxDrop = Math.Min(3, Math.Max(0, fonts.Count - 5));
        int dropCount = fontsRng.NextInt(0, maxDrop);
        if (dropCount > 0)
        {
            var indices = Enumerable.Range(0, fonts.Count).ToList();
            var toRemove = fontsRng.Sample(indices, dropCount);
            toRemove.Sort((a, b) => b.CompareTo(a));
            foreach (int idx in toRemove)
            {
                fonts.RemoveAt(idx);
            }
        }

        var voicesRng = FieldRng(seed, normalizedPlatform, "voices");
        var voices = new List<PersonaVoice>(p.Voices);
        if (voices.Count > 3)
        {
            int minKeep = Math.Max(2, voices.Count / 2);
            int keep = voicesRng.NextInt(minKeep, voices.Count);
            voices = voicesRng.Sample(voices, keep);
        }

        int outerHeight = Math.Max(300, height - taskbar);
        int innerHeight = Math.Max(200, outerHeight - (normalizedPlatform == "windows" ? 121 : 90));

        return new Persona(
            Seed: seed,
            Platform: normalizedPlatform,
            UserAgent: p.UserAgent,
            NavigatorPlatform: p.NavigatorPlatform,
            Languages: localeProfile.Languages,
            Locale: localeProfile.Locale,
            Timezone: localeProfile.Timezone,
            Screen: new PersonaScreen(width, height, width, height - taskbar, taskbar, dpr),
            Window: new PersonaWindow(width, outerHeight, width, innerHeight),
            HardwareConcurrency: hc,
            DeviceMemory: memory,
            Gpu: new PersonaGpu(vendorKey, gpuEntry.Model, webglVendor, webglRenderer),
            Fonts: fonts,
            Voices: voices)
        {
            WebGpu = webGpu,
        };
    }

    public static string FormatSummary(Persona persona) =>
        string.Create(
            CultureInfo.InvariantCulture,
            $"{persona.Platform} seed={persona.Seed} screen={persona.Screen.Width}x{persona.Screen.Height}@{persona.Screen.Dpr} " +
            $"hc={persona.HardwareConcurrency} mem={persona.DeviceMemory}GB gpu={persona.Gpu.WebglRenderer} " +
            $"fonts={persona.Fonts.Count} voices={persona.Voices.Count}");
}
