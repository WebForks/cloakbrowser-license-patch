/**
 * Puppeteer Page / Browser humanization patcher with CDP isolated-world target
 * inspection and Bezier/log-normal/notched-wheel input dispatch.
 */

import type {
  BoundingBox,
  CdpSessionLike,
  HumanConfig,
  HumanRuntimeOptions,
  KeyEvent,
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
  type SelectorStep,
} from "./world.ts";

interface PuppeteerMouseLike {
  move(x: number, y: number, options?: Record<string, unknown>): Promise<void>;
  down(options?: Record<string, unknown>): Promise<void>;
  up(options?: Record<string, unknown>): Promise<void>;
  click(x: number, y: number, options?: Record<string, unknown>): Promise<void>;
  wheel(options?: { deltaX?: number; deltaY?: number }): Promise<void>;
}

interface PuppeteerKeyboardLike {
  down(key: string, options?: Record<string, unknown>): Promise<void>;
  up(key: string): Promise<void>;
  type(text: string, options?: Record<string, unknown>): Promise<void>;
  sendCharacter?(char: string): Promise<void>;
  press?(key: string, options?: Record<string, unknown>): Promise<void>;
}

interface PuppeteerPageLike {
  mouse: PuppeteerMouseLike;
  keyboard: PuppeteerKeyboardLike;
  click(selector: string, options?: Record<string, unknown>): Promise<void>;
  hover?(selector: string, options?: Record<string, unknown>): Promise<void>;
  type?(selector: string, text: string, options?: Record<string, unknown>): Promise<void>;
  createCDPSession?(): Promise<CdpSessionLike>;
  $?(selector: string): Promise<{ boundingBox?(): Promise<BoundingBox | null> } | null>;
}

interface PuppeteerBrowserLike {
  newPage(): Promise<PuppeteerPageLike>;
  pages?(): Promise<PuppeteerPageLike[]>;
  on?(
    event: string,
    listener: (target: { page?(): Promise<PuppeteerPageLike | null> }) => void,
  ): void;
}

interface PuppeteerHumanState {
  page: PuppeteerPageLike;
  cursor: Point2D;
  cursorInitialized: boolean;
  world: IsolatedWorld | null;
  worldInitAttempted: boolean;
  platform: string | null;
  cfg: HumanConfig;
  rng: HumanRng;
  timeScale: number;
  sleep: boolean;
  rawMouseMove: PuppeteerMouseLike["move"];
  rawMouseDown: PuppeteerMouseLike["down"];
  rawMouseUp: PuppeteerMouseLike["up"];
  rawMouseWheel: PuppeteerMouseLike["wheel"];
  rawKeyboardDown: PuppeteerKeyboardLike["down"];
  rawKeyboardUp: PuppeteerKeyboardLike["up"];
  rawKeyboardPress?: PuppeteerKeyboardLike["press"];
  rawSendCharacter?: PuppeteerKeyboardLike["sendCharacter"];
}

interface ActionabilityOptions {
  requireVisible?: boolean;
  requireEnabled?: boolean;
  requireEditable?: boolean;
  force?: boolean;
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

const PATCHED_PUPPETEER_PAGES = new WeakMap<object, PuppeteerHumanState>();
const PATCHED_PUPPETEER_BROWSERS = new WeakSet<object>();

async function ensurePuppeteerWorld(
  page: PuppeteerPageLike,
  state: PuppeteerHumanState,
): Promise<IsolatedWorld | null> {
  if (state.world) {
    return state.world;
  }
  if (state.worldInitAttempted) {
    return null;
  }
  state.worldInitAttempted = true;
  try {
    if (typeof page.createCDPSession === "function") {
      const cdp = await page.createCDPSession();
      state.world = new IsolatedWorld(cdp);
      return state.world;
    }
  } catch {
    // Graceful fallback if CDP session is unavailable.
  }
  return null;
}

async function tryCdpSend(
  state: PuppeteerHumanState,
  method: string,
  params: Record<string, unknown>,
): Promise<boolean> {
  const world = state.world ?? (await ensurePuppeteerWorld(state.page, state));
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

async function isMacPlatform(state: PuppeteerHumanState): Promise<boolean> {
  if (state.platform === null) {
    const world = state.world ?? (await ensurePuppeteerWorld(state.page, state));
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
  state: PuppeteerHumanState,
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
  state: PuppeteerHumanState,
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
  state: PuppeteerHumanState,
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
    await state.rawMouseWheel({ deltaX, deltaY });
  }
}

function isNonAsciiText(ev: KeyEvent): boolean {
  const hasNonAsciiText = ev.text.length > 0 && /[^\x00-\x7f]/.test(ev.text);
  const hasNonAsciiKey = ev.key.length === 1 && /[^\x00-\x7f]/.test(ev.key);
  return hasNonAsciiText || hasNonAsciiKey;
}

async function dispatchKeyEvent(
  state: PuppeteerHumanState,
  ev: KeyEvent,
  extraModifiers = 0,
): Promise<void> {
  if (isNonAsciiText(ev)) {
    if (ev.action === "down") {
      const txt = ev.text || ev.key;
      const ok = await tryCdpSend(state, "Input.insertText", { text: txt });
      if (!ok) {
        if (state.rawSendCharacter) {
          await state.rawSendCharacter(txt);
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
        if (state.rawSendCharacter) {
          await state.rawSendCharacter(ev.text || ev.key);
        } else {
          await state.rawKeyboardDown(
            ev.key,
            ev.text ? { text: ev.text } : undefined,
          );
        }
      } else if (!state.rawSendCharacter) {
        await state.rawKeyboardUp(ev.key);
      }
    } else if (ev.action === "down") {
      await state.rawKeyboardDown(
        ev.key,
        ev.text ? { text: ev.text } : undefined,
      );
    } else {
      await state.rawKeyboardUp(ev.key);
    }
  }
}

async function modifierDown(
  state: PuppeteerHumanState,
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
  state: PuppeteerHumanState,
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
  state: PuppeteerHumanState,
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

async function ensureCursor(state: PuppeteerHumanState): Promise<void> {
  if (state.cursorInitialized) {
    return;
  }
  const [ix, iy] = pickInitialCursorPoint(state.rng);
  state.cursor = [ix, iy];
  await dispatchMouseMove(state, ix, iy, 0);
  state.cursorInitialized = true;
}

async function movePuppeteerMouse(
  state: PuppeteerHumanState,
  x: number,
  y: number,
  buttons = 0,
): Promise<void> {
  await ensureCursor(state);
  const pathPoints = planMouseMove(state.cursor, [x, y], {
    cfg: state.cfg,
    rng: state.rng,
  });
  for (const pt of pathPoints) {
    await waitDelay(pt.delayMs, state.timeScale, state.sleep);
    await dispatchMouseMove(state, pt.x, pt.y, buttons);
    state.cursor = [pt.x, pt.y];
  }
  state.cursor = [x, y];
}

async function wheelPuppeteerMouse(
  state: PuppeteerHumanState,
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

async function clickPuppeteerPoint(
  state: PuppeteerHumanState,
  x: number,
  y: number,
  options?: {
    button?: string;
    count?: number;
    clickCount?: number;
    delay?: number;
    modifiers?: string[];
  },
): Promise<void> {
  const button = options?.button ?? "left";
  const clicks = Math.max(
    1,
    Math.trunc(options?.count ?? options?.clickCount ?? 1),
  );
  await movePuppeteerMouse(state, x, y);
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

async function typePuppeteerText(
  state: PuppeteerHumanState,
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

function candidatesForInfo(
  info: ElementTargetInfo,
  rng: HumanRng,
): Point2D[] {
  const rect = info.rect;
  if (!rect) {
    return [];
  }
  const box = visibleRect(rect, info.viewport);
  return pickCandidatePoints(box, {
    rng,
    isInput: Boolean(info.isInput ?? info.editable),
    maxAttempts: 6,
  });
}

async function resolvePuppeteerTarget(
  page: PuppeteerPageLike,
  state: PuppeteerHumanState,
  selector: string,
  options: ActionabilityOptions,
): Promise<PreparedTarget | null> {
  const steps: SelectorStep[] = [{ selector }];
  const desc = describeSelectorSteps(steps);
  const world = await ensurePuppeteerWorld(page, state);
  if (world) {
    let info = await world.resolveTarget(steps);
    checkActionability(info, desc, options);
    if (!options.force) {
      for (let round = 0; round < 3; round += 1) {
        if (!info.found || !info.visible || info.inViewport || !info.rect) {
          break;
        }
        const delta = world.computeScrollDelta(info);
        if (delta === 0) {
          break;
        }
        const beforeY = info.rect.y;
        await wheelPuppeteerMouse(state, 0, delta);
        const updated = await world.resolveTarget(steps);
        if (!updated.found) {
          break;
        }
        info = updated;
        if (Math.abs((updated.rect?.y ?? beforeY) - beforeY) < 1) {
          break;
        }
      }
      checkActionability(info, desc, options);
    }
    const candidates = candidatesForInfo(info, state.rng);
    const first = candidates[0];
    if (!first) {
      throw new Error(`Element has no clickable interior point: ${desc}`);
    }
    if (options.force) {
      return { info, x: first[0], y: first[1], world };
    }
    for (const [px, py] of candidates) {
      const hit = await world.hitTest(px, py, selector);
      if (hit) {
        return { info, x: px, y: py, world };
      }
    }
    throw new Error(
      `Element ${desc} is occluded by another element (all hit-target candidates failed)`,
    );
  }

  if (typeof page.$ === "function") {
    const handle = await page.$(selector);
    if (handle && typeof handle.boundingBox === "function") {
      const box = await handle.boundingBox();
      if (box) {
        const info: ElementTargetInfo = {
          found: true,
          visible: true,
          editable: true,
          enabled: true,
          checked: false,
          isInput: false,
          inputType: "",
          inViewport: true,
          centerHit: true,
          tagName: "",
          rect: box,
          viewport: { width: 1280, height: 720 },
        };
        checkActionability(info, desc, options);
        const candidates = candidatesForInfo(info, state.rng);
        const first = candidates[0];
        if (first) {
          return { info, x: first[0], y: first[1], world: null };
        }
      }
    }
  }
  return null;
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

function extractDelay(options?: Record<string, unknown>): number | undefined {
  return typeof options?.delay === "number" ? options.delay : undefined;
}

function extractModifiers(options?: Record<string, unknown>): string[] {
  const raw = options?.modifiers;
  if (!Array.isArray(raw)) {
    return [];
  }
  return raw.filter((item): item is string => typeof item === "string");
}

/** Patch a Puppeteer Page in-place with isolated-world target inspection and human input. */
export function humanizePuppeteerPage<T extends object>(
  pageObj: T,
  options?: HumanRuntimeOptions,
): T {
  if (PATCHED_PUPPETEER_PAGES.has(pageObj)) {
    return pageObj;
  }
  const page = pageObj as unknown as PuppeteerPageLike;
  const cfg = resolveHumanConfig(options?.preset, options?.config);
  const rng = createRng(options?.seed);

  const state: PuppeteerHumanState = {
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
    rawKeyboardPress: page.keyboard.press?.bind(page.keyboard),
    rawSendCharacter: page.keyboard.sendCharacter?.bind(page.keyboard),
  };
  PATCHED_PUPPETEER_PAGES.set(pageObj, state);

  const origClick = page.click.bind(page);
  const origHover = page.hover?.bind(page);
  const origType = page.type?.bind(page);

  page.mouse.move = async (x: number, y: number) => {
    await movePuppeteerMouse(state, x, y);
  };

  page.mouse.click = async (
    x: number,
    y: number,
    clickOpts?: Record<string, unknown>,
  ) => {
    await clickPuppeteerPoint(state, x, y, {
      button: extractButton(clickOpts),
      count: typeof clickOpts?.count === "number" ? clickOpts.count : undefined,
      clickCount: extractClickCount(clickOpts),
      delay: extractDelay(clickOpts),
      modifiers: extractModifiers(clickOpts),
    });
  };

  page.mouse.wheel = async (wheelOpts?: { deltaX?: number; deltaY?: number }) => {
    await wheelPuppeteerMouse(
      state,
      wheelOpts?.deltaX ?? 0,
      wheelOpts?.deltaY ?? 0,
    );
  };

  page.keyboard.type = async (text: string, typeOpts?: Record<string, unknown>) => {
    await typePuppeteerText(state, text, extractDelay(typeOpts));
  };

  page.keyboard.press = async (
    key: string,
    pressOpts?: Record<string, unknown>,
  ) => {
    await keyboardPressHuman(state, key, extractDelay(pressOpts));
  };

  page.click = async (selector: string, clickOpts?: Record<string, unknown>) => {
    const prepared = await resolvePuppeteerTarget(page, state, selector, {
      requireVisible: true,
      requireEnabled: true,
      force: Boolean(clickOpts?.force),
    });
    if (!prepared) {
      return await origClick(selector, clickOpts);
    }
    if (clickOpts?.trial) {
      return;
    }
    await clickPuppeteerPoint(state, prepared.x, prepared.y, {
      button: extractButton(clickOpts),
      count: typeof clickOpts?.count === "number" ? clickOpts.count : undefined,
      clickCount: extractClickCount(clickOpts),
      delay: extractDelay(clickOpts),
      modifiers: extractModifiers(clickOpts),
    });
  };

  page.hover = async (
    selector: string,
    hoverOpts?: Record<string, unknown>,
  ) => {
    const prepared = await resolvePuppeteerTarget(page, state, selector, {
      requireVisible: true,
      requireEnabled: false,
      force: Boolean(hoverOpts?.force),
    });
    if (!prepared) {
      if (origHover) {
        return await origHover(selector, hoverOpts);
      }
      return;
    }
    if (hoverOpts?.trial) {
      return;
    }
    await movePuppeteerMouse(state, prepared.x, prepared.y);
  };

  page.type = async (
    selector: string,
    text: string,
    typeOpts?: Record<string, unknown>,
  ) => {
    const prepared = await resolvePuppeteerTarget(page, state, selector, {
      requireVisible: true,
      requireEnabled: true,
      requireEditable: true,
      force: Boolean(typeOpts?.force),
    });
    if (!prepared) {
      if (origType) {
        return await origType(selector, text, typeOpts);
      }
      return;
    }
    if (typeOpts?.trial) {
      return;
    }
    await clickPuppeteerPoint(state, prepared.x, prepared.y);
    await typePuppeteerText(state, text, extractDelay(typeOpts));
  };

  return pageObj;
}

/** Patch a Puppeteer Browser so existing and newly created pages are humanized. */
export async function humanizePuppeteerBrowser<T extends object>(
  browserObj: T,
  options?: HumanRuntimeOptions,
): Promise<T> {
  if (PATCHED_PUPPETEER_BROWSERS.has(browserObj)) {
    return browserObj;
  }
  PATCHED_PUPPETEER_BROWSERS.add(browserObj);
  const browser = browserObj as unknown as PuppeteerBrowserLike;

  if (typeof browser.pages === "function") {
    const pages = await browser.pages();
    for (const page of pages) {
      humanizePuppeteerPage(page as unknown as object, options);
    }
  }

  const origNewPage = browser.newPage.bind(browser);
  browser.newPage = async () => {
    const page = await origNewPage();
    return humanizePuppeteerPage(
      page as unknown as object,
      options,
    ) as unknown as PuppeteerPageLike;
  };

  if (typeof browser.on === "function") {
    browser.on("targetcreated", async (target) => {
      try {
        const page = typeof target.page === "function" ? await target.page() : null;
        if (page) {
          humanizePuppeteerPage(page as unknown as object, options);
        }
      } catch {
        // ignore non-page targets
      }
    });
  }

  return browserObj;
}
