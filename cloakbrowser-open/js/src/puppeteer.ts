/**
 * Puppeteer wrapper for cloakbrowser-open.
 *
 * Zero vendor binary downloads, zero license keys, and zero update/telemetry
 * requests. Routes proxy flags directly through Chromium CLI arguments.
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
  humanizePuppeteerBrowser,
  humanizePuppeteerPage,
} from "./human/puppeteer.ts";
import { buildChromeArgs, generateSeed, resolveSeed } from "./profiles.ts";
import { extractProxyIp, resolvePuppeteerProxyArgs } from "./proxy.ts";
import type {
  HumanRuntimeOptions,
  PlatformName,
  PuppeteerLaunchOptions,
  PuppeteerLike,
  PuppeteerPreparedOptions,
} from "./types.ts";
import { seedWidevineHint } from "./widevine.ts";

export { humanizePuppeteerBrowser, humanizePuppeteerPage };

function buildHumanRuntimeOptions(
  options: PuppeteerLaunchOptions,
): HumanRuntimeOptions {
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

/**
 * Build Puppeteer `launch(opts)` compatible options with hardened flags,
 * persistent `.cloakbrowser-seed`, Widevine CDM hint seeding, and fontconfig
 * isolation.
 */
export function buildPuppeteerOptions(
  options: PuppeteerLaunchOptions = {},
): PuppeteerPreparedOptions {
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

  const proxyArgs = resolvePuppeteerProxyArgs(options.proxy, options.proxyBypass);
  const extraArgs = [...(options.args ?? []), ...proxyArgs];
  const suppressMaximize =
    options.suppressMaximize ??
    (options.defaultViewport !== undefined && options.defaultViewport !== null);

  let timezone = options.timezone;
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

  const chromeArgs = buildChromeArgs({
    seed: resolvedSeed,
    platform,
    profileDir,
    // Puppeteer passes `userDataDir` as a top-level launch option to avoid duplicates.
    includeUserDataDir: false,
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
    suppressMaximize,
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

  const prepared: PuppeteerPreparedOptions = {
    ...(options.launchOptions ?? {}),
    executablePath: binaryPath,
    headless,
    args: chromeArgs,
    ignoreDefaultArgs: [...IGNORE_DEFAULT_ARGS],
    defaultViewport:
      options.defaultViewport !== undefined ? options.defaultViewport : null,
  };

  if (profileDir) {
    prepared.userDataDir = profileDir;
  }
  if (Object.keys(mergedEnv).length > 0) {
    prepared.env = mergedEnv;
  }
  return prepared;
}

async function loadPuppeteer(explicit?: PuppeteerLike): Promise<PuppeteerLike> {
  if (explicit) {
    return explicit;
  }
  try {
    const modName = "puppeteer-core";
    const mod = (await import(modName)) as unknown as {
      default?: PuppeteerLike;
      launch?: PuppeteerLike["launch"];
    };
    return (mod.default ?? mod) as PuppeteerLike;
  } catch {
    try {
      const modName = "puppeteer";
      const mod = (await import(modName)) as unknown as {
        default?: PuppeteerLike;
        launch?: PuppeteerLike["launch"];
      };
      return (mod.default ?? mod) as PuppeteerLike;
    } catch (err) {
      throw new Error(
        "Puppeteer is not installed. Install `puppeteer-core` (or `puppeteer`) " +
          "or pass an explicit `puppeteer` instance in options.",
        { cause: err },
      );
    }
  }
}

/** Launch Chromium via Puppeteer with hardened cloakbrowser-open flags. */
export async function launch<TBrowser = unknown>(
  options: PuppeteerLaunchOptions = {},
): Promise<TBrowser> {
  const puppeteer = await loadPuppeteer(options.puppeteer);
  const opts = buildPuppeteerOptions(options);
  const browser = (await puppeteer.launch(opts)) as object;
  if (options.humanize) {
    await humanizePuppeteerBrowser(browser, buildHumanRuntimeOptions(options));
  }
  return browser as TBrowser;
}

/** Launch a persistent Puppeteer Chromium instance bound to `userDataDir`. */
export async function launchPersistentContext<TBrowser = unknown>(
  options: PuppeteerLaunchOptions & { userDataDir: string },
): Promise<TBrowser> {
  if (!options.userDataDir || !options.userDataDir.trim()) {
    throw new Error("`userDataDir` is required for launchPersistentContext()");
  }
  return await launch<TBrowser>(options);
}
