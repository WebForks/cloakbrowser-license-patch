/**
 * Cubic Bezier + Fitts' law mouse trajectory planner with overshoot & click timing.
 *
 * Matches `cloakbrowser_open/human.py`.
 */

import type { BoundingBox, ClickTiming, HumanConfig, MousePoint } from "../types.ts";
import {
  clamp,
  createRng,
  DEFAULT_HUMAN_CONFIG,
  lognormalMs,
  randRange,
  type HumanRng,
} from "./config.ts";

export type Point2D = readonly [number, number];

/** Natural initial cursor placement range near top-center / address bar area (not [0, 0]). */
export const INITIAL_CURSOR_X_RANGE = [400.0, 700.0] as const;
export const INITIAL_CURSOR_Y_RANGE = [45.0, 60.0] as const;

export interface MousePlanOptions {
  cfg?: HumanConfig;
  rng?: HumanRng;
}

export interface CandidatePointOptions {
  rng?: HumanRng;
  /** Bias the natural aim point toward the left-third of text inputs. */
  isInput?: boolean;
  /** Maximum number of candidates including the natural aim point (default 6). */
  maxAttempts?: number;
  /** Optional absolute override point (already in viewport coordinates). */
  position?: Point2D | null;
}

function round2(value: number): number {
  return Math.round(value * 100) / 100;
}

/** Pick a deterministic natural initial viewport cursor point near top-center. */
export function pickInitialCursorPoint(rng?: HumanRng): Point2D {
  const r = rng ?? createRng();
  const x = round2(r.uniform(INITIAL_CURSOR_X_RANGE[0], INITIAL_CURSOR_X_RANGE[1]));
  const y = round2(r.uniform(INITIAL_CURSOR_Y_RANGE[0], INITIAL_CURSOR_Y_RANGE[1]));
  return [x, y];
}

/** Clip a rect to the visible viewport area (falls back to the input rect if fully offscreen). */
export function visibleRect(
  box: BoundingBox,
  viewport: { width: number; height: number },
): BoundingBox {
  const x0 = Math.max(0, box.x);
  const y0 = Math.max(0, box.y);
  const x1 = Math.min(viewport.width, box.x + box.width);
  const y1 = Math.min(viewport.height, box.y + box.height);
  const width = Math.max(0, x1 - x0);
  const height = Math.max(0, y1 - y0);
  if (width > 0 && height > 0) {
    return { x: x0, y: y0, width, height };
  }
  return { ...box };
}

function easeInOutCubic(t: number): number {
  if (t < 0.5) {
    return 4.0 * t * t * t;
  }
  return 1.0 - Math.pow(-2.0 * t + 2.0, 3) / 2.0;
}

function cubicBezier(
  p0: Point2D,
  p1: Point2D,
  p2: Point2D,
  p3: Point2D,
  t: number,
): Point2D {
  const u = 1.0 - t;
  const uu = u * u;
  const uuu = uu * u;
  const tt = t * t;
  const ttt = tt * t;
  const x = uuu * p0[0] + 3 * uu * t * p1[0] + 3 * u * tt * p2[0] + ttt * p3[0];
  const y = uuu * p0[1] + 3 * uu * t * p1[1] + 3 * u * tt * p2[1] + ttt * p3[1];
  return [x, y];
}

/**
 * Plan a single pointer stroke from `start` to `end` ending cleanly on `round(end)`.
 */
export function planMouseStroke(
  start: Point2D,
  end: Point2D,
  options?: MousePlanOptions,
): MousePoint[] {
  const cfg = options?.cfg ?? DEFAULT_HUMAN_CONFIG;
  const rng = options?.rng ?? createRng();
  const [sx, sy] = start;
  const [ex, ey] = end;
  const dist = Math.hypot(ex - sx, ey - sy);
  if (dist < 0.5) {
    return [];
  }

  const totalMs = lognormalMs(
    rng,
    120.0 + 95.0 * Math.log2(1.0 + dist / 8.0),
    0.28,
    33.0,
    1400.0,
  );
  let steps = Math.round(totalMs / 16.6);
  steps = Math.max(cfg.mouseSteps[0], Math.min(cfg.mouseSteps[1], steps));
  steps = Math.max(1, steps);

  const dx = ex - sx;
  const dy = ey - sy;
  const px = -dy / dist;
  const py = dx / dist;
  const curvature = rng.uniform(-0.16, 0.16) * dist;
  const bend2 = curvature * rng.uniform(0.2, 1.1);
  const cp1: Point2D = [sx + dx * 0.25 + px * curvature, sy + dy * 0.25 + py * curvature];
  const cp2: Point2D = [sx + dx * 0.72 + px * bend2, sy + dy * 0.72 + py * bend2];

  const peak = rng.uniform(0.24, 0.38);
  const k = Math.log(0.5) / Math.log(peak);
  const wobbleAmp = Math.min(cfg.mouseWobblePx, dist * 0.015) * rng.uniform(-1.0, 1.0);
  const waves = rng.uniform(0.5, 1.4);
  const phase = rng.uniform(0.0, Math.PI);

  const points: MousePoint[] = [];
  let lastX = sx;
  let lastY = sy;
  let prevT = 0.0;

  for (let i = 1; i <= steps; i += 1) {
    let t = 1.0;
    let x: number;
    let y: number;

    if (i === steps) {
      x = Math.round(ex);
      y = Math.round(ey);
      if (x === lastX && y === lastY && points.length > 0) {
        const prev = points.pop()!;
        points.push({
          x,
          y,
          delayMs: prev.delayMs + (1.0 - prevT) * totalMs,
        });
        break;
      }
      if (x === lastX && y === lastY) {
        break;
      }
    } else {
      const jitter = rng.uniform(-0.18, 0.18);
      t = clamp((i + jitter) / steps, 0.0, 1.0);
      const progressT = easeInOutCubic(t);
      const u = progressT > 0 ? Math.pow(progressT, k) : 0.0;
      const p = peak < 0.5 ? easeInOutCubic(u) : 3 * u * u - 2 * u * u * u;
      const [bx, by] = cubicBezier([sx, sy], cp1, cp2, [ex, ey], p);
      const w =
        wobbleAmp *
        Math.sin(Math.PI * t) *
        Math.sin(phase + 2 * Math.PI * waves * t);
      x = Math.round(bx - py * w);
      y = Math.round(by + px * w);
      if (x === lastX && y === lastY) {
        continue;
      }
    }

    const delayMs = Math.max(1.0, (t - prevT) * totalMs);
    prevT = t;
    points.push({ x, y, delayMs });
    lastX = x;
    lastY = y;
  }

  return points;
}

/**
 * Plan a human pointer move, optionally overshooting slightly and correcting
 * onto the target on longer trajectories (`dist > 40`).
 */
export function planMouseMove(
  start: Point2D,
  end: Point2D,
  options?: MousePlanOptions,
): MousePoint[] {
  const cfg = options?.cfg ?? DEFAULT_HUMAN_CONFIG;
  const rng = options?.rng ?? createRng();
  const [sx, sy] = start;
  const [ex, ey] = end;
  const dist = Math.hypot(ex - sx, ey - sy);
  if (dist < 0.5) {
    return [];
  }

  if (dist > 40 && rng.random() < cfg.mouseOvershootChance) {
    const angle = Math.atan2(ey - sy, ex - sx) + rng.uniform(-0.22, 0.22);
    let magnitude =
      dist * rng.uniform(0.01, 0.04) + randRange(rng, cfg.mouseOvershootPx);
    if (rng.random() < 0.3) {
      magnitude = -magnitude;
    }
    const mx = Math.round(ex + Math.cos(angle) * magnitude);
    const my = Math.round(ey + Math.sin(angle) * magnitude);
    const first = planMouseStroke([sx, sy], [mx, my], { cfg, rng });
    const pause = rng.uniform(35.0, 120.0);
    const correction = planMouseStroke([mx, my], [ex, ey], { cfg, rng });
    if (first.length > 0 && correction.length > 0) {
      const firstCorr = correction[0]!;
      correction[0] = {
        x: firstCorr.x,
        y: firstCorr.y,
        delayMs: firstCorr.delayMs + pause,
      };
      return [...first, ...correction];
    }
  }

  return planMouseStroke([sx, sy], [ex, ey], { cfg, rng });
}

/** Plan pre-click aim settle delay and button hold duration. */
export function planClickTiming(options?: MousePlanOptions): ClickTiming {
  const cfg = options?.cfg ?? DEFAULT_HUMAN_CONFIG;
  const rng = options?.rng ?? createRng();
  return {
    aimDelayMs: lognormalMs(rng, randRange(rng, cfg.clickAimMs), 0.35, 15.0, 500.0),
    holdMs: lognormalMs(rng, randRange(rng, cfg.clickHoldMs), 0.35, 20.0, 350.0),
  };
}

/** Pick an organic interior click point within a bounding box (avoids exact 50/50 dead center). */
export function pickTargetPoint(box: BoundingBox, rng?: HumanRng): Point2D {
  const r = rng ?? createRng();
  const rx = clamp(0.5 + r.gauss(0, 0.14), 0.2, 0.8);
  const ry = clamp(0.5 + r.gauss(0, 0.14), 0.2, 0.8);
  return [
    Math.round(box.x + box.width * rx),
    Math.round(box.y + box.height * ry),
  ];
}

/**
 * Build an ordered list of candidate interior click points: a natural aim point
 * followed by quadrant/edge fallbacks for occlusion retries.
 */
export function pickCandidatePoints(
  box: BoundingBox,
  options?: CandidatePointOptions,
): Point2D[] {
  const r = options?.rng ?? createRng();
  if (options?.position) {
    const [ox, oy] = options.position;
    return [[round2(ox), round2(oy)]];
  }
  const bx = box.x;
  const by = box.y;
  const bw = Math.max(1, box.width);
  const bh = Math.max(1, box.height);
  const attempts = Math.max(1, Math.trunc(options?.maxAttempts ?? 6));
  const points: Point2D[] = [];

  // First point: natural human aim bias (left-third for inputs, central zone for buttons).
  if (options?.isInput) {
    const fx = r.uniform(0.08, 0.35);
    const fy = r.uniform(0.3, 0.7);
    points.push([round2(bx + bw * fx), round2(by + bh * fy)]);
  } else {
    const fx = clamp(0.5 + r.gauss(0, 0.14), 0.2, 0.8);
    const fy = clamp(0.5 + r.gauss(0, 0.14), 0.2, 0.8);
    points.push([round2(bx + bw * fx), round2(by + bh * fy)]);
  }

  // Fallback spread across quadrants and mid-edges if the first point is occluded.
  const fallbackFracs: ReadonlyArray<readonly [number, number]> = [
    [0.2, 0.25],
    [0.8, 0.75],
    [0.8, 0.25],
    [0.2, 0.75],
    [0.5, 0.5],
    [0.15, 0.5],
    [0.85, 0.5],
    [0.5, 0.15],
    [0.5, 0.85],
  ];
  for (const [qx, qy] of fallbackFracs) {
    if (points.length >= attempts) {
      break;
    }
    const jx = clamp(qx + r.uniform(-0.04, 0.04), 0.05, 0.95);
    const jy = clamp(qy + r.uniform(-0.04, 0.04), 0.05, 0.95);
    points.push([round2(bx + bw * jx), round2(by + bh * jy)]);
  }
  while (points.length < attempts) {
    const fx = r.uniform(0.1, 0.9);
    const fy = r.uniform(0.1, 0.9);
    points.push([round2(bx + bw * fx), round2(by + bh * fy)]);
  }
  return points;
}
