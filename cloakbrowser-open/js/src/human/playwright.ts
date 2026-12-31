/**
 * Playwright Page / Locator / BrowserContext / Browser humanization patcher.
 *
 * Uses CDP `Page.createIsolatedWorld` (via `IsolatedWorld`) for DOM target
 * resolution and hit-target checks without injecting anything into the page's
 * main JavaScript world, and drives input through Bezier mouse strokes,
 * notched wheel scrolls, and log-normal keyboard schedules.
 */

import type {
  BoundingBox,
  CdpSessionLike,
  HumanConfig,
  KeyEvent,
  HumanRuntimeOptions,
} from "../types.ts";
import { createRng, resolveHumanConfig, waitDelay, type HumanRng } from "./config.ts";
import {
  MODIFIER_BITS,
  parseKeyChord,
  resolveKeySpec,
  SHIFT_SYMBOLS,
  typingSchedule,
} from "./keyboard.ts";
import {
  pickCandidatePoints,
  pickInitialCursorPoint,
  planClickTiming,
  planMouseMove,
  visibleRect,
  type Point2D,
} from "./mouse.ts";
import { planScroll } from "./scroll.ts";
import {
  describeSelectorSteps,
  IsolatedWorld,
  type ElementTargetInfo,
  type SelectOptionResult,
  type SelectOptionSpec,
  type SelectorStep,
} from "./world.ts";

interface PlaywrightMouseLike {
  move(x: number, y: number, options?: Record<string, unknown>): Promise<void>;
  down(options?: Record<string, unknown>): Promise<void>;
  up(options?: Record<string, unknown>): Promise<void>;
  click(x: number, y: number, options?: Record<string, unknown>): Promise<void>;
  dblclick?(x: number, y: number, options?: Record<string, unknown>): Promise<void>;
  wheel(deltaX: number, deltaY: number): Promise<void>;
}

interface PlaywrightKeyboardLike {
  down(key: string): Promise<void>;
  up(key: string): Promise<void>;
  press(key: string, options?: Record<string, unknown>): Promise<void>;
  type(text: string, options?: Record<string, unknown>): Promise<void>;
  insertText?(text: string): Promise<void>;
}

interface PlaywrightLocatorLike {
  boundingBox?(options?: Record<string, unknown>): Promise<BoundingBox | null>;
  scrollIntoViewIfNeeded?(options?: Record<string, unknown>): Promise<void>;
  click?(options?: Record<string, unknown>): Promise<void>;
  dblclick?(options?: Record<string, unknown>): Promise<void>;
  hover?(options?: Record<string, unknown>): Promise<void>;
  fill?(value: string, options?: Record<string, unknown>): Promise<void>;
  type?(text: string, options?: Record<string, unknown>): Promise<void>;
  pressSequentially?(text: string, options?: Record<string, unknown>): Promise<void>;
  press?(key: string, options?: Record<string, unknown>): Promise<void>;
  check?(options?: Record<string, unknown>): Promise<void>;
  uncheck?(options?: Record<string, unknown>): Promise<void>;
  selectOption?(values?: unknown, options?: Record<string, unknown>): Promise<unknown>;
  locator?(selector: string, options?: Record<string, unknown>): PlaywrightLocatorLike;
  first?(): PlaywrightLocatorLike;
  last?(): PlaywrightLocatorLike;
  nth?(index: number): PlaywrightLocatorLike;
  filter?(options?: Record<string, unknown>): PlaywrightLocatorLike;
  isVisible?(): Promise<boolean> | boolean;
  isEnabled?(): Promise<boolean> | boolean;
  isEditable?(): Promise<boolean> | boolean;
  isChecked?(): Promise<boolean> | boolean;
}

interface PlaywrightPageLike {
  mouse: PlaywrightMouseLike;
  keyboard: PlaywrightKeyboardLike;
  click(selector: string, options?: Record<string, unknown>): Promise<void>;
  dblclick?(selector: string, options?: Record<string, unknown>): Promise<void>;
  hover?(selector: string, options?: Record<string, unknown>): Promise<void>;
  fill?(selector: string, value: string, options?: Record<string, unknown>): Promise<void>;
  type?(selector: string, text: string, options?: Record<string, unknown>): Promise<void>;
  press?(selector: string, key: string, options?: Record<string, unknown>): Promise<void>;
  check?(selector: string, options?: Record<string, unknown>): Promise<void>;
  uncheck?(selector: string, options?: Record<string, unknown>): Promise<void>;
  selectOption?(
    selector: string,
    values?: unknown,
    options?: Record<string, unknown>,
  ): Promise<unknown>;
  dragAndDrop?(
    source: string,
    target: string,
    options?: Record<string, unknown>,
  ): Promise<void>;
  locator?(selector: string, options?: Record<string, unknown>): PlaywrightLocatorLike;
  goto?(url: string, options?: Record<string, unknown>): Promise<unknown>;
  on?(event: string, listener: (...args: unknown[]) => void): void;
  mainFrame?(): unknown;
  context?(): {
    newCDPSession?(page: unknown): Promise<CdpSessionLike>;
  };
}

interface PlaywrightContextLike {
  newPage(): Promise<PlaywrightPageLike>;
  pages?(): PlaywrightPageLike[];
  on?(event: string, listener: (page: PlaywrightPageLike) => void): void;
}

interface PlaywrightBrowserLike {
  newContext?(options?: Record<string, unknown>): Promise<PlaywrightContextLike>;
  newPage?(options?: Record<string, unknown>): Promise<PlaywrightPageLike>;
  contexts?(): PlaywrightContextLike[];
}

interface PageHumanState {
  page: PlaywrightPageLike;
  cursor: Point2D;
  cursorInitialized: boolean;
  world: IsolatedWorld | null;
  worldInitAttempted: boolean;
  platform: string | null;
  cfg: HumanConfig;
  rng: HumanRng;
  timeScale: number;
  sleep: boolean;
  rawMouseMove: PlaywrightMouseLike["move"];
  rawMouseDown: PlaywrightMouseLike["down"];
  rawMouseUp: PlaywrightMouseLike["up"];
  rawMouseWheel: PlaywrightMouseLike["wheel"];
  rawKeyboardDown: PlaywrightKeyboardLike["down"];
  rawKeyboardUp: PlaywrightKeyboardLike["up"];
  rawKeyboardPress: PlaywrightKeyboardLike["press"];
  rawKeyboardInsertText?: PlaywrightKeyboardLike["insertText"];
}

interface ActionabilityOptions {
  requireVisible?: boolean;
  requireEnabled?: boolean;
  requireEditable?: boolean;
  force?: boolean;
  position?: Point2D | null;
}

interface PreparedTarget {
  info: ElementTargetInfo;
  x: number;
  y: number;
  world: IsolatedWorld | null;
}

const BUTTON_MASKS: Readonly<Record<string, number>> = Object.freeze({
  left: 1,
  right: 2,
  middle: 4,
  none: 0,
});

const PATCHED_PAGES = new WeakMap<object, PageHumanState>();
const PATCHED_CONTEXTS = new WeakSet<object>();
const PATCHED_BROWSERS = new WeakSet<object>();

async function ensureIsolatedWorld(
  page: PlaywrightPageLike,
  state: PageHumanState,
): Promise<IsolatedWorld | null> {
  if (state.world) {
    return state.world;
  }
  if (state.worldInitAttempted) {
    return null;
  }
  state.worldInitAttempted = true;
  try {
    const ctx = typeof page.context === "function" ? page.context() : null;
    if (ctx && typeof ctx.newCDPSession === "function") {
      const cdp = await ctx.newCDPSession(page);
      state.world = new IsolatedWorld(cdp);
      return state.world;
    }
  } catch {
    // Graceful fallback if CDP session is unavailable.
  }
  return null;
}

async function tryCdpSend(
  state: PageHumanState,
  method: string,
  params: Record<string, unknown>,
): Promise<boolean> {
  const world = state.world ?? (await ensureIsolatedWorld(state.page, state));
  if (!world) {
    return false;
  }
  try {
    await world.cdp.send(method, params);
    return true;
  } catch {
    return false;
  }
}

async function isMacPlatform(state: PageHumanState): Promise<boolean> {
  if (state.platform === null) {
    const world = state.world ?? (await ensureIsolatedWorld(state.page, state));
    let platform = "";
    if (world) {
      try {
        platform = await world.getPlatform();
      } catch {
        platform = "";
      }
    }
    state.platform = platform;
  }
  return (state.platform ?? "").toLowerCase().startsWith("mac");
}

async function dispatchMouseMove(
  state: PageHumanState,
  x: number,
  y: number,
  buttons = 0,
): Promise<void> {
  const ok = await tryCdpSend(state, "Input.dispatchMouseEvent", {
    type: "mouseMoved",
    x,
    y,
    buttons,
  });
  if (!ok) {
    await state.rawMouseMove(x, y);
  }
}

async function dispatchMouseButton(
  state: PageHumanState,
  eventType: "mousePressed" | "mouseReleased",
  x: number,
  y: number,
  button = "left",
  clickCount = 1,
): Promise<void> {
  const buttons =
    eventType === "mousePressed" ? (BUTTON_MASKS[button] ?? 1) : 0;
  const ok = await tryCdpSend(state, "Input.dispatchMouseEvent", {
    type: eventType,
    x,
    y,
    button,
    buttons,
    clickCount,
  });
  if (!ok) {
    if (eventType === "mousePressed") {
      await state.rawMouseDown({ button, clickCount });
    } else {
      await state.rawMouseUp({ button, clickCount });
    }
  }
}

async function dispatchMouseWheel(
  state: PageHumanState,
  deltaX: number,
  deltaY: number,
): Promise<void> {
  const ok = await tryCdpSend(state, "Input.dispatchMouseEvent", {
    type: "mouseWheel",
    x: state.cursor[0],
    y: state.cursor[1],
    deltaX,
    deltaY,
  });
  if (!ok) {
    await state.rawMouseWheel(deltaX, deltaY);
  }
}

function isNonAsciiText(ev: KeyEvent): boolean {
  const hasNonAsciiText = ev.text.length > 0 && /[^\x00-\x7f]/.test(ev.text);
  const hasNonAsciiKey = ev.key.length === 1 && /[^\x00-\x7f]/.test(ev.key);
  return hasNonAsciiText || hasNonAsciiKey;
}

async function dispatchKeyEvent(
  state: PageHumanState,
  ev: KeyEvent,
  extraModifiers = 0,
): Promise<void> {
  if (isNonAsciiText(ev)) {
    if (ev.action === "down") {
      const txt = ev.text || ev.key;
      const ok = await tryCdpSend(state, "Input.insertText", { text: txt });
      if (!ok) {
        if (state.rawKeyboardInsertText) {
          await state.rawKeyboardInsertText(txt);
        } else {
          await state.rawKeyboardDown(txt);
        }
      }
    }
    return;
  }

  const modifiers = (ev.shift ? 8 : 0) | extraModifiers;
  const params: Record<string, unknown> = {
    type: ev.action === "down" ? "keyDown" : "keyUp",
    key: ev.key,
    code: ev.code,
    windowsVirtualKeyCode: ev.vk,
    nativeVirtualKeyCode: ev.vk,
    modifiers,
  };
  if (ev.action === "down" && ev.text.length === 1) {
    params.text = ev.text;
    params.unmodifiedText = ev.text;
  }
  const ok = await tryCdpSend(state, "Input.dispatchKeyEvent", params);
  if (!ok) {
    if (SHIFT_SYMBOLS.has(ev.key)) {
      if (ev.action === "down") {
        if (state.rawKeyboardInsertText) {
          await state.rawKeyboardInsertText(ev.text || ev.key);
        } else {
          await state.rawKeyboardDown(ev.key);
        }
      } else if (!state.rawKeyboardInsertText) {
        await state.rawKeyboardUp(ev.key);
      }
    } else if (ev.action === "down") {
      await state.rawKeyboardDown(ev.key);
    } else {
      await state.rawKeyboardUp(ev.key);
    }
  }
}

async function modifierDown(
  state: PageHumanState,
  mod: string,
  activeMask: number,
): Promise<number> {
  const spec = resolveKeySpec(mod);
  const bit = MODIFIER_BITS[spec.key] ?? 0;
  const newMask = activeMask | bit;
  await dispatchKeyEvent(
    state,
    {
      action: "down",
      key: spec.key,
      code: spec.code,
      vk: spec.vk,
      shift: spec.key === "Shift",
      delayMs: 0,
      text: spec.text,
    },
    newMask,
  );
  return newMask;
}

async function modifierUp(
  state: PageHumanState,
  mod: string,
  activeMask: number,
): Promise<number> {
  const spec = resolveKeySpec(mod);
  const bit = MODIFIER_BITS[spec.key] ?? 0;
  const newMask = activeMask & ~bit;
  await dispatchKeyEvent(
    state,
    {
      action: "up",
      key: spec.key,
      code: spec.code,
      vk: spec.vk,
      shift: false,
      delayMs: 0,
      text: "",
    },
    newMask,
  );
  return newMask;
}

async function keyboardPressHuman(
  state: PageHumanState,
  key: string,
  delayMs?: number,
): Promise<void> {
  const isMac = await isMacPlatform(state);
  const { modifiers, main } = parseKeyChord(key, isMac);
  const spec = resolveKeySpec(main);
  const mods = [...modifiers];
  if (spec.needsShift && !mods.includes("Shift")) {
    mods.push("Shift");
  }
  const holdMs =
    delayMs !== undefined
      ? delayMs
      : state.rng.uniform(state.cfg.keyHoldMs[0], state.cfg.keyHoldMs[1]);
  let mask = 0;
  const held: string[] = [];
  try {
    for (const mod of mods) {
      mask = await modifierDown(state, mod, mask);
      held.push(mod);
      await waitDelay(
        state.rng.uniform(state.cfg.shiftDownMs[0], state.cfg.shiftDownMs[1]) * 0.5,
        state.timeScale,
        state.sleep,
      );
    }
    await dispatchKeyEvent(
      state,
      {
        action: "down",
        key: spec.key,
        code: spec.code,
        vk: spec.vk,
        shift: Boolean(mask & 8),
        delayMs: 0,
        text: spec.text,
      },
      mask,
    );
    await waitDelay(holdMs, state.timeScale, state.sleep);
    await dispatchKeyEvent(
      state,
      {
        action: "up",
        key: spec.key,
        code: spec.code,
        vk: spec.vk,
        shift: Boolean(mask & 8),
        delayMs: 0,
        text: "",
      },
      mask,
    );
  } finally {
    for (const mod of held.reverse()) {
      mask = await modifierUp(state, mod, mask);
    }
  }
}

async function ensureCursor(state: PageHumanState): Promise<void> {
  if (state.cursorInitialized) {
    return;
  }
  const [ix, iy] = pickInitialCursorPoint(state.rng);
  state.cursor = [ix, iy];
  await dispatchMouseMove(state, ix, iy, 0);
  state.cursorInitialized = true;
}

async function moveCursorHuman(
  state: PageHumanState,
  targetX: number,
  targetY: number,
  buttons = 0,
): Promise<void> {
  await ensureCursor(state);
  const pathPoints = planMouseMove(state.cursor, [targetX, targetY], {
    cfg: state.cfg,
    rng: state.rng,
  });
  for (const pt of pathPoints) {
    await waitDelay(pt.delayMs, state.timeScale, state.sleep);
    await dispatchMouseMove(state, pt.x, pt.y, buttons);
    state.cursor = [pt.x, pt.y];
  }
  state.cursor = [targetX, targetY];
}

async function wheelHuman(
  state: PageHumanState,
  deltaX: number,
  deltaY: number,
): Promise<void> {
  await ensureCursor(state);
  if (deltaY !== 0) {
    for (const notch of planScroll(deltaY, { cfg: state.cfg, rng: state.rng })) {
      await waitDelay(notch.delayMs, state.timeScale, state.sleep);
      await dispatchMouseWheel(state, 0, notch.deltaY);
    }
  }
  if (deltaX !== 0) {
    for (const notch of planScroll(deltaX, { cfg: state.cfg, rng: state.rng })) {
      await waitDelay(notch.delayMs, state.timeScale, state.sleep);
      await dispatchMouseWheel(state, notch.deltaY, 0);
    }
  }
}

async function clickPointHuman(
  state: PageHumanState,
  x: number,
  y: number,
  options?: {
    button?: string;
    clickCount?: number;
    delay?: number;
    modifiers?: string[];
  },
): Promise<void> {
  const button = options?.button ?? "left";
  const clicks = Math.max(1, Math.trunc(options?.clickCount ?? 1));
  await moveCursorHuman(state, x, y);
  const timing = planClickTiming({ cfg: state.cfg, rng: state.rng });
  const holdMs = options?.delay !== undefined ? options.delay : timing.holdMs;
  await waitDelay(timing.aimDelayMs, state.timeScale, state.sleep);
  let mask = 0;
  const held: string[] = [];
  try {
    for (const mod of options?.modifiers ?? []) {
      const resolved =
        mod === "ControlOrMeta"
          ? (await isMacPlatform(state))
            ? "Meta"
            : "Control"
          : mod;
      mask = await modifierDown(state, resolved, mask);
      held.push(resolved);
    }
    for (let i = 1; i <= clicks; i += 1) {
      if (i > 1) {
        await waitDelay(
          state.rng.uniform(60, 140),
          state.timeScale,
          state.sleep,
        );
      }
      await dispatchMouseButton(state, "mousePressed", x, y, button, i);
      await waitDelay(holdMs, state.timeScale, state.sleep);
      await dispatchMouseButton(state, "mouseReleased", x, y, button, i);
    }
  } finally {
    for (const mod of held.reverse()) {
      mask = await modifierUp(state, mod, mask);
    }
  }
}

async function typeTextHuman(
  state: PageHumanState,
  text: string,
  delayMs?: number,
): Promise<void> {
  const cfg =
    delayMs !== undefined
      ? { ...state.cfg, typingDelayMs: Math.max(1.0, delayMs) }
      : state.cfg;
  const schedule = typingSchedule(text, { cfg, rng: state.rng });
  for (const ev of schedule) {
    await waitDelay(ev.delayMs, state.timeScale, state.sleep);
    await dispatchKeyEvent(state, ev);
  }
}

async function selectAllAndDelete(state: PageHumanState): Promise<void> {
  const isMac = await isMacPlatform(state);
  await keyboardPressHuman(state, isMac ? "Meta+a" : "Control+a");
  await waitDelay(
    state.rng.uniform(35, 90),
    state.timeScale,
    state.sleep,
  );
  await keyboardPressHuman(state, "Backspace");
}

function checkActionability(
  info: ElementTargetInfo,
  desc: string,
  options: ActionabilityOptions,
): void {
  if (!info.found) {
    throw new Error(`Element not found: ${desc}`);
  }
  if (options.force) {
    return;
  }
  if (options.requireVisible !== false) {
    if (
      !info.visible ||
      !info.rect ||
      info.rect.width <= 0 ||
      info.rect.height <= 0
    ) {
      throw new Error(
        `Element is not visible or has zero bounding box: ${desc}`,
      );
    }
  }
  if (options.requireEnabled && info.enabled === false) {
    throw new Error(`Element is disabled: ${desc}`);
  }
  if (options.requireEditable && info.editable !== true) {
    throw new Error(`Element is not editable: ${desc}`);
  }
}

async function queryFallbackInfo(
  rawLocator: PlaywrightLocatorLike | null,
): Promise<ElementTargetInfo | null> {
  if (!rawLocator) {
    return null;
  }
  let box: BoundingBox | null = null;
  if (typeof rawLocator.boundingBox === "function") {
    try {
      box = await rawLocator.boundingBox();
    } catch {
      box = null;
    }
  }
  if (!box) {
    return null;
  }
  const callBool = async (
    fn: (() => Promise<boolean> | boolean) | undefined,
    fallback: boolean,
  ): Promise<boolean> => {
    if (typeof fn !== "function") {
      return fallback;
    }
    try {
      return Boolean(await Reflect.apply(fn, rawLocator, []));
    } catch {
      return fallback;
    }
  };
  const visible = await callBool(rawLocator.isVisible, true);
  const enabled = await callBool(rawLocator.isEnabled, true);
  const editable = await callBool(rawLocator.isEditable, true);
  const checked = await callBool(rawLocator.isChecked, false);
  return {
    found: true,
    visible,
    editable,
    enabled,
    checked,
    isInput: editable,
    inputType: editable ? "text" : "",
    inViewport: true,
    centerHit: true,
    tagName: "",
    rect: box,
    viewport: { width: 1280, height: 720 },
  };
}

function candidatesForInfo(
  info: ElementTargetInfo,
  position: Point2D | null | undefined,
  rng: HumanRng,
): Point2D[] {
  const rect = info.rect;
  if (!rect) {
    return [];
  }
  if (position) {
    return [
      [
        Math.round((rect.x + position[0]) * 100) / 100,
        Math.round((rect.y + position[1]) * 100) / 100,
      ],
    ];
  }
  const box = visibleRect(rect, info.viewport);
  return pickCandidatePoints(box, {
    rng,
    isInput: Boolean(info.isInput ?? info.editable),
    maxAttempts: 6,
  });
}

async function scrollTargetIntoView(
  world: IsolatedWorld,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  info: ElementTargetInfo,
): Promise<ElementTargetInfo> {
  let current = info;
  for (let round = 0; round < 3; round += 1) {
    if (!current.found || !current.visible || current.inViewport || !current.rect) {
      break;
    }
    const delta = world.computeScrollDelta(current);
    if (delta === 0) {
      break;
    }
    const beforeY = current.rect.y;
    await wheelHuman(state, 0, delta);
    const updated = await world.resolveTarget(steps);
    if (!updated.found) {
      break;
    }
    current = updated;
    if (Math.abs((updated.rect?.y ?? beforeY) - beforeY) < 1) {
      break;
    }
  }
  return current;
}

async function resolvePreparedTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  options: ActionabilityOptions,
): Promise<PreparedTarget | null> {
  const desc = describeSelectorSteps(steps);
  const world = await ensureIsolatedWorld(page, state);
  if (world) {
    let info = await world.resolveTarget(steps);
    checkActionability(info, desc, options);
    if (!options.force) {
      info = await scrollTargetIntoView(world, state, steps, info);
      checkActionability(info, desc, options);
    }
    const candidates = candidatesForInfo(info, options.position, state.rng);
    const first = candidates[0];
    if (!first) {
      throw new Error(`Element has no clickable interior point: ${desc}`);
    }
    if (options.force) {
      return { info, x: first[0], y: first[1], world };
    }
    const firstStep = steps[0];
    const hitTarget =
      steps.length === 1 &&
      firstStep &&
      firstStep.selector !== undefined &&
      firstStep.selector !== null
        ? firstStep.selector
        : steps;
    for (const [px, py] of candidates) {
      const hit = await world.hitTest(px, py, hitTarget);
      if (hit) {
        return { info, x: px, y: py, world };
      }
    }
    throw new Error(
      `Element ${desc} is occluded by another element (all hit-target candidates failed)`,
    );
  }

  const info = await queryFallbackInfo(rawLocator);
  if (!info) {
    return null;
  }
  checkActionability(info, desc, options);
  const candidates = candidatesForInfo(info, options.position, state.rng);
  const first = candidates[0];
  if (!first) {
    throw new Error(`Element has no clickable interior point: ${desc}`);
  }
  return { info, x: first[0], y: first[1], world: null };
}

function extractButton(options?: Record<string, unknown>): string {
  return typeof options?.button === "string" ? options.button : "left";
}

function extractClickCount(options?: Record<string, unknown>): number {
  if (typeof options?.clickCount === "number") {
    return options.clickCount;
  }
  if (typeof options?.count === "number") {
    return options.count;
  }
  return 1;
}

function extractModifiers(options?: Record<string, unknown>): string[] {
  const raw = options?.modifiers;
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw.filter((item): item is string => typeof item === "string");
}

function extractDelay(options?: Record<string, unknown>): number | undefined {
  return typeof options?.delay === "number" ? options.delay : undefined;
}

function extractPosition(value: unknown): Point2D | null {
  if (!value || typeof value !== "object") {
    return null;
  }
  const obj = value as { x?: unknown; y?: unknown };
  if (
    typeof obj.x !== "number" ||
    typeof obj.y !== "number" ||
    !Number.isFinite(obj.x) ||
    !Number.isFinite(obj.y)
  ) {
    return null;
  }
  return [obj.x, obj.y];
}

async function clickTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  options: Record<string, unknown> | undefined,
  fallback: (() => Promise<void>) | null,
  forcedClickCount?: number,
): Promise<void> {
  const prepared = await resolvePreparedTarget(page, state, steps, rawLocator, {
    requireVisible: true,
    requireEnabled: true,
    force: Boolean(options?.force),
    position: extractPosition(options?.position),
  });
  if (!prepared) {
    if (fallback) {
      await fallback();
    }
    return;
  }
  if (options?.trial) {
    return;
  }
  await clickPointHuman(state, prepared.x, prepared.y, {
    button: extractButton(options),
    clickCount:
      forcedClickCount ?? Math.max(1, Math.trunc(extractClickCount(options))),
    delay: extractDelay(options),
    modifiers: extractModifiers(options),
  });
}

async function hoverTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  options: Record<string, unknown> | undefined,
  fallback: (() => Promise<void>) | null,
): Promise<void> {
  const prepared = await resolvePreparedTarget(page, state, steps, rawLocator, {
    requireVisible: true,
    requireEnabled: false,
    force: Boolean(options?.force),
    position: extractPosition(options?.position),
  });
  if (!prepared) {
    if (fallback) {
      await fallback();
    }
    return;
  }
  if (options?.trial) {
    return;
  }
  let mask = 0;
  const held: string[] = [];
  try {
    for (const mod of extractModifiers(options)) {
      const resolved =
        mod === "ControlOrMeta"
          ? (await isMacPlatform(state))
            ? "Meta"
            : "Control"
          : mod;
      mask = await modifierDown(state, resolved, mask);
      held.push(resolved);
    }
    await moveCursorHuman(state, prepared.x, prepared.y);
  } finally {
    for (const mod of held.reverse()) {
      mask = await modifierUp(state, mod, mask);
    }
  }
}

async function fillTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  value: string,
  options: Record<string, unknown> | undefined,
  fallback: (() => Promise<void>) | null,
): Promise<void> {
  const prepared = await resolvePreparedTarget(page, state, steps, rawLocator, {
    requireVisible: true,
    requireEnabled: true,
    requireEditable: true,
    force: Boolean(options?.force),
    position: extractPosition(options?.position),
  });
  if (!prepared) {
    if (fallback) {
      await fallback();
    }
    return;
  }
  if (options?.trial) {
    return;
  }
  await clickPointHuman(state, prepared.x, prepared.y);
  await selectAllAndDelete(state);
  if (value) {
    await typeTextHuman(state, value);
  }
}

async function typeTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  text: string,
  options: Record<string, unknown> | undefined,
  fallback: (() => Promise<void>) | null,
): Promise<void> {
  const prepared = await resolvePreparedTarget(page, state, steps, rawLocator, {
    requireVisible: true,
    requireEnabled: true,
    requireEditable: true,
    force: Boolean(options?.force),
    position: extractPosition(options?.position),
  });
  if (!prepared) {
    if (fallback) {
      await fallback();
    }
    return;
  }
  if (options?.trial) {
    return;
  }
  await clickPointHuman(state, prepared.x, prepared.y);
  await typeTextHuman(state, text, extractDelay(options));
}

async function pressTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  key: string,
  options: Record<string, unknown> | undefined,
  fallback: (() => Promise<void>) | null,
): Promise<void> {
  const prepared = await resolvePreparedTarget(page, state, steps, rawLocator, {
    requireVisible: true,
    requireEnabled: true,
    force: Boolean(options?.force),
    position: extractPosition(options?.position),
  });
  if (!prepared) {
    if (fallback) {
      await fallback();
    }
    return;
  }
  if (options?.trial) {
    return;
  }
  await clickPointHuman(state, prepared.x, prepared.y);
  await keyboardPressHuman(state, key, extractDelay(options));
}

async function setCheckedTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  desired: boolean,
  options: Record<string, unknown> | undefined,
  fallback: (() => Promise<void>) | null,
): Promise<void> {
  const prepared = await resolvePreparedTarget(page, state, steps, rawLocator, {
    requireVisible: true,
    requireEnabled: true,
    force: Boolean(options?.force),
    position: extractPosition(options?.position),
  });
  if (!prepared) {
    if (fallback) {
      await fallback();
    }
    return;
  }
  if (options?.trial) {
    return;
  }
  if (Boolean(prepared.info.checked) === desired) {
    return;
  }
  await clickPointHuman(state, prepared.x, prepared.y);
}

function normalizeSelectSpec(
  value: unknown,
  options?: Record<string, unknown>,
): SelectOptionSpec {
  const values: string[] = [];
  const labels: string[] = [];
  const indices: number[] = [];

  const consumeLabels = (item: unknown): void => {
    if (item === null || item === undefined) {
      return;
    }
    if (Array.isArray(item)) {
      for (const sub of item) {
        consumeLabels(sub);
      }
      return;
    }
    labels.push(String(item));
  };
  const consumeIndices = (item: unknown): void => {
    if (item === null || item === undefined) {
      return;
    }
    if (Array.isArray(item)) {
      for (const sub of item) {
        consumeIndices(sub);
      }
      return;
    }
    const num = typeof item === "number" ? item : Number(item);
    if (Number.isInteger(num)) {
      indices.push(num);
    }
  };
  const consumeAny = (item: unknown): void => {
    if (item === null || item === undefined) {
      return;
    }
    if (Array.isArray(item)) {
      for (const sub of item) {
        consumeAny(sub);
      }
      return;
    }
    if (typeof item === "string") {
      values.push(item);
      return;
    }
    if (typeof item === "number" && Number.isInteger(item)) {
      indices.push(item);
      return;
    }
    if (typeof item === "object") {
      const obj = item as Record<string, unknown>;
      if ("value" in obj) {
        consumeAny(obj.value);
      }
      if ("label" in obj) {
        consumeLabels(obj.label);
      }
      if ("index" in obj) {
        consumeIndices(obj.index);
      }
    }
  };

  consumeAny(value);
  if (options) {
    if ("value" in options) {
      consumeAny(options.value);
    }
    if ("values" in options) {
      consumeAny(options.values);
    }
    if ("label" in options) {
      consumeLabels(options.label);
    }
    if ("labels" in options) {
      consumeLabels(options.labels);
    }
    if ("index" in options) {
      consumeIndices(options.index);
    }
    if ("indices" in options) {
      consumeIndices(options.indices);
    }
  }
  return { values, labels, indices };
}

function normalizeSelectResult(result: unknown): string[] {
  if (result === null || result === undefined) {
    return [];
  }
  if (Array.isArray(result)) {
    return result.map((item) => String(item));
  }
  if (typeof result === "string") {
    return [result];
  }
  return [];
}

async function selectOptionTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike | null,
  values: unknown,
  options: Record<string, unknown> | undefined,
  fallback: (() => Promise<unknown>) | null,
): Promise<string[]> {
  const prepared = await resolvePreparedTarget(page, state, steps, rawLocator, {
    requireVisible: true,
    requireEnabled: true,
    force: Boolean(options?.force),
    position: extractPosition(options?.position),
  });
  if (!prepared) {
    if (fallback) {
      return normalizeSelectResult(await fallback());
    }
    return [];
  }
  await clickPointHuman(state, prepared.x, prepared.y);
  const spec = normalizeSelectSpec(values, options);
  if (prepared.world) {
    const res: SelectOptionResult = await prepared.world.selectOption(steps, spec);
    if (res && typeof res === "object") {
      if (typeof res.error === "string") {
        throw new Error(res.error);
      }
      if (Array.isArray(res.values)) {
        await keyboardPressHuman(state, "Escape");
        return res.values.map((item) => String(item));
      }
    }
  }
  if (rawLocator && typeof rawLocator.selectOption === "function") {
    return normalizeSelectResult(await rawLocator.selectOption(values, options));
  }
  return [];
}

async function dragAndDropTarget(
  page: PlaywrightPageLike,
  state: PageHumanState,
  source: string,
  target: string,
  options: Record<string, unknown> | undefined,
  rawSource: PlaywrightLocatorLike | null,
  rawTarget: PlaywrightLocatorLike | null,
  fallback: (() => Promise<void>) | null,
): Promise<void> {
  const force = Boolean(options?.force);
  const srcSteps: SelectorStep[] = [{ selector: source }];
  const dstSteps: SelectorStep[] = [{ selector: target }];
  const src = await resolvePreparedTarget(page, state, srcSteps, rawSource, {
    requireVisible: true,
    requireEnabled: true,
    force,
    position: extractPosition(options?.sourcePosition),
  });
  const dst = await resolvePreparedTarget(page, state, dstSteps, rawTarget, {
    requireVisible: true,
    requireEnabled: false,
    force,
    position: extractPosition(options?.targetPosition),
  });
  if (!src || !dst) {
    if (fallback) {
      await fallback();
    }
    return;
  }
  if (options?.trial) {
    return;
  }
  await moveCursorHuman(state, src.x, src.y);
  const timing = planClickTiming({ cfg: state.cfg, rng: state.rng });
  await waitDelay(timing.aimDelayMs, state.timeScale, state.sleep);
  await dispatchMouseButton(state, "mousePressed", src.x, src.y, "left", 1);
  await waitDelay(
    state.rng.uniform(50, 140),
    state.timeScale,
    state.sleep,
  );
  await moveCursorHuman(state, dst.x, dst.y, 1);
  await waitDelay(
    state.rng.uniform(50, 140),
    state.timeScale,
    state.sleep,
  );
  await dispatchMouseButton(state, "mouseReleased", dst.x, dst.y, "left", 1);
}

function hasTextFromOptions(options?: Record<string, unknown>): string | null {
  if (!options) {
    return null;
  }
  const raw = options.hasText ?? options.has_text;
  if (typeof raw === "string") {
    return raw;
  }
  if (raw instanceof RegExp) {
    return raw.source;
  }
  return null;
}

function makeSelectorStep(
  selector: string,
  options?: Record<string, unknown>,
): SelectorStep {
  const hasText = hasTextFromOptions(options);
  const step: SelectorStep = { selector };
  if (hasText !== null) {
    step.hasText = hasText;
  }
  return step;
}

function makeFilterStep(options?: Record<string, unknown>): SelectorStep {
  const hasText = hasTextFromOptions(options);
  return hasText !== null ? { hasText } : {};
}

function wrapLocator(
  page: PlaywrightPageLike,
  state: PageHumanState,
  steps: readonly SelectorStep[],
  rawLocator: PlaywrightLocatorLike,
): PlaywrightLocatorLike {
  const target = rawLocator as unknown as Record<PropertyKey, unknown>;
  const getRawMethod = (
    name: string,
  ): ((...args: unknown[]) => unknown) | null => {
    const value = Reflect.get(rawLocator as object, name, rawLocator as object);
    if (typeof value === "function") {
      return (value as (...args: unknown[]) => unknown).bind(rawLocator);
    }
    return null;
  };

  const proxy = new Proxy(rawLocator as object, {
    get(_obj, prop) {
      if (prop === "locator") {
        return (selector: string, opts?: Record<string, unknown>) => {
          const rawChild = getRawMethod("locator");
          const sub = rawChild
            ? (rawChild(selector, opts) as PlaywrightLocatorLike)
            : rawLocator;
          return wrapLocator(page, state, [...steps, makeSelectorStep(selector, opts)], sub);
        };
      }
      if (prop === "first") {
        return () => {
          const rawFirst = Reflect.get(rawLocator as object, "first", rawLocator as object);
          let sub: PlaywrightLocatorLike;
          if (typeof rawFirst === "function") {
            sub = (rawFirst as () => PlaywrightLocatorLike).call(rawLocator);
          } else if (rawFirst && typeof rawFirst === "object") {
            sub = rawFirst as PlaywrightLocatorLike;
          } else {
            sub = rawLocator;
          }
          return wrapLocator(page, state, [...steps, { nth: 0 }], sub);
        };
      }
      if (prop === "last") {
        return () => {
          const rawLast = Reflect.get(rawLocator as object, "last", rawLocator as object);
          let sub: PlaywrightLocatorLike;
          if (typeof rawLast === "function") {
            sub = (rawLast as () => PlaywrightLocatorLike).call(rawLocator);
          } else if (rawLast && typeof rawLast === "object") {
            sub = rawLast as PlaywrightLocatorLike;
          } else {
            sub = rawLocator;
          }
          return wrapLocator(page, state, [...steps, { nth: -1 }], sub);
        };
      }
      if (prop === "nth") {
        return (index: number) => {
          const rawNth = getRawMethod("nth");
          const sub = rawNth
            ? (rawNth(index) as PlaywrightLocatorLike)
            : rawLocator;
          return wrapLocator(
            page,
            state,
            [...steps, { nth: Math.trunc(Number(index)) }],
            sub,
          );
        };
      }
      if (prop === "filter") {
        return (opts?: Record<string, unknown>) => {
          const rawFilter = getRawMethod("filter");
          const sub = rawFilter
            ? (rawFilter(opts) as PlaywrightLocatorLike)
            : rawLocator;
          return wrapLocator(page, state, [...steps, makeFilterStep(opts)], sub);
        };
      }
      if (prop === "click") {
        return async (opts?: Record<string, unknown>) => {
          const rawClick = getRawMethod("click");
          await clickTarget(
            page,
            state,
            steps,
            rawLocator,
            opts,
            rawClick ? async () => await (rawClick(opts) as Promise<void>) : null,
          );
        };
      }
      if (prop === "dblclick") {
        return async (opts?: Record<string, unknown>) => {
          const rawDblclick = getRawMethod("dblclick");
          await clickTarget(
            page,
            state,
            steps,
            rawLocator,
            opts,
            rawDblclick
              ? async () => await (rawDblclick(opts) as Promise<void>)
              : null,
            2,
          );
        };
      }
      if (prop === "hover") {
        return async (opts?: Record<string, unknown>) => {
          const rawHover = getRawMethod("hover");
          await hoverTarget(
            page,
            state,
            steps,
            rawLocator,
            opts,
            rawHover ? async () => await (rawHover(opts) as Promise<void>) : null,
          );
        };
      }
      if (prop === "fill") {
        return async (value: string, opts?: Record<string, unknown>) => {
          const rawFill = getRawMethod("fill");
          await fillTarget(
            page,
            state,
            steps,
            rawLocator,
            value,
            opts,
            rawFill
              ? async () => await (rawFill(value, opts) as Promise<void>)
              : null,
          );
        };
      }
      if (prop === "type") {
        return async (text: string, opts?: Record<string, unknown>) => {
          const rawType = getRawMethod("type");
          await typeTarget(
            page,
            state,
            steps,
            rawLocator,
            text,
            opts,
            rawType
              ? async () => await (rawType(text, opts) as Promise<void>)
              : null,
          );
        };
      }
      if (prop === "pressSequentially") {
        return async (text: string, opts?: Record<string, unknown>) => {
          const rawPressSeq = getRawMethod("pressSequentially");
          await typeTarget(
            page,
            state,
            steps,
            rawLocator,
            text,
            opts,
            rawPressSeq
              ? async () => await (rawPressSeq(text, opts) as Promise<void>)
              : null,
          );
        };
      }
      if (prop === "press") {
        return async (key: string, opts?: Record<string, unknown>) => {
          const rawPress = getRawMethod("press");
          await pressTarget(
            page,
            state,
            steps,
            rawLocator,
            key,
            opts,
            rawPress
              ? async () => await (rawPress(key, opts) as Promise<void>)
              : null,
          );
        };
      }
      if (prop === "check") {
        return async (opts?: Record<string, unknown>) => {
          const rawCheck = getRawMethod("check");
          await setCheckedTarget(
            page,
            state,
            steps,
            rawLocator,
            true,
            opts,
            rawCheck ? async () => await (rawCheck(opts) as Promise<void>) : null,
          );
        };
      }
      if (prop === "uncheck") {
        return async (opts?: Record<string, unknown>) => {
          const rawUncheck = getRawMethod("uncheck");
          await setCheckedTarget(
            page,
            state,
            steps,
            rawLocator,
            false,
            opts,
            rawUncheck
              ? async () => await (rawUncheck(opts) as Promise<void>)
              : null,
          );
        };
      }
      if (prop === "selectOption") {
        return async (values?: unknown, opts?: Record<string, unknown>) => {
          const rawSelect = getRawMethod("selectOption");
          return await selectOptionTarget(
            page,
            state,
            steps,
            rawLocator,
            values,
            opts,
            rawSelect ? async () => await rawSelect(values, opts) : null,
          );
        };
      }
      if (prop === "boundingBox") {
        return async (opts?: Record<string, unknown>) => {
          const rawBox = getRawMethod("boundingBox");
          if (rawBox) {
            return await rawBox(opts);
          }
          const world = await ensureIsolatedWorld(page, state);
          if (world) {
            const info = await world.resolveTarget(steps);
            return info.rect;
          }
          return null;
        };
      }
      if (prop === "scrollIntoViewIfNeeded") {
        return async (opts?: Record<string, unknown>) => {
          const rawScroll = getRawMethod("scrollIntoViewIfNeeded");
          if (rawScroll) {
            return await rawScroll(opts);
          }
          return undefined;
        };
      }
      const value = Reflect.get(target, prop, rawLocator as object);
      if (typeof value === "function") {
        return (value as (...args: unknown[]) => unknown).bind(rawLocator);
      }
      return value;
    },
  });
  return proxy as unknown as PlaywrightLocatorLike;
}

/**
 * Patch a Playwright Page in-place with isolated-world target resolution and
 * humanized mouse, keyboard, wheel, and locator interactions.
 */
export function humanizePage<T extends object>(
  pageObj: T,
  options?: HumanRuntimeOptions,
): T {
  if (PATCHED_PAGES.has(pageObj)) {
    return pageObj;
  }
  const page = pageObj as unknown as PlaywrightPageLike;
  const cfg = resolveHumanConfig(options?.preset, options?.config);
  const rng = createRng(options?.seed);
  const state: PageHumanState = {
    page,
    cursor: [0, 0],
    cursorInitialized: false,
    world: null,
    worldInitAttempted: false,
    platform: null,
    cfg,
    rng,
    timeScale: options?.timeScale ?? 1.0,
    sleep: options?.sleep ?? true,
    rawMouseMove: page.mouse.move.bind(page.mouse),
    rawMouseDown: page.mouse.down.bind(page.mouse),
    rawMouseUp: page.mouse.up.bind(page.mouse),
    rawMouseWheel: page.mouse.wheel.bind(page.mouse),
    rawKeyboardDown: page.keyboard.down.bind(page.keyboard),
    rawKeyboardUp: page.keyboard.up.bind(page.keyboard),
    rawKeyboardPress: page.keyboard.press.bind(page.keyboard),
    rawKeyboardInsertText: page.keyboard.insertText?.bind(page.keyboard),
  };
  PATCHED_PAGES.set(pageObj, state);

  if (typeof page.on === "function") {
    page.on("framenavigated", (...args: unknown[]) => {
      const frame = args[0];
      const isMainFrame =
        !frame ||
        typeof page.mainFrame !== "function" ||
        frame === page.mainFrame();
      if (isMainFrame) {
        state.world?.invalidate();
        state.platform = null;
      }
    });
  }

  const origClick = page.click.bind(page);
  const origDblClick = page.dblclick?.bind(page);
  const origHover = page.hover?.bind(page);
  const origFill = page.fill?.bind(page);
  const origType = page.type?.bind(page);
  const origPress = page.press?.bind(page);
  const origCheck = page.check?.bind(page);
  const origUncheck = page.uncheck?.bind(page);
  const origSelectOption = page.selectOption?.bind(page);
  const origDragAndDrop = page.dragAndDrop?.bind(page);
  const origLocator = page.locator?.bind(page);
  const origGoto = page.goto?.bind(page);

  const rawLocatorFor = (selector: string): PlaywrightLocatorLike | null => {
    if (typeof origLocator !== "function") {
      return null;
    }
    try {
      return origLocator(selector) ?? null;
    } catch {
      return null;
    }
  };

  page.mouse.move = async (x: number, y: number) => {
    await moveCursorHuman(state, x, y);
  };

  page.mouse.click = async (
    x: number,
    y: number,
    clickOpts?: Record<string, unknown>,
  ) => {
    await clickPointHuman(state, x, y, {
      button: extractButton(clickOpts),
      clickCount: extractClickCount(clickOpts),
      delay: extractDelay(clickOpts),
      modifiers: extractModifiers(clickOpts),
    });
  };

  page.mouse.wheel = async (deltaX: number, deltaY: number) => {
    await wheelHuman(state, deltaX, deltaY);
  };

  page.keyboard.type = async (text: string) => {
    await typeTextHuman(state, text);
  };

  page.keyboard.press = async (key: string, pressOpts?: Record<string, unknown>) => {
    await keyboardPressHuman(state, key, extractDelay(pressOpts));
  };

  page.click = async (selector: string, clickOpts?: Record<string, unknown>) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await clickTarget(
      page,
      state,
      steps,
      rawLocator,
      clickOpts,
      async () => await origClick(selector, clickOpts),
    );
  };

  page.dblclick = async (
    selector: string,
    clickOpts?: Record<string, unknown>,
  ) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await clickTarget(
      page,
      state,
      steps,
      rawLocator,
      clickOpts,
      origDblClick
        ? async () => await origDblClick(selector, clickOpts)
        : null,
      2,
    );
  };

  page.hover = async (selector: string, hoverOpts?: Record<string, unknown>) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await hoverTarget(
      page,
      state,
      steps,
      rawLocator,
      hoverOpts,
      origHover ? async () => await origHover(selector, hoverOpts) : null,
    );
  };

  page.fill = async (
    selector: string,
    value: string,
    fillOpts?: Record<string, unknown>,
  ) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await fillTarget(
      page,
      state,
      steps,
      rawLocator,
      value,
      fillOpts,
      origFill
        ? async () => await origFill(selector, value, fillOpts)
        : null,
    );
  };

  page.type = async (
    selector: string,
    text: string,
    typeOpts?: Record<string, unknown>,
  ) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await typeTarget(
      page,
      state,
      steps,
      rawLocator,
      text,
      typeOpts,
      origType ? async () => await origType(selector, text, typeOpts) : null,
    );
  };

  page.press = async (
    selector: string,
    key: string,
    pressOpts?: Record<string, unknown>,
  ) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await pressTarget(
      page,
      state,
      steps,
      rawLocator,
      key,
      pressOpts,
      origPress
        ? async () => await origPress(selector, key, pressOpts)
        : null,
    );
  };

  page.check = async (selector: string, checkOpts?: Record<string, unknown>) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await setCheckedTarget(
      page,
      state,
      steps,
      rawLocator,
      true,
      checkOpts,
      origCheck ? async () => await origCheck(selector, checkOpts) : null,
    );
  };

  page.uncheck = async (
    selector: string,
    checkOpts?: Record<string, unknown>,
  ) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    await setCheckedTarget(
      page,
      state,
      steps,
      rawLocator,
      false,
      checkOpts,
      origUncheck ? async () => await origUncheck(selector, checkOpts) : null,
    );
  };

  page.selectOption = async (
    selector: string,
    values?: unknown,
    selectOpts?: Record<string, unknown>,
  ) => {
    const steps: SelectorStep[] = [{ selector }];
    const rawLocator = rawLocatorFor(selector);
    return await selectOptionTarget(
      page,
      state,
      steps,
      rawLocator,
      values,
      selectOpts,
      origSelectOption
        ? async () => await origSelectOption(selector, values, selectOpts)
        : null,
    );
  };

  page.dragAndDrop = async (
    source: string,
    target: string,
    dragOpts?: Record<string, unknown>,
  ) => {
    await dragAndDropTarget(
      page,
      state,
      source,
      target,
      dragOpts,
      rawLocatorFor(source),
      rawLocatorFor(target),
      origDragAndDrop
        ? async () => await origDragAndDrop(source, target, dragOpts)
        : null,
    );
  };

  if (origLocator) {
    page.locator = (selector: string, locOpts?: Record<string, unknown>) => {
      const rawLoc = origLocator(selector, locOpts);
      return wrapLocator(
        page,
        state,
        [makeSelectorStep(selector, locOpts)],
        rawLoc,
      );
    };
  }

  if (origGoto) {
    page.goto = async (url: string, gotoOpts?: Record<string, unknown>) => {
      state.world?.invalidate();
      state.platform = null;
      try {
        return await origGoto(url, gotoOpts);
      } finally {
        state.world?.invalidate();
        state.platform = null;
      }
    };
  }

  return pageObj;
}

/** Patch a Playwright BrowserContext so existing and newly created pages are humanized. */
export function humanizeContext<T extends object>(
  contextObj: T,
  options?: HumanRuntimeOptions,
): T {
  if (PATCHED_CONTEXTS.has(contextObj)) {
    return contextObj;
  }
  PATCHED_CONTEXTS.add(contextObj);
  const ctx = contextObj as unknown as PlaywrightContextLike;

  if (typeof ctx.pages === "function") {
    for (const page of ctx.pages()) {
      humanizePage(page as unknown as object, options);
    }
  }

  const origNewPage = ctx.newPage.bind(ctx);
  ctx.newPage = async () => {
    const page = await origNewPage();
    return humanizePage(page as unknown as object, options) as unknown as PlaywrightPageLike;
  };

  if (typeof ctx.on === "function") {
    ctx.on("page", (page) => {
      humanizePage(page as unknown as object, options);
    });
  }

  return contextObj;
}

/** Patch a Playwright Browser so all contexts and pages are humanized automatically. */
export function humanizeBrowser<T extends object>(
  browserObj: T,
  options?: HumanRuntimeOptions,
): T {
  if (PATCHED_BROWSERS.has(browserObj)) {
    return browserObj;
  }
  PATCHED_BROWSERS.add(browserObj);
  const browser = browserObj as unknown as PlaywrightBrowserLike;

  if (typeof browser.contexts === "function") {
    for (const ctx of browser.contexts()) {
      humanizeContext(ctx as unknown as object, options);
    }
  }

  if (typeof browser.newContext === "function") {
    const origNewContext = browser.newContext.bind(browser);
    browser.newContext = async (ctxOpts?: Record<string, unknown>) => {
      const nextOpts: Record<string, unknown> = ctxOpts ? { ...ctxOpts } : {};
      if (!("viewport" in nextOpts)) {
        nextOpts.viewport = null;
      }
      const ctx = await origNewContext(nextOpts);
      return humanizeContext(
        ctx as unknown as object,
        options,
      ) as unknown as PlaywrightContextLike;
    };
  }

  if (typeof browser.newPage === "function") {
    const origNewPage = browser.newPage.bind(browser);
    browser.newPage = async (pageOpts?: Record<string, unknown>) => {
      const nextOpts: Record<string, unknown> = pageOpts ? { ...pageOpts } : {};
      if (!("viewport" in nextOpts)) {
        nextOpts.viewport = null;
      }
      const page = await origNewPage(nextOpts);
      return humanizePage(
        page as unknown as object,
        options,
      ) as unknown as PlaywrightPageLike;
    };
  }

  return browserObj;
}
