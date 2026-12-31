using System.Buffers.Binary;
using System.Net;
using System.Net.Sockets;
using System.Numerics;
using System.Text;
using System.Text.Json;

namespace CloakBrowserOpen;

/// <summary>Result of an offline MMDB GeoIP lookup.</summary>
public sealed record GeoIpResult(
    string Ip,
    string? Timezone,
    string? Locale,
    string? CountryIsoCode);

/// <summary>MMDB v2 database metadata header.</summary>
public sealed record MmdbMetadata(
    int NodeCount,
    int RecordSize,
    int IpVersion,
    string DatabaseType,
    int BinaryFormatMajorVersion,
    int BinaryFormatMinorVersion);

/// <summary>
/// Offline-first pure-C# MaxMind DB (MMDB v2) binary reader + explicit opt-in
/// proxy exit-IP resolver. Zero network calls happen by default.
/// </summary>
public static class GeoIp
{
    /// <summary>Public ISO-3166-1 alpha-2 country -> BCP-47 locale map matching Python/JS.</summary>
    public static readonly IReadOnlyDictionary<string, string> CountryLocale =
        new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
        {
            ["US"] = "en-US", ["GB"] = "en-GB", ["AU"] = "en-AU", ["CA"] = "en-CA", ["NZ"] = "en-NZ",
            ["IE"] = "en-IE", ["ZA"] = "en-ZA", ["SG"] = "en-SG", ["DE"] = "de-DE", ["AT"] = "de-AT",
            ["CH"] = "de-CH", ["FR"] = "fr-FR", ["BE"] = "fr-BE", ["ES"] = "es-ES", ["MX"] = "es-MX",
            ["AR"] = "es-AR", ["CO"] = "es-CO", ["CL"] = "es-CL", ["BR"] = "pt-BR", ["PT"] = "pt-PT",
            ["IT"] = "it-IT", ["NL"] = "nl-NL", ["JP"] = "ja-JP", ["KR"] = "ko-KR", ["CN"] = "zh-CN",
            ["TW"] = "zh-TW", ["HK"] = "zh-HK", ["RU"] = "ru-RU", ["UA"] = "uk-UA", ["PL"] = "pl-PL",
            ["CZ"] = "cs-CZ", ["RO"] = "ro-RO", ["IL"] = "he-IL", ["TR"] = "tr-TR", ["SA"] = "ar-SA",
            ["AE"] = "ar-AE", ["EG"] = "ar-EG", ["IN"] = "hi-IN", ["ID"] = "id-ID", ["TH"] = "th-TH",
            ["VN"] = "vi-VN", ["MY"] = "ms-MY", ["SE"] = "sv-SE", ["NO"] = "nb-NO", ["DK"] = "da-DK",
            ["FI"] = "fi-FI", ["GR"] = "el-GR", ["HU"] = "hu-HU", ["BG"] = "bg-BG",
        };

    /// <summary>
    /// Resolve timezone, locale, and country ISO code for <paramref name="ip"/> using a
    /// local MaxMind GeoLite2-City/City <c>.mmdb</c> file. Makes zero network calls.
    /// </summary>
    public static GeoIpResult ResolveFromDb(string ip, string dbPath)
    {
        if (!IPAddress.TryParse(ip, out _))
        {
            throw new ArgumentException($"Invalid IP address: '{ip}'.", nameof(ip));
        }
        var reader = MmdbReader.Open(dbPath);
        Dictionary<string, object?>? record = reader.Lookup(ip);

        string? timezone = null;
        string? countryIso = null;
        if (record is not null)
        {
            if (record.TryGetValue("location", out object? locObj) &&
                locObj is Dictionary<string, object?> locMap &&
                locMap.TryGetValue("time_zone", out object? tzObj) &&
                tzObj is string tzStr)
            {
                timezone = tzStr;
            }

            if (record.TryGetValue("country", out object? cObj) &&
                cObj is Dictionary<string, object?> cMap &&
                cMap.TryGetValue("iso_code", out object? isoObj) &&
                isoObj is string isoStr)
            {
                countryIso = isoStr;
            }
            else if (record.TryGetValue("registered_country", out object? rcObj) &&
                     rcObj is Dictionary<string, object?> rcMap &&
                     rcMap.TryGetValue("iso_code", out object? rIsoObj) &&
                     rIsoObj is string rIsoStr)
            {
                countryIso = rIsoStr;
            }
        }

        string? locale = countryIso is not null && CountryLocale.TryGetValue(countryIso, out string? loc)
            ? loc
            : null;
        return new GeoIpResult(ip, timezone, locale, countryIso);
    }

    /// <summary>
    /// Explicit opt-in exit-IP resolver. Never called automatically by any launcher.
    /// Requires the caller to supply <paramref name="echoUrl"/> explicitly.
    /// </summary>
    public static async Task<string> ResolveExitIpAsync(
        string echoUrl,
        object? proxy = null,
        TimeSpan? timeout = null,
        CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(echoUrl))
        {
            throw new ArgumentException("An explicit echoUrl must be provided.", nameof(echoUrl));
        }

        using var handler = new SocketsHttpHandler();
        if (proxy is not null)
        {
            ResolvedProxy resolved = ProxyResolver.Resolve(proxy);
            if (!string.IsNullOrEmpty(resolved.NormalizedServer))
            {
                var proxyUri = new Uri(resolved.NormalizedServer);
                var webProxy = new WebProxy(proxyUri);
                if (!string.IsNullOrEmpty(proxyUri.UserInfo))
                {
                    int colon = proxyUri.UserInfo.IndexOf(':');
                    string user = colon >= 0
                        ? Uri.UnescapeDataString(proxyUri.UserInfo[..colon])
                        : Uri.UnescapeDataString(proxyUri.UserInfo);
                    string pass = colon >= 0
                        ? Uri.UnescapeDataString(proxyUri.UserInfo[(colon + 1)..])
                        : string.Empty;
                    webProxy.Credentials = new NetworkCredential(user, pass);
                }
                handler.Proxy = webProxy;
                handler.UseProxy = true;
            }
        }

        using var client = new HttpClient(handler)
        {
            Timeout = timeout ?? TimeSpan.FromSeconds(10),
        };
        string body = await client.GetStringAsync(echoUrl, cancellationToken).ConfigureAwait(false);
        return ExtractIpFromBody(body);
    }

    private static string ExtractIpFromBody(string body)
    {
        string trimmed = body.Trim();
        if (IPAddress.TryParse(trimmed, out _))
        {
            return trimmed;
        }
        try
        {
            using var doc = JsonDocument.Parse(trimmed);
            if (doc.RootElement.ValueKind == JsonValueKind.Object)
            {
                foreach (string key in new[] { "ip", "origin", "address", "query" })
                {
                    if (doc.RootElement.TryGetProperty(key, out var elem) &&
                        elem.ValueKind == JsonValueKind.String)
                    {
                        string candidate = (elem.GetString() ?? string.Empty).Split(',')[0].Trim();
                        if (IPAddress.TryParse(candidate, out _))
                        {
                            return candidate;
                        }
                    }
                }
            }
        }
        catch (JsonException)
        {
            // fall through
        }

        throw new FormatException($"Unable to parse IP address from echo response: '{trimmed}'.");
    }
}

/// <summary>Zero-dependency pure-C# MaxMind DB v2 binary reader.</summary>
public sealed class MmdbReader
{
    private static readonly byte[] MetadataMarker =
        [0xab, 0xcd, 0xef, (byte)'M', (byte)'a', (byte)'x', (byte)'M', (byte)'i', (byte)'n', (byte)'d', (byte)'.', (byte)'c', (byte)'o', (byte)'m'];

    private const int DataSeparatorSize = 16;
    private const int MaxMetadataSearch = 128 * 1024;

    private readonly byte[] _buffer;
    private readonly int _nodeByteSize;
    private readonly int _searchTreeSize;
    private readonly int _dataSectionStart;
    private readonly int _metadataMarkerOffset;

    public MmdbMetadata Metadata { get; }

    public MmdbReader(byte[] buffer)
    {
        _buffer = buffer ?? throw new ArgumentNullException(nameof(buffer));
        int markerIdx = FindLastMarker(buffer);
        if (markerIdx < 0)
        {
            throw new InvalidDataException("Invalid MMDB file: MaxMind metadata marker not found.");
        }
        _metadataMarkerOffset = markerIdx;

        int metaStart = markerIdx + MetadataMarker.Length;
        var (rawMeta, _) = DecodeAt(metaStart, metaStart, buffer.Length, 0, new HashSet<int>());
        if (rawMeta is not Dictionary<string, object?> m)
        {
            throw new InvalidDataException("Invalid MMDB file: metadata root is not a map.");
        }

        int nodeCount = ReadMetaInt(m, "node_count");
        int recordSize = ReadMetaInt(m, "record_size");
        int ipVersion = m.ContainsKey("ip_version") ? ReadMetaInt(m, "ip_version") : 4;
        if (recordSize is not (24 or 28 or 32))
        {
            throw new InvalidDataException($"Unsupported MMDB record_size: {recordSize}.");
        }
        if (nodeCount <= 0)
        {
            throw new InvalidDataException($"Invalid MMDB node_count: {nodeCount}.");
        }

        Metadata = new MmdbMetadata(
            NodeCount: nodeCount,
            RecordSize: recordSize,
            IpVersion: ipVersion,
            DatabaseType: m.TryGetValue("database_type", out object? dt) && dt is string s ? s : string.Empty,
            BinaryFormatMajorVersion: m.ContainsKey("binary_format_major_version") ? ReadMetaInt(m, "binary_format_major_version") : 2,
            BinaryFormatMinorVersion: m.ContainsKey("binary_format_minor_version") ? ReadMetaInt(m, "binary_format_minor_version") : 0);

        _nodeByteSize = (recordSize * 2) / 8;
        long searchTreeSizeLong = (long)nodeCount * _nodeByteSize;
        long dataSectionStartLong = searchTreeSizeLong + DataSeparatorSize;
        if (dataSectionStartLong > buffer.Length || dataSectionStartLong > _metadataMarkerOffset)
        {
            throw new InvalidDataException(
                "Invalid MMDB file: search tree extends past the metadata marker or file end.");
        }
        _searchTreeSize = checked((int)searchTreeSizeLong);
        _dataSectionStart = checked((int)dataSectionStartLong);
    }

    public static MmdbReader Open(string filePath)
    {
        if (!File.Exists(filePath))
        {
            throw new FileNotFoundException($"GeoIP database not found: {filePath}", filePath);
        }
        return new MmdbReader(File.ReadAllBytes(filePath));
    }

    private static int FindLastMarker(byte[] buffer)
    {
        int start = Math.Max(0, buffer.Length - MaxMetadataSearch);
        int lastStart = buffer.Length - MetadataMarker.Length;
        for (int i = lastStart; i >= start; i--)
        {
            if (buffer.AsSpan(i, MetadataMarker.Length).SequenceEqual(MetadataMarker))
            {
                return i;
            }
        }
        return -1;
    }

    private static int ReadMetaInt(Dictionary<string, object?> map, string key)
    {
        if (!map.TryGetValue(key, out object? val) || val is null)
        {
            return 0;
        }
        return Convert.ToInt32(val, System.Globalization.CultureInfo.InvariantCulture);
    }

    private uint ReadNodeRecord(int nodeNumber, int bit)
    {
        int b = nodeNumber * _nodeByteSize;
        if (Metadata.RecordSize == 24)
        {
            int off = b + (bit == 0 ? 0 : 3);
            return ((uint)_buffer[off] << 16) | ((uint)_buffer[off + 1] << 8) | _buffer[off + 2];
        }
        if (Metadata.RecordSize == 28)
        {
            byte mid = _buffer[b + 3];
            return bit == 0
                ? (((uint)(mid & 0xf0) << 20) | ((uint)_buffer[b] << 16) | ((uint)_buffer[b + 1] << 8) | _buffer[b + 2])
                : (((uint)(mid & 0x0f) << 24) | ((uint)_buffer[b + 4] << 16) | ((uint)_buffer[b + 5] << 8) | _buffer[b + 6]);
        }
        return BinaryPrimitives.ReadUInt32BigEndian(_buffer.AsSpan(b + (bit == 0 ? 0 : 4), 4));
    }

    private void RequireRange(int offset, int count, int endOffset)
    {
        if (offset < 0 || count < 0 || endOffset < 0 || endOffset > _buffer.Length ||
            offset > endOffset || count > endOffset - offset)
        {
            throw new InvalidDataException(
                $"MMDB read out of bounds: offset={offset}, count={count}, end={endOffset}, length={_buffer.Length}.");
        }
    }

    private (int Size, int NextOffset) DecodeSize(int ctrlLow5, int offset, int endOffset)
    {
        if (ctrlLow5 < 29)
        {
            return (ctrlLow5, offset);
        }
        if (ctrlLow5 == 29)
        {
            RequireRange(offset, 1, endOffset);
            return (29 + _buffer[offset], offset + 1);
        }
        if (ctrlLow5 == 30)
        {
            RequireRange(offset, 2, endOffset);
            return (285 + BinaryPrimitives.ReadUInt16BigEndian(_buffer.AsSpan(offset, 2)), offset + 2);
        }
        RequireRange(offset, 3, endOffset);
        int val = (_buffer[offset] << 16) | (_buffer[offset + 1] << 8) | _buffer[offset + 2];
        return (65821 + val, offset + 3);
    }

    private (object? Value, int NextOffset) DecodeAt(
        int offset,
        int baseOffset,
        int endOffset,
        int depth,
        HashSet<int> activePointers)
    {
        if (depth > 64)
        {
            throw new InvalidDataException("MMDB decode recursion limit exceeded.");
        }
        if (offset < baseOffset || offset >= endOffset)
        {
            throw new InvalidDataException($"MMDB decode offset out of bounds: {offset}.");
        }
        RequireRange(offset, 1, endOffset);

        byte ctrl = _buffer[offset];
        int next = offset + 1;
        int type = ctrl >> 5;

        if (type == 1) // Pointer
        {
            int pointerSize = (ctrl >> 3) & 0x03;
            int baseVal = ctrl & 0x07;
            long ptrOffset;
            if (pointerSize == 0)
            {
                RequireRange(next, 1, endOffset);
                ptrOffset = (baseVal << 8) + _buffer[next];
                next += 1;
            }
            else if (pointerSize == 1)
            {
                RequireRange(next, 2, endOffset);
                ptrOffset = (baseVal << 16) + BinaryPrimitives.ReadUInt16BigEndian(_buffer.AsSpan(next, 2)) + 2048;
                next += 2;
            }
            else if (pointerSize == 2)
            {
                RequireRange(next, 3, endOffset);
                int tail = (_buffer[next] << 16) | (_buffer[next + 1] << 8) | _buffer[next + 2];
                ptrOffset = (baseVal << 24) + tail + 526336;
                next += 3;
            }
            else
            {
                RequireRange(next, 4, endOffset);
                ptrOffset = BinaryPrimitives.ReadUInt32BigEndian(_buffer.AsSpan(next, 4));
                next += 4;
            }

            long targetLong = (long)baseOffset + ptrOffset;
            if (targetLong < baseOffset || targetLong >= endOffset)
            {
                throw new InvalidDataException($"MMDB pointer target out of bounds: {targetLong}.");
            }
            int target = (int)targetLong;
            if (!activePointers.Add(target))
            {
                throw new InvalidDataException($"MMDB pointer cycle detected at offset {target}.");
            }
            try
            {
                var (pointed, _) = DecodeAt(target, baseOffset, endOffset, depth + 1, activePointers);
                return (pointed, next);
            }
            finally
            {
                activePointers.Remove(target);
            }
        }

        if (type == 0) // Extended type
        {
            RequireRange(next, 1, endOffset);
            type = _buffer[next] + 7;
            next += 1;
        }

        var (size, payloadStart) = DecodeSize(ctrl & 0x1f, next, endOffset);

        switch (type)
        {
            case 2: // utf8_string
                RequireRange(payloadStart, size, endOffset);
                return (Encoding.UTF8.GetString(_buffer, payloadStart, size), payloadStart + size);
            case 3: // double
                if (size != 8)
                {
                    throw new InvalidDataException($"Invalid MMDB double size: {size}.");
                }
                RequireRange(payloadStart, 8, endOffset);
                return (BinaryPrimitives.ReadDoubleBigEndian(_buffer.AsSpan(payloadStart, 8)), payloadStart + 8);
            case 4: // bytes
                RequireRange(payloadStart, size, endOffset);
                return (_buffer.AsSpan(payloadStart, size).ToArray(), payloadStart + size);
            case 5: // uint16
            case 6: // uint32
            {
                if ((type == 5 && size > 2) || (type == 6 && size > 4))
                {
                    throw new InvalidDataException($"Invalid MMDB uint size: {size}.");
                }
                RequireRange(payloadStart, size, endOffset);
                ulong val = 0;
                for (int i = 0; i < size; i++)
                {
                    val = (val << 8) | _buffer[payloadStart + i];
                }
                return (checked((long)val), payloadStart + size);
            }
            case 7: // map
            {
                if (size > _buffer.Length)
                {
                    throw new InvalidDataException($"Invalid MMDB map size: {size}.");
                }
                var map = new Dictionary<string, object?>(size);
                int cursor = payloadStart;
                for (int i = 0; i < size; i++)
                {
                    var (k, afterKey) = DecodeAt(cursor, baseOffset, endOffset, depth + 1, activePointers);
                    var (v, afterVal) = DecodeAt(afterKey, baseOffset, endOffset, depth + 1, activePointers);
                    map[Convert.ToString(k, System.Globalization.CultureInfo.InvariantCulture) ?? string.Empty] = v;
                    cursor = afterVal;
                }
                return (map, cursor);
            }
            case 8: // int32
            {
                if (size > 4)
                {
                    throw new InvalidDataException($"Invalid MMDB int32 size: {size}.");
                }
                RequireRange(payloadStart, size, endOffset);
                int val = 0;
                for (int i = 0; i < size; i++)
                {
                    val = (val << 8) | _buffer[payloadStart + i];
                }
                return (val, payloadStart + size);
            }
            case 9: // uint64
            case 10: // uint128
            {
                int maxSize = type == 9 ? 8 : 16;
                if (size > maxSize)
                {
                    throw new InvalidDataException($"Invalid MMDB uint size: {size}.");
                }
                RequireRange(payloadStart, size, endOffset);
                var big = new BigInteger(_buffer.AsSpan(payloadStart, size), isUnsigned: true, isBigEndian: true);
                return (big, payloadStart + size);
            }
            case 11: // array
            {
                if (size > _buffer.Length)
                {
                    throw new InvalidDataException($"Invalid MMDB array size: {size}.");
                }
                var list = new List<object?>(size);
                int cursor = payloadStart;
                for (int i = 0; i < size; i++)
                {
                    var (item, afterItem) = DecodeAt(cursor, baseOffset, endOffset, depth + 1, activePointers);
                    list.Add(item);
                    cursor = afterItem;
                }
                return (list, cursor);
            }
            case 14: // boolean
                return (size != 0, payloadStart);
            case 15: // float
                if (size != 4)
                {
                    throw new InvalidDataException($"Invalid MMDB float size: {size}.");
                }
                RequireRange(payloadStart, 4, endOffset);
                return (BinaryPrimitives.ReadSingleBigEndian(_buffer.AsSpan(payloadStart, 4)), payloadStart + 4);
            default:
                RequireRange(payloadStart, size, endOffset);
                return (null, payloadStart + size);
        }
    }

    /// <summary>Look up an IPv4 or IPv6 address and return the decoded record map, or null.</summary>
    public Dictionary<string, object?>? Lookup(string ip)
    {
        if (!IPAddress.TryParse(ip, out IPAddress? addr))
        {
            throw new ArgumentException($"Invalid IP address: '{ip}'.", nameof(ip));
        }
        bool isV6 = addr.AddressFamily == AddressFamily.InterNetworkV6;
        if (isV6 && Metadata.IpVersion == 4)
        {
            throw new ArgumentException($"Cannot look up IPv6 address '{ip}' in an IPv4-only MMDB.", nameof(ip));
        }

        byte[] bytes = addr.GetAddressBytes();
        uint node = 0;
        uint nodeCount = (uint)Metadata.NodeCount;

        if (!isV6 && Metadata.IpVersion == 6)
        {
            for (int i = 0; i < 96 && node < nodeCount; i++)
            {
                node = ReadNodeRecord((int)node, 0);
            }
        }

        int bitCount = bytes.Length * 8;
        for (int i = 0; i < bitCount && node < nodeCount; i++)
        {
            int bit = (bytes[i >> 3] >> (7 - (i & 7))) & 1;
            node = ReadNodeRecord((int)node, bit);
        }

        if (node == nodeCount)
        {
            return null;
        }
        if (node > nodeCount)
        {
            long minimumDataNode = (long)nodeCount + DataSeparatorSize;
            if (node < minimumDataNode)
            {
                throw new InvalidDataException($"Invalid MMDB data section pointer: {node}.");
            }
            long dataOffsetLong = (long)_searchTreeSize + ((long)node - nodeCount);
            if (dataOffsetLong < _dataSectionStart || dataOffsetLong >= _metadataMarkerOffset)
            {
                throw new InvalidDataException($"MMDB data section pointer out of bounds: {node}.");
            }
            int dataOffset = (int)dataOffsetLong;
            var (decoded, _) = DecodeAt(dataOffset, _dataSectionStart, _metadataMarkerOffset, 0, new HashSet<int>());
            return decoded as Dictionary<string, object?>;
        }
        return null;
    }
}
