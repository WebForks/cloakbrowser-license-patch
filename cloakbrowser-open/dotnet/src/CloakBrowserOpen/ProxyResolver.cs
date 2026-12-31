using System.Globalization;
using System.Text;
using Microsoft.Playwright;

namespace CloakBrowserOpen;

/// <summary>
/// Result of resolving a proxy configuration for Playwright vs Chrome CLI arguments.
/// </summary>
public sealed record ResolvedProxy(
    Proxy? PlaywrightProxy,
    IReadOnlyList<string> ChromeArgs,
    string? NormalizedServer = null,
    string? Bypass = null);

/// <summary>
/// Proxy URL normalization and Playwright vs Chromium CLI routing matching
/// <c>cloakbrowser_open/profiles.py</c> and <c>cloakbrowser_open/wrapper.py</c>.
/// </summary>
public static class ProxyResolver
{
    private static readonly char[] SuffixSeparators = ['/', '?', '#'];

    private sealed record ParsedProxy(
        string Scheme,
        string? Username,
        string? Password,
        string Host,
        string? Port,
        string Suffix);

    private static string SafeUnescape(string value)
    {
        try
        {
            return Uri.UnescapeDataString(value);
        }
        catch (UriFormatException)
        {
            return value;
        }
    }

    private static string EncodeComponentStrict(string value)
    {
        string escaped = Uri.EscapeDataString(value);
        var sb = new StringBuilder(escaped.Length);
        foreach (char ch in escaped)
        {
            switch (ch)
            {
                case '!': sb.Append("%21"); break;
                case '\'': sb.Append("%27"); break;
                case '(': sb.Append("%28"); break;
                case ')': sb.Append("%29"); break;
                case '*': sb.Append("%2A"); break;
                default: sb.Append(ch); break;
            }
        }
        return sb.ToString();
    }

    private static bool LooksLikeHostTail(string candidate)
    {
        if (string.IsNullOrEmpty(candidate) || candidate[0] == '/')
        {
            return false;
        }
        int suffixIdx = candidate.IndexOfAny(SuffixSeparators);
        string hostPort = suffixIdx >= 0 ? candidate[..suffixIdx] : candidate;
        if (string.IsNullOrEmpty(hostPort))
        {
            return false;
        }
        if (hostPort[0] == '[')
        {
            int closeIdx = hostPort.IndexOf(']');
            if (closeIdx <= 1)
            {
                return false;
            }
            string rem = hostPort[(closeIdx + 1)..];
            return rem.Length == 0 || (rem[0] == ':' && rem.Length > 1 && rem[1..].All(char.IsAsciiDigit));
        }
        int colon = hostPort.LastIndexOf(':');
        if (colon >= 0)
        {
            string portPart = hostPort[(colon + 1)..];
            string hostPart = hostPort[..colon];
            return hostPart.Length > 0 && portPart.Length > 0 && portPart.All(char.IsAsciiDigit)
                   && !hostPart.Any(c => char.IsWhiteSpace(c) || c == '@');
        }
        return !hostPort.Any(c => char.IsWhiteSpace(c) || c == '@');
    }

    private static ParsedProxy? ParseRaw(string raw)
    {
        string trimmed = raw.Trim();
        if (string.IsNullOrEmpty(trimmed))
        {
            return null;
        }

        int schemeIdx = trimmed.IndexOf("://", StringComparison.Ordinal);
        string scheme = schemeIdx >= 0 ? trimmed[..schemeIdx].ToLowerInvariant() : "http";
        string rest = schemeIdx >= 0 ? trimmed[(schemeIdx + 3)..] : trimmed;

        string? userInfo = null;
        string hostAndRest = rest;
        int atIdx = rest.LastIndexOf('@');
        if (atIdx >= 0)
        {
            string afterAt = rest[(atIdx + 1)..];
            if (LooksLikeHostTail(afterAt))
            {
                userInfo = rest[..atIdx];
                hostAndRest = afterAt;
            }
        }

        int suffixIdx = hostAndRest.IndexOfAny(SuffixSeparators);
        string hostPort = suffixIdx >= 0 ? hostAndRest[..suffixIdx] : hostAndRest;
        string suffix = suffixIdx >= 0 ? hostAndRest[suffixIdx..] : string.Empty;

        string host;
        string? port = null;
        if (hostPort.StartsWith('['))
        {
            int closeBracket = hostPort.IndexOf(']');
            if (closeBracket < 0)
            {
                return null;
            }
            host = hostPort[..(closeBracket + 1)];
            string remainder = hostPort[(closeBracket + 1)..];
            if (remainder.StartsWith(':'))
            {
                string candidatePort = remainder[1..];
                if (string.IsNullOrEmpty(candidatePort) || !candidatePort.All(char.IsAsciiDigit))
                {
                    return null;
                }
                port = candidatePort;
            }
            else if (remainder.Length > 0)
            {
                return null;
            }
        }
        else
        {
            int colonIdx = hostPort.LastIndexOf(':');
            if (colonIdx >= 0)
            {
                string candidatePort = hostPort[(colonIdx + 1)..];
                if (string.IsNullOrEmpty(candidatePort) || !candidatePort.All(char.IsAsciiDigit))
                {
                    return null;
                }
                host = hostPort[..colonIdx];
                port = candidatePort;
            }
            else
            {
                host = hostPort;
            }
        }

        if (port is not null)
        {
            if (!int.TryParse(port, NumberStyles.None, CultureInfo.InvariantCulture, out int portNum) ||
                portNum < 0 || portNum > 65535)
            {
                return null;
            }
        }

        string? username = null;
        string? password = null;
        if (userInfo is not null)
        {
            int sep = userInfo.IndexOf(':');
            if (sep >= 0)
            {
                username = userInfo[..sep];
                password = userInfo[(sep + 1)..];
            }
            else
            {
                username = userInfo;
            }
        }

        return new ParsedProxy(scheme, username, password, host, port, suffix);
    }

    private static string FormatParts(ParsedProxy parts)
    {
        string host = parts.Host;
        if (host.Contains(':') && !host.StartsWith('['))
        {
            host = $"[{host}]";
        }
        string auth = string.Empty;
        if (parts.Username is not null || parts.Password is not null)
        {
            string user = EncodeComponentStrict(SafeUnescape(parts.Username ?? string.Empty));
            auth = parts.Password is not null
                ? $"{user}:{EncodeComponentStrict(SafeUnescape(parts.Password))}@"
                : $"{user}@";
        }
        string portPart = parts.Port is not null ? $":{parts.Port}" : string.Empty;
        return $"{parts.Scheme}://{auth}{host}{portPart}{parts.Suffix}";
    }

    private static bool IsSocksScheme(string scheme) =>
        scheme is "socks5" or "socks5h" or "socks4";

    /// <summary>
    /// Normalize an HTTP/HTTPS/SOCKS5 proxy URL, preserving and re-encoding inline
    /// credentials and IPv6 brackets. Schemeless inputs default to <c>http://</c>.
    /// </summary>
    public static string NormalizeProxyUrl(string proxy)
    {
        string trimmed = proxy.Trim();
        string withScheme = trimmed.Contains("://", StringComparison.Ordinal)
            ? trimmed
            : $"http://{trimmed}";
        ParsedProxy? parsed = ParseRaw(withScheme);
        return parsed is null ? withScheme : FormatParts(parsed);
    }

    /// <summary>
    /// Resolve a proxy string or <see cref="ProxySettings"/> into either a Playwright
    /// <see cref="Proxy"/> object (for unauthenticated HTTP/HTTPS) or Chromium
    /// <c>--proxy-server</c> / <c>--proxy-bypass-list</c> arguments (for SOCKS5 or authenticated proxies).
    /// </summary>
    public static ResolvedProxy Resolve(object? proxy, string? proxyBypass = null)
    {
        if (proxy is null)
        {
            return new ResolvedProxy(null, Array.Empty<string>());
        }

        if (proxy is string rawStr)
        {
            string trimmed = rawStr.Trim();
            if (string.IsNullOrEmpty(trimmed))
            {
                return new ResolvedProxy(null, Array.Empty<string>());
            }

            string normalized = NormalizeProxyUrl(trimmed);
            ParsedProxy? parsed = ParseRaw(normalized);
            string scheme = parsed?.Scheme ?? "http";
            bool hasCreds = parsed?.Username is not null || parsed?.Password is not null;
            string? bypass = string.IsNullOrWhiteSpace(proxyBypass) ? null : proxyBypass.Trim();

            if (IsSocksScheme(scheme) || hasCreds)
            {
                var args = new List<string> { $"--proxy-server={normalized}" };
                if (bypass is not null)
                {
                    args.Add($"--proxy-bypass-list={bypass}");
                }
                return new ResolvedProxy(null, args, normalized, bypass);
            }

            return new ResolvedProxy(
                new Proxy { Server = normalized, Bypass = bypass },
                Array.Empty<string>(),
                normalized,
                bypass);
        }

        if (proxy is ProxySettings settings)
        {
            string serverRaw = settings.Server.Trim();
            if (string.IsNullOrEmpty(serverRaw))
            {
                return new ResolvedProxy(null, Array.Empty<string>());
            }

            string? bypassRaw = settings.Bypass ?? proxyBypass;
            string? bypass = string.IsNullOrWhiteSpace(bypassRaw) ? null : bypassRaw.Trim();
            ParsedProxy? parsed = ParseRaw(serverRaw);
            string scheme = parsed?.Scheme ?? "http";

            string? explicitUser = string.IsNullOrEmpty(settings.Username) ? null : settings.Username;
            string? explicitPass = string.IsNullOrEmpty(settings.Password) ? null : settings.Password;
            bool hasCreds = explicitUser is not null || explicitPass is not null
                            || parsed?.Username is not null || parsed?.Password is not null;

            string normalized = parsed is not null && (explicitUser is not null || explicitPass is not null)
                ? FormatParts(parsed with
                {
                    Username = explicitUser ?? parsed.Username ?? string.Empty,
                    Password = explicitPass ?? parsed.Password,
                })
                : NormalizeProxyUrl(serverRaw);

            if (IsSocksScheme(scheme) || hasCreds)
            {
                var args = new List<string> { $"--proxy-server={normalized}" };
                if (bypass is not null)
                {
                    args.Add($"--proxy-bypass-list={bypass}");
                }
                return new ResolvedProxy(null, args, normalized, bypass);
            }

            return new ResolvedProxy(
                new Proxy { Server = normalized, Bypass = bypass },
                Array.Empty<string>(),
                normalized,
                bypass);
        }

        throw new ArgumentException(
            $"Unsupported proxy type '{proxy.GetType().Name}'. Expected string or ProxySettings.",
            nameof(proxy));
    }
}
