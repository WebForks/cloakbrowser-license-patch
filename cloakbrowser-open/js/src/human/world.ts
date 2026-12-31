/**
 * CDP isolated-world DOM inspection (`Page.createIsolatedWorld`).
 *
 * Evaluates selector bounds, visibility, editability, and `elementFromPoint`
 * hit-target checks inside an anonymous isolated V8 execution context so no
 * scripts, helpers, or properties are ever exposed to the page's main world.
 */

import type { BoundingBox, CdpSessionLike } from "../types.ts";

export interface SelectorStep {
  selector?: string | null;
  nth?: number | null;
  hasText?: string | null;
}

export type SelectorTarget = string | readonly SelectorStep[];

export interface ElementTargetInfo {
  found: boolean;
  visible: boolean;
  editable: boolean;
  inViewport: boolean;
  centerHit: boolean;
  tagName: string;
  rect: BoundingBox | null;
  viewport: { width: number; height: number };
  enabled?: boolean;
  checked?: boolean;
  isInput?: boolean;
  inputType?: string;
}

export interface ViewportMetrics {
  width: number;
  height: number;
  scrollX: number;
  scrollY: number;
}

export interface SelectOptionSpec {
  values?: string[];
  labels?: string[];
  indices?: number[];
}

export interface SelectOptionResult {
  values?: string[];
  error?: string;
}

/** Normalize a selector string or chained locator steps into an ordered step list. */
export function normalizeSelectorSteps(target: SelectorTarget): SelectorStep[] {
  if (typeof target === "string") {
    return [{ selector: target }];
  }
  return target.map((step) => ({ ...step }));
}

/** Build a human-readable description of a selector step chain for error messages. */
export function describeSelectorSteps(target: SelectorTarget): string {
  const steps = normalizeSelectorSteps(target);
  const parts: string[] = [];
  for (const step of steps) {
    if (step.selector !== undefined && step.selector !== null) {
      parts.push(step.selector);
    }
    if (step.hasText !== undefined && step.hasText !== null) {
      parts.push(`filter(hasText=${JSON.stringify(step.hasText)})`);
    }
    if (step.nth !== undefined && step.nth !== null) {
      parts.push(`nth(${step.nth})`);
    }
  }
  return parts.join(" => ") || "<target>";
}

const ISOLATED_HELPERS_JS = `
const NON_TEXT_INPUT_TYPES = new Set([
  "button", "submit", "reset", "checkbox", "radio", "file",
  "image", "range", "color", "hidden"
]);

function querySingle(roots, rawSelector) {
  const sel = String(rawSelector || "").trim();
  if (!sel) return roots;
  const subParts = sel.split(/\\s*>>\\s*/);
  let current = roots;
  for (const part of subParts) {
    const next = [];
    const seen = new Set();
    const push = (el) => {
      if (el && el.nodeType === 1 && !seen.has(el)) {
        seen.add(el);
        next.push(el);
      }
    };
    if (part.startsWith("text=")) {
      const needle = part.slice(5).trim().toLowerCase();
      for (const root of current) {
        const all = root.querySelectorAll ? root.querySelectorAll("*") : [];
        for (const el of all) {
          const txt = (el.textContent || "").trim().toLowerCase();
          if (!txt.includes(needle)) continue;
          let childMatches = false;
          for (const ch of el.children) {
            if ((ch.textContent || "").trim().toLowerCase().includes(needle)) {
              childMatches = true;
              break;
            }
          }
          if (!childMatches) push(el);
        }
      }
    } else if (part.startsWith("xpath=")) {
      const expr = part.slice(6);
      for (const root of current) {
        const doc = root.ownerDocument || root;
        const snap = doc.evaluate(expr, root, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
        for (let i = 0; i < snap.snapshotLength; i++) push(snap.snapshotItem(i));
      }
    } else {
      const css = part.startsWith("css=") ? part.slice(4) : part;
      for (const root of current) {
        if (!root.querySelectorAll) continue;
        for (const el of root.querySelectorAll(css)) push(el);
      }
    }
    current = next;
  }
  return current;
}

function resolveSteps(steps) {
  let nodes = [document];
  for (const step of steps) {
    if (step.selector !== undefined && step.selector !== null) {
      nodes = querySingle(nodes, step.selector);
    }
    if (step.hasText !== undefined && step.hasText !== null) {
      const needle = String(step.hasText).toLowerCase();
      nodes = nodes.filter((el) => (el.textContent || "").toLowerCase().includes(needle));
    }
    if (step.nth !== undefined && step.nth !== null) {
      const idx = step.nth < 0 ? nodes.length + step.nth : step.nth;
      nodes = idx >= 0 && idx < nodes.length ? [nodes[idx]] : [];
    }
  }
  return nodes.filter((n) => n && n.nodeType === 1);
}

function isVisible(el, rect) {
  if (!el || !el.isConnected) return false;
  const st = getComputedStyle(el);
  if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity || "1") === 0) {
    return false;
  }
  return rect.width > 0 && rect.height > 0;
}

function isEnabled(el) {
  if (el.disabled) return false;
  if (el.getAttribute && el.getAttribute("aria-disabled") === "true") return false;
  if (el.closest && el.closest("fieldset:disabled")) return false;
  return true;
}

function isEditable(el) {
  if (!isEnabled(el)) return false;
  if (el.isContentEditable) return true;
  const tag = (el.tagName || "").toLowerCase();
  if (tag === "textarea") return !el.readOnly;
  if (tag === "input") {
    const type = String(el.type || "text").toLowerCase();
    return !NON_TEXT_INPUT_TYPES.has(type) && !el.readOnly;
  }
  return false;
}

function isInputLike(el) {
  if (el.isContentEditable) return true;
  const tag = (el.tagName || "").toLowerCase();
  if (tag === "textarea") return true;
  if (tag === "input") {
    const type = String(el.type || "text").toLowerCase();
    return !NON_TEXT_INPUT_TYPES.has(type);
  }
  return false;
}

function deepElementFromPoint(x, y) {
  let el = document.elementFromPoint(x, y);
  while (el && el.shadowRoot && el.shadowRoot.elementFromPoint) {
    const inner = el.shadowRoot.elementFromPoint(x, y);
    if (!inner || inner === el) break;
    el = inner;
  }
  return el;
}

function describeEl(el) {
  if (!el) return "null";
  let desc = (el.tagName || "node").toLowerCase();
  if (el.id) desc += "#" + el.id;
  if (el.className && typeof el.className === "string") {
    const cls = el.className.trim().split(/\\s+/).filter(Boolean).slice(0, 2);
    if (cls.length) desc += "." + cls.join(".");
  }
  return desc;
}
`;

export class IsolatedWorld {
  readonly cdp: CdpSessionLike;
  frameId: string | null;
  contextId: number | null;
  attachedListeners: boolean;

  constructor(cdp: CdpSessionLike, frameId?: string) {
    this.cdp = cdp;
    this.frameId = frameId ?? null;
    this.contextId = null;
    this.attachedListeners = false;
    this.bindInvalidationEvents();
  }

  private bindInvalidationEvents(): void {
    if (this.attachedListeners || typeof this.cdp.on !== "function") {
      return;
    }
    this.attachedListeners = true;
    this.cdp.on("Runtime.executionContextsCleared", () => {
      this.contextId = null;
    });
    this.cdp.on("Runtime.executionContextDestroyed", (payload: unknown) => {
      const id = (payload as { executionContextId?: number } | undefined)
        ?.executionContextId;
      if (id !== undefined && id === this.contextId) {
        this.contextId = null;
      }
    });
    this.cdp.on("Page.frameNavigated", (payload: unknown) => {
      const navFrameId = (payload as { frame?: { id?: string } } | undefined)
        ?.frame?.id;
      if (!this.frameId || navFrameId === this.frameId) {
        this.contextId = null;
      }
    });
  }

  invalidate(): void {
    this.contextId = null;
  }

  /** Ensure an isolated execution context exists for the target frame. */
  async ensureContextId(): Promise<number> {
    if (this.contextId !== null) {
      return this.contextId;
    }
    let frameId = this.frameId;
    if (!frameId) {
      const tree = await this.cdp.send("Page.getFrameTree");
      const frame = (tree.frameTree as { frame?: { id?: string } } | undefined)
        ?.frame;
      frameId = frame?.id ?? null;
      if (!frameId) {
        throw new Error("Unable to resolve main frameId from Page.getFrameTree");
      }
      this.frameId = frameId;
    }

    const created = await this.cdp.send("Page.createIsolatedWorld", {
      frameId,
      worldName: "",
      grantUniveralAccess: false,
    });
    const ctxId = Number(created.executionContextId);
    if (!Number.isFinite(ctxId) || ctxId <= 0) {
      throw new Error("Page.createIsolatedWorld did not return a valid executionContextId");
    }
    this.contextId = ctxId;
    return ctxId;
  }

  /** Evaluate an expression inside the isolated world and return its JSON value. */
  async evaluate<T>(expression: string): Promise<T> {
    let contextId = await this.ensureContextId();
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        const res = await this.cdp.send("Runtime.evaluate", {
          expression,
          contextId,
          returnByValue: true,
          awaitPromise: false,
          userGesture: false,
        });
        if (res.exceptionDetails) {
          const details = res.exceptionDetails as {
            text?: string;
            exception?: { description?: string };
          };
          const msg =
            details.exception?.description ??
            details.text ??
            "Isolated world evaluation failed";
          throw new Error(msg);
        }
        const resultObj = res.result as { value?: T } | undefined;
        return resultObj?.value as T;
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (
          attempt === 0 &&
          /Cannot find context|Execution context was destroyed|Inspected target navigated|Cannot find default execution context/i.test(
            msg,
          )
        ) {
          this.contextId = null;
          contextId = await this.ensureContextId();
          continue;
        }
        throw err;
      }
    }
    throw new Error("Isolated world evaluation failed after context retry");
  }

  /** Inspect selector geometry, visibility, editability, and actionability state. */
  async resolveTarget(target: SelectorTarget): Promise<ElementTargetInfo> {
    const steps = normalizeSelectorSteps(target);
    const stepsJson = JSON.stringify(steps);
    const expr = `(() => {
      /* cb:query __cbOpenHuman.query */
      ${ISOLATED_HELPERS_JS}
      const steps = ${stepsJson};
      const vw = window.innerWidth || document.documentElement.clientWidth || 0;
      const vh = window.innerHeight || document.documentElement.clientHeight || 0;
      const nodes = resolveSteps(steps);
      if (!nodes.length) {
        return {
          found: false, visible: false, editable: false, enabled: false,
          checked: false, isInput: false, inputType: "", inViewport: false,
          centerHit: false, tagName: "", rect: null,
          viewport: { width: vw, height: vh }
        };
      }
      const el = nodes[0];
      const r = el.getBoundingClientRect();
      const visible = isVisible(el, r);
      const tag = (el.tagName || "").toLowerCase();
      const inputType = tag === "input" ? String(el.type || "text").toLowerCase() : "";
      const checked = Boolean(el.checked) ||
        (el.getAttribute && el.getAttribute("aria-checked") === "true");
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      const inViewport = cx >= 0 && cx <= vw && cy >= 0 && cy <= vh;
      let centerHit = false;
      if (visible && inViewport) {
        const hit = deepElementFromPoint(cx, cy);
        centerHit = hit === el || (hit !== null && (el.contains(hit) || hit.contains(el)));
      }
      return {
        found: true,
        visible,
        editable: isEditable(el),
        enabled: isEnabled(el),
        checked,
        isInput: isInputLike(el),
        inViewport,
        centerHit,
        tagName: tag.toUpperCase(),
        inputType,
        rect: { x: r.left, y: r.top, width: r.width, height: r.height },
        viewport: { width: vw, height: vh }
      };
    })()`;
    return await this.evaluate<ElementTargetInfo>(expr);
  }

  /** Inspect a single CSS selector (backwards-compatible wrapper around resolveTarget). */
  async resolveSelectorTarget(selector: string): Promise<ElementTargetInfo> {
    return await this.resolveTarget(selector);
  }

  /** Verify whether viewport point `(x, y)` hits the target or a descendant/label. */
  async hitTest(
    x: number,
    y: number,
    target: SelectorTarget,
  ): Promise<boolean> {
    const steps = normalizeSelectorSteps(target);
    const stepsJson = JSON.stringify(steps);
    const expr = `(() => {
      /* cb:hitTest __cbOpenHuman.hitTest */
      ${ISOLATED_HELPERS_JS}
      const steps = ${stepsJson};
      const x = ${Number(x)};
      const y = ${Number(y)};
      const nodes = resolveSteps(steps);
      if (!nodes.length) return false;
      const targetEl = nodes[0];
      const hit = deepElementFromPoint(x, y);
      if (!hit) return false;
      if (hit === targetEl || targetEl.contains(hit)) return true;
      const label = hit.closest ? hit.closest("label") : null;
      if (label && label.control === targetEl) return true;
      return false;
    })()`;
    const result = await this.evaluate<boolean | { hit?: boolean }>(expr);
    if (result && typeof result === "object" && "hit" in result) {
      return Boolean(result.hit);
    }
    return Boolean(result);
  }

  /** Read `navigator.platform` from the browser's isolated world. */
  async getPlatform(): Promise<string> {
    const expr = `(() => {
      /* cb:platform __cbOpenHuman.platform */
      if (typeof navigator !== "undefined" && navigator.platform) {
        return String(navigator.platform);
      }
      return "";
    })()`;
    const value = await this.evaluate<unknown>(expr);
    if (typeof value === "string") {
      return value;
    }
    if (value && typeof value === "object" && "platform" in value) {
      const platform = (value as { platform?: unknown }).platform;
      return typeof platform === "string" ? platform : "";
    }
    return "";
  }

  /** Apply a selection to a `<select>` element in the isolated world. */
  async selectOption(
    target: SelectorTarget,
    spec: SelectOptionSpec,
  ): Promise<SelectOptionResult> {
    const steps = normalizeSelectorSteps(target);
    const stepsJson = JSON.stringify(steps);
    const specJson = JSON.stringify({
      values: spec.values ?? [],
      labels: spec.labels ?? [],
      indices: spec.indices ?? [],
    });
    const expr = `(() => {
      /* cb:selectOption __cbOpenHuman.selectOption */
      ${ISOLATED_HELPERS_JS}
      const steps = ${stepsJson};
      const spec = ${specJson};
      const nodes = resolveSteps(steps);
      if (!nodes.length) return { error: "Element not found" };
      const el = nodes[0];
      if ((el.tagName || "").toLowerCase() !== "select") {
        return { error: "Element is not a <select> element" };
      }
      const opts = Array.from(el.options || []);
      const wantValues = spec.values || [];
      const wantLabels = spec.labels || [];
      const wantIndices = spec.indices || [];
      const matched = [];
      for (let i = 0; i < opts.length; i++) {
        const o = opts[i];
        if (o.disabled) continue;
        const text = (o.textContent || "").trim();
        const byVal = wantValues.includes(o.value) || wantValues.includes(text);
        const byLbl = wantLabels.includes(o.label) || wantLabels.includes(text);
        const byIdx = wantIndices.includes(i);
        if (byVal || byLbl || byIdx) {
          matched.push(o);
          if (!el.multiple) break;
        }
      }
      if (!matched.length && (wantValues.length || wantLabels.length || wantIndices.length)) {
        return { error: "did not find matching option(s)" };
      }
      for (const o of opts) o.selected = false;
      for (const o of matched) o.selected = true;
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      return { values: matched.map((o) => o.value) };
    })()`;
    return await this.evaluate<SelectOptionResult>(expr);
  }

  /** Read viewport dimensions and scroll offsets from the isolated world. */
  async getViewport(): Promise<ViewportMetrics> {
    return await this.evaluate<ViewportMetrics>(`({
      width: window.innerWidth || document.documentElement.clientWidth || 0,
      height: window.innerHeight || document.documentElement.clientHeight || 0,
      scrollX: window.scrollX || 0,
      scrollY: window.scrollY || 0
    })`);
  }

  /** Compute vertical scroll delta needed to bring an offscreen element into view. */
  computeScrollDelta(target: ElementTargetInfo): number {
    if (!target.rect || target.inViewport) {
      return 0;
    }
    const desiredCenterY = target.viewport.height * 0.45;
    const elementCenterY = target.rect.y + target.rect.height / 2;
    return Math.round(elementCenterY - desiredCenterY);
  }
}
