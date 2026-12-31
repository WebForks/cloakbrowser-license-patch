/**
 * Proxy URL normalization and Playwright vs Chrome CLI routing.
 *
 * Matches `cloakbrowser_open/profiles.py` and `cloakbrowser_open/wrapper.py`:
 * - Schemeless proxy strings default to `http://`.
 * - Inline credentials are decoded and percent-encoded cleanly (preserving IPv6
 *   brackets and passwords containing `@`, `:`, `#`, `/`, `%`, etc.).
 * - SOCKS5/SOCKS5H proxies and proxies with credentials route directly through
 *   Chrome `--proxy-server` (avoiding Playwright's CDP auth interceptor).
 * - Plain HTTP(S) proxies without credentials use Playwright's `proxy` option.
 */

import net from "node:net";

import type { ProxySettings, ResolvedProxy } from "./types.ts";

interface ParsedProxyParts {
  scheme: string;
  username?: string;
  password?: string;
  host: string;
  port?: string;
  suffix: string;
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function encodeComponentStrict(value: string): string {
  return encodeURIComponent(value).replace(
    /[!'()*]/g,
    (ch) => `%${ch.charCodeAt(0).toString(16).toUpperCase()}`,
  );
}

function parseProxyRaw(raw: string): ParsedProxyParts | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return null;
  }
  const schemeIdx = trimmed.indexOf("://");
  const scheme = schemeIdx >= 0 ? trimmed.slice(0, schemeIdx).toLowerCase() : "http";
  const rest = schemeIdx >= 0 ? trimmed.slice(schemeIdx + 3) : trimmed;

  // Split authority from path/query/fragment only AFTER the last `@` if credentials
  // exist, because passwords can contain `#`, `?`, or `/`.
  // Wait: a path could also contain `@` (e.g. `host:8080/a@b`), so locate the
  // earliest `/` or `?` or `#` ONLY if there is no `@` after it that looks like
  // a hostport. In proxy URLs, paths are almost always empty; check for authority
  // cleanly by scanning for `@` before any slash that follows a valid host.
  const atIdx = rest.lastIndexOf("@");
  let userInfo: string | undefined;
  let hostAndRest = rest;
  if (atIdx >= 0) {
    // Verify the part after `@` starts with a host (not a path segment after `/`).
    const beforeAt = rest.slice(0, atIdx);
    const afterAt = rest.slice(atIdx + 1);
    const looksLikeHost =
      afterAt.length > 0 &&
      !afterAt.startsWith("/") &&
      (/^\[[0-9a-fA-F:]+\](?::\d+)?(?:[/?#].*)?$/.test(afterAt) ||
        /^[^/?#:@\s]+(?::\d+)?(?:[/?#].*)?$/.test(afterAt));
    if (looksLikeHost) {
      userInfo = beforeAt;
      hostAndRest = afterAt;
    }
  }

  let suffixIdx = hostAndRest.length;
  for (const sep of ["/", "?", "#"]) {
    const idx = hostAndRest.indexOf(sep);
    if (idx >= 0 && idx < suffixIdx) {
      suffixIdx = idx;
    }
  }
  const hostPort = hostAndRest.slice(0, suffixIdx);
  const suffix = hostAndRest.slice(suffixIdx);

  let host = hostPort;
  let port: string | undefined;
  if (hostPort.startsWith("[")) {
    const closeBracket = hostPort.indexOf("]");
    if (closeBracket < 0) {
      return null;
    }
    host = hostPort.slice(0, closeBracket + 1);
    const remainder = hostPort.slice(closeBracket + 1);
    if (remainder.startsWith(":")) {
      const candidatePort = remainder.slice(1);
      if (!/^\d+$/.test(candidatePort)) {
        return null;
      }
      port = candidatePort;
    } else if (remainder.length > 0) {
      return null;
    }
  } else {
    const colonIdx = hostPort.lastIndexOf(":");
    if (colonIdx >= 0) {
      const candidatePort = hostPort.slice(colonIdx + 1);
      if (/^\d+$/.test(candidatePort)) {
        host = hostPort.slice(0, colonIdx);
        port = candidatePort;
      } else {
        // Invalid port — caller will fall back to raw normalized string.
        return null;
      }
    }
  }

  if (port !== undefined) {
    const portNum = Number.parseInt(port, 10);
    if (portNum < 0 || portNum > 65535) {
      return null;
    }
  }

  let username: string | undefined;
  let password: string | undefined;
  if (userInfo !== undefined) {
    const sepIdx = userInfo.indexOf(":");
    if (sepIdx >= 0) {
      username = userInfo.slice(0, sepIdx);
      password = userInfo.slice(sepIdx + 1);
    } else {
      username = userInfo;
    }
  }

  return { scheme, username, password, host, port, suffix };
}

function formatProxyParts(parts: ParsedProxyParts): string {
  let host = parts.host;
  if (host.includes(":") && !host.startsWith("[")) {
    host = `[${host}]`;
  }
  let auth = "";
  if (parts.username !== undefined || parts.password !== undefined) {
    const user = encodeComponentStrict(safeDecode(parts.username ?? ""));
    if (parts.password !== undefined) {
      const pass = encodeComponentStrict(safeDecode(parts.password));
      auth = `${user}:${pass}@`;
    } else {
      auth = `${user}@`;
    }
  }
  const portPart = parts.port !== undefined ? `:${parts.port}` : "";
  return `${parts.scheme}://${auth}${host}${portPart}${parts.suffix}`;
}

/**
 * Return the proxy hostname if it is a literal IPv4/IPv6 address, else null.
 * Used for zero-network GeoIP timezone/locale inference.
 */
export function extractProxyIp(
  proxy?: string | ProxySettings | null,
): string | null {
  if (!proxy) {
    return null;
  }
  const server = typeof proxy === "string" ? proxy : proxy.server;
  if (!server || !server.trim()) {
    return null;
  }
  try {
    const parsed = new URL(
      server.includes("://") ? server : `http://${server}`,
    );
    const host = parsed.hostname.replace(/^\[|\]$/g, "");
    if (!host) {
      return null;
    }
    return net.isIP(host) !== 0 ? host : null;
  } catch {
    return null;
  }
}

/**
 * Normalize an HTTP/HTTPS/SOCKS5 proxy URL, preserving and re-encoding inline
 * credentials and IPv6 brackets. Schemeless inputs default to `http://`.
 */
export function normalizeProxyUrl(proxy: string): string {
  const trimmed = proxy.trim();
  const withScheme = trimmed.includes("://") ? trimmed : `http://${trimmed}`;
  const parsed = parseProxyRaw(withScheme);
  if (!parsed) {
    return withScheme;
  }
  if (parsed.username === undefined && parsed.password === undefined) {
    return formatProxyParts(parsed);
  }
  return formatProxyParts(parsed);
}

function isSocksScheme(scheme: string): boolean {
  return scheme === "socks5" || scheme === "socks5h" || scheme === "socks4";
}

/**
 * Route proxy settings between Playwright's `proxy` dict and Chrome's
 * `--proxy-server` / `--proxy-bypass-list` CLI flags.
 */
export function resolveProxy(
  proxy?: string | ProxySettings | null,
  proxyBypass?: string,
): ResolvedProxy {
  if (!proxy) {
    return { chromeArgs: [] };
  }

  if (typeof proxy === "string") {
    const trimmed = proxy.trim();
    if (!trimmed) {
      return { chromeArgs: [] };
    }
    const normalized = normalizeProxyUrl(trimmed);
    const parsed = parseProxyRaw(normalized);
    const scheme = parsed?.scheme ?? "http";
    const hasCreds =
      parsed?.username !== undefined || parsed?.password !== undefined;
    const bypass = proxyBypass?.trim() || undefined;

    if (isSocksScheme(scheme) || hasCreds) {
      const chromeArgs = [`--proxy-server=${normalized}`];
      if (bypass) {
        chromeArgs.push(`--proxy-bypass-list=${bypass}`);
      }
      return { chromeArgs, normalizedServer: normalized, bypass };
    }

    const playwrightProxy: ProxySettings = { server: normalized };
    if (bypass) {
      playwrightProxy.bypass = bypass;
    }
    return { playwrightProxy, chromeArgs: [], normalizedServer: normalized, bypass };
  }

  const serverRaw = proxy.server.trim();
  if (!serverRaw) {
    return { chromeArgs: [] };
  }
  const bypass = (proxy.bypass ?? proxyBypass)?.trim() || undefined;
  const parsed = parseProxyRaw(serverRaw);
  const scheme = parsed?.scheme ?? "http";
  const explicitUser = proxy.username !== undefined && proxy.username !== "" ? proxy.username : undefined;
  const explicitPass = proxy.password !== undefined && proxy.password !== "" ? proxy.password : undefined;
  const hasCreds =
    explicitUser !== undefined ||
    explicitPass !== undefined ||
    parsed?.username !== undefined ||
    parsed?.password !== undefined;

  let normalized: string;
  if (parsed && (explicitUser !== undefined || explicitPass !== undefined)) {
    normalized = formatProxyParts({
      ...parsed,
      username: explicitUser ?? parsed.username ?? "",
      password: explicitPass ?? parsed.password,
    });
  } else {
    normalized = normalizeProxyUrl(serverRaw);
  }

  if (isSocksScheme(scheme) || hasCreds) {
    const chromeArgs = [`--proxy-server=${normalized}`];
    if (bypass) {
      chromeArgs.push(`--proxy-bypass-list=${bypass}`);
    }
    return { chromeArgs, normalizedServer: normalized, bypass };
  }

  const playwrightProxy: ProxySettings = { server: normalized };
  if (bypass) {
    playwrightProxy.bypass = bypass;
  }
  return { playwrightProxy, chromeArgs: [], normalizedServer: normalized, bypass };
}

/**
 * Route proxy settings for Puppeteer (always via Chrome `--proxy-server` flags).
 */
export function resolvePuppeteerProxyArgs(
  proxy?: string | ProxySettings | null,
  proxyBypass?: string,
): string[] {
  const resolved = resolveProxy(proxy, proxyBypass);
  if (resolved.chromeArgs.length > 0) {
    return resolved.chromeArgs;
  }
  if (!resolved.normalizedServer) {
    return [];
  }
  const args = [`--proxy-server=${resolved.normalizedServer}`];
  if (resolved.bypass) {
    args.push(`--proxy-bypass-list=${resolved.bypass}`);
  }
  return args;
}
