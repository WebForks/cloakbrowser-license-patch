/**
 * Profile seed persistence (`.cloakbrowser-seed`) and hardened Chromium
 * argument construction matching `cloakbrowser_open/profiles.py`.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import {
  DEFAULT_BLINK_SETTINGS,
  HARDENED_CHROME_ARGS,
  SEED_FILE,
  SEED_MAX,
  SEED_MIN,
} from "./config.ts";
import { normalizeProxyUrl } from "./proxy.ts";
import type { PlatformName } from "./types.ts";

const SUPPORTED_PLATFORMS: ReadonlySet<string> = new Set([
  "windows",
  "macos",
  "linux",
]);

export function isValidSeedText(text: string): boolean {
  if (!/^[0-9]{5}$/.test(text)) {
    return false;
  }
  const value = Number.parseInt(text, 10);
  return value >= SEED_MIN && value <= SEED_MAX;
}

/** Read a persisted 5-digit seed from `<profileDir>/.cloakbrowser-seed`. */
export function readSeed(profileDir: string): number | null {
  const target = path.join(profileDir, SEED_FILE);
  try {
    const raw = fs.readFileSync(target, "ascii").trim();
    if (isValidSeedText(raw)) {
      return Number.parseInt(raw, 10);
    }
    return null;
  } catch {
    return null;
  }
}

/** Generate a cryptographically uniform 5-digit seed in 10000..99999. */
export function generateSeed(): number {
  return crypto.randomInt(SEED_MIN, SEED_MAX + 1);
}

/** Atomically write a 5-digit seed to `<profileDir>/.cloakbrowser-seed`. */
export function writeSeed(profileDir: string, seed: number): string {
  if (!Number.isInteger(seed) || seed < SEED_MIN || seed > SEED_MAX) {
    throw new RangeError(`seed must be an integer in ${SEED_MIN}..${SEED_MAX}`);
  }
  fs.mkdirSync(profileDir, { recursive: true });
  const target = path.join(profileDir, SEED_FILE);
  const tmp = path.join(
    profileDir,
    `${SEED_FILE}.${crypto.randomBytes(16).toString("hex")}.tmp`,
  );
  const payload = `${seed}\n`;
  let fd: number | null = null;
  try {
    fd = fs.openSync(tmp, "w");
    fs.writeSync(fd, payload, 0, "ascii");
    fs.fsyncSync(fd);
    fs.closeSync(fd);
    fd = null;
    fs.renameSync(tmp, target);
  } finally {
    if (fd !== null) {
      try {
        fs.closeSync(fd);
      } catch {
        // ignore close cleanup errors
      }
    }
    try {
      fs.unlinkSync(tmp);
    } catch {
      // already renamed or absent
    }
  }
  return target;
}

/**
 * Resolve the fingerprint seed for a profile directory.
 *
 * An explicit seed is returned as-is without reading, creating, or altering
 * `.cloakbrowser-seed`. Otherwise the stored seed is reused, or a fresh
 * 5-digit seed is generated and persisted atomically.
 */
export function resolveSeed(
  profileDir: string,
  explicit?: string | number | null,
): string {
  if (explicit !== undefined && explicit !== null) {
    const trimmed = String(explicit).trim();
    if (trimmed.length > 0) {
      return trimmed;
    }
  }
  const stored = readSeed(profileDir);
  if (stored !== null) {
    return String(stored);
  }
  const generated = generateSeed();
  writeSeed(profileDir, generated);
  return String(generated);
}

/** Return the core stealth + fingerprint flags matching Python's `stealth_flags()`. */
export function stealthFlags(seed: string, platform: PlatformName): string[] {
  if (!SUPPORTED_PLATFORMS.has(platform)) {
    throw new Error(`unsupported platform: ${JSON.stringify(platform)}`);
  }
  return [
    `--fingerprint=${seed}`,
    `--fingerprint-platform=${platform}`,
    ...HARDENED_CHROME_ARGS,
    `--blink-settings=${DEFAULT_BLINK_SETTINGS}`,
  ];
}

export interface BuildChromeArgsOptions {
  seed: string;
  platform?: PlatformName;
  profileDir?: string;
  includeUserDataDir?: boolean;
  headless?: boolean;
  noSandbox?: boolean;
  stealthArgs?: boolean;
  remoteDebuggingPort?: number;
  screenWidth?: number;
  screenHeight?: number;
  proxy?: string;
  proxyBypass?: string;
  timezone?: string;
  locale?: string;
  extensions?: string[];
  webrtcIp?: string;
  searchEngine?: string;
  allow3pCookies?: boolean;
  portableCookies?: boolean;
  suppressMaximize?: boolean;
  extraArgs?: string[];
}

function hasFlagPrefix(args: readonly string[], prefix: string): boolean {
  return args.some((a) => a === prefix || a.startsWith(`${prefix}=`));
}

/**
 * Build hardened Chromium CLI flags (excluding executable path and start URL)
 * matching `cloakbrowser_open/profiles.py`.
 */
export function buildChromeArgs(options: BuildChromeArgsOptions): string[] {
  const platform: PlatformName = options.platform ?? "windows";
  if (!SUPPORTED_PLATFORMS.has(platform)) {
    throw new Error(`unsupported platform: ${JSON.stringify(platform)}`);
  }
  const extra = options.extraArgs ?? [];
  const headless = options.headless ?? true;
  const noSandbox = options.noSandbox ?? true;
  const useStealth = options.stealthArgs ?? true;

  const args: string[] = [];
  if (noSandbox) {
    args.push("--no-sandbox");
  }
  args.push("--disable-dev-shm-usage");

  if (options.includeUserDataDir && options.profileDir) {
    args.push(`--user-data-dir=${options.profileDir}`);
  }

  if (useStealth) {
    if (!hasFlagPrefix(extra, "--fingerprint")) {
      args.push(`--fingerprint=${options.seed}`);
    }
    if (!hasFlagPrefix(extra, "--fingerprint-platform")) {
      args.push(`--fingerprint-platform=${platform}`);
    }
    for (const flag of HARDENED_CHROME_ARGS) {
      if (!extra.includes(flag)) {
        args.push(flag);
      }
    }
    if (!hasFlagPrefix(extra, "--blink-settings")) {
      args.push(`--blink-settings=${DEFAULT_BLINK_SETTINGS}`);
    }
  }

  if (headless) {
    args.push("--headless=new");
  }
  if (options.remoteDebuggingPort !== undefined) {
    args.push(`--remote-debugging-port=${Math.trunc(options.remoteDebuggingPort)}`);
  }
  if (options.screenWidth !== undefined) {
    args.push(`--fingerprint-screen-width=${Math.trunc(options.screenWidth)}`);
  }
  if (options.screenHeight !== undefined) {
    args.push(`--fingerprint-screen-height=${Math.trunc(options.screenHeight)}`);
  }
  if (options.timezone) {
    args.push(`--fingerprint-timezone=${options.timezone}`);
  }
  if (options.locale) {
    args.push(`--lang=${options.locale}`, `--fingerprint-locale=${options.locale}`);
  }
  if (options.proxy) {
    args.push(`--proxy-server=${normalizeProxyUrl(options.proxy)}`);
    if (options.proxyBypass) {
      args.push(`--proxy-bypass-list=${options.proxyBypass}`);
    }
  }
  if (options.extensions && options.extensions.length > 0) {
    const resolved = options.extensions.map((p) => path.resolve(p)).join(",");
    args.push(
      `--load-extension=${resolved}`,
      `--disable-extensions-except=${resolved}`,
    );
  }
  if (options.webrtcIp) {
    args.push(`--fingerprint-webrtc-ip=${options.webrtcIp}`);
  }
  if (options.searchEngine) {
    args.push(`--fingerprint-search-engine=${options.searchEngine}`);
  }
  if (options.allow3pCookies) {
    args.push("--fingerprint-allow-3p-cookies");
  }
  if (options.portableCookies) {
    args.push("--fingerprint-portable-cookies");
  }
  if (!headless && !options.suppressMaximize) {
    args.push("--start-maximized");
  }
  if (extra.length > 0) {
    args.push(...extra);
  }
  return args;
}
