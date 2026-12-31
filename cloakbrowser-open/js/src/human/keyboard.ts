/**
 * Humanized keyboard timing planner: log-normal inter-key cadence, Shift
 * rollover/symbols, nearby-key mistype + Backspace correction, and US VK codes.
 *
 * Matches `cloakbrowser_open/human.py`.
 */

import type { HumanConfig, KeyEvent } from "../types.ts";
import {
  createRng,
  DEFAULT_HUMAN_CONFIG,
  lognormalMs,
  randRange,
  type HumanRng,
} from "./config.ts";

export const SHIFT_SYMBOLS: ReadonlySet<string> = new Set(
  '~!@#$%^&*()_+{}|:"<>?'.split(""),
);

export const NEARBY_KEYS: Readonly<Record<string, string>> = Object.freeze({
  a: "sqwz", b: "vghn", c: "xdfv", d: "sfecx", e: "wrsdf",
  f: "dgrtcv", g: "fhtyb", h: "gjybn", i: "ujko", j: "hkunm",
  k: "jloi", l: "kop", m: "njk", n: "bhjm", o: "iklp",
  p: "ol", q: "wa", r: "edft", s: "awedxz", t: "rfgy",
  u: "yhji", v: "cfgb", w: "qase", x: "zsdc", y: "tghu",
  z: "asx",
});

const BASE_KEYCODES: Readonly<Record<string, readonly [string, number]>> = Object.freeze({
  "1": ["Digit1", 49], "2": ["Digit2", 50], "3": ["Digit3", 51],
  "4": ["Digit4", 52], "5": ["Digit5", 53], "6": ["Digit6", 54],
  "7": ["Digit7", 55], "8": ["Digit8", 56], "9": ["Digit9", 57],
  "0": ["Digit0", 48], "-": ["Minus", 189], "=": ["Equal", 187],
  "[": ["BracketLeft", 219], "]": ["BracketRight", 221],
  "\\": ["Backslash", 220], ";": ["Semicolon", 186],
  "'": ["Quote", 222], ",": ["Comma", 188], ".": ["Period", 190],
  "/": ["Slash", 191], "`": ["Backquote", 192],
});

const SHIFT_BASE: Readonly<Record<string, string>> = Object.freeze({
  "~": "`", "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
  "&": "7", "*": "8", "(": "9", ")": "0", "_": "-", "+": "=", "{": "[",
  "}": "]", "|": "\\", ":": ";", '"': "'", "<": ",", ">": ".", "?": "/",
});

export interface KeyInfo {
  key: string;
  code: string;
  vk: number;
  needsShift: boolean;
  text: string;
}

function isAsciiLetter(ch: string): boolean {
  return /^[a-zA-Z]$/.test(ch);
}

function isAsciiUpper(ch: string): boolean {
  return /^[A-Z]$/.test(ch);
}

/** Return US-layout `(key, code, vk, needsShift, text)` metadata for a character. */
export function keyInfo(ch: string): KeyInfo {
  if (ch === " ") {
    return { key: " ", code: "Space", vk: 32, needsShift: false, text: " " };
  }
  if (ch === "\n") {
    return { key: "Enter", code: "Enter", vk: 13, needsShift: false, text: "\r" };
  }
  if (ch === "\t") {
    return { key: "Tab", code: "Tab", vk: 9, needsShift: false, text: "\t" };
  }
  if (ch === "\b") {
    return { key: "Backspace", code: "Backspace", vk: 8, needsShift: false, text: "" };
  }
  const base = SHIFT_BASE[ch] ?? ch;
  const needsShift = SHIFT_SYMBOLS.has(ch) || isAsciiUpper(ch);
  let code = "";
  let vk = 0;
  if (isAsciiLetter(base)) {
    const upper = base.toUpperCase();
    code = `Key${upper}`;
    vk = upper.charCodeAt(0);
  } else if (base in BASE_KEYCODES) {
    const pair = BASE_KEYCODES[base]!;
    code = pair[0];
    vk = pair[1];
  }
  const key = needsShift ? ch : base;
  return { key, code, vk, needsShift, text: ch };
}

function keyDownUp(
  ch: string,
  holdMs: number,
  shiftGapMs = 0.0,
  shiftReleaseOffsetMs = 0.0,
): KeyEvent[] {
  const info = keyInfo(ch);
  const events: KeyEvent[] = [];
  if (info.needsShift) {
    events.push({
      action: "down",
      key: "Shift",
      code: "ShiftLeft",
      vk: 16,
      shift: true,
      delayMs: 0.0,
      text: "",
    });
  }
  events.push({
    action: "down",
    key: info.key,
    code: info.code,
    vk: info.vk,
    shift: info.needsShift,
    delayMs: info.needsShift ? shiftGapMs : 0.0,
    text: info.needsShift ? ch : info.text,
  });

  if (info.needsShift && shiftReleaseOffsetMs < 0) {
    // Shift rollover: user releases Shift slightly before releasing the character key.
    const shiftUpWait = Math.max(5.0, holdMs + shiftReleaseOffsetMs);
    const keyUpWait = Math.max(1.0, holdMs - shiftUpWait);
    events.push({
      action: "up",
      key: "Shift",
      code: "ShiftLeft",
      vk: 16,
      shift: false,
      delayMs: shiftUpWait,
      text: "",
    });
    events.push({
      action: "up",
      key: info.key,
      code: info.code,
      vk: info.vk,
      shift: false,
      delayMs: keyUpWait,
      text: "",
    });
  } else {
    events.push({
      action: "up",
      key: info.key,
      code: info.code,
      vk: info.vk,
      shift: info.needsShift,
      delayMs: holdMs,
      text: "",
    });
    if (info.needsShift) {
      events.push({
        action: "up",
        key: "Shift",
        code: "ShiftLeft",
        vk: 16,
        shift: false,
        delayMs: Math.max(0.0, shiftReleaseOffsetMs),
        text: "",
      });
    }
  }
  return events;
}

export const MODIFIER_BITS: Readonly<Record<string, number>> = Object.freeze({
  Alt: 1,
  Control: 2,
  Meta: 4,
  Shift: 8,
});

const NAMED_KEYS: Readonly<
  Record<string, readonly [string, string, number, string]>
> = Object.freeze({
  Enter: ["Enter", "Enter", 13, "\r"],
  Tab: ["Tab", "Tab", 9, "\t"],
  Backspace: ["Backspace", "Backspace", 8, ""],
  Escape: ["Escape", "Escape", 27, ""],
  Space: [" ", "Space", 32, " "],
  " ": [" ", "Space", 32, " "],
  Delete: ["Delete", "Delete", 46, ""],
  Insert: ["Insert", "Insert", 45, ""],
  Home: ["Home", "Home", 36, ""],
  End: ["End", "End", 35, ""],
  PageUp: ["PageUp", "PageUp", 33, ""],
  PageDown: ["PageDown", "PageDown", 34, ""],
  ArrowUp: ["ArrowUp", "ArrowUp", 38, ""],
  ArrowDown: ["ArrowDown", "ArrowDown", 40, ""],
  ArrowLeft: ["ArrowLeft", "ArrowLeft", 37, ""],
  ArrowRight: ["ArrowRight", "ArrowRight", 39, ""],
  Shift: ["Shift", "ShiftLeft", 16, ""],
  ShiftLeft: ["Shift", "ShiftLeft", 16, ""],
  ShiftRight: ["Shift", "ShiftRight", 16, ""],
  Control: ["Control", "ControlLeft", 17, ""],
  ControlLeft: ["Control", "ControlLeft", 17, ""],
  ControlRight: ["Control", "ControlRight", 17, ""],
  Alt: ["Alt", "AltLeft", 18, ""],
  AltLeft: ["Alt", "AltLeft", 18, ""],
  AltRight: ["Alt", "AltRight", 18, ""],
  Meta: ["Meta", "MetaLeft", 91, ""],
  MetaLeft: ["Meta", "MetaLeft", 91, ""],
  MetaRight: ["Meta", "MetaRight", 92, ""],
  F1: ["F1", "F1", 112, ""],
  F2: ["F2", "F2", 113, ""],
  F3: ["F3", "F3", 114, ""],
  F4: ["F4", "F4", 115, ""],
  F5: ["F5", "F5", 116, ""],
  F6: ["F6", "F6", 117, ""],
  F7: ["F7", "F7", 118, ""],
  F8: ["F8", "F8", 119, ""],
  F9: ["F9", "F9", 120, ""],
  F10: ["F10", "F10", 121, ""],
  F11: ["F11", "F11", 122, ""],
  F12: ["F12", "F12", 123, ""],
});

/** Resolve a named or single-character key into key/code/vk/shift/text metadata. */
export function resolveKeySpec(name: string): KeyInfo {
  const named = NAMED_KEYS[name];
  if (named) {
    return {
      key: named[0],
      code: named[1],
      vk: named[2],
      needsShift: false,
      text: named[3],
    };
  }
  if (name.length === 1) {
    return keyInfo(name);
  }
  return { key: name, code: name, vk: 0, needsShift: false, text: "" };
}

/** Split a chord like `ControlOrMeta+Shift+a` into modifiers and the main key. */
export function parseKeyChord(
  key: string,
  isMac: boolean,
): { modifiers: string[]; main: string } {
  if (!key.includes("+") || key === "+") {
    return { modifiers: [], main: key };
  }
  const parts = key.split("+");
  const main = parts[parts.length - 1] ?? "";
  const modifiers = parts.slice(0, -1).map((raw) =>
    raw === "ControlOrMeta" ? (isMac ? "Meta" : "Control") : raw,
  );
  return { modifiers, main };
}

export interface KeyboardPlanOptions {
  cfg?: HumanConfig;
  rng?: HumanRng;
}

/** Generate a timed key-down / key-up schedule for typing `text`. */
export function typingSchedule(
  text: string,
  options?: KeyboardPlanOptions,
): KeyEvent[] {
  const cfg = options?.cfg ?? DEFAULT_HUMAN_CONFIG;
  const rng = options?.rng ?? createRng();
  const events: KeyEvent[] = [];
  let prevChar = "";

  for (const ch of text) {
    // Thinking pause (higher probability after spaces).
    if (
      events.length > 0 &&
      rng.random() < cfg.typingPauseChance * (prevChar === " " ? 1.0 : 0.1)
    ) {
      const pause = randRange(rng, cfg.typingPauseMs);
      const last = events[events.length - 1]!;
      events[events.length - 1] = { ...last, delayMs: last.delayMs + pause };
    }

    // Optional nearby-key mistype + notice pause + Backspace correction.
    const lower = ch.toLowerCase();
    const neighbors = NEARBY_KEYS[lower];
    if (
      cfg.mistypeChance > 0 &&
      neighbors &&
      rng.random() < cfg.mistypeChance
    ) {
      let wrong = neighbors[rng.randint(0, neighbors.length - 1)]!;
      if (isAsciiUpper(ch)) {
        wrong = wrong.toUpperCase();
      }
      for (const ev of keyDownUp(wrong, randRange(rng, cfg.keyHoldMs))) {
        events.push(ev);
      }
      const notice = rng.uniform(90.0, 320.0);
      if (events.length > 0) {
        const last = events[events.length - 1]!;
        events[events.length - 1] = { ...last, delayMs: last.delayMs + notice };
      }
      for (const ev of keyDownUp("\b", rng.uniform(35.0, 90.0))) {
        events.push(ev);
      }
    }

    const hold = lognormalMs(
      rng,
      (cfg.keyHoldMs[0] + cfg.keyHoldMs[1]) / 2.0,
      0.32,
      cfg.keyHoldMs[0],
      cfg.keyHoldMs[1],
    );

    const needsShift = SHIFT_SYMBOLS.has(ch) || isAsciiUpper(ch);
    const shiftDelay = needsShift
      ? lognormalMs(
          rng,
          (cfg.shiftDownMs[0] + cfg.shiftDownMs[1]) / 2.0,
          0.35,
          cfg.shiftDownMs[0],
          cfg.shiftDownMs[1],
        )
      : 0.0;
    const shiftUpOffset = needsShift ? randRange(rng, cfg.shiftUpMs) : 0.0;

    const gap = prevChar
      ? lognormalMs(rng, cfg.typingDelayMs, cfg.typingSpread, 35.0, 650.0)
      : lognormalMs(rng, cfg.typingDelayMs, 0.25, 60.0, 300.0);

    const chunk = keyDownUp(ch, hold, shiftDelay, shiftUpOffset);
    if (chunk.length > 0) {
      chunk[0] = { ...chunk[0]!, delayMs: gap };
    }
    events.push(...chunk);
    prevChar = ch;
  }

  return events;
}
