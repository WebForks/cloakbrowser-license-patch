/**
 * Humanization configuration presets and deterministic PRNG utilities.
 *
 * Defaults match `cloakbrowser_open/human.py`.
 */

import type { HumanConfig, HumanPreset, RangeTuple } from "../types.ts";

export const DEFAULT_HUMAN_CONFIG: Readonly<HumanConfig> = Object.freeze({
  typingDelayMs: 150.0,
  typingSpread: 0.48,
  keyHoldMs: [55.0, 165.0] as const,
  shiftDownMs: [45.0, 160.0] as const,
  shiftUpMs: [-45.0, 25.0] as const,
  typingPauseChance: 0.12,
  typingPauseMs: [280.0, 900.0] as const,
  mistypeChance: 0.0,

  mouseSteps: [12, 34] as const,
  mouseWobblePx: 2.0,
  mouseOvershootChance: 0.1,
  mouseOvershootPx: [1.0, 8.0] as const,
  clickHoldMs: [45.0, 135.0] as const,
  clickAimMs: [40.0, 180.0] as const,

  scrollNotchPx: 100.0,
  scrollPauseMs: [25.0, 95.0] as const,
  scrollAccelNotches: [2, 5] as const,
  scrollSettleMs: [80.0, 220.0] as const,
});

export const CAREFUL_HUMAN_CONFIG: Readonly<HumanConfig> = Object.freeze({
  ...DEFAULT_HUMAN_CONFIG,
  typingDelayMs: 195.0,
  typingSpread: 0.52,
  keyHoldMs: [65.0, 185.0] as const,
  typingPauseChance: 0.18,
  typingPauseMs: [350.0, 1150.0] as const,
  mistypeChance: 0.02,
  mouseSteps: [16, 42] as const,
  mouseWobblePx: 2.4,
  mouseOvershootChance: 0.15,
  clickHoldMs: [60.0, 155.0] as const,
  clickAimMs: [70.0, 230.0] as const,
  scrollPauseMs: [35.0, 120.0] as const,
  scrollSettleMs: [120.0, 280.0] as const,
});

export function resolveHumanConfig(
  preset: HumanPreset = "default",
  overrides?: Partial<HumanConfig>,
): HumanConfig {
  const base = preset === "careful" ? CAREFUL_HUMAN_CONFIG : DEFAULT_HUMAN_CONFIG;
  return {
    ...base,
    ...(overrides ?? {}),
  };
}

export interface HumanRng {
  /** Uniform float in [0, 1). */
  random(): number;
  /** Standard normal N(0, 1) via Box-Muller transform. */
  gauss(mean?: number, stdDev?: number): number;
  /** Uniform float in [lo, hi]. */
  uniform(lo: number, hi: number): number;
  /** Inclusive integer in [min, max]. */
  randint(min: number, max: number): number;
}

/**
 * Create a fast PRNG (Mulberry32 when seeded, `Math.random` when unseeded).
 */
export function createRng(seed?: number): HumanRng {
  let rawNext: () => number;
  if (seed !== undefined) {
    let state = (Math.trunc(seed) >>> 0) || 0x6d2b79f5;
    rawNext = () => {
      state = (state + 0x6d2b79f5) | 0;
      let t = Math.imul(state ^ (state >>> 15), 1 | state);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  } else {
    rawNext = () => Math.random();
  }

  let spare: number | null = null;
  const rng: HumanRng = {
    random: rawNext,
    gauss(mean = 0, stdDev = 1): number {
      if (spare !== null) {
        const val = spare;
        spare = null;
        return mean + val * stdDev;
      }
      let u = 0;
      let v = 0;
      while (u <= Number.EPSILON) {
        u = rawNext();
      }
      v = rawNext();
      const mag = Math.sqrt(-2.0 * Math.log(u));
      const z0 = mag * Math.cos(2.0 * Math.PI * v);
      const z1 = mag * Math.sin(2.0 * Math.PI * v);
      spare = z1;
      return mean + z0 * stdDev;
    },
    uniform(lo: number, hi: number): number {
      return lo + (hi - lo) * rawNext();
    },
    randint(min: number, max: number): number {
      const lo = Math.ceil(min);
      const hi = Math.floor(max);
      if (hi <= lo) {
        return lo;
      }
      return lo + Math.floor(rawNext() * (hi - lo + 1));
    },
  };
  return rng;
}

export function clamp(value: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, value));
}

export function randRange(rng: HumanRng, pair: RangeTuple): number {
  return rng.uniform(pair[0], pair[1]);
}

export function lognormalMs(
  rng: HumanRng,
  median: number,
  sigma: number,
  lo: number,
  hi: number,
): number {
  const value = median * Math.exp(rng.gauss(0.0, sigma));
  return clamp(value, lo, hi);
}

export async function waitDelay(
  delayMs: number,
  timeScale = 1.0,
  shouldSleep = true,
): Promise<void> {
  if (!shouldSleep || delayMs <= 0 || timeScale <= 0) {
    return;
  }
  const scaled = Math.max(0, Math.round(delayMs * timeScale));
  if (scaled <= 0) {
    return;
  }
  await new Promise<void>((resolve) => setTimeout(resolve, scaled));
}
