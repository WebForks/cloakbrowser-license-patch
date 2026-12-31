/**
 * Notched wheel scroll planner matching `cloakbrowser_open/human.py`.
 */

import type { HumanConfig, ScrollNotch } from "../types.ts";
import {
  createRng,
  DEFAULT_HUMAN_CONFIG,
  lognormalMs,
  randRange,
  type HumanRng,
} from "./config.ts";

export interface ScrollPlanOptions {
  cfg?: HumanConfig;
  rng?: HumanRng;
}

/** Return timed wheel notches summing to `deltaY` (positive = scroll down). */
export function planScroll(
  deltaY: number,
  options?: ScrollPlanOptions,
): ScrollNotch[] {
  const cfg = options?.cfg ?? DEFAULT_HUMAN_CONFIG;
  const rng = options?.rng ?? createRng();
  if (deltaY === 0) {
    return [];
  }

  const sign = deltaY > 0 ? 1.0 : -1.0;
  let remaining = Math.abs(deltaY);
  const notch = Math.max(1.0, cfg.scrollNotchPx);
  const steps: number[] = [];

  while (remaining > 0) {
    const step = Math.min(notch * rng.uniform(0.85, 1.15), remaining);
    steps.push(sign * step);
    remaining -= step;
  }

  const accel = Math.max(
    1,
    rng.randint(cfg.scrollAccelNotches[0], cfg.scrollAccelNotches[1]),
  );
  const out: ScrollNotch[] = [];

  for (let i = 0; i < steps.length; i += 1) {
    const step = steps[i]!;
    const delayMs =
      i < accel
        ? rng.uniform(cfg.scrollPauseMs[0] * 0.7, cfg.scrollPauseMs[1] * 0.7)
        : lognormalMs(
            rng,
            (cfg.scrollPauseMs[0] + cfg.scrollPauseMs[1]) / 2.0,
            0.35,
            cfg.scrollPauseMs[0] / 2.0,
            cfg.scrollPauseMs[1] * 2.0,
          );
    out.push({
      deltaY: Math.round(step * 100) / 100,
      delayMs,
    });
  }

  if (out.length > 0) {
    const last = out[out.length - 1]!;
    out[out.length - 1] = {
      deltaY: last.deltaY,
      delayMs: last.delayMs + randRange(rng, cfg.scrollSettleMs),
    };
  }

  return out;
}
