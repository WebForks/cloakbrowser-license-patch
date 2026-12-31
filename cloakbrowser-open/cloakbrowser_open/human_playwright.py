"""Clean-room Playwright humanization layer (sync and async).

Provides CDP isolated-world DOM inspection, actionability and hit-target
verification, smooth wheel scroll-into-view, and humanized mouse/keyboard
dispatch built on top of the clean-room planners in ``cloakbrowser_open.human``.

Key stealth properties:
  * DOM queries, bounding-box reads, state checks, and ``elementFromPoint``
    hit-target checks run inside a dedicated CDP isolated world created with
    ``Page.createIsolatedWorld`` and evaluated via ``Runtime.evaluate`` with
    ``contextId``. The page's main JavaScript world is never touched.
  * Input events are dispatched through CDP ``Input.dispatchMouseEvent`` and
    ``Input.dispatchKeyEvent`` (producing ``isTrusted: true`` events including
    for shifted symbols like ``@!#$%``), falling back gracefully to Playwright's
    raw mouse/keyboard methods when no CDP session is available.
  * ``humanize_browser`` / ``humanize_browser_async`` default new contexts and
    pages to ``no_viewport=True`` when ``viewport`` is not explicitly provided,
    avoiding Playwright's emulated 1280x720 viewport mismatch.

100% clean-room, MIT-licensed, and free of vendor download/license/telemetry
plumbing.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import json
import math
import random
import time
from dataclasses import dataclass, replace
from typing import Any, Literal, Mapping, Sequence

from .human import (
    SHIFT_SYMBOLS,
    HumanConfig,
    KeyEvent,
    key_info,
    plan_click_timing,
    plan_mouse_move,
    plan_scroll,
    typing_schedule,
)

HumanPreset = Literal["default", "careful"]

# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class IsolatedWorldError(RuntimeError):
    """Raised when an isolated-world CDP evaluation fails."""


class ActionabilityError(RuntimeError):
    """Raised when a target element is missing, hidden, disabled, uneditable, or occluded."""


# ---------------------------------------------------------------------------
# Configuration & Presets
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlaywrightHumanConfig(HumanConfig):
    """Extended ``HumanConfig`` with Playwright actionability & cursor settings."""

    # Initial cursor placement (near top-center / address bar area, not (0, 0)).
    initial_cursor_x: tuple[float, float] = (400.0, 700.0)
    initial_cursor_y: tuple[float, float] = (45.0, 60.0)

    # Jitter distributions inside target bounding boxes (fractions 0..1).
    click_input_x_range: tuple[float, float] = (0.08, 0.35)
    click_button_jitter: tuple[float, float] = (0.30, 0.70)

    # Scroll viewport framing and pacing.
    scroll_target_zone: tuple[float, float] = (0.20, 0.80)
    scroll_pre_move_ms: tuple[float, float] = (80.0, 220.0)
    scroll_max_rounds: int = 8

    # Double-click, drag, and field-switch timing.
    dblclick_gap_ms: tuple[float, float] = (60.0, 140.0)
    drag_hold_ms: tuple[float, float] = (50.0, 140.0)
    field_switch_ms: tuple[float, float] = (350.0, 850.0)

    # Optional idle micro-drift between actions.
    idle_between_actions: bool = False
    idle_drift_px: float = 3.0
    idle_duration_ms: tuple[float, float] = (250.0, 650.0)

    # Actionability & hit-target retries.
    action_timeout_ms: float = 10000.0
    hit_target_attempts: int = 6

    # Determinism and timing controls (set sleep=False or time_scale=0 in tests).
    time_scale: float = 1.0
    sleep: bool = True
    seed: int | None = None


def _careful_preset() -> PlaywrightHumanConfig:
    return PlaywrightHumanConfig(
        typing_delay_ms=210.0,
        typing_spread=0.52,
        key_hold_ms=(70.0, 190.0),
        shift_down_ms=(70.0, 220.0),
        shift_up_ms=(-40.0, 35.0),
        typing_pause_chance=0.22,
        typing_pause_ms=(450.0, 1100.0),
        mistype_chance=0.03,
        mouse_steps=(18, 46),
        mouse_wobble_px=1.6,
        mouse_overshoot_chance=0.22,
        mouse_overshoot_px=(2.0, 6.0),
        click_hold_ms=(65.0, 175.0),
        click_aim_ms=(80.0, 240.0),
        scroll_pause_ms=(60.0, 180.0),
        scroll_settle_ms=(220.0, 500.0),
        scroll_pre_move_ms=(140.0, 350.0),
        field_switch_ms=(700.0, 1400.0),
        idle_between_actions=True,
        idle_duration_ms=(350.0, 850.0),
    )


PRESETS: dict[str, PlaywrightHumanConfig] = {
    "default": PlaywrightHumanConfig(),
    "careful": _careful_preset(),
}

_CONFIG_FIELDS = frozenset(f.name for f in dataclasses.fields(PlaywrightHumanConfig))


def resolve_human_config(
    preset: HumanPreset = "default",
    overrides: Mapping[str, Any] | HumanConfig | None = None,
) -> PlaywrightHumanConfig:
    """Resolve *preset* plus optional *overrides* into a ``PlaywrightHumanConfig``.

    Accepts ``"default"`` or ``"careful"`` presets, a mapping of field
    overrides, a base ``HumanConfig``, or a ``PlaywrightHumanConfig``.
    """
    if preset not in PRESETS:
        valid = ", ".join(sorted(PRESETS))
        raise ValueError(f"Unknown humanize preset {preset!r}. Valid presets: {valid}")
    base = PRESETS[preset]
    if overrides is None:
        return base
    if isinstance(overrides, PlaywrightHumanConfig):
        return overrides
    if isinstance(overrides, HumanConfig):
        vals = {
            f.name: getattr(overrides, f.name)
            for f in dataclasses.fields(HumanConfig)
        }
        return replace(base, **vals)
    if isinstance(overrides, Mapping):
        unknown = sorted(k for k in overrides if k not in _CONFIG_FIELDS)
        if unknown:
            raise ValueError(f"Unknown human_config field(s): {', '.join(unknown)}")
        return replace(base, **dict(overrides))
    raise TypeError(
        f"overrides must be a mapping, HumanConfig, or None; got {type(overrides).__name__}"
    )


def _merge_call_config(
    base: PlaywrightHumanConfig,
    overrides: Mapping[str, Any] | HumanConfig | None,
) -> PlaywrightHumanConfig:
    if overrides is None:
        return base
    if isinstance(overrides, PlaywrightHumanConfig):
        return overrides
    if isinstance(overrides, HumanConfig):
        vals = {
            f.name: getattr(overrides, f.name)
            for f in dataclasses.fields(HumanConfig)
        }
        return replace(base, **vals)
    if isinstance(overrides, Mapping):
        valid = {k: v for k, v in overrides.items() if k in _CONFIG_FIELDS}
        return replace(base, **valid) if valid else base
    raise TypeError(f"invalid human_config override: {type(overrides).__name__}")


# ---------------------------------------------------------------------------
# Cursor state
# ---------------------------------------------------------------------------


@dataclass
class CursorState:
    """Tracks the current viewport pointer coordinates for a page."""

    x: float = 0.0
    y: float = 0.0
    initialized: bool = False


# ---------------------------------------------------------------------------
# Selector chain representation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SelectorStep:
    """One resolution step in a chained Playwright locator."""

    selector: str | None = None
    nth: int | None = None
    has_text: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.selector is not None:
            out["selector"] = self.selector
        if self.nth is not None:
            out["nth"] = int(self.nth)
        if self.has_text is not None:
            out["hasText"] = self.has_text
        return out


def _describe_steps(steps: Sequence[SelectorStep]) -> str:
    parts: list[str] = []
    for st in steps:
        if st.selector is not None:
            parts.append(st.selector)
        if st.has_text is not None:
            parts.append(f"filter(has_text={st.has_text!r})")
        if st.nth is not None:
            parts.append(f"nth({st.nth})")
    return " >> ".join(parts) or "<target>"


# ---------------------------------------------------------------------------
# Isolated-world JavaScript helper (standard DOM APIs only)
# ---------------------------------------------------------------------------

_ISOLATED_HELPERS_JS = r"""(() => {
if (globalThis.__cbOpenHuman) return true;

const NON_TEXT_INPUT_TYPES = new Set([
  'button', 'submit', 'reset', 'checkbox', 'radio', 'file',
  'image', 'range', 'color', 'hidden'
]);

function querySingle(roots, rawSelector) {
  const sel = String(rawSelector || '').trim();
  if (!sel) return roots;
  const subParts = sel.split(/\s*>>\s*/);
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
    if (part.startsWith('text=')) {
      const needle = part.slice(5).trim().toLowerCase();
      for (const root of current) {
        const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
        for (const el of all) {
          const txt = (el.textContent || '').trim().toLowerCase();
          if (!txt.includes(needle)) continue;
          let childMatches = false;
          for (const ch of el.children) {
            if ((ch.textContent || '').trim().toLowerCase().includes(needle)) {
              childMatches = true;
              break;
            }
          }
          if (!childMatches) push(el);
        }
      }
    } else if (part.startsWith('xpath=')) {
      const expr = part.slice(6);
      for (const root of current) {
        const doc = root.ownerDocument || root;
        const snap = doc.evaluate(expr, root, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
        for (let i = 0; i < snap.snapshotLength; i++) push(snap.snapshotItem(i));
      }
    } else {
      const css = part.startsWith('css=') ? part.slice(4) : part;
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
      nodes = nodes.filter((el) => (el.textContent || '').toLowerCase().includes(needle));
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
  if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) {
    return false;
  }
  return rect.width > 0 && rect.height > 0;
}

function isEnabled(el) {
  if (el.disabled) return false;
  if (el.getAttribute && el.getAttribute('aria-disabled') === 'true') return false;
  if (el.closest && el.closest('fieldset:disabled')) return false;
  return true;
}

function isEditable(el) {
  if (!isEnabled(el)) return false;
  if (el.isContentEditable) return true;
  const tag = (el.tagName || '').toLowerCase();
  if (tag === 'textarea') return !el.readOnly;
  if (tag === 'input') {
    const type = String(el.type || 'text').toLowerCase();
    return !NON_TEXT_INPUT_TYPES.has(type) && !el.readOnly;
  }
  return false;
}

function isInputLike(el) {
  if (el.isContentEditable) return true;
  const tag = (el.tagName || '').toLowerCase();
  if (tag === 'textarea') return true;
  if (tag === 'input') {
    const type = String(el.type || 'text').toLowerCase();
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
  if (!el) return 'null';
  let desc = (el.tagName || 'node').toLowerCase();
  if (el.id) desc += '#' + el.id;
  if (el.className && typeof el.className === 'string') {
    const cls = el.className.trim().split(/\s+/).filter(Boolean).slice(0, 2);
    if (cls.length) desc += '.' + cls.join('.');
  }
  return desc;
}

function viewportInfo() {
  const docEl = document.scrollingElement || document.documentElement;
  return {
    width: window.innerWidth || (docEl ? docEl.clientWidth : 1280),
    height: window.innerHeight || (docEl ? docEl.clientHeight : 720),
    scrollX: window.scrollX || 0,
    scrollY: window.scrollY || 0,
    maxScrollX: docEl ? Math.max(0, docEl.scrollWidth - docEl.clientWidth) : 0,
    maxScrollY: docEl ? Math.max(0, docEl.scrollHeight - docEl.clientHeight) : 0
  };
}

const API = {
  platform() {
    return navigator.platform || '';
  },
  viewport() {
    return viewportInfo();
  },
  query(steps) {
    const nodes = resolveSteps(steps);
    if (!nodes.length) {
      return { found: false, count: 0, viewport: viewportInfo() };
    }
    const el = nodes[0];
    const r = el.getBoundingClientRect();
    const tag = (el.tagName || '').toLowerCase();
    const inputType = tag === 'input' ? String(el.type || 'text').toLowerCase() : '';
    const checked = Boolean(el.checked) || (el.getAttribute && el.getAttribute('aria-checked') === 'true');
    return {
      found: true,
      count: nodes.length,
      visible: isVisible(el, r),
      enabled: isEnabled(el),
      editable: isEditable(el),
      checked,
      isInput: isInputLike(el),
      tag,
      inputType,
      rect: { x: r.left, y: r.top, width: r.width, height: r.height },
      viewport: viewportInfo()
    };
  },
  hitTest(steps, x, y) {
    const nodes = resolveSteps(steps);
    if (!nodes.length) return { hit: false, interceptor: 'missing-target' };
    const target = nodes[0];
    const hit = deepElementFromPoint(x, y);
    if (!hit) return { hit: false, interceptor: 'none' };
    if (hit === target || target.contains(hit)) return { hit: true };
    const label = hit.closest ? hit.closest('label') : null;
    if (label && label.control === target) return { hit: true };
    return { hit: false, interceptor: describeEl(hit) };
  },
  selectOption(steps, spec) {
    const nodes = resolveSteps(steps);
    if (!nodes.length) return { error: 'element not found' };
    const el = nodes[0];
    if ((el.tagName || '').toLowerCase() !== 'select') {
      return { error: 'Element is not a <select> element' };
    }
    const opts = Array.from(el.options || []);
    const matched = [];
    const wantValues = spec.values || [];
    const wantLabels = spec.labels || [];
    const wantIndices = spec.indices || [];
    for (let i = 0; i < opts.length; i++) {
      const o = opts[i];
      if (o.disabled) continue;
      const byVal = wantValues.includes(o.value) || wantValues.includes((o.textContent || '').trim());
      const byLbl = wantLabels.includes(o.label) || wantLabels.includes((o.textContent || '').trim());
      const byIdx = wantIndices.includes(i);
      if (byVal || byLbl || byIdx) {
        matched.push(o);
        if (!el.multiple) break;
      }
    }
    if (!matched.length && (wantValues.length || wantLabels.length || wantIndices.length)) {
      return { error: 'did not find matching option(s)' };
    }
    for (const o of opts) o.selected = false;
    for (const o of matched) o.selected = true;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return { values: matched.map((o) => o.value) };
  }
};

Object.defineProperty(globalThis, '__cbOpenHuman', { value: API });
return true;
})()"""

_STALE_CONTEXT_MARKERS = (
    "Cannot find context",
    "Execution context was destroyed",
    "Inspected target navigated",
    "Cannot find default execution context",
)


def _is_stale_cdp_error(exc: BaseException) -> bool:
    msg = str(exc)
    return any(m in msg for m in _STALE_CONTEXT_MARKERS)


def _make_frame_navigation_handler(page: Any, world: Any) -> Any:
    """Build a ``framenavigated`` listener that only resets the main-frame world."""

    def _on_frame_navigated(frame: Any = None) -> None:
        if frame is None:
            world.invalidate()
            return
        if not hasattr(page, "main_frame"):
            world.invalidate()
            return
        try:
            is_main = frame == page.main_frame
        except Exception:
            is_main = False
        if is_main:
            world.invalidate()

    return _on_frame_navigated


# ---------------------------------------------------------------------------
# Named key & modifier tables for CDP Input.dispatchKeyEvent
# ---------------------------------------------------------------------------

_MODIFIER_BITS: dict[str, int] = {
    "Alt": 1,
    "Control": 2,
    "Meta": 4,
    "Shift": 8,
}

_NAMED_KEYS: dict[str, tuple[str, str, int, str]] = {
    "Enter": ("Enter", "Enter", 13, "\r"),
    "Tab": ("Tab", "Tab", 9, "\t"),
    "Backspace": ("Backspace", "Backspace", 8, ""),
    "Escape": ("Escape", "Escape", 27, ""),
    "Space": (" ", "Space", 32, " "),
    " ": (" ", "Space", 32, " "),
    "Delete": ("Delete", "Delete", 46, ""),
    "Insert": ("Insert", "Insert", 45, ""),
    "Home": ("Home", "Home", 36, ""),
    "End": ("End", "End", 35, ""),
    "PageUp": ("PageUp", "PageUp", 33, ""),
    "PageDown": ("PageDown", "PageDown", 34, ""),
    "ArrowUp": ("ArrowUp", "ArrowUp", 38, ""),
    "ArrowDown": ("ArrowDown", "ArrowDown", 40, ""),
    "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37, ""),
    "ArrowRight": ("ArrowRight", "ArrowRight", 39, ""),
    "Shift": ("Shift", "ShiftLeft", 16, ""),
    "ShiftLeft": ("Shift", "ShiftLeft", 16, ""),
    "ShiftRight": ("Shift", "ShiftRight", 16, ""),
    "Control": ("Control", "ControlLeft", 17, ""),
    "ControlLeft": ("Control", "ControlLeft", 17, ""),
    "ControlRight": ("Control", "ControlRight", 17, ""),
    "Alt": ("Alt", "AltLeft", 18, ""),
    "AltLeft": ("Alt", "AltLeft", 18, ""),
    "AltRight": ("Alt", "AltRight", 18, ""),
    "Meta": ("Meta", "MetaLeft", 91, ""),
    "MetaLeft": ("Meta", "MetaLeft", 91, ""),
    "MetaRight": ("Meta", "MetaRight", 92, ""),
    **{f"F{i}": (f"F{i}", f"F{i}", 111 + i, "") for i in range(1, 13)},
}

_BUTTON_MASKS: dict[str, int] = {
    "left": 1,
    "right": 2,
    "middle": 4,
    "none": 0,
}


def _resolve_key_spec(name: str) -> tuple[str, str, int, bool, str]:
    """Return ``(key, code, vk, needs_shift, text)`` for a single key name."""
    if name in _NAMED_KEYS:
        key, code, vk, text = _NAMED_KEYS[name]
        return key, code, vk, False, text
    if len(name) == 1:
        return key_info(name)
    return name, name, 0, False, ""


def _parse_key_chord(key: str, *, is_mac: bool) -> tuple[list[str], str]:
    """Split a chord like ``'ControlOrMeta+Shift+a'`` into ``(modifiers, main_key)``."""
    if "+" not in key or key == "+":
        return [], key
    parts = key.split("+")
    mods: list[str] = []
    for raw in parts[:-1]:
        if raw == "ControlOrMeta":
            mods.append("Meta" if is_mac else "Control")
        else:
            mods.append(raw)
    return mods, parts[-1]


# ---------------------------------------------------------------------------
# Sync CDP Isolated World
# ---------------------------------------------------------------------------


class IsolatedWorld:
    """Sync CDP isolated-world manager for a Playwright ``Page``.

    Creates a dedicated execution context via ``Page.createIsolatedWorld`` and
    evaluates all DOM inspection scripts via ``Runtime.evaluate`` with
    ``contextId`` so the page's main world is never polluted.
    """

    def __init__(self, page: Any) -> None:
        self.page = page
        self._session: Any = None
        self._unavailable: bool = False
        self._frame_id: str | None = None
        self._context_id: int | None = None

    @property
    def available(self) -> bool:
        return self._ensure_session() is not None

    @property
    def context_id(self) -> int | None:
        return self._context_id

    def _ensure_session(self) -> Any | None:
        if self._unavailable:
            return None
        if self._session is not None:
            return self._session
        try:
            ctx = getattr(self.page, "context", None)
            if ctx is not None and hasattr(ctx, "new_cdp_session"):
                sess = ctx.new_cdp_session(self.page)
            elif hasattr(self.page, "new_cdp_session"):
                sess = self.page.new_cdp_session()
            else:
                sess = None
        except Exception:
            sess = None
        if sess is None or not hasattr(sess, "send"):
            self._unavailable = True
            return None
        self._session = sess
        return self._session

    def invalidate(self, *_args: Any, **_kwargs: Any) -> None:
        """Reset cached execution context (e.g. after page navigation)."""
        self._context_id = None
        self._frame_id = None

    def ensure_world(self) -> tuple[Any, int] | None:
        """Return ``(cdp_session, execution_context_id)`` or ``None`` if unavailable."""
        session = self._ensure_session()
        if session is None:
            return None
        if self._context_id is not None:
            return session, self._context_id
        frame_id = self._frame_id
        if frame_id is None:
            try:
                tree = session.send("Page.getFrameTree")
                frame_id = str(tree["frameTree"]["frame"]["id"])
            except Exception:
                frame_id = ""
            self._frame_id = frame_id
        res = session.send(
            "Page.createIsolatedWorld",
            {
                "frameId": frame_id,
                "worldName": "",
                "grantUniveralAccess": False,
            },
        )
        ctx_id = int(res["executionContextId"])
        self._raw_eval(session, ctx_id, _ISOLATED_HELPERS_JS)
        self._context_id = ctx_id
        return session, ctx_id

    @staticmethod
    def _raw_eval(
        session: Any,
        ctx_id: int,
        expression: str,
        *,
        return_by_value: bool = True,
        await_promise: bool = False,
    ) -> Any:
        res = session.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "contextId": ctx_id,
                "returnByValue": return_by_value,
                "awaitPromise": await_promise,
            },
        )
        if isinstance(res, dict) and "exceptionDetails" in res:
            det = res["exceptionDetails"]
            desc = (det.get("exception") or {}).get("description") or det.get("text", "")
            raise IsolatedWorldError(f"isolated-world evaluation failed: {desc}")
        result = res.get("result", {}) if isinstance(res, dict) else {}
        return result.get("value") if return_by_value else result

    def evaluate(
        self,
        expression: str,
        *,
        return_by_value: bool = True,
        await_promise: bool = False,
    ) -> Any:
        """Evaluate *expression* inside the isolated world, recreating once if stale."""
        for attempt in (0, 1):
            ready = self.ensure_world()
            if ready is None:
                raise IsolatedWorldError("CDP session unavailable")
            session, ctx_id = ready
            try:
                return self._raw_eval(
                    session,
                    ctx_id,
                    expression,
                    return_by_value=return_by_value,
                    await_promise=await_promise,
                )
            except IsolatedWorldError:
                raise
            except Exception as exc:
                if attempt == 0 and _is_stale_cdp_error(exc):
                    self.invalidate()
                    continue
                raise
        raise IsolatedWorldError("isolated world unavailable")  # pragma: no cover

    def call(self, method: str, *args: Any) -> Any:
        encoded = ", ".join(json.dumps(a) for a in args)
        return self.evaluate(f"globalThis.__cbOpenHuman.{method}({encoded})")

    def cdp_send(self, method: str, params: dict[str, Any] | None = None) -> tuple[bool, Any]:
        session = self._ensure_session()
        if session is None:
            return False, None
        if params is None:
            return True, session.send(method)
        return True, session.send(method, params)


# ---------------------------------------------------------------------------
# Async CDP Isolated World
# ---------------------------------------------------------------------------


async def _maybe_await(val: Any) -> Any:
    if inspect.isawaitable(val):
        return await val
    return val


class AsyncIsolatedWorld:
    """Async CDP isolated-world manager for an async Playwright ``Page``."""

    def __init__(self, page: Any) -> None:
        self.page = page
        self._session: Any = None
        self._unavailable: bool = False
        self._frame_id: str | None = None
        self._context_id: int | None = None
        self._lock: asyncio.Lock | None = None

    @property
    def context_id(self) -> int | None:
        return self._context_id

    async def _ensure_session(self) -> Any | None:
        if self._unavailable:
            return None
        if self._session is not None:
            return self._session
        try:
            ctx = getattr(self.page, "context", None)
            if ctx is not None and hasattr(ctx, "new_cdp_session"):
                sess = await _maybe_await(ctx.new_cdp_session(self.page))
            elif hasattr(self.page, "new_cdp_session"):
                sess = await _maybe_await(self.page.new_cdp_session())
            else:
                sess = None
        except Exception:
            sess = None
        if sess is None or not hasattr(sess, "send"):
            self._unavailable = True
            return None
        self._session = sess
        return self._session

    def invalidate(self, *_args: Any, **_kwargs: Any) -> None:
        """Reset cached execution context (e.g. after page navigation)."""
        self._context_id = None
        self._frame_id = None

    async def ensure_world(self) -> tuple[Any, int] | None:
        session = await self._ensure_session()
        if session is None:
            return None
        if self._context_id is not None:
            return session, self._context_id
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._context_id is not None:
                return session, self._context_id
            frame_id = self._frame_id
            if frame_id is None:
                try:
                    tree = await _maybe_await(session.send("Page.getFrameTree"))
                    frame_id = str(tree["frameTree"]["frame"]["id"])
                except Exception:
                    frame_id = ""
                self._frame_id = frame_id
            res = await _maybe_await(
                session.send(
                    "Page.createIsolatedWorld",
                    {
                        "frameId": frame_id,
                        "worldName": "",
                        "grantUniveralAccess": False,
                    },
                )
            )
            ctx_id = int(res["executionContextId"])
            await self._raw_eval(session, ctx_id, _ISOLATED_HELPERS_JS)
            self._context_id = ctx_id
        return session, self._context_id

    @staticmethod
    async def _raw_eval(
        session: Any,
        ctx_id: int,
        expression: str,
        *,
        return_by_value: bool = True,
        await_promise: bool = False,
    ) -> Any:
        res = await _maybe_await(
            session.send(
                "Runtime.evaluate",
                {
                    "expression": expression,
                    "contextId": ctx_id,
                    "returnByValue": return_by_value,
                    "awaitPromise": await_promise,
                },
            )
        )
        if isinstance(res, dict) and "exceptionDetails" in res:
            det = res["exceptionDetails"]
            desc = (det.get("exception") or {}).get("description") or det.get("text", "")
            raise IsolatedWorldError(f"isolated-world evaluation failed: {desc}")
        result = res.get("result", {}) if isinstance(res, dict) else {}
        return result.get("value") if return_by_value else result

    async def evaluate(
        self,
        expression: str,
        *,
        return_by_value: bool = True,
        await_promise: bool = False,
    ) -> Any:
        for attempt in (0, 1):
            ready = await self.ensure_world()
            if ready is None:
                raise IsolatedWorldError("CDP session unavailable")
            session, ctx_id = ready
            try:
                return await self._raw_eval(
                    session,
                    ctx_id,
                    expression,
                    return_by_value=return_by_value,
                    await_promise=await_promise,
                )
            except IsolatedWorldError:
                raise
            except Exception as exc:
                if attempt == 0 and _is_stale_cdp_error(exc):
                    self.invalidate()
                    continue
                raise
        raise IsolatedWorldError("isolated world unavailable")  # pragma: no cover

    async def call(self, method: str, *args: Any) -> Any:
        encoded = ", ".join(json.dumps(a) for a in args)
        return await self.evaluate(f"globalThis.__cbOpenHuman.{method}({encoded})")

    async def cdp_send(self, method: str, params: dict[str, Any] | None = None) -> tuple[bool, Any]:
        session = await self._ensure_session()
        if session is None:
            return False, None
        if params is None:
            return True, await _maybe_await(session.send(method))
        return True, await _maybe_await(session.send(method, params))


# ---------------------------------------------------------------------------
# Shared geometry & candidate-point helpers
# ---------------------------------------------------------------------------


def _visible_rect(rect: dict[str, float], vp: dict[str, float]) -> dict[str, float]:
    x0 = max(0.0, float(rect["x"]))
    y0 = max(0.0, float(rect["y"]))
    x1 = min(float(vp["width"]), float(rect["x"]) + float(rect["width"]))
    y1 = min(float(vp["height"]), float(rect["y"]) + float(rect["height"]))
    return {"x": x0, "y": y0, "width": max(0.0, x1 - x0), "height": max(0.0, y1 - y0)}


def _needs_scroll(rect: dict[str, float], vp: dict[str, float], cfg: PlaywrightHumanConfig) -> tuple[float, float]:
    """Return ``(delta_x, delta_y)`` needed to bring *rect* cleanly into viewport."""
    vp_w = max(1.0, float(vp.get("width", 1280)))
    vp_h = max(1.0, float(vp.get("height", 720)))
    left = float(rect["x"])
    top = float(rect["y"])
    width = float(rect["width"])
    height = float(rect["height"])
    right = left + width
    bottom = top + height

    dy = 0.0
    dx = 0.0
    z_top = vp_h * cfg.scroll_target_zone[0]
    z_bot = vp_h * cfg.scroll_target_zone[1]
    if top < 0 or bottom > vp_h:
        target_center = vp_h * ((cfg.scroll_target_zone[0] + cfg.scroll_target_zone[1]) / 2.0)
        dy = (top + height / 2.0) - target_center
    elif height <= (z_bot - z_top) and (top < z_top or bottom > z_bot):
        scroll_y = float(vp.get("scrollY", 0.0))
        max_y = float(vp.get("maxScrollY", 0.0))
        cand_dy = (top + height / 2.0) - vp_h * 0.5
        if (cand_dy < 0 and scroll_y > 0) or (cand_dy > 0 and scroll_y < max_y):
            dy = cand_dy

    if left < 0 or right > vp_w:
        dx = (left + width / 2.0) - vp_w * 0.5

    return dx, dy


def _candidate_points(
    rect: dict[str, float],
    vp: dict[str, float],
    *,
    is_input: bool,
    position: Mapping[str, float] | None,
    cfg: PlaywrightHumanConfig,
    rng: random.Random,
) -> list[tuple[float, float]]:
    """Build an ordered list of click points inside the visible portion of *rect*."""
    if position is not None:
        return [(float(rect["x"]) + float(position["x"]), float(rect["y"]) + float(position["y"]))]
    vis = _visible_rect(rect, vp)
    box = vis if (vis["width"] > 0 and vis["height"] > 0) else rect
    bx, by, bw, bh = float(box["x"]), float(box["y"]), max(1.0, float(box["width"])), max(1.0, float(box["height"]))
    attempts = max(1, int(cfg.hit_target_attempts))

    points: list[tuple[float, float]] = []
    # First point: natural human aim bias (left-third for inputs, central zone for buttons).
    if is_input:
        fx = rng.uniform(*cfg.click_input_x_range)
        fy = rng.uniform(0.30, 0.70)
    else:
        fx = rng.uniform(*cfg.click_button_jitter)
        fy = rng.uniform(*cfg.click_button_jitter)
    points.append((round(bx + bw * fx, 2), round(by + bh * fy, 2)))

    # Fallback spread across quadrants & edges in case the first point is occluded.
    fallback_fracs = [
        (0.20, 0.25),
        (0.80, 0.75),
        (0.80, 0.25),
        (0.20, 0.75),
        (0.50, 0.50),
        (0.15, 0.50),
        (0.85, 0.50),
        (0.50, 0.15),
        (0.50, 0.85),
    ]
    for qx, qy in fallback_fracs:
        if len(points) >= attempts:
            break
        jx = max(0.05, min(0.95, qx + rng.uniform(-0.04, 0.04)))
        jy = max(0.05, min(0.95, qy + rng.uniform(-0.04, 0.04)))
        points.append((round(bx + bw * jx, 2), round(by + bh * jy, 2)))

    while len(points) < attempts:
        fx = rng.uniform(0.10, 0.90)
        fy = rng.uniform(0.10, 0.90)
        points.append((round(bx + bw * fx, 2), round(by + bh * fy, 2)))
    return points


def _normalize_select_spec(
    value: Any = None,
    *,
    index: Any = None,
    label: Any = None,
) -> dict[str, list[Any]]:
    values: list[str] = []
    labels: list[str] = []
    indices: list[int] = []

    def _consume(item: Any) -> None:
        if item is None:
            return
        if isinstance(item, dict):
            if "value" in item:
                values.append(str(item["value"]))
            if "label" in item:
                labels.append(str(item["label"]))
            if "index" in item:
                indices.append(int(item["index"]))
        elif isinstance(item, int) and not isinstance(item, bool):
            indices.append(item)
        else:
            values.append(str(item))

    if value is not None:
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            _consume(item)
    if label is not None:
        for item in (label if isinstance(label, (list, tuple)) else [label]):
            labels.append(str(item))
    if index is not None:
        for item in (index if isinstance(index, (list, tuple)) else [index]):
            indices.append(int(item))
    return {"values": values, "labels": labels, "indices": indices}


def _check_actionability_info(
    info: dict[str, Any],
    desc: str,
    *,
    require_visible: bool = True,
    require_enabled: bool = False,
    require_editable: bool = False,
    force: bool = False,
) -> None:
    if not info.get("found"):
        raise ActionabilityError(f"Element not found: {desc}")
    if force:
        return
    rect = info.get("rect") or {}
    if require_visible:
        if not info.get("visible") or float(rect.get("width", 0)) <= 0 or float(rect.get("height", 0)) <= 0:
            raise ActionabilityError(f"Element is not visible or has zero bounding box: {desc}")
    if require_enabled and not info.get("enabled", True):
        raise ActionabilityError(f"Element is disabled: {desc}")
    if require_editable and not info.get("editable", False):
        raise ActionabilityError(f"Element is not editable: {desc}")


# ---------------------------------------------------------------------------
# Sync Original-Method Holder & Driver
# ---------------------------------------------------------------------------


class _SyncOriginals:
    """Stores raw unpatched page/mouse/keyboard callables before wrapping."""

    def __init__(self, page: Any) -> None:
        self.page = page
        for name in (
            "click", "dblclick", "hover", "type", "fill", "press",
            "check", "uncheck", "select_option", "drag_and_drop",
            "locator", "goto",
        ):
            if hasattr(page, name):
                setattr(self, name, getattr(page, name))
        mouse = getattr(page, "mouse", None)
        if mouse is not None:
            for name in ("move", "click", "dblclick", "down", "up", "wheel"):
                if hasattr(mouse, name):
                    setattr(self, f"mouse_{name}", getattr(mouse, name))
        kb = getattr(page, "keyboard", None)
        if kb is not None:
            for name in ("type", "press", "down", "up", "insert_text"):
                if hasattr(kb, name):
                    setattr(self, f"keyboard_{name}", getattr(kb, name))


class _SyncHumanDriver:
    """Sync humanization engine bound to one Playwright ``Page``."""

    def __init__(
        self,
        page: Any,
        cfg: PlaywrightHumanConfig,
        cursor: CursorState,
        originals: _SyncOriginals,
    ) -> None:
        self.page = page
        self.cfg = cfg
        self.cursor = cursor
        self.originals = originals
        self.world = IsolatedWorld(page)
        self.rng = random.Random(cfg.seed) if cfg.seed is not None else random.Random()
        self._platform_cache: str | None = None
        self._last_input_desc: str | None = None

    def _wait(self, delay_ms: float, cfg: PlaywrightHumanConfig) -> None:
        if cfg.sleep and delay_ms > 0 and cfg.time_scale > 0:
            time.sleep(delay_ms * cfg.time_scale / 1000.0)

    def _handle_field_switch(self, steps: Sequence[SelectorStep], cfg: PlaywrightHumanConfig) -> str:
        desc = _describe_steps(steps)
        if self._last_input_desc is not None and self._last_input_desc != desc:
            self._wait(self.rng.uniform(*cfg.field_switch_ms), cfg)
        return desc

    def _idle_drift(self, c: PlaywrightHumanConfig | None = None) -> None:
        cfg = c or self.cfg
        if not cfg.idle_between_actions or not self.cursor.initialized:
            return
        max_drift = max(0.0, float(cfg.idle_drift_px))
        dx = self.rng.uniform(-max_drift, max_drift) if max_drift > 0 else 0.0
        dy = self.rng.uniform(-max_drift, max_drift) if max_drift > 0 else 0.0
        nx = max(0.0, self.cursor.x + dx)
        ny = max(0.0, self.cursor.y + dy)
        self._dispatch_mouse_move(nx, ny, buttons=0)
        self.cursor.x, self.cursor.y = nx, ny
        self._wait(self.rng.uniform(*cfg.idle_duration_ms), cfg)

    def _is_mac(self) -> bool:
        if self._platform_cache is None:
            if self.world.available:
                try:
                    self._platform_cache = str(self.world.call("platform") or "")
                except Exception:
                    self._platform_cache = ""
            else:
                self._platform_cache = ""
        return self._platform_cache.lower().startswith("mac")

    def _ensure_cursor(self, cfg: PlaywrightHumanConfig) -> None:
        if not self.cursor.initialized:
            self.cursor.x = round(self.rng.uniform(*cfg.initial_cursor_x), 2)
            self.cursor.y = round(self.rng.uniform(*cfg.initial_cursor_y), 2)
            self._dispatch_mouse_move(self.cursor.x, self.cursor.y, buttons=0)
            self.cursor.initialized = True

    def _dispatch_mouse_move(self, x: float, y: float, *, buttons: int = 0) -> None:
        ok, _ = self.world.cdp_send(
            "Input.dispatchMouseEvent",
            {"type": "mouseMoved", "x": float(x), "y": float(y), "buttons": buttons},
        )
        if not ok and hasattr(self.originals, "mouse_move"):
            self.originals.mouse_move(float(x), float(y))

    def _dispatch_mouse_button(
        self,
        event_type: str,
        x: float,
        y: float,
        *,
        button: str = "left",
        click_count: int = 1,
    ) -> None:
        buttons = _BUTTON_MASKS.get(button, 1) if event_type == "mousePressed" else 0
        ok, _ = self.world.cdp_send(
            "Input.dispatchMouseEvent",
            {
                "type": event_type,
                "x": float(x),
                "y": float(y),
                "button": button,
                "buttons": buttons,
                "clickCount": int(click_count),
            },
        )
        if not ok:
            if event_type == "mousePressed" and hasattr(self.originals, "mouse_down"):
                self.originals.mouse_down(button=button, click_count=click_count)
            elif event_type == "mouseReleased" and hasattr(self.originals, "mouse_up"):
                self.originals.mouse_up(button=button, click_count=click_count)

    def _dispatch_mouse_wheel(self, delta_x: float, delta_y: float) -> None:
        ok, _ = self.world.cdp_send(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseWheel",
                "x": float(self.cursor.x),
                "y": float(self.cursor.y),
                "deltaX": float(delta_x),
                "deltaY": float(delta_y),
            },
        )
        if not ok and hasattr(self.originals, "mouse_wheel"):
            self.originals.mouse_wheel(float(delta_x), float(delta_y))

    def _dispatch_key_event(self, ev: KeyEvent, *, extra_modifiers: int = 0) -> None:
        is_non_ascii = (bool(ev.text) and not ev.text.isascii()) or (
            len(ev.key) == 1 and not ev.key.isascii()
        )
        if is_non_ascii:
            if ev.action == "down":
                txt = ev.text or ev.key
                ok, _ = self.world.cdp_send("Input.insertText", {"text": txt})
                if not ok and hasattr(self.originals, "keyboard_insert_text"):
                    self.originals.keyboard_insert_text(txt)
            return

        modifiers = (8 if ev.shift else 0) | extra_modifiers
        params: dict[str, Any] = {
            "type": "keyDown" if ev.action == "down" else "keyUp",
            "key": ev.key,
            "code": ev.code,
            "windowsVirtualKeyCode": ev.vk,
            "nativeVirtualKeyCode": ev.vk,
            "modifiers": modifiers,
        }
        if ev.action == "down" and ev.text and len(ev.text) == 1:
            params["text"] = ev.text
            params["unmodifiedText"] = ev.text
        ok, _ = self.world.cdp_send("Input.dispatchKeyEvent", params)
        if not ok:
            if ev.key in SHIFT_SYMBOLS:
                if ev.action == "down":
                    if hasattr(self.originals, "keyboard_insert_text"):
                        self.originals.keyboard_insert_text(ev.text or ev.key)
                    elif hasattr(self.originals, "keyboard_down"):
                        self.originals.keyboard_down(ev.key)
                elif not hasattr(self.originals, "keyboard_insert_text") and hasattr(
                    self.originals, "keyboard_up"
                ):
                    self.originals.keyboard_up(ev.key)
            elif ev.action == "down" and hasattr(self.originals, "keyboard_down"):
                self.originals.keyboard_down(ev.key)
            elif ev.action == "up" and hasattr(self.originals, "keyboard_up"):
                self.originals.keyboard_up(ev.key)

    def _modifier_down(self, mod: str, active_mask: int) -> int:
        key, code, vk, _, _ = _resolve_key_spec(mod)
        bit = _MODIFIER_BITS.get(key, 0)
        new_mask = active_mask | bit
        self._dispatch_key_event(KeyEvent("down", key, code, vk, key == "Shift", 0.0), extra_modifiers=new_mask)
        return new_mask

    def _modifier_up(self, mod: str, active_mask: int) -> int:
        key, code, vk, _, _ = _resolve_key_spec(mod)
        bit = _MODIFIER_BITS.get(key, 0)
        new_mask = active_mask & ~bit
        self._dispatch_key_event(KeyEvent("up", key, code, vk, False, 0.0), extra_modifiers=new_mask)
        return new_mask

    # -- low-level humanized mouse/keyboard ----------------------------------

    def mouse_move(
        self,
        x: float,
        y: float,
        *,
        steps: int | None = None,
        buttons: int = 0,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        self._ensure_cursor(c)
        move_cfg = c
        if steps is not None and steps > 0:
            move_cfg = replace(c, mouse_steps=(int(steps), int(steps)), mouse_overshoot_chance=0.0)
        points = plan_mouse_move((self.cursor.x, self.cursor.y), (float(x), float(y)), cfg=move_cfg, rng=self.rng)
        for px, py, dt_ms in points:
            self._wait(dt_ms, move_cfg)
            self._dispatch_mouse_move(px, py, buttons=buttons)
            self.cursor.x, self.cursor.y = px, py
        self.cursor.x, self.cursor.y = float(x), float(y)

    def mouse_click(
        self,
        x: float,
        y: float,
        *,
        button: str = "left",
        click_count: int = 1,
        delay: float | None = None,
        modifiers: Sequence[str] | None = None,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        self.mouse_move(x, y, cfg=c)
        aim_ms, hold_ms = plan_click_timing(c, self.rng)
        if delay is not None:
            hold_ms = float(delay)
        self._wait(aim_ms, c)
        mask = 0
        held_mods: list[str] = []
        try:
            for mod in modifiers or ():
                resolved = ("Meta" if self._is_mac() else "Control") if mod == "ControlOrMeta" else mod
                mask = self._modifier_down(resolved, mask)
                held_mods.append(resolved)
            for idx in range(1, max(1, int(click_count)) + 1):
                if idx > 1:
                    self._wait(self.rng.uniform(*c.dblclick_gap_ms), c)
                self._dispatch_mouse_button("mousePressed", x, y, button=button, click_count=idx)
                self._wait(hold_ms, c)
                self._dispatch_mouse_button("mouseReleased", x, y, button=button, click_count=idx)
        finally:
            for mod in reversed(held_mods):
                mask = self._modifier_up(mod, mask)

    def mouse_wheel(
        self,
        delta_x: float,
        delta_y: float,
        *,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        self._ensure_cursor(c)
        if delta_y:
            for dy, delay_ms in plan_scroll(float(delta_y), cfg=c, rng=self.rng):
                self._wait(delay_ms, c)
                self._dispatch_mouse_wheel(0.0, dy)
        if delta_x:
            for dx, delay_ms in plan_scroll(float(delta_x), cfg=c, rng=self.rng):
                self._wait(delay_ms, c)
                self._dispatch_mouse_wheel(dx, 0.0)

    def keyboard_type(
        self,
        text: str,
        *,
        delay: float | None = None,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        if delay is not None:
            c = replace(c, typing_delay_ms=max(1.0, float(delay)))
        for ev in typing_schedule(text, cfg=c, rng=self.rng):
            self._wait(ev.delay_ms, c)
            self._dispatch_key_event(ev)

    def keyboard_press(
        self,
        key: str,
        *,
        delay: float | None = None,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        mods, main = _parse_key_chord(key, is_mac=self._is_mac())
        m_key, m_code, m_vk, needs_shift, m_text = _resolve_key_spec(main)
        if needs_shift and "Shift" not in mods:
            mods.append("Shift")
        hold_ms = float(delay) if delay is not None else self.rng.uniform(*c.key_hold_ms)
        mask = 0
        held: list[str] = []
        try:
            for mod in mods:
                mask = self._modifier_down(mod, mask)
                held.append(mod)
                self._wait(self.rng.uniform(*c.shift_down_ms) * 0.5, c)
            self._dispatch_key_event(
                KeyEvent("down", m_key, m_code, m_vk, bool(mask & 8), 0.0, m_text),
                extra_modifiers=mask,
            )
            self._wait(hold_ms, c)
            self._dispatch_key_event(
                KeyEvent("up", m_key, m_code, m_vk, bool(mask & 8), 0.0, ""),
                extra_modifiers=mask,
            )
        finally:
            for mod in reversed(held):
                mask = self._modifier_up(mod, mask)

    # -- DOM query / scroll / hit-target -------------------------------------

    def _raw_locator_for_steps(
        self,
        steps: Sequence[SelectorStep],
        raw_locator: Any | None = None,
    ) -> Any | None:
        if raw_locator is not None:
            return raw_locator
        if not hasattr(self.originals, "locator"):
            return None
        loc = None
        for st in steps:
            if st.selector is not None:
                loc = self.originals.locator(st.selector) if loc is None else loc.locator(st.selector)
            if st.has_text is not None and loc is not None and hasattr(loc, "filter"):
                loc = loc.filter(has_text=st.has_text)
            if st.nth is not None and loc is not None:
                if st.nth == 0 and hasattr(loc, "first"):
                    loc = loc.first
                elif st.nth == -1 and hasattr(loc, "last"):
                    loc = loc.last
                elif hasattr(loc, "nth"):
                    loc = loc.nth(st.nth)
        return loc

    def _query_info(
        self,
        steps: Sequence[SelectorStep],
        raw_locator: Any | None = None,
    ) -> dict[str, Any]:
        if self.world.available:
            payload = [s.to_dict() for s in steps]
            res = self.world.call("query", payload)
            if isinstance(res, dict):
                return res
        # Graceful fallback when CDP session is unavailable (never calls page.evaluate).
        loc = self._raw_locator_for_steps(steps, raw_locator)
        vp_raw = getattr(self.page, "viewport_size", None) or {"width": 1280, "height": 720}
        vp = {
            "width": float(vp_raw.get("width", 1280)),
            "height": float(vp_raw.get("height", 720)),
            "scrollX": 0.0,
            "scrollY": 0.0,
            "maxScrollX": 0.0,
            "maxScrollY": 0.0,
        }
        if loc is None:
            return {"found": False, "count": 0, "viewport": vp}
        box = loc.bounding_box() if hasattr(loc, "bounding_box") else None
        if box is None:
            return {"found": False, "count": 0, "viewport": vp}
        visible = bool(loc.is_visible()) if hasattr(loc, "is_visible") else True
        enabled = bool(loc.is_enabled()) if hasattr(loc, "is_enabled") else True
        editable = bool(loc.is_editable()) if hasattr(loc, "is_editable") else True
        checked = bool(loc.is_checked()) if hasattr(loc, "is_checked") else False
        return {
            "found": True,
            "count": 1,
            "visible": visible,
            "enabled": enabled,
            "editable": editable,
            "checked": checked,
            "isInput": editable,
            "tag": "input" if editable else "div",
            "inputType": "text" if editable else "",
            "rect": {
                "x": float(box["x"]),
                "y": float(box["y"]),
                "width": float(box["width"]),
                "height": float(box["height"]),
            },
            "viewport": vp,
        }

    def _scroll_into_view(
        self,
        steps: Sequence[SelectorStep],
        info: dict[str, Any],
        cfg: PlaywrightHumanConfig,
        raw_locator: Any | None = None,
    ) -> dict[str, Any]:
        for _ in range(max(1, cfg.scroll_max_rounds)):
            rect = info["rect"]
            vp = info["viewport"]
            dx, dy = _needs_scroll(rect, vp, cfg)
            if abs(dx) < 1.0 and abs(dy) < 1.0:
                break
            vp_w, vp_h = float(vp["width"]), float(vp["height"])
            if not (0.0 <= self.cursor.x <= vp_w and 0.0 <= self.cursor.y <= vp_h):
                self.mouse_move(
                    round(vp_w * self.rng.uniform(0.35, 0.65), 2),
                    round(vp_h * self.rng.uniform(0.35, 0.65), 2),
                    cfg=cfg,
                )
                self._wait(self.rng.uniform(*cfg.scroll_pre_move_ms), cfg)
            prev_x, prev_y = float(rect["x"]), float(rect["y"])
            self.mouse_wheel(dx, dy, cfg=cfg)
            updated = self._query_info(steps, raw_locator)
            if not updated.get("found"):
                break
            new_rect = updated["rect"]
            moved = abs(float(new_rect["x"]) - prev_x) + abs(float(new_rect["y"]) - prev_y)
            info = updated
            if moved < 1.0:
                break
        return info

    def _pick_hit_point(
        self,
        steps: Sequence[SelectorStep],
        info: dict[str, Any],
        *,
        position: Mapping[str, float] | None,
        force: bool,
        cfg: PlaywrightHumanConfig,
    ) -> tuple[float, float]:
        candidates = _candidate_points(
            info["rect"],
            info["viewport"],
            is_input=bool(info.get("isInput")),
            position=position,
            cfg=cfg,
            rng=self.rng,
        )
        if force or not self.world.available:
            return candidates[0]
        payload = [s.to_dict() for s in steps]
        last_interceptor = "unknown element"
        for px, py in candidates:
            res = self.world.call("hitTest", payload, px, py)
            if isinstance(res, dict) and res.get("hit"):
                return px, py
            if isinstance(res, dict) and res.get("interceptor"):
                last_interceptor = str(res["interceptor"])
        raise ActionabilityError(
            f"Element {_describe_steps(steps)} is occluded by {last_interceptor}"
        )

    def _prepare_target(
        self,
        steps: Sequence[SelectorStep],
        *,
        raw_locator: Any | None = None,
        require_visible: bool = True,
        require_enabled: bool = True,
        require_editable: bool = False,
        position: Mapping[str, float] | None = None,
        force: bool = False,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> tuple[dict[str, Any], float, float]:
        c = cfg or self.cfg
        desc = _describe_steps(steps)
        info = self._query_info(steps, raw_locator)
        _check_actionability_info(
            info,
            desc,
            require_visible=require_visible,
            require_enabled=require_enabled,
            require_editable=require_editable,
            force=force,
        )
        info = self._scroll_into_view(steps, info, c, raw_locator)
        tx, ty = self._pick_hit_point(steps, info, position=position, force=force, cfg=c)
        return info, tx, ty

    # -- high-level actions --------------------------------------------------

    def click(
        self,
        steps: Sequence[SelectorStep],
        *,
        raw_locator: Any | None = None,
        button: str = "left",
        click_count: int = 1,
        delay: float | None = None,
        position: Mapping[str, float] | None = None,
        modifiers: Sequence[str] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            position=position,
            force=force,
            cfg=c,
        )
        if trial:
            return
        self.mouse_click(tx, ty, button=button, click_count=click_count, delay=delay, modifiers=modifiers, cfg=c)
        self._idle_drift(c)

    def hover(
        self,
        steps: Sequence[SelectorStep],
        *,
        raw_locator: Any | None = None,
        position: Mapping[str, float] | None = None,
        modifiers: Sequence[str] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=False,
            position=position,
            force=force,
            cfg=c,
        )
        if trial:
            return
        mask = 0
        held: list[str] = []
        try:
            for mod in modifiers or ():
                resolved = ("Meta" if self._is_mac() else "Control") if mod == "ControlOrMeta" else mod
                mask = self._modifier_down(resolved, mask)
                held.append(resolved)
            self.mouse_move(tx, ty, cfg=c)
        finally:
            for mod in reversed(held):
                mask = self._modifier_up(mod, mask)
        self._idle_drift(c)

    def type_target(
        self,
        steps: Sequence[SelectorStep],
        text: str,
        *,
        raw_locator: Any | None = None,
        delay: float | None = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        desc = self._handle_field_switch(steps, c)
        _, tx, ty = self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            require_editable=True,
            force=force,
            cfg=c,
        )
        self.mouse_click(tx, ty, cfg=c)
        self._last_input_desc = desc
        self.keyboard_type(text, delay=delay, cfg=c)
        self._idle_drift(c)

    def fill(
        self,
        steps: Sequence[SelectorStep],
        value: str,
        *,
        raw_locator: Any | None = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        desc = self._handle_field_switch(steps, c)
        _, tx, ty = self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            require_editable=True,
            force=force,
            cfg=c,
        )
        self.mouse_click(tx, ty, cfg=c)
        self._last_input_desc = desc
        self.keyboard_press("Meta+a" if self._is_mac() else "Control+a", cfg=c)
        self._wait(self.rng.uniform(35.0, 90.0), c)
        self.keyboard_press("Backspace", cfg=c)
        if value:
            self.keyboard_type(str(value), cfg=c)
        self._idle_drift(c)

    def press_target(
        self,
        steps: Sequence[SelectorStep],
        key: str,
        *,
        raw_locator: Any | None = None,
        delay: float | None = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            force=force,
            cfg=c,
        )
        self.mouse_click(tx, ty, cfg=c)
        self.keyboard_press(key, delay=delay, cfg=c)
        self._idle_drift(c)

    def set_checked(
        self,
        steps: Sequence[SelectorStep],
        desired: bool,
        *,
        raw_locator: Any | None = None,
        position: Mapping[str, float] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        info, tx, ty = self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            position=position,
            force=force,
            cfg=c,
        )
        if trial or bool(info.get("checked")) == bool(desired):
            return
        self.mouse_click(tx, ty, cfg=c)
        self._idle_drift(c)

    def select_option(
        self,
        steps: Sequence[SelectorStep],
        value: Any = None,
        *,
        raw_locator: Any | None = None,
        index: Any = None,
        label: Any = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **extra: Any,
    ) -> list[str]:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            force=force,
            cfg=c,
        )
        self.mouse_click(tx, ty, cfg=c)
        spec = _normalize_select_spec(value, index=index, label=label)
        if self.world.available:
            res = self.world.call("selectOption", [s.to_dict() for s in steps], spec)
            if isinstance(res, dict):
                if "error" in res:
                    raise ActionabilityError(res["error"])
                values = list(res.get("values") or [])
                # Close the native <select> popup opened by the click above.
                self.keyboard_press("Escape", cfg=c)
                return values
        loc = self._raw_locator_for_steps(steps, raw_locator)
        if loc is not None and hasattr(loc, "select_option"):
            kwargs: dict[str, Any] = {}
            if value is not None:
                kwargs["value"] = value
            if index is not None:
                kwargs["index"] = index
            if label is not None:
                kwargs["label"] = label
            return list(loc.select_option(**kwargs))
        if hasattr(self.originals, "select_option") and steps and steps[0].selector:
            return list(
                self.originals.select_option(
                    steps[0].selector, value=value, index=index, label=label, **extra
                )
            )
        return []

    def drag_and_drop(
        self,
        source: str,
        target: str,
        *,
        source_position: Mapping[str, float] | None = None,
        target_position: Mapping[str, float] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        src_steps = [SelectorStep(selector=source)]
        dst_steps = [SelectorStep(selector=target)]
        _, sx, sy = self._prepare_target(
            src_steps,
            require_visible=True,
            require_enabled=True,
            position=source_position,
            force=force,
            cfg=c,
        )
        _, tx, ty = self._prepare_target(
            dst_steps,
            require_visible=True,
            require_enabled=False,
            position=target_position,
            force=force,
            cfg=c,
        )
        if trial:
            return
        self.mouse_move(sx, sy, cfg=c)
        aim_ms, _ = plan_click_timing(c, self.rng)
        self._wait(aim_ms, c)
        self._dispatch_mouse_button("mousePressed", sx, sy, button="left", click_count=1)
        self._wait(self.rng.uniform(*c.drag_hold_ms), c)
        self.mouse_move(tx, ty, buttons=1, cfg=c)
        self._wait(self.rng.uniform(*c.drag_hold_ms), c)
        self._dispatch_mouse_button("mouseReleased", tx, ty, button="left", click_count=1)


# ---------------------------------------------------------------------------
# Async Original-Method Holder & Driver
# ---------------------------------------------------------------------------


class _AsyncOriginals:
    """Stores raw unpatched async page/mouse/keyboard callables before wrapping."""

    def __init__(self, page: Any) -> None:
        self.page = page
        for name in (
            "click", "dblclick", "hover", "type", "fill", "press",
            "check", "uncheck", "select_option", "drag_and_drop",
            "locator", "goto",
        ):
            if hasattr(page, name):
                setattr(self, name, getattr(page, name))
        mouse = getattr(page, "mouse", None)
        if mouse is not None:
            for name in ("move", "click", "dblclick", "down", "up", "wheel"):
                if hasattr(mouse, name):
                    setattr(self, f"mouse_{name}", getattr(mouse, name))
        kb = getattr(page, "keyboard", None)
        if kb is not None:
            for name in ("type", "press", "down", "up", "insert_text"):
                if hasattr(kb, name):
                    setattr(self, f"keyboard_{name}", getattr(kb, name))


class _AsyncHumanDriver:
    """Async humanization engine bound to one async Playwright ``Page``."""

    def __init__(
        self,
        page: Any,
        cfg: PlaywrightHumanConfig,
        cursor: CursorState,
        originals: _AsyncOriginals,
    ) -> None:
        self.page = page
        self.cfg = cfg
        self.cursor = cursor
        self.originals = originals
        self.world = AsyncIsolatedWorld(page)
        self.rng = random.Random(cfg.seed) if cfg.seed is not None else random.Random()
        self._platform_cache: str | None = None
        self._last_input_desc: str | None = None

    async def _wait(self, delay_ms: float, cfg: PlaywrightHumanConfig) -> None:
        if cfg.sleep and delay_ms > 0 and cfg.time_scale > 0:
            await asyncio.sleep(delay_ms * cfg.time_scale / 1000.0)

    async def _handle_field_switch(
        self, steps: Sequence[SelectorStep], cfg: PlaywrightHumanConfig
    ) -> str:
        desc = _describe_steps(steps)
        if self._last_input_desc is not None and self._last_input_desc != desc:
            await self._wait(self.rng.uniform(*cfg.field_switch_ms), cfg)
        return desc

    async def _idle_drift(self, c: PlaywrightHumanConfig | None = None) -> None:
        cfg = c or self.cfg
        if not cfg.idle_between_actions or not self.cursor.initialized:
            return
        max_drift = max(0.0, float(cfg.idle_drift_px))
        dx = self.rng.uniform(-max_drift, max_drift) if max_drift > 0 else 0.0
        dy = self.rng.uniform(-max_drift, max_drift) if max_drift > 0 else 0.0
        nx = max(0.0, self.cursor.x + dx)
        ny = max(0.0, self.cursor.y + dy)
        await self._dispatch_mouse_move(nx, ny, buttons=0)
        self.cursor.x, self.cursor.y = nx, ny
        await self._wait(self.rng.uniform(*cfg.idle_duration_ms), cfg)

    async def _is_mac(self) -> bool:
        if self._platform_cache is None:
            sess = await self.world._ensure_session()
            if sess is not None:
                try:
                    self._platform_cache = str(await self.world.call("platform") or "")
                except Exception:
                    self._platform_cache = ""
            else:
                self._platform_cache = ""
        return self._platform_cache.lower().startswith("mac")

    async def _ensure_cursor(self, cfg: PlaywrightHumanConfig) -> None:
        if not self.cursor.initialized:
            self.cursor.x = round(self.rng.uniform(*cfg.initial_cursor_x), 2)
            self.cursor.y = round(self.rng.uniform(*cfg.initial_cursor_y), 2)
            await self._dispatch_mouse_move(self.cursor.x, self.cursor.y, buttons=0)
            self.cursor.initialized = True

    async def _dispatch_mouse_move(self, x: float, y: float, *, buttons: int = 0) -> None:
        ok, _ = await self.world.cdp_send(
            "Input.dispatchMouseEvent",
            {"type": "mouseMoved", "x": float(x), "y": float(y), "buttons": buttons},
        )
        if not ok and hasattr(self.originals, "mouse_move"):
            await _maybe_await(self.originals.mouse_move(float(x), float(y)))

    async def _dispatch_mouse_button(
        self,
        event_type: str,
        x: float,
        y: float,
        *,
        button: str = "left",
        click_count: int = 1,
    ) -> None:
        buttons = _BUTTON_MASKS.get(button, 1) if event_type == "mousePressed" else 0
        ok, _ = await self.world.cdp_send(
            "Input.dispatchMouseEvent",
            {
                "type": event_type,
                "x": float(x),
                "y": float(y),
                "button": button,
                "buttons": buttons,
                "clickCount": int(click_count),
            },
        )
        if not ok:
            if event_type == "mousePressed" and hasattr(self.originals, "mouse_down"):
                await _maybe_await(self.originals.mouse_down(button=button, click_count=click_count))
            elif event_type == "mouseReleased" and hasattr(self.originals, "mouse_up"):
                await _maybe_await(self.originals.mouse_up(button=button, click_count=click_count))

    async def _dispatch_mouse_wheel(self, delta_x: float, delta_y: float) -> None:
        ok, _ = await self.world.cdp_send(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseWheel",
                "x": float(self.cursor.x),
                "y": float(self.cursor.y),
                "deltaX": float(delta_x),
                "deltaY": float(delta_y),
            },
        )
        if not ok and hasattr(self.originals, "mouse_wheel"):
            await _maybe_await(self.originals.mouse_wheel(float(delta_x), float(delta_y)))

    async def _dispatch_key_event(self, ev: KeyEvent, *, extra_modifiers: int = 0) -> None:
        is_non_ascii = (bool(ev.text) and not ev.text.isascii()) or (
            len(ev.key) == 1 and not ev.key.isascii()
        )
        if is_non_ascii:
            if ev.action == "down":
                txt = ev.text or ev.key
                ok, _ = await self.world.cdp_send("Input.insertText", {"text": txt})
                if not ok and hasattr(self.originals, "keyboard_insert_text"):
                    await _maybe_await(self.originals.keyboard_insert_text(txt))
            return

        modifiers = (8 if ev.shift else 0) | extra_modifiers
        params: dict[str, Any] = {
            "type": "keyDown" if ev.action == "down" else "keyUp",
            "key": ev.key,
            "code": ev.code,
            "windowsVirtualKeyCode": ev.vk,
            "nativeVirtualKeyCode": ev.vk,
            "modifiers": modifiers,
        }
        if ev.action == "down" and ev.text and len(ev.text) == 1:
            params["text"] = ev.text
            params["unmodifiedText"] = ev.text
        ok, _ = await self.world.cdp_send("Input.dispatchKeyEvent", params)
        if not ok:
            if ev.key in SHIFT_SYMBOLS:
                if ev.action == "down":
                    if hasattr(self.originals, "keyboard_insert_text"):
                        await _maybe_await(self.originals.keyboard_insert_text(ev.text or ev.key))
                    elif hasattr(self.originals, "keyboard_down"):
                        await _maybe_await(self.originals.keyboard_down(ev.key))
                elif not hasattr(self.originals, "keyboard_insert_text") and hasattr(
                    self.originals, "keyboard_up"
                ):
                    await _maybe_await(self.originals.keyboard_up(ev.key))
            elif ev.action == "down" and hasattr(self.originals, "keyboard_down"):
                await _maybe_await(self.originals.keyboard_down(ev.key))
            elif ev.action == "up" and hasattr(self.originals, "keyboard_up"):
                await _maybe_await(self.originals.keyboard_up(ev.key))

    async def _modifier_down(self, mod: str, active_mask: int) -> int:
        key, code, vk, _, _ = _resolve_key_spec(mod)
        new_mask = active_mask | _MODIFIER_BITS.get(key, 0)
        await self._dispatch_key_event(
            KeyEvent("down", key, code, vk, key == "Shift", 0.0), extra_modifiers=new_mask
        )
        return new_mask

    async def _modifier_up(self, mod: str, active_mask: int) -> int:
        key, code, vk, _, _ = _resolve_key_spec(mod)
        new_mask = active_mask & ~_MODIFIER_BITS.get(key, 0)
        await self._dispatch_key_event(
            KeyEvent("up", key, code, vk, False, 0.0), extra_modifiers=new_mask
        )
        return new_mask

    # -- low-level humanized mouse/keyboard ----------------------------------

    async def mouse_move(
        self,
        x: float,
        y: float,
        *,
        steps: int | None = None,
        buttons: int = 0,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        await self._ensure_cursor(c)
        move_cfg = c
        if steps is not None and steps > 0:
            move_cfg = replace(c, mouse_steps=(int(steps), int(steps)), mouse_overshoot_chance=0.0)
        points = plan_mouse_move((self.cursor.x, self.cursor.y), (float(x), float(y)), cfg=move_cfg, rng=self.rng)
        for px, py, dt_ms in points:
            await self._wait(dt_ms, move_cfg)
            await self._dispatch_mouse_move(px, py, buttons=buttons)
            self.cursor.x, self.cursor.y = px, py
        self.cursor.x, self.cursor.y = float(x), float(y)

    async def mouse_click(
        self,
        x: float,
        y: float,
        *,
        button: str = "left",
        click_count: int = 1,
        delay: float | None = None,
        modifiers: Sequence[str] | None = None,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        await self.mouse_move(x, y, cfg=c)
        aim_ms, hold_ms = plan_click_timing(c, self.rng)
        if delay is not None:
            hold_ms = float(delay)
        await self._wait(aim_ms, c)
        mask = 0
        held_mods: list[str] = []
        try:
            for mod in modifiers or ():
                resolved = ("Meta" if await self._is_mac() else "Control") if mod == "ControlOrMeta" else mod
                mask = await self._modifier_down(resolved, mask)
                held_mods.append(resolved)
            for idx in range(1, max(1, int(click_count)) + 1):
                if idx > 1:
                    await self._wait(self.rng.uniform(*c.dblclick_gap_ms), c)
                await self._dispatch_mouse_button("mousePressed", x, y, button=button, click_count=idx)
                await self._wait(hold_ms, c)
                await self._dispatch_mouse_button("mouseReleased", x, y, button=button, click_count=idx)
        finally:
            for mod in reversed(held_mods):
                mask = await self._modifier_up(mod, mask)

    async def mouse_wheel(
        self,
        delta_x: float,
        delta_y: float,
        *,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        await self._ensure_cursor(c)
        if delta_y:
            for dy, delay_ms in plan_scroll(float(delta_y), cfg=c, rng=self.rng):
                await self._wait(delay_ms, c)
                await self._dispatch_mouse_wheel(0.0, dy)
        if delta_x:
            for dx, delay_ms in plan_scroll(float(delta_x), cfg=c, rng=self.rng):
                await self._wait(delay_ms, c)
                await self._dispatch_mouse_wheel(dx, 0.0)

    async def keyboard_type(
        self,
        text: str,
        *,
        delay: float | None = None,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        if delay is not None:
            c = replace(c, typing_delay_ms=max(1.0, float(delay)))
        for ev in typing_schedule(text, cfg=c, rng=self.rng):
            await self._wait(ev.delay_ms, c)
            await self._dispatch_key_event(ev)

    async def keyboard_press(
        self,
        key: str,
        *,
        delay: float | None = None,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> None:
        c = cfg or self.cfg
        mods, main = _parse_key_chord(key, is_mac=await self._is_mac())
        m_key, m_code, m_vk, needs_shift, m_text = _resolve_key_spec(main)
        if needs_shift and "Shift" not in mods:
            mods.append("Shift")
        hold_ms = float(delay) if delay is not None else self.rng.uniform(*c.key_hold_ms)
        mask = 0
        held: list[str] = []
        try:
            for mod in mods:
                mask = await self._modifier_down(mod, mask)
                held.append(mod)
                await self._wait(self.rng.uniform(*c.shift_down_ms) * 0.5, c)
            await self._dispatch_key_event(
                KeyEvent("down", m_key, m_code, m_vk, bool(mask & 8), 0.0, m_text),
                extra_modifiers=mask,
            )
            await self._wait(hold_ms, c)
            await self._dispatch_key_event(
                KeyEvent("up", m_key, m_code, m_vk, bool(mask & 8), 0.0, ""),
                extra_modifiers=mask,
            )
        finally:
            for mod in reversed(held):
                mask = await self._modifier_up(mod, mask)

    # -- DOM query / scroll / hit-target -------------------------------------

    def _raw_locator_for_steps(
        self,
        steps: Sequence[SelectorStep],
        raw_locator: Any | None = None,
    ) -> Any | None:
        if raw_locator is not None:
            return raw_locator
        if not hasattr(self.originals, "locator"):
            return None
        loc = None
        for st in steps:
            if st.selector is not None:
                loc = self.originals.locator(st.selector) if loc is None else loc.locator(st.selector)
            if st.has_text is not None and loc is not None and hasattr(loc, "filter"):
                loc = loc.filter(has_text=st.has_text)
            if st.nth is not None and loc is not None:
                if st.nth == 0 and hasattr(loc, "first"):
                    loc = loc.first
                elif st.nth == -1 and hasattr(loc, "last"):
                    loc = loc.last
                elif hasattr(loc, "nth"):
                    loc = loc.nth(st.nth)
        return loc

    async def _query_info(
        self,
        steps: Sequence[SelectorStep],
        raw_locator: Any | None = None,
    ) -> dict[str, Any]:
        if await self.world._ensure_session() is not None:
            res = await self.world.call("query", [s.to_dict() for s in steps])
            if isinstance(res, dict):
                return res
        loc = self._raw_locator_for_steps(steps, raw_locator)
        vp_raw = getattr(self.page, "viewport_size", None) or {"width": 1280, "height": 720}
        vp = {
            "width": float(vp_raw.get("width", 1280)),
            "height": float(vp_raw.get("height", 720)),
            "scrollX": 0.0,
            "scrollY": 0.0,
            "maxScrollX": 0.0,
            "maxScrollY": 0.0,
        }
        if loc is None:
            return {"found": False, "count": 0, "viewport": vp}
        box = await _maybe_await(loc.bounding_box()) if hasattr(loc, "bounding_box") else None
        if box is None:
            return {"found": False, "count": 0, "viewport": vp}
        visible = bool(await _maybe_await(loc.is_visible())) if hasattr(loc, "is_visible") else True
        enabled = bool(await _maybe_await(loc.is_enabled())) if hasattr(loc, "is_enabled") else True
        editable = bool(await _maybe_await(loc.is_editable())) if hasattr(loc, "is_editable") else True
        checked = bool(await _maybe_await(loc.is_checked())) if hasattr(loc, "is_checked") else False
        return {
            "found": True,
            "count": 1,
            "visible": visible,
            "enabled": enabled,
            "editable": editable,
            "checked": checked,
            "isInput": editable,
            "tag": "input" if editable else "div",
            "inputType": "text" if editable else "",
            "rect": {
                "x": float(box["x"]),
                "y": float(box["y"]),
                "width": float(box["width"]),
                "height": float(box["height"]),
            },
            "viewport": vp,
        }

    async def _scroll_into_view(
        self,
        steps: Sequence[SelectorStep],
        info: dict[str, Any],
        cfg: PlaywrightHumanConfig,
        raw_locator: Any | None = None,
    ) -> dict[str, Any]:
        for _ in range(max(1, cfg.scroll_max_rounds)):
            rect = info["rect"]
            vp = info["viewport"]
            dx, dy = _needs_scroll(rect, vp, cfg)
            if abs(dx) < 1.0 and abs(dy) < 1.0:
                break
            vp_w, vp_h = float(vp["width"]), float(vp["height"])
            if not (0.0 <= self.cursor.x <= vp_w and 0.0 <= self.cursor.y <= vp_h):
                await self.mouse_move(
                    round(vp_w * self.rng.uniform(0.35, 0.65), 2),
                    round(vp_h * self.rng.uniform(0.35, 0.65), 2),
                    cfg=cfg,
                )
                await self._wait(self.rng.uniform(*cfg.scroll_pre_move_ms), cfg)
            prev_x, prev_y = float(rect["x"]), float(rect["y"])
            await self.mouse_wheel(dx, dy, cfg=cfg)
            updated = await self._query_info(steps, raw_locator)
            if not updated.get("found"):
                break
            new_rect = updated["rect"]
            moved = abs(float(new_rect["x"]) - prev_x) + abs(float(new_rect["y"]) - prev_y)
            info = updated
            if moved < 1.0:
                break
        return info

    async def _pick_hit_point(
        self,
        steps: Sequence[SelectorStep],
        info: dict[str, Any],
        *,
        position: Mapping[str, float] | None,
        force: bool,
        cfg: PlaywrightHumanConfig,
    ) -> tuple[float, float]:
        candidates = _candidate_points(
            info["rect"],
            info["viewport"],
            is_input=bool(info.get("isInput")),
            position=position,
            cfg=cfg,
            rng=self.rng,
        )
        if force or (await self.world._ensure_session()) is None:
            return candidates[0]
        payload = [s.to_dict() for s in steps]
        last_interceptor = "unknown element"
        for px, py in candidates:
            res = await self.world.call("hitTest", payload, px, py)
            if isinstance(res, dict) and res.get("hit"):
                return px, py
            if isinstance(res, dict) and res.get("interceptor"):
                last_interceptor = str(res["interceptor"])
        raise ActionabilityError(
            f"Element {_describe_steps(steps)} is occluded by {last_interceptor}"
        )

    async def _prepare_target(
        self,
        steps: Sequence[SelectorStep],
        *,
        raw_locator: Any | None = None,
        require_visible: bool = True,
        require_enabled: bool = True,
        require_editable: bool = False,
        position: Mapping[str, float] | None = None,
        force: bool = False,
        cfg: PlaywrightHumanConfig | None = None,
    ) -> tuple[dict[str, Any], float, float]:
        c = cfg or self.cfg
        desc = _describe_steps(steps)
        info = await self._query_info(steps, raw_locator)
        _check_actionability_info(
            info,
            desc,
            require_visible=require_visible,
            require_enabled=require_enabled,
            require_editable=require_editable,
            force=force,
        )
        info = await self._scroll_into_view(steps, info, c, raw_locator)
        tx, ty = await self._pick_hit_point(steps, info, position=position, force=force, cfg=c)
        return info, tx, ty

    # -- high-level actions --------------------------------------------------

    async def click(
        self,
        steps: Sequence[SelectorStep],
        *,
        raw_locator: Any | None = None,
        button: str = "left",
        click_count: int = 1,
        delay: float | None = None,
        position: Mapping[str, float] | None = None,
        modifiers: Sequence[str] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = await self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            position=position,
            force=force,
            cfg=c,
        )
        if trial:
            return
        await self.mouse_click(tx, ty, button=button, click_count=click_count, delay=delay, modifiers=modifiers, cfg=c)
        await self._idle_drift(c)

    async def hover(
        self,
        steps: Sequence[SelectorStep],
        *,
        raw_locator: Any | None = None,
        position: Mapping[str, float] | None = None,
        modifiers: Sequence[str] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = await self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=False,
            position=position,
            force=force,
            cfg=c,
        )
        if trial:
            return
        mask = 0
        held: list[str] = []
        try:
            for mod in modifiers or ():
                resolved = ("Meta" if await self._is_mac() else "Control") if mod == "ControlOrMeta" else mod
                mask = await self._modifier_down(resolved, mask)
                held.append(resolved)
            await self.mouse_move(tx, ty, cfg=c)
        finally:
            for mod in reversed(held):
                mask = await self._modifier_up(mod, mask)
        await self._idle_drift(c)

    async def type_target(
        self,
        steps: Sequence[SelectorStep],
        text: str,
        *,
        raw_locator: Any | None = None,
        delay: float | None = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        desc = await self._handle_field_switch(steps, c)
        _, tx, ty = await self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            require_editable=True,
            force=force,
            cfg=c,
        )
        await self.mouse_click(tx, ty, cfg=c)
        self._last_input_desc = desc
        await self.keyboard_type(text, delay=delay, cfg=c)
        await self._idle_drift(c)

    async def fill(
        self,
        steps: Sequence[SelectorStep],
        value: str,
        *,
        raw_locator: Any | None = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        desc = await self._handle_field_switch(steps, c)
        _, tx, ty = await self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            require_editable=True,
            force=force,
            cfg=c,
        )
        await self.mouse_click(tx, ty, cfg=c)
        self._last_input_desc = desc
        await self.keyboard_press("Meta+a" if await self._is_mac() else "Control+a", cfg=c)
        await self._wait(self.rng.uniform(35.0, 90.0), c)
        await self.keyboard_press("Backspace", cfg=c)
        if value:
            await self.keyboard_type(str(value), cfg=c)
        await self._idle_drift(c)

    async def press_target(
        self,
        steps: Sequence[SelectorStep],
        key: str,
        *,
        raw_locator: Any | None = None,
        delay: float | None = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = await self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            force=force,
            cfg=c,
        )
        await self.mouse_click(tx, ty, cfg=c)
        await self.keyboard_press(key, delay=delay, cfg=c)
        await self._idle_drift(c)

    async def set_checked(
        self,
        steps: Sequence[SelectorStep],
        desired: bool,
        *,
        raw_locator: Any | None = None,
        position: Mapping[str, float] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        info, tx, ty = await self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            position=position,
            force=force,
            cfg=c,
        )
        if trial or bool(info.get("checked")) == bool(desired):
            return
        await self.mouse_click(tx, ty, cfg=c)
        await self._idle_drift(c)

    async def select_option(
        self,
        steps: Sequence[SelectorStep],
        value: Any = None,
        *,
        raw_locator: Any | None = None,
        index: Any = None,
        label: Any = None,
        force: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **extra: Any,
    ) -> list[str]:
        c = _merge_call_config(self.cfg, human_config)
        _, tx, ty = await self._prepare_target(
            steps,
            raw_locator=raw_locator,
            require_visible=True,
            require_enabled=True,
            force=force,
            cfg=c,
        )
        await self.mouse_click(tx, ty, cfg=c)
        spec = _normalize_select_spec(value, index=index, label=label)
        if await self.world._ensure_session() is not None:
            res = await self.world.call("selectOption", [s.to_dict() for s in steps], spec)
            if isinstance(res, dict):
                if "error" in res:
                    raise ActionabilityError(res["error"])
                values = list(res.get("values") or [])
                # Close the native <select> popup opened by the click above.
                await self.keyboard_press("Escape", cfg=c)
                return values
        loc = self._raw_locator_for_steps(steps, raw_locator)
        if loc is not None and hasattr(loc, "select_option"):
            kwargs: dict[str, Any] = {}
            if value is not None:
                kwargs["value"] = value
            if index is not None:
                kwargs["index"] = index
            if label is not None:
                kwargs["label"] = label
            return list(await _maybe_await(loc.select_option(**kwargs)))
        if hasattr(self.originals, "select_option") and steps and steps[0].selector:
            return list(
                await _maybe_await(
                    self.originals.select_option(
                        steps[0].selector, value=value, index=index, label=label, **extra
                    )
                )
            )
        return []

    async def drag_and_drop(
        self,
        source: str,
        target: str,
        *,
        source_position: Mapping[str, float] | None = None,
        target_position: Mapping[str, float] | None = None,
        force: bool = False,
        trial: bool = False,
        human_config: Mapping[str, Any] | HumanConfig | None = None,
        **_extra: Any,
    ) -> None:
        c = _merge_call_config(self.cfg, human_config)
        src_steps = [SelectorStep(selector=source)]
        dst_steps = [SelectorStep(selector=target)]
        _, sx, sy = await self._prepare_target(
            src_steps,
            require_visible=True,
            require_enabled=True,
            position=source_position,
            force=force,
            cfg=c,
        )
        _, tx, ty = await self._prepare_target(
            dst_steps,
            require_visible=True,
            require_enabled=False,
            position=target_position,
            force=force,
            cfg=c,
        )
        if trial:
            return
        await self.mouse_move(sx, sy, cfg=c)
        aim_ms, _ = plan_click_timing(c, self.rng)
        await self._wait(aim_ms, c)
        await self._dispatch_mouse_button("mousePressed", sx, sy, button="left", click_count=1)
        await self._wait(self.rng.uniform(*c.drag_hold_ms), c)
        await self.mouse_move(tx, ty, buttons=1, cfg=c)
        await self._wait(self.rng.uniform(*c.drag_hold_ms), c)
        await self._dispatch_mouse_button("mouseReleased", tx, ty, button="left", click_count=1)


# ---------------------------------------------------------------------------
# Humanized Locator Wrappers (Sync & Async)
# ---------------------------------------------------------------------------


class HumanLocator:
    """Sync Playwright ``Locator`` wrapper preserving humanization across chains."""

    def __init__(
        self,
        driver: _SyncHumanDriver,
        raw: Any,
        steps: tuple[SelectorStep, ...],
    ) -> None:
        self._driver = driver
        self._raw = raw
        self._steps = steps

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw, name)

    # -- chaining ------------------------------------------------------------

    def locator(self, selector: str, **kwargs: Any) -> "HumanLocator":
        sub = self._raw.locator(selector, **kwargs) if hasattr(self._raw, "locator") else self._raw
        has_text = kwargs.get("has_text")
        step = SelectorStep(selector=selector, has_text=str(has_text) if has_text is not None else None)
        return HumanLocator(self._driver, sub, self._steps + (step,))

    @property
    def first(self) -> "HumanLocator":
        sub = self._raw.first if hasattr(self._raw, "first") else self._raw
        return HumanLocator(self._driver, sub, self._steps + (SelectorStep(nth=0),))

    @property
    def last(self) -> "HumanLocator":
        sub = self._raw.last if hasattr(self._raw, "last") else self._raw
        return HumanLocator(self._driver, sub, self._steps + (SelectorStep(nth=-1),))

    def nth(self, index: int) -> "HumanLocator":
        sub = self._raw.nth(index) if hasattr(self._raw, "nth") else self._raw
        return HumanLocator(self._driver, sub, self._steps + (SelectorStep(nth=int(index)),))

    def filter(self, *, has_text: str | None = None, **kwargs: Any) -> "HumanLocator":
        call_kwargs = dict(kwargs)
        if has_text is not None:
            call_kwargs["has_text"] = has_text
        sub = self._raw.filter(**call_kwargs) if hasattr(self._raw, "filter") else self._raw
        step = SelectorStep(has_text=str(has_text) if has_text is not None else None)
        return HumanLocator(self._driver, sub, self._steps + (step,))

    # -- actions -------------------------------------------------------------

    def click(self, **kwargs: Any) -> None:
        self._driver.click(self._steps, raw_locator=self._raw, **kwargs)

    def dblclick(self, **kwargs: Any) -> None:
        kwargs["click_count"] = 2
        self._driver.click(self._steps, raw_locator=self._raw, **kwargs)

    def hover(self, **kwargs: Any) -> None:
        self._driver.hover(self._steps, raw_locator=self._raw, **kwargs)

    def fill(self, value: str, **kwargs: Any) -> None:
        self._driver.fill(self._steps, value, raw_locator=self._raw, **kwargs)

    def type(self, text: str, **kwargs: Any) -> None:
        self._driver.type_target(self._steps, text, raw_locator=self._raw, **kwargs)

    def press_sequentially(self, text: str, **kwargs: Any) -> None:
        self._driver.type_target(self._steps, text, raw_locator=self._raw, **kwargs)

    def press(self, key: str, **kwargs: Any) -> None:
        self._driver.press_target(self._steps, key, raw_locator=self._raw, **kwargs)

    def check(self, **kwargs: Any) -> None:
        self._driver.set_checked(self._steps, True, raw_locator=self._raw, **kwargs)

    def uncheck(self, **kwargs: Any) -> None:
        self._driver.set_checked(self._steps, False, raw_locator=self._raw, **kwargs)

    def select_option(self, value: Any = None, **kwargs: Any) -> list[str]:
        return self._driver.select_option(self._steps, value, raw_locator=self._raw, **kwargs)


class AsyncHumanLocator:
    """Async Playwright ``Locator`` wrapper preserving humanization across chains."""

    def __init__(
        self,
        driver: _AsyncHumanDriver,
        raw: Any,
        steps: tuple[SelectorStep, ...],
    ) -> None:
        self._driver = driver
        self._raw = raw
        self._steps = steps

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw, name)

    # -- chaining ------------------------------------------------------------

    def locator(self, selector: str, **kwargs: Any) -> "AsyncHumanLocator":
        sub = self._raw.locator(selector, **kwargs) if hasattr(self._raw, "locator") else self._raw
        has_text = kwargs.get("has_text")
        step = SelectorStep(selector=selector, has_text=str(has_text) if has_text is not None else None)
        return AsyncHumanLocator(self._driver, sub, self._steps + (step,))

    @property
    def first(self) -> "AsyncHumanLocator":
        sub = self._raw.first if hasattr(self._raw, "first") else self._raw
        return AsyncHumanLocator(self._driver, sub, self._steps + (SelectorStep(nth=0),))

    @property
    def last(self) -> "AsyncHumanLocator":
        sub = self._raw.last if hasattr(self._raw, "last") else self._raw
        return AsyncHumanLocator(self._driver, sub, self._steps + (SelectorStep(nth=-1),))

    def nth(self, index: int) -> "AsyncHumanLocator":
        sub = self._raw.nth(index) if hasattr(self._raw, "nth") else self._raw
        return AsyncHumanLocator(self._driver, sub, self._steps + (SelectorStep(nth=int(index)),))

    def filter(self, *, has_text: str | None = None, **kwargs: Any) -> "AsyncHumanLocator":
        call_kwargs = dict(kwargs)
        if has_text is not None:
            call_kwargs["has_text"] = has_text
        sub = self._raw.filter(**call_kwargs) if hasattr(self._raw, "filter") else self._raw
        step = SelectorStep(has_text=str(has_text) if has_text is not None else None)
        return AsyncHumanLocator(self._driver, sub, self._steps + (step,))

    # -- actions -------------------------------------------------------------

    async def click(self, **kwargs: Any) -> None:
        await self._driver.click(self._steps, raw_locator=self._raw, **kwargs)

    async def dblclick(self, **kwargs: Any) -> None:
        kwargs["click_count"] = 2
        await self._driver.click(self._steps, raw_locator=self._raw, **kwargs)

    async def hover(self, **kwargs: Any) -> None:
        await self._driver.hover(self._steps, raw_locator=self._raw, **kwargs)

    async def fill(self, value: str, **kwargs: Any) -> None:
        await self._driver.fill(self._steps, value, raw_locator=self._raw, **kwargs)

    async def type(self, text: str, **kwargs: Any) -> None:
        await self._driver.type_target(self._steps, text, raw_locator=self._raw, **kwargs)

    async def press_sequentially(self, text: str, **kwargs: Any) -> None:
        await self._driver.type_target(self._steps, text, raw_locator=self._raw, **kwargs)

    async def press(self, key: str, **kwargs: Any) -> None:
        await self._driver.press_target(self._steps, key, raw_locator=self._raw, **kwargs)

    async def check(self, **kwargs: Any) -> None:
        await self._driver.set_checked(self._steps, True, raw_locator=self._raw, **kwargs)

    async def uncheck(self, **kwargs: Any) -> None:
        await self._driver.set_checked(self._steps, False, raw_locator=self._raw, **kwargs)

    async def select_option(self, value: Any = None, **kwargs: Any) -> list[str]:
        return await self._driver.select_option(self._steps, value, raw_locator=self._raw, **kwargs)


# ---------------------------------------------------------------------------
# Public Sync Patchers: humanize_page / humanize_context / humanize_browser
# ---------------------------------------------------------------------------


def _resolve_patch_cfg(
    preset: HumanPreset,
    config: Mapping[str, Any] | HumanConfig | None,
    overrides: Mapping[str, Any] | None,
) -> PlaywrightHumanConfig:
    cfg = resolve_human_config(preset, config)
    if overrides:
        cfg = resolve_human_config(preset, {**dataclasses.asdict(cfg), **dict(overrides)})
    return cfg


def humanize_page(
    page: Any,
    *,
    preset: HumanPreset = "default",
    config: Mapping[str, Any] | HumanConfig | None = None,
    overrides: Mapping[str, Any] | None = None,
    cursor: CursorState | None = None,
) -> Any:
    """Patch a sync Playwright ``Page`` with humanized input and isolated-world DOM checks."""
    cfg = _resolve_patch_cfg(preset, config, overrides)
    existing: _SyncHumanDriver | None = getattr(page, "_human_driver", None)
    if existing is not None:
        existing.cfg = cfg
        page._human_config = cfg
        return page

    originals = _SyncOriginals(page)
    cursor_state = cursor if cursor is not None else CursorState()
    driver = _SyncHumanDriver(page, cfg, cursor_state, originals)

    page._human_driver = driver
    page._human_original = originals
    page._human_config = cfg
    page._human_cursor = cursor_state
    page._human_world = driver.world

    if hasattr(page, "on"):
        try:
            page.on("framenavigated", _make_frame_navigation_handler(page, driver.world))
        except Exception:
            pass

    def click(selector: str, **kwargs: Any) -> None:
        driver.click((SelectorStep(selector=selector),), **kwargs)

    def dblclick(selector: str, **kwargs: Any) -> None:
        kwargs["click_count"] = 2
        driver.click((SelectorStep(selector=selector),), **kwargs)

    def hover(selector: str, **kwargs: Any) -> None:
        driver.hover((SelectorStep(selector=selector),), **kwargs)

    def type_(selector: str, text: str, **kwargs: Any) -> None:
        driver.type_target((SelectorStep(selector=selector),), text, **kwargs)

    def fill(selector: str, value: str, **kwargs: Any) -> None:
        driver.fill((SelectorStep(selector=selector),), value, **kwargs)

    def press(selector: str, key: str, **kwargs: Any) -> None:
        driver.press_target((SelectorStep(selector=selector),), key, **kwargs)

    def check(selector: str, **kwargs: Any) -> None:
        driver.set_checked((SelectorStep(selector=selector),), True, **kwargs)

    def uncheck(selector: str, **kwargs: Any) -> None:
        driver.set_checked((SelectorStep(selector=selector),), False, **kwargs)

    def select_option(selector: str, value: Any = None, **kwargs: Any) -> list[str]:
        return driver.select_option((SelectorStep(selector=selector),), value, **kwargs)

    def drag_and_drop(source: str, target: str, **kwargs: Any) -> None:
        driver.drag_and_drop(source, target, **kwargs)

    def locator(selector: str, **kwargs: Any) -> HumanLocator:
        raw = originals.locator(selector, **kwargs) if hasattr(originals, "locator") else None
        has_text = kwargs.get("has_text")
        step = SelectorStep(selector=selector, has_text=str(has_text) if has_text is not None else None)
        return HumanLocator(driver, raw, (step,))

    def goto(url: str, **kwargs: Any) -> Any:
        driver.world.invalidate()
        try:
            return originals.goto(url, **kwargs)
        finally:
            driver.world.invalidate()

    page.click = click
    page.dblclick = dblclick
    page.hover = hover
    page.type = type_
    page.fill = fill
    page.press = press
    page.check = check
    page.uncheck = uncheck
    page.select_option = select_option
    page.drag_and_drop = drag_and_drop
    page.locator = locator
    if hasattr(originals, "goto"):
        page.goto = goto

    mouse = getattr(page, "mouse", None)
    if mouse is not None:
        def mouse_move(x: float, y: float, *, steps: int | None = None, human_config: Any = None) -> None:
            driver.mouse_move(x, y, steps=steps, cfg=_merge_call_config(driver.cfg, human_config))

        def mouse_click(
            x: float,
            y: float,
            *,
            button: str = "left",
            click_count: int = 1,
            delay: float | None = None,
            human_config: Any = None,
        ) -> None:
            driver.mouse_click(
                x, y, button=button, click_count=click_count, delay=delay,
                cfg=_merge_call_config(driver.cfg, human_config),
            )

        def mouse_dblclick(
            x: float,
            y: float,
            *,
            button: str = "left",
            delay: float | None = None,
            human_config: Any = None,
        ) -> None:
            driver.mouse_click(
                x, y, button=button, click_count=2, delay=delay,
                cfg=_merge_call_config(driver.cfg, human_config),
            )

        def mouse_wheel(delta_x: float, delta_y: float, *, human_config: Any = None) -> None:
            driver.mouse_wheel(delta_x, delta_y, cfg=_merge_call_config(driver.cfg, human_config))

        mouse.move = mouse_move
        mouse.click = mouse_click
        mouse.dblclick = mouse_dblclick
        mouse.wheel = mouse_wheel

    kb = getattr(page, "keyboard", None)
    if kb is not None:
        def kb_type(text: str, *, delay: float | None = None, human_config: Any = None) -> None:
            driver.keyboard_type(text, delay=delay, cfg=_merge_call_config(driver.cfg, human_config))

        def kb_press(key: str, *, delay: float | None = None, human_config: Any = None) -> None:
            driver.keyboard_press(key, delay=delay, cfg=_merge_call_config(driver.cfg, human_config))

        kb.type = kb_type
        kb.press = kb_press

    return page


def humanize_context(
    context: Any,
    *,
    preset: HumanPreset = "default",
    config: Mapping[str, Any] | HumanConfig | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Any:
    """Patch a sync Playwright ``BrowserContext`` so all existing and future pages are humanized."""
    cfg = _resolve_patch_cfg(preset, config, overrides)
    if getattr(context, "_humanized", False):
        context._human_config = cfg
        for p in getattr(context, "pages", ()):
            humanize_page(p, config=cfg)
        return context

    context._humanized = True
    context._human_config = cfg
    for p in list(getattr(context, "pages", ())):
        humanize_page(p, config=cfg)

    if hasattr(context, "on"):
        try:
            context.on("page", lambda p: humanize_page(p, config=context._human_config))
        except Exception:
            pass

    if hasattr(context, "new_page"):
        orig_new_page = context.new_page

        def new_page(*args: Any, **kwargs: Any) -> Any:
            p = orig_new_page(*args, **kwargs)
            return humanize_page(p, config=context._human_config)

        context.new_page = new_page
    return context


def humanize_browser(
    browser: Any,
    *,
    preset: HumanPreset = "default",
    config: Mapping[str, Any] | HumanConfig | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Any:
    """Patch a sync Playwright ``Browser`` so all contexts/pages are humanized and default to ``no_viewport=True``."""
    cfg = _resolve_patch_cfg(preset, config, overrides)
    if getattr(browser, "_humanized", False):
        browser._human_config = cfg
        for ctx in getattr(browser, "contexts", ()):
            humanize_context(ctx, config=cfg)
        return browser

    browser._humanized = True
    browser._human_config = cfg
    for ctx in list(getattr(browser, "contexts", ())):
        humanize_context(ctx, config=cfg)

    if hasattr(browser, "new_context"):
        orig_new_context = browser.new_context

        def new_context(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            ctx = orig_new_context(*args, **kwargs)
            return humanize_context(ctx, config=browser._human_config)

        browser.new_context = new_context

    if hasattr(browser, "new_page"):
        orig_new_page = browser.new_page

        def new_page(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            p = orig_new_page(*args, **kwargs)
            return humanize_page(p, config=browser._human_config)

        browser.new_page = new_page

    return browser


# ---------------------------------------------------------------------------
# Public Async Patchers: humanize_page_async / humanize_context_async / humanize_browser_async
# ---------------------------------------------------------------------------


def humanize_page_async(
    page: Any,
    *,
    preset: HumanPreset = "default",
    config: Mapping[str, Any] | HumanConfig | None = None,
    overrides: Mapping[str, Any] | None = None,
    cursor: CursorState | None = None,
) -> Any:
    """Patch an async Playwright ``Page`` with humanized input and isolated-world DOM checks."""
    cfg = _resolve_patch_cfg(preset, config, overrides)
    existing: _AsyncHumanDriver | None = getattr(page, "_human_driver", None)
    if existing is not None:
        existing.cfg = cfg
        page._human_config = cfg
        return page

    originals = _AsyncOriginals(page)
    cursor_state = cursor if cursor is not None else CursorState()
    driver = _AsyncHumanDriver(page, cfg, cursor_state, originals)

    page._human_driver = driver
    page._human_original = originals
    page._human_config = cfg
    page._human_cursor = cursor_state
    page._human_world = driver.world

    if hasattr(page, "on"):
        try:
            page.on("framenavigated", _make_frame_navigation_handler(page, driver.world))
        except Exception:
            pass

    async def click(selector: str, **kwargs: Any) -> None:
        await driver.click((SelectorStep(selector=selector),), **kwargs)

    async def dblclick(selector: str, **kwargs: Any) -> None:
        kwargs["click_count"] = 2
        await driver.click((SelectorStep(selector=selector),), **kwargs)

    async def hover(selector: str, **kwargs: Any) -> None:
        await driver.hover((SelectorStep(selector=selector),), **kwargs)

    async def type_(selector: str, text: str, **kwargs: Any) -> None:
        await driver.type_target((SelectorStep(selector=selector),), text, **kwargs)

    async def fill(selector: str, value: str, **kwargs: Any) -> None:
        await driver.fill((SelectorStep(selector=selector),), value, **kwargs)

    async def press(selector: str, key: str, **kwargs: Any) -> None:
        await driver.press_target((SelectorStep(selector=selector),), key, **kwargs)

    async def check(selector: str, **kwargs: Any) -> None:
        await driver.set_checked((SelectorStep(selector=selector),), True, **kwargs)

    async def uncheck(selector: str, **kwargs: Any) -> None:
        await driver.set_checked((SelectorStep(selector=selector),), False, **kwargs)

    async def select_option(selector: str, value: Any = None, **kwargs: Any) -> list[str]:
        return await driver.select_option((SelectorStep(selector=selector),), value, **kwargs)

    async def drag_and_drop(source: str, target: str, **kwargs: Any) -> None:
        await driver.drag_and_drop(source, target, **kwargs)

    def locator(selector: str, **kwargs: Any) -> AsyncHumanLocator:
        raw = originals.locator(selector, **kwargs) if hasattr(originals, "locator") else None
        has_text = kwargs.get("has_text")
        step = SelectorStep(selector=selector, has_text=str(has_text) if has_text is not None else None)
        return AsyncHumanLocator(driver, raw, (step,))

    async def goto(url: str, **kwargs: Any) -> Any:
        driver.world.invalidate()
        try:
            return await _maybe_await(originals.goto(url, **kwargs))
        finally:
            driver.world.invalidate()

    page.click = click
    page.dblclick = dblclick
    page.hover = hover
    page.type = type_
    page.fill = fill
    page.press = press
    page.check = check
    page.uncheck = uncheck
    page.select_option = select_option
    page.drag_and_drop = drag_and_drop
    page.locator = locator
    if hasattr(originals, "goto"):
        page.goto = goto

    mouse = getattr(page, "mouse", None)
    if mouse is not None:
        async def mouse_move(x: float, y: float, *, steps: int | None = None, human_config: Any = None) -> None:
            await driver.mouse_move(x, y, steps=steps, cfg=_merge_call_config(driver.cfg, human_config))

        async def mouse_click(
            x: float,
            y: float,
            *,
            button: str = "left",
            click_count: int = 1,
            delay: float | None = None,
            human_config: Any = None,
        ) -> None:
            await driver.mouse_click(
                x, y, button=button, click_count=click_count, delay=delay,
                cfg=_merge_call_config(driver.cfg, human_config),
            )

        async def mouse_dblclick(
            x: float,
            y: float,
            *,
            button: str = "left",
            delay: float | None = None,
            human_config: Any = None,
        ) -> None:
            await driver.mouse_click(
                x, y, button=button, click_count=2, delay=delay,
                cfg=_merge_call_config(driver.cfg, human_config),
            )

        async def mouse_wheel(delta_x: float, delta_y: float, *, human_config: Any = None) -> None:
            await driver.mouse_wheel(delta_x, delta_y, cfg=_merge_call_config(driver.cfg, human_config))

        mouse.move = mouse_move
        mouse.click = mouse_click
        mouse.dblclick = mouse_dblclick
        mouse.wheel = mouse_wheel

    kb = getattr(page, "keyboard", None)
    if kb is not None:
        async def kb_type(text: str, *, delay: float | None = None, human_config: Any = None) -> None:
            await driver.keyboard_type(text, delay=delay, cfg=_merge_call_config(driver.cfg, human_config))

        async def kb_press(key: str, *, delay: float | None = None, human_config: Any = None) -> None:
            await driver.keyboard_press(key, delay=delay, cfg=_merge_call_config(driver.cfg, human_config))

        kb.type = kb_type
        kb.press = kb_press

    return page


def humanize_context_async(
    context: Any,
    *,
    preset: HumanPreset = "default",
    config: Mapping[str, Any] | HumanConfig | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Any:
    """Patch an async Playwright ``BrowserContext`` so all existing and future pages are humanized."""
    cfg = _resolve_patch_cfg(preset, config, overrides)
    if getattr(context, "_humanized", False):
        context._human_config = cfg
        for p in getattr(context, "pages", ()):
            humanize_page_async(p, config=cfg)
        return context

    context._humanized = True
    context._human_config = cfg
    for p in list(getattr(context, "pages", ())):
        humanize_page_async(p, config=cfg)

    if hasattr(context, "on"):
        try:
            context.on("page", lambda p: humanize_page_async(p, config=context._human_config))
        except Exception:
            pass

    if hasattr(context, "new_page"):
        orig_new_page = context.new_page

        async def new_page(*args: Any, **kwargs: Any) -> Any:
            p = await _maybe_await(orig_new_page(*args, **kwargs))
            return humanize_page_async(p, config=context._human_config)

        context.new_page = new_page
    return context


def humanize_browser_async(
    browser: Any,
    *,
    preset: HumanPreset = "default",
    config: Mapping[str, Any] | HumanConfig | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Any:
    """Patch an async Playwright ``Browser`` so all contexts/pages are humanized and default to ``no_viewport=True``."""
    cfg = _resolve_patch_cfg(preset, config, overrides)
    if getattr(browser, "_humanized", False):
        browser._human_config = cfg
        for ctx in getattr(browser, "contexts", ()):
            humanize_context_async(ctx, config=cfg)
        return browser

    browser._humanized = True
    browser._human_config = cfg
    for ctx in list(getattr(browser, "contexts", ())):
        humanize_context_async(ctx, config=cfg)

    if hasattr(browser, "new_context"):
        orig_new_context = browser.new_context

        async def new_context(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            ctx = await _maybe_await(orig_new_context(*args, **kwargs))
            return humanize_context_async(ctx, config=browser._human_config)

        browser.new_context = new_context

    if hasattr(browser, "new_page"):
        orig_new_page = browser.new_page

        async def new_page(*args: Any, **kwargs: Any) -> Any:
            if "viewport" not in kwargs:
                kwargs.setdefault("no_viewport", True)
            p = await _maybe_await(orig_new_page(*args, **kwargs))
            return humanize_page_async(p, config=browser._human_config)

        browser.new_page = new_page

    return browser


__all__ = [
    "ActionabilityError",
    "AsyncHumanLocator",
    "AsyncIsolatedWorld",
    "CursorState",
    "HumanLocator",
    "HumanPreset",
    "IsolatedWorld",
    "IsolatedWorldError",
    "PRESETS",
    "PlaywrightHumanConfig",
    "SelectorStep",
    "humanize_browser",
    "humanize_browser_async",
    "humanize_context",
    "humanize_context_async",
    "humanize_page",
    "humanize_page_async",
    "resolve_human_config",
]
