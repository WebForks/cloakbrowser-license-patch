/**
 * Fontconfig isolation helpers matching `cloakbrowser_open/fonts.py`.
 *
 * - Windows persona + real Windows font files: generates a Windows-only
 *   FONTCONFIG_FILE with `binding="strong"` generic CSS aliases so Linux
 *   fallback families are never enumerated.
 * - macOS persona on Linux: hides Office metric clones (`crosextra`) so only
 *   cross-platform families remain.
 * - Linux persona: no fontconfig override.
 */

import { execFileSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import type { PlatformName } from "./types.ts";

export const WINDOWS_FONT_SUFFIXES: readonly string[] = Object.freeze([
  ".ttf",
  ".otf",
  ".ttc",
]);

function escapeXml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&apos;");
}

/** Return true if `directory` contains at least one `.ttf`, `.otf`, or `.ttc` file. */
export function hasWindowsFontFiles(directory: string, maxDepth = 3): boolean {
  let rootStat: fs.Stats;
  try {
    rootStat = fs.statSync(directory);
  } catch {
    return false;
  }
  if (!rootStat.isDirectory()) {
    return false;
  }

  const stack: Array<{ dir: string; depth: number }> = [
    { dir: directory, depth: 0 },
  ];
  while (stack.length > 0) {
    const current = stack.pop();
    if (!current) {
      break;
    }
    let entries: fs.Dirent[];
    try {
      entries = fs.readdirSync(current.dir, { withFileTypes: true });
    } catch {
      continue;
    }
    for (const entry of entries) {
      if (entry.isFile()) {
        const lower = entry.name.toLowerCase();
        if (WINDOWS_FONT_SUFFIXES.some((ext) => lower.endsWith(ext))) {
          return true;
        }
      } else if (entry.isDirectory() && current.depth < maxDepth) {
        stack.push({
          dir: path.join(current.dir, entry.name),
          depth: current.depth + 1,
        });
      }
    }
  }
  return false;
}

/** Render Windows-only fontconfig XML with `binding="strong"` generic CSS aliases. */
export function renderWindowsFontconfig(
  windowsFontsDir: string,
  cacheDir: string,
): string {
  const fontDir = escapeXml(path.resolve(windowsFontsDir));
  const cache = escapeXml(path.resolve(cacheDir));
  return `<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>${fontDir}</dir>
  <cachedir>${cache}</cachedir>
  <alias binding="strong">
    <family>sans</family>
    <prefer><family>Arial</family><family>Segoe UI</family><family>Tahoma</family></prefer>
  </alias>
  <alias binding="strong">
    <family>sans-serif</family>
    <prefer><family>Arial</family><family>Segoe UI</family><family>Tahoma</family></prefer>
  </alias>
  <alias binding="strong">
    <family>serif</family>
    <prefer><family>Times New Roman</family><family>Georgia</family><family>Cambria</family></prefer>
  </alias>
  <alias binding="strong">
    <family>mono</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>monospace</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>cursive</family>
    <prefer><family>Comic Sans MS</family></prefer>
  </alias>
  <alias binding="strong">
    <family>fantasy</family>
    <prefer><family>Impact</family></prefer>
  </alias>
  <alias binding="strong">
    <family>system</family>
    <prefer><family>Segoe UI</family><family>Tahoma</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>system-ui</family>
    <prefer><family>Segoe UI</family><family>Tahoma</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-sans-serif</family>
    <prefer><family>Segoe UI</family><family>Arial</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-serif</family>
    <prefer><family>Georgia</family><family>Times New Roman</family></prefer>
  </alias>
  <alias binding="strong">
    <family>ui-monospace</family>
    <prefer><family>Consolas</family><family>Courier New</family></prefer>
  </alias>
  <alias binding="strong">
    <family>emoji</family>
    <prefer><family>Segoe UI Emoji</family></prefer>
  </alias>
</fontconfig>
`;
}

/** Render macOS fontconfig XML rejecting Windows Office metric clones (`crosextra`). */
export function renderMacosFontconfig(cacheDir: string): string {
  const cache = escapeXml(path.resolve(cacheDir));
  return `<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>
  <cachedir>${cache}</cachedir>
  <selectfont>
    <rejectfont>
      <glob>/usr/share/fonts/truetype/crosextra/*</glob>
    </rejectfont>
  </selectfont>
</fontconfig>
`;
}

/** Write fontconfig XML to `targetPath` or a unique temp file. */
export function writeFontconfig(content: string, targetPath?: string): string {
  let outPath: string;
  if (targetPath) {
    outPath = path.resolve(targetPath);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
  } else {
    const suffix = crypto.randomBytes(8).toString("hex");
    outPath = path.join(os.tmpdir(), `cloakbrowser-fonts-${suffix}.conf`);
  }
  fs.writeFileSync(outPath, content, "utf-8");
  return outPath;
}

export interface SetupFontconfigOptions {
  platform: PlatformName;
  windowsFontsDir?: string;
  configPath?: string;
  cacheDir?: string;
  runFcCache?: boolean;
}

/**
 * Prepare `FONTCONFIG_FILE` environment override for the browser process
 * (returns `{}` when no override is applicable).
 */
export function setupFontconfigEnv(
  options: SetupFontconfigOptions,
): Record<string, string> {
  const cache = options.cacheDir
    ? path.resolve(options.cacheDir)
    : path.join(os.tmpdir(), "cloakbrowser-fontcache");

  if (options.platform === "windows") {
    if (options.windowsFontsDir && hasWindowsFontFiles(options.windowsFontsDir)) {
      const conf = writeFontconfig(
        renderWindowsFontconfig(options.windowsFontsDir, cache),
        options.configPath,
      );
      if (options.runFcCache) {
        try {
          execFileSync("fc-cache", ["-f"], {
            env: { ...process.env, FONTCONFIG_FILE: conf },
            stdio: "ignore",
            timeout: 30_000,
          });
        } catch {
          // Best-effort cache warm-up; Chromium will still read FONTCONFIG_FILE.
        }
      }
      return { FONTCONFIG_FILE: conf };
    }
    return {};
  }

  if (options.platform === "macos") {
    const conf = writeFontconfig(renderMacosFontconfig(cache), options.configPath);
    return { FONTCONFIG_FILE: conf };
  }

  return {};
}
