#!/usr/bin/env node
/**
 * Zero-dependency CLI for cloakbrowser-open (Node.js).
 *
 * Subcommands:
 *   seed <profileDir> [--set <10000-99999>]
 *   persona [--seed <seed>] [--platform windows|macos|linux] [--json]
 *   human-plan [--seed <n>] [--text <str>] [--start x,y] [--end x,y] [--delta-y <n>]
 *   geoip --ip <addr> --db <path.mmdb>
 *   launch-options [--target playwright|puppeteer] [--binary <path>] [--profile <dir>] ...
 */

import { pathToFileURL } from "node:url";

import { SEED_MAX, SEED_MIN } from "./config.ts";
import { resolveGeoipFromDb } from "./geoip.ts";
import { createRng, DEFAULT_HUMAN_CONFIG } from "./human/config.ts";
import { typingSchedule } from "./human/keyboard.ts";
import { planMouseMove } from "./human/mouse.ts";
import { planScroll } from "./human/scroll.ts";
import { generatePersona, personaSummary } from "./persona.ts";
import { buildLaunchOptions } from "./playwright.ts";
import { resolveSeed, writeSeed } from "./profiles.ts";
import { buildPuppeteerOptions } from "./puppeteer.ts";
import type { PlatformName } from "./types.ts";

function parseFlags(argv: string[]): {
  positional: string[];
  flags: Record<string, string | boolean>;
} {
  const positional: string[] = [];
  const flags: Record<string, string | boolean> = {};
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i]!;
    if (arg.startsWith("--")) {
      const eq = arg.indexOf("=");
      if (eq >= 0) {
        flags[arg.slice(2, eq)] = arg.slice(eq + 1);
      } else {
        const key = arg.slice(2);
        const next = argv[i + 1];
        if (next !== undefined && !next.startsWith("--")) {
          flags[key] = next;
          i += 1;
        } else {
          flags[key] = true;
        }
      }
    } else {
      positional.push(arg);
    }
  }
  return { positional, flags };
}

function asPlatform(value: string | boolean | undefined): PlatformName {
  const v = typeof value === "string" ? value : "windows";
  if (v !== "windows" && v !== "macos" && v !== "linux") {
    throw new Error(`Unsupported platform: ${v}`);
  }
  return v;
}

export function runCli(argv: string[]): number {
  const [command, ...rest] = argv;
  if (!command || command === "--help" || command === "-h") {
    console.log(
      [
        "Usage: cloakbrowser-open <command> [options]",
        "",
        "Commands:",
        "  seed <profileDir> [--set <10000-99999>]",
        "  persona [--seed <seed>] [--platform windows|macos|linux] [--dataset <path>] [--json]",
        "  human-plan [--seed <n>] [--text <str>] [--start x,y] [--end x,y] [--delta-y <n>]",
        "  geoip --ip <ip> --db <file.mmdb>",
        "  launch-options [--target playwright|puppeteer] [--binary <path>] [--profile <dir>]",
        "                 [--platform windows|macos|linux] [--seed <seed>] [--proxy <url>]",
        "                 [--timezone <tz>] [--locale <loc>] [--geoip-db <path.mmdb>]",
        "                 [--geoip-ip <ip>] [--headed] [--skip-binary-check]",
      ].join("\n"),
    );
    return 0;
  }

  const { positional, flags } = parseFlags(rest);

  switch (command) {
    case "seed": {
      const profileDir = positional[0];
      if (!profileDir) {
        throw new Error("seed requires <profileDir>");
      }
      if (typeof flags.set === "string") {
        const val = Number.parseInt(flags.set, 10);
        if (!Number.isInteger(val) || val < SEED_MIN || val > SEED_MAX) {
          throw new Error(`seed must be an integer in ${SEED_MIN}..${SEED_MAX}`);
        }
        writeSeed(profileDir, val);
        console.log(String(val));
        return 0;
      }
      console.log(resolveSeed(profileDir));
      return 0;
    }

    case "persona": {
      const seed = typeof flags.seed === "string" ? flags.seed : "42424";
      const platform = asPlatform(flags.platform);
      const datasetPath =
        typeof flags.dataset === "string" ? flags.dataset : undefined;
      const persona = generatePersona(seed, platform, { datasetPath });
      if (flags.json) {
        console.log(JSON.stringify(persona, null, 2));
      } else {
        console.log(personaSummary(persona));
      }
      return 0;
    }

    case "human-plan": {
      const seed =
        typeof flags.seed === "string" ? Number.parseInt(flags.seed, 10) : 1;
      const rng = createRng(seed);
      const out: Record<string, unknown> = {};
      if (typeof flags.text === "string") {
        out.typing = typingSchedule(flags.text, {
          cfg: DEFAULT_HUMAN_CONFIG,
          rng,
        });
      }
      if (typeof flags.end === "string") {
        const startStr = typeof flags.start === "string" ? flags.start : "0,0";
        const [sx, sy] = startStr.split(",").map(Number);
        const [ex, ey] = flags.end.split(",").map(Number);
        if (
          !Number.isFinite(sx) ||
          !Number.isFinite(sy) ||
          !Number.isFinite(ex) ||
          !Number.isFinite(ey)
        ) {
          throw new Error("--start and --end must be X,Y coordinates");
        }
        out.mouse = planMouseMove([sx!, sy!], [ex!, ey!], {
          cfg: DEFAULT_HUMAN_CONFIG,
          rng,
        });
      }
      if (typeof flags["delta-y"] === "string") {
        const dy = Number(flags["delta-y"]);
        if (!Number.isFinite(dy)) {
          throw new Error("--delta-y must be a finite number");
        }
        out.scroll = planScroll(dy, { cfg: DEFAULT_HUMAN_CONFIG, rng });
      }
      console.log(JSON.stringify(out, null, 2));
      return 0;
    }

    case "geoip": {
      if (typeof flags.ip !== "string" || typeof flags.db !== "string") {
        throw new Error("geoip requires --ip <addr> and --db <path.mmdb>");
      }
      const res = resolveGeoipFromDb(flags.ip, flags.db);
      console.log(JSON.stringify(res, null, 2));
      return 0;
    }

    case "launch-options": {
      const target =
        typeof flags.target === "string" ? flags.target : "playwright";
      const common = {
        binaryPath:
          typeof flags.binary === "string" ? flags.binary : undefined,
        userDataDir:
          typeof flags.profile === "string" ? flags.profile : undefined,
        platform: asPlatform(flags.platform),
        seed: typeof flags.seed === "string" ? flags.seed : undefined,
        proxy: typeof flags.proxy === "string" ? flags.proxy : undefined,
        proxyBypass:
          typeof flags["proxy-bypass"] === "string"
            ? flags["proxy-bypass"]
            : undefined,
        timezone:
          typeof flags.timezone === "string" ? flags.timezone : undefined,
        locale: typeof flags.locale === "string" ? flags.locale : undefined,
        geoipDb:
          typeof flags["geoip-db"] === "string"
            ? flags["geoip-db"]
            : undefined,
        geoipIp:
          typeof flags["geoip-ip"] === "string"
            ? flags["geoip-ip"]
            : undefined,
        headless: !flags.headed,
        skipBinaryCheck: Boolean(flags["skip-binary-check"]),
        runFcCache: false,
      };
      const opts =
        target === "puppeteer"
          ? buildPuppeteerOptions(common)
          : buildLaunchOptions(common);
      console.log(JSON.stringify(opts, null, 2));
      return 0;
    }

    default:
      throw new Error(`Unknown command: ${command}`);
  }
}

const isMain =
  process.argv[1] !== undefined &&
  import.meta.url === pathToFileURL(process.argv[1]).href;

if (isMain) {
  try {
    process.exitCode = runCli(process.argv.slice(2));
  } catch (err) {
    console.error(`error: ${err instanceof Error ? err.message : String(err)}`);
    process.exitCode = 1;
  }
}
