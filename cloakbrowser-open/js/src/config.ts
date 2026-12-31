/**
 * Hardened defaults and binary path resolution for cloakbrowser-open.
 *
 * Zero vendor downloads, zero license keys, and zero update/telemetry checks.
 */

import fs from "node:fs";
import path from "node:path";

export const SEED_MIN = 10000;
export const SEED_MAX = 99999;
export const SEED_FILE = ".cloakbrowser-seed";

export const ENV_BINARY_PATH = "CLOAKBROWSER_BINARY_PATH";
export const DEFAULT_WINDOWS_FONTS_DIR = "/usr/share/fonts/windows";

export const IGNORE_DEFAULT_ARGS: readonly string[] = Object.freeze([
  "--enable-automation",
  "--enable-unsafe-swiftshader",
]);

export const DEFAULT_BLINK_SETTINGS =
  "availablePointerTypes=4,availableHoverTypes=2," +
  "primaryPointerType=4,primaryHoverType=2";

export const HARDENED_CHROME_ARGS: readonly string[] = Object.freeze([
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-spell-checking",
  "--disable-background-networking",
  "--disable-component-update",
  "--disable-sync",
  "--metrics-recording-only",
  "--no-pings",
  "--disable-client-side-phishing-detection",
  "--disable-default-apps",
  "--ignore-gpu-blocklist",
  "--use-fake-device-for-media-stream",
]);

export interface ResolveBinaryOptions {
  /** Skip checking whether the resolved path exists as a regular file. */
  skipExistsCheck?: boolean;
  /** Environment map override (defaults to `process.env`). */
  env?: NodeJS.ProcessEnv;
}

/**
 * Resolve the user-supplied Chromium binary path from an explicit option or
 * `CLOAKBROWSER_BINARY_PATH`. Never triggers any download or network call.
 */
export function resolveBinaryPath(
  explicitBinary?: string,
  options?: ResolveBinaryOptions,
): string {
  const env = options?.env ?? process.env;
  const raw = (explicitBinary ?? env[ENV_BINARY_PATH] ?? "").trim();
  if (!raw) {
    throw new Error(
      `No Chromium binary path specified. Pass \`binaryPath\` or set ${ENV_BINARY_PATH}. ` +
        "cloakbrowser-open never downloads vendor binaries automatically.",
    );
  }
  const resolved = path.resolve(raw);
  if (!options?.skipExistsCheck) {
    let isFile = false;
    try {
      isFile = fs.statSync(resolved).isFile();
    } catch {
      isFile = false;
    }
    if (!isFile) {
      throw new Error(`Chromium binary not found: ${resolved}`);
    }
  }
  return resolved;
}
