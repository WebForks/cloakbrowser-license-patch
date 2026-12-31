/**
 * Clean-room humanization module exports (planners, isolated world, Playwright & Puppeteer).
 */

export {
  CAREFUL_HUMAN_CONFIG,
  DEFAULT_HUMAN_CONFIG,
  clamp,
  createRng,
  lognormalMs,
  randRange,
  resolveHumanConfig,
  waitDelay,
  type HumanRng,
} from "./config.ts";
export {
  MODIFIER_BITS,
  NEARBY_KEYS,
  SHIFT_SYMBOLS,
  keyInfo,
  parseKeyChord,
  resolveKeySpec,
  typingSchedule,
  type KeyInfo,
  type KeyboardPlanOptions,
} from "./keyboard.ts";
export {
  INITIAL_CURSOR_X_RANGE,
  INITIAL_CURSOR_Y_RANGE,
  pickCandidatePoints,
  pickInitialCursorPoint,
  pickTargetPoint,
  planClickTiming,
  planMouseMove,
  planMouseStroke,
  visibleRect,
  type CandidatePointOptions,
  type MousePlanOptions,
  type Point2D,
} from "./mouse.ts";
export {
  humanizeBrowser,
  humanizeContext,
  humanizePage,
} from "./playwright.ts";
export {
  humanizePuppeteerBrowser,
  humanizePuppeteerPage,
} from "./puppeteer.ts";
export { planScroll, type ScrollPlanOptions } from "./scroll.ts";
export {
  IsolatedWorld,
  describeSelectorSteps,
  normalizeSelectorSteps,
  type ElementTargetInfo,
  type SelectOptionResult,
  type SelectOptionSpec,
  type SelectorStep,
  type SelectorTarget,
  type ViewportMetrics,
} from "./world.ts";
