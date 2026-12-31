/**
 * Widevine CDM hint-file seeding (Linux), matching `cloakbrowser_open/widevine.py`.
 *
 * Never bundles or downloads the proprietary Google CDM. If the user supplies
 * a CDM directory (containing `manifest.json`) next to the binary, via
 * `CLOAKBROWSER_WIDEVINE_CDM`, or in `~/.cloakbrowser-open/WidevineCdm`, this
 * helper seeds `<userDataDir>/WidevineCdm/latest-component-updated-widevine-cdm`.
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export const HINT_FILENAME = "latest-component-updated-widevine-cdm";
export const ENV_CDM = "CLOAKBROWSER_WIDEVINE_CDM";
export const ENV_DISABLE = "CLOAKBROWSER_WIDEVINE";

const DISABLED_VALUES: ReadonlySet<string> = new Set([
  "0",
  "false",
  "off",
  "no",
]);

export function isWidevineDisabled(env: NodeJS.ProcessEnv = process.env): boolean {
  const raw = (env[ENV_DISABLE] ?? "").trim().toLowerCase();
  return DISABLED_VALUES.has(raw);
}

function isFile(filePath: string): boolean {
  try {
    return fs.statSync(filePath).isFile();
  } catch {
    return false;
  }
}

export interface WidevineOptions {
  cacheDir?: string;
  env?: NodeJS.ProcessEnv;
  platform?: NodeJS.Platform;
}

/** Locate a user-supplied CDM directory containing `manifest.json`. */
export function resolveCdmDir(
  binaryPath: string,
  options?: WidevineOptions,
): string | null {
  const env = options?.env ?? process.env;
  const custom = env[ENV_CDM];
  if (custom !== undefined) {
    const trimmed = custom.trim();
    if (!trimmed) {
      return null;
    }
    const candidate = path.resolve(trimmed);
    return isFile(path.join(candidate, "manifest.json")) ? candidate : null;
  }

  const cache = options?.cacheDir
    ? path.resolve(options.cacheDir)
    : path.join(os.homedir(), ".cloakbrowser-open");
  const candidates = [
    path.join(path.dirname(path.resolve(binaryPath)), "WidevineCdm"),
    path.join(cache, "WidevineCdm"),
  ];
  for (const candidate of candidates) {
    if (isFile(path.join(candidate, "manifest.json"))) {
      return path.resolve(candidate);
    }
  }
  return null;
}

/**
 * Best-effort Linux Widevine CDM hint seeding.
 * Returns `true` when the hint file was written, `false` otherwise. Never throws.
 */
export function seedWidevineHint(
  userDataDir: string,
  binaryPath: string,
  options?: WidevineOptions,
): boolean {
  const runtimePlatform = options?.platform ?? process.platform;
  if (runtimePlatform !== "linux" || isWidevineDisabled(options?.env)) {
    return false;
  }
  if (!userDataDir || !userDataDir.trim()) {
    return false;
  }
  try {
    const cdmDir = resolveCdmDir(binaryPath, options);
    if (!cdmDir) {
      return false;
    }
    const hintDir = path.join(userDataDir, "WidevineCdm");
    fs.mkdirSync(hintDir, { recursive: true });
    const hintFile = path.join(hintDir, HINT_FILENAME);
    fs.writeFileSync(hintFile, JSON.stringify({ Path: cdmDir }), "utf-8");
    return true;
  } catch {
    return false;
  }
}
