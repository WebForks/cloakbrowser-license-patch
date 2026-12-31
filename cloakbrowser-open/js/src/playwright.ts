/**
 * Playwright wrapper for cloakbrowser-open.
 *
 * Zero vendor binary downloads, zero license keys, and zero update/telemetry
 * requests. Matches `cloakbrowser_open/wrapper.py` defaults and flags.
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import {
  DEFAULT_WINDOWS_FONTS_DIR,
  IGNORE_DEFAULT_ARGS,
  resolveBinaryPath,
} from "./config.ts";
import { setupFontconfigEnv } from "./fonts.ts";
import { resolveGeoipFromDb } from "./geoip.ts";
import {
  humanizeBrowser,
  humanizeContext,
  humanizePage,
} from "./human/playwright.ts";
import { buildChromeArgs, generateSeed, resolveSeed } from "./profiles.ts";
import { extractProxyIp, resolveProxy } from "./proxy.ts";
import type {
  HumanRuntimeOptions,
  LaunchContextOptions,
  LaunchOptions,
  LaunchPersistentContextOptions,
  PlatformName,
  PlaywrightLaunchOptions,
  PlaywrightLike,
} from "./types.ts";
import { seedWidevineHint } from "./widevine.ts";

export { humanizeBrowser, humanizeContext, humanizePage };

function buildHumanRuntimeOptions(options: LaunchOptions): HumanRuntimeOptions {
  return {
    preset: options.humanPreset,
    config: options.humanConfig,
    ...(options.humanRuntime ?? {}),
  };
}

function defaultWindowsFontsDir(explicit?: string): string | undefined {
  if (explicit !== undefined) {
    return explicit;
  }
  try {
    if (fs.statSync(DEFAULT_WINDOWS_FONTS_DIR).isDirectory()) {
      return DEFAULT_WINDOWS_FONTS_DIR;
    }
  } catch {
    // default directory not mounted
  }
  return undefined;
}

export interface EffectiveGeoOptions {
  timezone?: string;
  locale?: string;
}

/**
 * Resolve effective timezone/locale options, including the `timezoneId` alias
 * and offline `geoipDb` / `geoipIp` / literal-IP proxy lookup.
 */
export function resolveEffectiveGeoOptions(
  options: LaunchOptions,
): EffectiveGeoOptions {
  let timezone =
    options.timezone ?? (options as LaunchContextOptions).timezoneId;
  let locale = options.locale;

  if (options.geoipDb !== undefined || options.geoipIp !== undefined) {
    if (options.geoipDb === undefined) {
      throw new Error("geoipDb must be provided when geoipIp is set");
    }
    const ipForGeoip = options.geoipIp ?? extractProxyIp(options.proxy);
    if (!ipForGeoip) {
      throw new Error(
        "geoipIp is required when geoipDb is set and proxy host is not an IP address",
      );
    }
    if (timezone === undefined || locale === undefined) {
      const geo = resolveGeoipFromDb(ipForGeoip, options.geoipDb);
      if (timezone === undefined && geo.timezone) {
        timezone = geo.timezone;
      }
      if (locale === undefined && geo.locale) {
        locale = geo.locale;
      }
    }
  }
  return { timezone, locale };
}

/**
 * Build Playwright `chromium.launch(opts)` compatible options with hardened
 * flags, persistent `.cloakbrowser-seed`, Linux Widevine CDM hint seeding,
 * and fontconfig isolation.
 */
export function buildLaunchOptions(
  options: LaunchOptions = {},
  resolvedGeo?: EffectiveGeoOptions,
): PlaywrightLaunchOptions {
  const binaryPath = resolveBinaryPath(options.binaryPath, {
    skipExistsCheck: options.skipBinaryCheck,
  });
  const platform: PlatformName = options.platform ?? "windows";
  const headless = options.headless ?? true;
  const profileDir = options.userDataDir ? path.resolve(options.userDataDir) : undefined;

  let resolvedSeed: string;
  if (profileDir) {
    fs.mkdirSync(profileDir, { recursive: true });
    resolvedSeed = resolveSeed(profileDir, options.seed);
    seedWidevineHint(profileDir, binaryPath, { cacheDir: options.cacheDir });
  } else if (options.seed !== undefined && String(options.seed).trim()) {
    resolvedSeed = String(options.seed).trim();
  } else {
    resolvedSeed = String(generateSeed());
  }

  const proxyResolution = resolveProxy(options.proxy, options.proxyBypass);
  const extraArgs = [...(options.args ?? []), ...proxyResolution.chromeArgs];
  const { timezone, locale } = resolvedGeo ?? resolveEffectiveGeoOptions(options);

  const chromeArgs = buildChromeArgs({
    seed: resolvedSeed,
    platform,
    profileDir,
    includeUserDataDir: Boolean(profileDir && !options.persistent),
    headless,
    noSandbox: options.noSandbox ?? true,
    stealthArgs: options.stealthArgs ?? true,
    remoteDebuggingPort: options.remoteDebuggingPort,
    screenWidth: options.screenWidth,
    screenHeight: options.screenHeight,
    timezone,
    locale,
    extensions: options.extensionPaths,
    webrtcIp: options.webrtcIp,
    searchEngine: options.searchEngine,
    allow3pCookies: options.allow3pCookies,
    portableCookies: options.portableCookies,
    suppressMaximize: options.suppressMaximize,
    extraArgs,
  });

  const fontEnv = setupFontconfigEnv({
    platform,
    windowsFontsDir: defaultWindowsFontsDir(options.windowsFontsDir),
    cacheDir: options.cacheDir
      ? path.join(options.cacheDir, "fontcache")
      : path.join(os.tmpdir(), "cloakbrowser-fontcache"),
    runFcCache: options.runFcCache ?? true,
  });

  const mergedEnv: Record<string, string> = {
    ...(options.env ?? {}),
    ...fontEnv,
  };

  const result: PlaywrightLaunchOptions = {
    ...(options.launchOptions ?? {}),
    executablePath: binaryPath,
    headless,
    args: chromeArgs,
    ignoreDefaultArgs: [...IGNORE_DEFAULT_ARGS],
  };

  if (proxyResolution.playwrightProxy) {
    result.proxy = proxyResolution.playwrightProxy;
  }
  if (Object.keys(mergedEnv).length > 0) {
    result.env = mergedEnv;
  }
  return result;
}

/**
 * Build Playwright `browser.newContext()` options.
 *
 * Strips `locale` and `timezoneId` from `contextOptions` when routed through
 * binary flags so Playwright does not inject detectable CDP emulation.
 */
export function buildContextOptions(
  options: LaunchContextOptions = {},
  resolvedGeo?: { timezone?: string; locale?: string },
): Record<string, unknown> {
  const ctx: Record<string, unknown> = { ...(options.contextOptions ?? {}) };

  let effectiveTimezone: string | undefined;
  let effectiveLocale: string | undefined;
  if (resolvedGeo) {
    effectiveTimezone = resolvedGeo.timezone;
    effectiveLocale = resolvedGeo.locale;
  } else if (options.geoipDb !== undefined || options.geoipIp !== undefined) {
    const geo = resolveEffectiveGeoOptions(options);
    effectiveTimezone = geo.timezone;
    effectiveLocale = geo.locale;
  } else {
    effectiveTimezone = options.timezone ?? options.timezoneId;
    effectiveLocale = options.locale;
  }

  if (effectiveTimezone) {
    delete ctx.timezoneId;
  }
  if (effectiveLocale) {
    delete ctx.locale;
  }
  if (options.userAgent !== undefined) {
    ctx.userAgent = options.userAgent;
  }
  if (options.viewport !== undefined) {
    ctx.viewport = options.viewport;
  } else if (!("viewport" in ctx)) {
    // Null disables Playwright's 1280x720 emulation so real/spoofed screen metrics match.
    ctx.viewport = null;
  }
  if (options.colorScheme !== undefined) {
    ctx.colorScheme = options.colorScheme;
  }
  return ctx;
}

async function loadPlaywright(explicit?: PlaywrightLike): Promise<PlaywrightLike> {
  if (explicit) {
    return explicit;
  }
  try {
    const modName = "playwright-core";
    return (await import(modName)) as unknown as PlaywrightLike;
  } catch {
    try {
      const modName = "playwright";
      return (await import(modName)) as unknown as PlaywrightLike;
    } catch (err) {
      throw new Error(
        "Playwright is not installed. Install `playwright-core` (or `playwright`) " +
          "or pass an explicit `playwright` instance in options.",
        { cause: err },
      );
    }
  }
}

/** Launch a Chromium Browser via Playwright with hardened cloakbrowser-open flags. */
export async function launch<TBrowser = unknown>(
  options: LaunchOptions = {},
  resolvedGeo?: EffectiveGeoOptions,
): Promise<TBrowser> {
  const pw = await loadPlaywright(options.playwright);
  const launchOpts = buildLaunchOptions(options, resolvedGeo);
  const browser = (await pw.chromium.launch(launchOpts)) as object;
  if (options.humanize) {
    humanizeBrowser(browser, buildHumanRuntimeOptions(options));
  }
  return browser as TBrowser;
}

/** Launch a Chromium Browser and create a hardened Playwright BrowserContext. */
export async function launchContext<TContext = unknown>(
  options: LaunchContextOptions = {},
): Promise<TContext> {
  const suppressMaximize =
    options.suppressMaximize ??
    (options.viewport !== undefined && options.viewport !== null);
  const resolvedGeo = resolveEffectiveGeoOptions(options);
  const browser = (await launch<{
    newContext(ctxOpts: Record<string, unknown>): Promise<object>;
    close?(): Promise<void>;
  }>(
    {
      ...options,
      suppressMaximize,
    },
    resolvedGeo,
  )) as {
    newContext(ctxOpts: Record<string, unknown>): Promise<object>;
    close?(): Promise<void>;
  };

  const contextOpts = buildContextOptions(options, resolvedGeo);
  let context: object;
  try {
    context = await browser.newContext(contextOpts);
  } catch (err) {
    if (typeof browser.close === "function") {
      try {
        await browser.close();
      } catch {
        // Ignore secondary close errors so the original failure is rethrown.
      }
    }
    throw err;
  }

  const contextRecord = context as { close?: () => Promise<void> };
  if (
    typeof contextRecord.close === "function" &&
    typeof browser.close === "function"
  ) {
    const origClose = contextRecord.close.bind(contextRecord);
    const browserClose = browser.close.bind(browser);
    contextRecord.close = async () => {
      try {
        await origClose();
      } finally {
        await browserClose();
      }
    };
  }

  if (options.humanize) {
    humanizeContext(context, buildHumanRuntimeOptions(options));
  }
  return context as TContext;
}

/** Launch a persistent Playwright BrowserContext with persisted `.cloakbrowser-seed`. */
export async function launchPersistentContext<TContext = unknown>(
  options: LaunchPersistentContextOptions,
): Promise<TContext> {
  if (!options.userDataDir || !options.userDataDir.trim()) {
    throw new Error("`userDataDir` is required for launchPersistentContext()");
  }
  const pw = await loadPlaywright(options.playwright);
  const suppressMaximize =
    options.suppressMaximize ??
    (options.viewport !== undefined && options.viewport !== null);

  const resolvedGeo = resolveEffectiveGeoOptions(options);
  const launchOpts = buildLaunchOptions(
    {
      ...options,
      persistent: true,
      suppressMaximize,
    },
    resolvedGeo,
  );
  const contextOpts = buildContextOptions(options, resolvedGeo);
  const merged = { ...contextOpts, ...launchOpts };

  const context = (await pw.chromium.launchPersistentContext(
    path.resolve(options.userDataDir),
    merged,
  )) as object;

  if (options.humanize) {
    humanizeContext(context, buildHumanRuntimeOptions(options));
  }
  return context as TContext;
}
