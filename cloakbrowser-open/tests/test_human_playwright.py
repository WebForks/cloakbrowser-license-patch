import asyncio
import json
import re
import unittest
from dataclasses import dataclass, field
from typing import Any

from cloakbrowser_open.human import HumanConfig
from cloakbrowser_open.human_playwright import (
    ActionabilityError,
    AsyncHumanLocator,
    CursorState,
    HumanLocator,
    PlaywrightHumanConfig,
    humanize_browser,
    humanize_browser_async,
    humanize_context,
    humanize_context_async,
    humanize_page,
    humanize_page_async,
    resolve_human_config,
)


# ---------------------------------------------------------------------------
# Realistic Fake Playwright + CDP Environment (Sync & Async)
# ---------------------------------------------------------------------------


@dataclass
class FakeElement:
    selector: str
    tag: str = "button"
    x: float = 100.0
    y: float = 100.0
    width: float = 120.0
    height: float = 40.0
    visible: bool = True
    enabled: bool = True
    editable: bool = False
    checked: bool = False
    text: str = ""
    input_type: str = ""
    value: str = ""
    options: list[dict[str, str]] = field(default_factory=list)
    selected_values: list[str] = field(default_factory=list)
    # Optional occlusion rectangle in viewport coords (relative to element box): (x0, y0, x1, y1, interceptor_name)
    occluded_box: tuple[float, float, float, float, str] | None = None
    fully_occluded_by: str | None = None


class FakeDOM:
    """Simulated browser DOM & CDP event sink for isolated-world tests."""

    def __init__(self, *, platform: str = "Win32", width: int = 1280, height: int = 720) -> None:
        self.platform = platform
        self.viewport_width = width
        self.viewport_height = height
        self.scroll_x = 0.0
        self.scroll_y = 0.0
        self.max_scroll_y = 2400.0
        self.elements: list[FakeElement] = []
        self.focused: FakeElement | None = None

        self.cdp_calls: list[tuple[str, dict[str, Any] | None]] = []
        self.mouse_events: list[dict[str, Any]] = []
        self.key_events: list[dict[str, Any]] = []
        self.insert_texts: list[str] = []
        self.context_counter = 100
        self.active_context_id: int | None = None
        self.helpers_installed_contexts: set[int] = set()
        self.fail_next_eval_stale: bool = False
        self.main_world_evaluate_called: bool = False

    def add(self, el: FakeElement) -> FakeElement:
        self.elements.append(el)
        return el

    def _resolve_steps(self, steps: list[dict[str, Any]]) -> list[FakeElement]:
        matches = list(self.elements)
        for step in steps:
            sel = step.get("selector")
            if sel is not None:
                # Match by exact selector or substring token for chained selectors
                if matches == self.elements:
                    exact = [e for e in matches if e.selector == sel]
                    matches = exact if exact else [e for e in matches if sel in e.selector.split()]
                else:
                    sub = [e for e in matches if e.selector == sel or sel in e.selector.split()]
                    matches = sub
            has_text = step.get("hasText")
            if has_text is not None:
                needle = str(has_text).lower()
                matches = [e for e in matches if needle in e.text.lower()]
            nth = step.get("nth")
            if nth is not None:
                idx = len(matches) + int(nth) if int(nth) < 0 else int(nth)
                matches = [matches[idx]] if 0 <= idx < len(matches) else []
        return matches

    def _element_vp_rect(self, el: FakeElement) -> dict[str, float]:
        return {
            "x": el.x - self.scroll_x,
            "y": el.y - self.scroll_y,
            "width": el.width,
            "height": el.height,
        }

    def handle_cdp(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.cdp_calls.append((method, params))
        params = params or {}

        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "frame-main-1"}}}

        if method == "Page.createIsolatedWorld":
            self.context_counter += 1
            self.active_context_id = self.context_counter
            return {"executionContextId": self.active_context_id}

        if method == "Runtime.evaluate":
            ctx_id = params.get("contextId")
            if ctx_id is None or ctx_id != self.active_context_id:
                raise RuntimeError("Cannot find context with specified id")
            if self.fail_next_eval_stale:
                self.fail_next_eval_stale = False
                raise RuntimeError("Execution context was destroyed")
            expr = str(params.get("expression", ""))
            if "globalThis.__cbOpenHuman" in expr and "Object.defineProperty" in expr:
                self.helpers_installed_contexts.add(ctx_id)
                return {"result": {"value": True}}
            if ctx_id not in self.helpers_installed_contexts:
                return {"exceptionDetails": {"text": "__cbOpenHuman not installed"}}

            m = re.match(r"^globalThis\.__cbOpenHuman\.(\w+)\((.*)\)$", expr, re.S)
            if not m:
                return {"result": {"value": None}}
            fn_name, raw_args = m.group(1), m.group(2).strip()
            args = json.loads(f"[{raw_args}]") if raw_args else []
            return {"result": {"value": self._dispatch_helper(fn_name, args)}}

        if method == "Input.dispatchMouseEvent":
            self.mouse_events.append(dict(params))
            etype = params.get("type")
            if etype == "mouseWheel":
                self.scroll_y = max(0.0, min(self.max_scroll_y, self.scroll_y + float(params.get("deltaY", 0.0))))
                self.scroll_x = max(0.0, self.scroll_x + float(params.get("deltaX", 0.0)))
            elif etype == "mousePressed":
                mx, my = float(params["x"]), float(params["y"])
                for el in reversed(self.elements):
                    if not el.visible:
                        continue
                    r = self._element_vp_rect(el)
                    if r["x"] <= mx <= r["x"] + r["width"] and r["y"] <= my <= r["y"] + r["height"]:
                        self.focused = el
                        if el.tag == "input" and el.input_type == "checkbox":
                            el.checked = not el.checked
                        break
            return {}

        if method == "Input.dispatchKeyEvent":
            self.key_events.append(dict(params))
            if params.get("type") == "keyDown" and self.focused is not None and self.focused.editable:
                key = params.get("key", "")
                mods = int(params.get("modifiers", 0))
                if key == "Backspace":
                    self.focused.value = self.focused.value[:-1]
                elif key.lower() == "a" and (mods & 2 or mods & 4):
                    self.focused.value = ""
                elif params.get("text"):
                    self.focused.value += str(params["text"])
            return {}

        if method == "Input.insertText":
            txt = str(params.get("text", ""))
            self.insert_texts.append(txt)
            if self.focused is not None and self.focused.editable:
                self.focused.value += txt
            return {}

        return {}

    def _dispatch_helper(self, fn_name: str, args: list[Any]) -> Any:
        if fn_name == "platform":
            return self.platform
        if fn_name == "viewport":
            return {
                "width": self.viewport_width,
                "height": self.viewport_height,
                "scrollX": self.scroll_x,
                "scrollY": self.scroll_y,
                "maxScrollX": 0.0,
                "maxScrollY": self.max_scroll_y,
            }
        if fn_name == "query":
            nodes = self._resolve_steps(args[0])
            vp = self._dispatch_helper("viewport", [])
            if not nodes:
                return {"found": False, "count": 0, "viewport": vp}
            el = nodes[0]
            rect = self._element_vp_rect(el)
            return {
                "found": True,
                "count": len(nodes),
                "visible": el.visible and el.width > 0 and el.height > 0,
                "enabled": el.enabled,
                "editable": el.editable and el.enabled,
                "checked": el.checked,
                "isInput": el.editable,
                "tag": el.tag,
                "inputType": el.input_type,
                "rect": rect,
                "viewport": vp,
            }
        if fn_name == "hitTest":
            nodes = self._resolve_steps(args[0])
            px, py = float(args[1]), float(args[2])
            if not nodes:
                return {"hit": False, "interceptor": "missing-target"}
            el = nodes[0]
            if el.fully_occluded_by:
                return {"hit": False, "interceptor": el.fully_occluded_by}
            r = self._element_vp_rect(el)
            if not (r["x"] <= px <= r["x"] + r["width"] and r["y"] <= py <= r["y"] + r["height"]):
                return {"hit": False, "interceptor": "body"}
            if el.occluded_box is not None:
                ox0, oy0, ox1, oy1, name = el.occluded_box
                rel_x, rel_y = px - r["x"], py - r["y"]
                if ox0 <= rel_x <= ox1 and oy0 <= rel_y <= oy1:
                    return {"hit": False, "interceptor": name}
            return {"hit": True}
        if fn_name == "selectOption":
            nodes = self._resolve_steps(args[0])
            spec = args[1]
            if not nodes:
                return {"error": "element not found"}
            el = nodes[0]
            if el.tag != "select":
                return {"error": "Element is not a <select> element"}
            matched = []
            for idx, opt in enumerate(el.options):
                if (
                    opt["value"] in spec["values"]
                    or opt["label"] in spec["values"]
                    or opt["label"] in spec["labels"]
                    or idx in spec["indices"]
                ):
                    matched.append(opt["value"])
                    break
            if not matched:
                return {"error": "did not find matching option(s)"}
            el.selected_values = matched
            return {"values": matched}
        return None


class FakeSyncCDPSession:
    def __init__(self, dom: FakeDOM) -> None:
        self.dom = dom

    def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.dom.handle_cdp(method, params)


class FakeAsyncCDPSession:
    def __init__(self, dom: FakeDOM) -> None:
        self.dom = dom

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.dom.handle_cdp(method, params)


class FakeMouse:
    def __init__(self, is_async: bool = False) -> None:
        self.is_async = is_async
        self.calls: list[tuple[str, Any]] = []

    def _record(self, name: str, data: Any) -> None:
        self.calls.append((name, data))

    def move(self, x: float, y: float, **kwargs: Any) -> Any:
        self._record("move", (x, y))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def down(self, **kwargs: Any) -> Any:
        self._record("down", kwargs)
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def up(self, **kwargs: Any) -> Any:
        self._record("up", kwargs)
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def click(self, x: float, y: float, **kwargs: Any) -> Any:
        self._record("click", (x, y, kwargs))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def dblclick(self, x: float, y: float, **kwargs: Any) -> Any:
        self._record("dblclick", (x, y, kwargs))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def wheel(self, dx: float, dy: float) -> Any:
        self._record("wheel", (dx, dy))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None


class FakeKeyboard:
    def __init__(self, is_async: bool = False) -> None:
        self.is_async = is_async
        self.calls: list[tuple[str, Any]] = []

    def down(self, key: str) -> Any:
        self.calls.append(("down", key))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def up(self, key: str) -> Any:
        self.calls.append(("up", key))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def type(self, text: str, **kwargs: Any) -> Any:
        self.calls.append(("type", text))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def press(self, key: str, **kwargs: Any) -> Any:
        self.calls.append(("press", key))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None

    def insert_text(self, text: str) -> Any:
        self.calls.append(("insert_text", text))
        if self.is_async:
            async def _coro():
                return None
            return _coro()
        return None


class FakeRawLocator:
    def __init__(self, dom: FakeDOM, selector: str, is_async: bool = False) -> None:
        self.dom = dom
        self.selector = selector
        self.is_async = is_async

    def locator(self, sub: str, **kwargs: Any) -> "FakeRawLocator":
        return FakeRawLocator(self.dom, f"{self.selector} {sub}", self.is_async)

    @property
    def first(self) -> "FakeRawLocator":
        return self

    @property
    def last(self) -> "FakeRawLocator":
        return self

    def nth(self, idx: int) -> "FakeRawLocator":
        return self

    def filter(self, **kwargs: Any) -> "FakeRawLocator":
        return self

    def _find(self) -> FakeElement | None:
        for el in self.dom.elements:
            if el.selector == self.selector:
                return el
        return None

    def bounding_box(self) -> Any:
        el = self._find()
        res = self.dom._element_vp_rect(el) if el else None
        if self.is_async:
            async def _c():
                return res
            return _c()
        return res

    def is_visible(self) -> Any:
        el = self._find()
        res = bool(el and el.visible)
        if self.is_async:
            async def _c():
                return res
            return _c()
        return res

    def is_enabled(self) -> Any:
        el = self._find()
        res = bool(el and el.enabled)
        if self.is_async:
            async def _c():
                return res
            return _c()
        return res

    def is_editable(self) -> Any:
        el = self._find()
        res = bool(el and el.editable)
        if self.is_async:
            async def _c():
                return res
            return _c()
        return res

    def is_checked(self) -> Any:
        el = self._find()
        res = bool(el and el.checked)
        if self.is_async:
            async def _c():
                return res
            return _c()
        return res


class FakeFrame:
    def __init__(self, name: str) -> None:
        self.name = name

    def __repr__(self) -> str:
        return f"FakeFrame({self.name!r})"


class FakePage:
    def __init__(self, context: Any, dom: FakeDOM, *, is_async: bool = False) -> None:
        self.context = context
        self.dom = dom
        self.is_async = is_async
        self.mouse = FakeMouse(is_async=is_async)
        self.keyboard = FakeKeyboard(is_async=is_async)
        self.viewport_size = {"width": dom.viewport_width, "height": dom.viewport_height}
        self._listeners: dict[str, list[Any]] = {}
        self.visited_urls: list[str] = []
        self.main_frame = FakeFrame("main")
        self.sub_frame = FakeFrame("iframe-ad")

    def on(self, event: str, cb: Any) -> None:
        self._listeners.setdefault(event, []).append(cb)

    def emit(self, event: str, *args: Any) -> None:
        for cb in self._listeners.get(event, []):
            cb(*args)

    def evaluate(self, *args: Any, **kwargs: Any) -> Any:
        self.dom.main_world_evaluate_called = True
        raise AssertionError("Main-world page.evaluate() must NEVER be called!")

    def locator(self, selector: str, **kwargs: Any) -> FakeRawLocator:
        return FakeRawLocator(self.dom, selector, is_async=self.is_async)

    def goto(self, url: str, **kwargs: Any) -> Any:
        self.visited_urls.append(url)
        if self.is_async:
            async def _c():
                return {"url": url}
            return _c()
        return {"url": url}

    # Stubs so originals exist
    def click(self, *a, **k): ...
    def dblclick(self, *a, **k): ...
    def hover(self, *a, **k): ...
    def type(self, *a, **k): ...
    def fill(self, *a, **k): ...
    def press(self, *a, **k): ...
    def check(self, *a, **k): ...
    def uncheck(self, *a, **k): ...
    def select_option(self, *a, **k): ...
    def drag_and_drop(self, *a, **k): ...


class FakeContext:
    def __init__(self, dom: FakeDOM | None = None, *, is_async: bool = False, support_cdp: bool = True) -> None:
        self.dom = dom or FakeDOM()
        self.is_async = is_async
        self.support_cdp = support_cdp
        self.pages: list[FakePage] = []
        self._listeners: dict[str, list[Any]] = {}
        self.closed = False

    def on(self, event: str, cb: Any) -> None:
        self._listeners.setdefault(event, []).append(cb)

    def new_cdp_session(self, page: FakePage) -> Any:
        if not self.support_cdp:
            raise NotImplementedError("CDP unsupported")
        if self.is_async:
            async def _c():
                return FakeAsyncCDPSession(page.dom)
            return _c()
        return FakeSyncCDPSession(page.dom)

    def new_page(self, **kwargs: Any) -> Any:
        page = FakePage(self, self.dom, is_async=self.is_async)
        self.pages.append(page)
        for cb in self._listeners.get("page", []):
            cb(page)
        if self.is_async:
            async def _c():
                return page
            return _c()
        return page

    def close(self, **kwargs: Any) -> Any:
        self.closed = True
        if self.is_async:
            async def _c():
                return None
            return _c()
        return None


class FakeBrowser:
    def __init__(self, dom: FakeDOM | None = None, *, is_async: bool = False, support_cdp: bool = True) -> None:
        self.dom = dom or FakeDOM()
        self.is_async = is_async
        self.support_cdp = support_cdp
        self.contexts: list[FakeContext] = []
        self.context_kwargs_log: list[dict[str, Any]] = []
        self.page_kwargs_log: list[dict[str, Any]] = []
        self.closed = False

    def new_context(self, **kwargs: Any) -> Any:
        self.context_kwargs_log.append(dict(kwargs))
        ctx = FakeContext(self.dom, is_async=self.is_async, support_cdp=self.support_cdp)
        self.contexts.append(ctx)
        if self.is_async:
            async def _c():
                return ctx
            return _c()
        return ctx

    def new_page(self, **kwargs: Any) -> Any:
        self.page_kwargs_log.append(dict(kwargs))
        ctx = FakeContext(self.dom, is_async=self.is_async, support_cdp=self.support_cdp)
        self.contexts.append(ctx)
        page = FakePage(ctx, self.dom, is_async=self.is_async)
        ctx.pages.append(page)
        if self.is_async:
            async def _c():
                return page
            return _c()
        return page

    def close(self) -> Any:
        self.closed = True
        if self.is_async:
            async def _c():
                return None
            return _c()
        return None


FAST_CFG = {"sleep": False, "time_scale": 0.0, "seed": 42, "typing_pause_chance": 0.0, "mistype_chance": 0.0}


# ---------------------------------------------------------------------------
# Tests: Config & Presets
# ---------------------------------------------------------------------------


class TestHumanConfigResolution(unittest.TestCase):
    def test_presets_and_overrides(self):
        default_cfg = resolve_human_config("default")
        careful_cfg = resolve_human_config("careful")
        self.assertIsInstance(default_cfg, HumanConfig)
        self.assertIsInstance(default_cfg, PlaywrightHumanConfig)
        self.assertGreater(careful_cfg.typing_delay_ms, default_cfg.typing_delay_ms)
        self.assertTrue(careful_cfg.idle_between_actions)
        self.assertFalse(default_cfg.idle_between_actions)

        custom = resolve_human_config("default", {"typing_delay_ms": 95.0, "hit_target_attempts": 9})
        self.assertEqual(custom.typing_delay_ms, 95.0)
        self.assertEqual(custom.hit_target_attempts, 9)

        from_base = resolve_human_config("careful", HumanConfig(typing_delay_ms=111.0))
        self.assertEqual(from_base.typing_delay_ms, 111.0)
        self.assertTrue(from_base.idle_between_actions)

        with self.assertRaises(ValueError):
            resolve_human_config("turbo")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            resolve_human_config("default", {"nonexistent_field": 1})


# ---------------------------------------------------------------------------
# Tests: Sync Humanization
# ---------------------------------------------------------------------------


class TestSyncHumanPlaywright(unittest.TestCase):
    def _make_page(
        self,
        dom: FakeDOM,
        *,
        support_cdp: bool = True,
        config: dict[str, Any] | None = None,
    ) -> FakePage:
        ctx = FakeContext(dom, is_async=False, support_cdp=support_cdp)
        page = ctx.new_page()
        humanize_page(page, config=config if config is not None else FAST_CFG)
        return page

    def test_subframe_navigation_does_not_invalidate_main_world(self):
        dom = FakeDOM()
        dom.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        page = self._make_page(dom)
        page.click("#btn")
        ctx_id = page._human_world.context_id
        self.assertIsNotNone(ctx_id)

        page.emit("framenavigated", page.sub_frame)
        self.assertEqual(page._human_world.context_id, ctx_id)

        page.emit("framenavigated", page.main_frame)
        self.assertIsNone(page._human_world.context_id)

        # No frame argument still invalidates, and a main_frame-less page invalidates.
        page.click("#btn")
        self.assertIsNotNone(page._human_world.context_id)
        page.emit("framenavigated")
        self.assertIsNone(page._human_world.context_id)

        dom2 = FakeDOM()
        dom2.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        page2 = self._make_page(dom2)
        del page2.main_frame
        page2.click("#btn")
        self.assertIsNotNone(page2._human_world.context_id)
        page2.emit("framenavigated", FakeFrame("whatever"))
        self.assertIsNone(page2._human_world.context_id)

    def test_grant_universal_access_is_false(self):
        dom = FakeDOM()
        dom.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        page = self._make_page(dom)
        page.click("#btn")
        world_calls = [p for m, p in dom.cdp_calls if m == "Page.createIsolatedWorld"]
        self.assertTrue(world_calls)
        self.assertIs(world_calls[0]["grantUniveralAccess"], False)

    def test_idle_between_actions_performs_micro_drift(self):
        dom = FakeDOM()
        dom.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        cfg = {
            **FAST_CFG,
            "idle_between_actions": True,
            "idle_drift_px": 2.5,
            "idle_duration_ms": (777.0, 778.0),
        }
        page = self._make_page(dom, config=cfg)
        driver = page._human_driver
        waits: list[float] = []
        orig_wait = driver._wait

        def record_wait(delay_ms: float, c: PlaywrightHumanConfig) -> None:
            waits.append(delay_ms)
            orig_wait(delay_ms, c)

        driver._wait = record_wait
        page.click("#btn")

        drift_waits = [w for w in waits if 777.0 <= w <= 778.0]
        self.assertEqual(len(drift_waits), 1)
        self.assertEqual(dom.mouse_events[-1]["type"], "mouseMoved")
        release = [e for e in dom.mouse_events if e["type"] == "mouseReleased"][-1]
        drift = dom.mouse_events[-1]
        self.assertLessEqual(abs(drift["x"] - release["x"]), 2.5 + 1e-6)
        self.assertLessEqual(abs(drift["y"] - release["y"]), 2.5 + 1e-6)
        self.assertGreaterEqual(drift["x"], 0.0)
        self.assertGreaterEqual(drift["y"], 0.0)
        self.assertEqual(driver.cursor.x, drift["x"])
        self.assertEqual(driver.cursor.y, drift["y"])

        # Disabled by default: no idle drift event after the release.
        dom_off = FakeDOM()
        dom_off.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        page_off = self._make_page(dom_off)
        page_off.click("#btn")
        self.assertEqual(dom_off.mouse_events[-1]["type"], "mouseReleased")

    def test_field_switch_pause_only_when_target_changes(self):
        dom = FakeDOM()
        dom.add(FakeElement("#first", tag="input", x=100, y=100, width=200, height=32, editable=True))
        dom.add(FakeElement("#second", tag="input", x=100, y=150, width=200, height=32, editable=True))
        cfg = {**FAST_CFG, "field_switch_ms": (555.0, 556.0)}
        page = self._make_page(dom, config=cfg)
        driver = page._human_driver
        waits: list[float] = []
        orig_wait = driver._wait

        def record_wait(delay_ms: float, c: PlaywrightHumanConfig) -> None:
            waits.append(delay_ms)
            orig_wait(delay_ms, c)

        driver._wait = record_wait

        def switches() -> list[float]:
            return [w for w in waits if 555.0 <= w <= 556.0]

        page.fill("#first", "a")
        self.assertEqual(switches(), [])
        page.fill("#second", "b")
        self.assertEqual(len(switches()), 1)
        page.fill("#second", "c")
        self.assertEqual(len(switches()), 1)
        page.type("#first", "d")
        self.assertEqual(len(switches()), 2)

    def test_select_option_dismisses_popup_with_escape(self):
        dom = FakeDOM()
        sel = dom.add(
            FakeElement(
                "#country",
                tag="select",
                x=100,
                y=220,
                width=180,
                height=32,
                options=[
                    {"value": "us", "label": "United States"},
                    {"value": "de", "label": "Germany"},
                ],
            )
        )
        page = self._make_page(dom)
        picked = page.select_option("#country", label="Germany")
        self.assertEqual(picked, ["de"])
        self.assertEqual(sel.selected_values, ["de"])
        self.assertTrue(
            any(e["type"] == "keyDown" and e["key"] == "Escape" for e in dom.key_events)
        )
        self.assertTrue(
            any(e["type"] == "keyUp" and e["key"] == "Escape" for e in dom.key_events)
        )

    def test_isolated_world_and_goto_reset_and_stale_recovery(self):
        dom = FakeDOM()
        dom.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        page = self._make_page(dom)

        page.click("#btn")
        self.assertFalse(dom.main_world_evaluate_called)
        methods = [m for m, _ in dom.cdp_calls]
        self.assertIn("Page.createIsolatedWorld", methods)
        eval_calls = [p for m, p in dom.cdp_calls if m == "Runtime.evaluate"]
        self.assertTrue(eval_calls)
        first_ctx = eval_calls[0]["contextId"]
        self.assertTrue(all(p["contextId"] == first_ctx for p in eval_calls))

        # Stale execution context auto-recreates the isolated world once
        dom.fail_next_eval_stale = True
        page.hover("#btn")
        self.assertNotEqual(page._human_world.context_id, first_ctx)
        second_ctx = page._human_world.context_id

        # goto() invalidates the isolated world so next action creates a fresh context
        page.goto("https://example.com/next")
        self.assertIsNone(page._human_world.context_id)
        page.click("#btn")
        self.assertIsNotNone(page._human_world.context_id)
        self.assertNotEqual(page._human_world.context_id, second_ctx)

    def test_scroll_into_view_and_click_offscreen_target(self):
        dom = FakeDOM(width=1280, height=720)
        dom.add(FakeElement("#far-btn", tag="button", x=300, y=1550, width=140, height=44))
        page = self._make_page(dom)

        page.click("#far-btn")
        wheel_events = [e for e in dom.mouse_events if e["type"] == "mouseWheel"]
        self.assertTrue(wheel_events, "Expected wheel events to scroll offscreen target into view")
        self.assertGreater(dom.scroll_y, 900)
        pressed = [e for e in dom.mouse_events if e["type"] == "mousePressed"]
        self.assertEqual(len(pressed), 1)
        self.assertTrue(0 <= pressed[0]["y"] <= dom.viewport_height)

    def test_hit_target_retries_other_points_when_occluded(self):
        dom = FakeDOM()
        # Center of button (30..90 x 10..30) covered by a badge overlay; corners are clear!
        dom.add(
            FakeElement(
                "#partial",
                tag="button",
                x=200,
                y=200,
                width=120,
                height=40,
                occluded_box=(30, 10, 90, 30, "div.badge"),
            )
        )
        dom.add(
            FakeElement(
                "#blocked",
                tag="button",
                x=400,
                y=200,
                width=100,
                height=40,
                fully_occluded_by="div#modal-backdrop",
            )
        )
        page = self._make_page(dom)

        # Partial occlusion should retry and succeed on an unoccluded candidate point
        page.click("#partial")
        pressed = [e for e in dom.mouse_events if e["type"] == "mousePressed"]
        self.assertEqual(len(pressed), 1)
        rel_x, rel_y = pressed[0]["x"] - 200, pressed[0]["y"] - 200
        self.assertFalse(30 <= rel_x <= 90 and 10 <= rel_y <= 30)

        # Full occlusion must raise ActionabilityError naming interceptor
        with self.assertRaises(ActionabilityError) as ctx:
            page.click("#blocked")
        self.assertIn("div#modal-backdrop", str(ctx.exception))

        # force=True bypasses occlusion check
        page.click("#blocked", force=True)

    def test_actionability_checks(self):
        dom = FakeDOM()
        dom.add(FakeElement("#hidden", visible=False))
        dom.add(FakeElement("#zero", width=0, height=0))
        dom.add(FakeElement("#disabled", enabled=False))
        dom.add(FakeElement("#readonly", tag="input", editable=False))
        page = self._make_page(dom)

        with self.assertRaises(ActionabilityError):
            page.click("#does-not-exist")
        with self.assertRaises(ActionabilityError):
            page.click("#hidden")
        with self.assertRaises(ActionabilityError):
            page.click("#zero")
        with self.assertRaises(ActionabilityError):
            page.click("#disabled")
        with self.assertRaises(ActionabilityError):
            page.fill("#readonly", "hello")
        with self.assertRaises(ActionabilityError):
            page.type("#readonly", "hello")

    def test_click_dblclick_hover_fill_type_shift_symbols_press_check_select_drag(self):
        dom = FakeDOM()
        inp = dom.add(FakeElement("#email", tag="input", x=100, y=100, width=220, height=34, editable=True, value="old"))
        chk = dom.add(FakeElement("#agree", tag="input", input_type="checkbox", x=100, y=170, width=20, height=20))
        sel = dom.add(
            FakeElement(
                "#country",
                tag="select",
                x=100,
                y=220,
                width=180,
                height=32,
                options=[
                    {"value": "us", "label": "United States"},
                    {"value": "de", "label": "Germany"},
                ],
            )
        )
        dom.add(FakeElement("#src", tag="div", x=100, y=320, width=60, height=60))
        dom.add(FakeElement("#dst", tag="div", x=450, y=320, width=60, height=60))
        page = self._make_page(dom)

        # Fill clears via Control+a + Backspace and types shift symbols + Unicode via CDP
        page.fill("#email", "A!@é")
        self.assertEqual(inp.value, "A!@é")
        bang_down = [e for e in dom.key_events if e["type"] == "keyDown" and e["key"] == "!"]
        self.assertEqual(len(bang_down), 1)
        self.assertEqual(bang_down[0]["modifiers"], 8)
        self.assertEqual(bang_down[0]["code"], "Digit1")
        self.assertEqual(bang_down[0]["windowsVirtualKeyCode"], 49)
        self.assertIn("é", dom.insert_texts)

        # dblclick produces clickCount 1 and 2
        dom.mouse_events.clear()
        page.dblclick("#src")
        presses = [e for e in dom.mouse_events if e["type"] == "mousePressed"]
        self.assertEqual([p["clickCount"] for p in presses], [1, 2])

        # hover moves without pressing mouse
        dom.mouse_events.clear()
        page.hover("#dst")
        self.assertTrue(any(e["type"] == "mouseMoved" for e in dom.mouse_events))
        self.assertFalse(any(e["type"] == "mousePressed" for e in dom.mouse_events))

        # check toggles False -> True, second check is a no-op, uncheck toggles True -> False
        self.assertFalse(chk.checked)
        page.check("#agree")
        self.assertTrue(chk.checked)
        dom.mouse_events.clear()
        page.check("#agree")
        self.assertFalse(any(e["type"] == "mousePressed" for e in dom.mouse_events))
        page.uncheck("#agree")
        self.assertFalse(chk.checked)

        # select_option
        picked = page.select_option("#country", label="Germany")
        self.assertEqual(picked, ["de"])
        self.assertEqual(sel.selected_values, ["de"])

        # press
        dom.key_events.clear()
        page.press("#email", "Enter")
        self.assertTrue(any(e["key"] == "Enter" and e["type"] == "keyDown" for e in dom.key_events))

        # drag_and_drop drags with buttons=1 along Bezier curve
        dom.mouse_events.clear()
        page.drag_and_drop("#src", "#dst")
        drag_moves = [e for e in dom.mouse_events if e["type"] == "mouseMoved" and e.get("buttons") == 1]
        self.assertGreater(len(drag_moves), 5)

        # Direct page.mouse and page.keyboard methods
        dom.mouse_events.clear()
        page.mouse.move(500, 400)
        page.mouse.click(520, 410)
        page.mouse.wheel(0, 250)
        self.assertTrue(any(e["type"] == "mouseWheel" for e in dom.mouse_events))
        self.assertIsInstance(page._human_cursor, CursorState)

        dom.key_events.clear()
        page.keyboard.type("Hi#")
        page.keyboard.press("Shift+Tab")
        self.assertTrue(any(e["key"] == "#" and e["modifiers"] == 8 for e in dom.key_events))
        self.assertTrue(any(e["key"] == "Tab" and e["modifiers"] == 8 for e in dom.key_events))

    def test_chained_locator_preserves_humanization(self):
        dom = FakeDOM()
        dom.add(FakeElement("ul li", tag="li", x=100, y=100, width=100, height=30, text="Alpha"))
        dom.add(FakeElement("ul li", tag="li", x=100, y=140, width=100, height=30, text="Beta"))
        dom.add(FakeElement("ul li", tag="li", x=100, y=180, width=100, height=30, text="Beta Extra"))
        page = self._make_page(dom)

        loc = page.locator("ul").locator("li").filter(has_text="Beta").last
        self.assertIsInstance(loc, HumanLocator)
        loc.click()
        pressed = [e for e in dom.mouse_events if e["type"] == "mousePressed"]
        self.assertEqual(len(pressed), 1)
        # Should land inside the 3rd li (y=180..210)
        self.assertTrue(180 <= pressed[0]["y"] <= 210)

        first_beta = page.locator("ul").locator("li").filter(has_text="Beta").first
        dom.mouse_events.clear()
        first_beta.click()
        pressed2 = [e for e in dom.mouse_events if e["type"] == "mousePressed"]
        self.assertTrue(140 <= pressed2[0]["y"] <= 170)

        nth_zero = page.locator("ul").locator("li").nth(0)
        dom.mouse_events.clear()
        nth_zero.click()
        pressed3 = [e for e in dom.mouse_events if e["type"] == "mousePressed"]
        self.assertTrue(100 <= pressed3[0]["y"] <= 130)

    def test_fallback_without_cdp_session(self):
        dom = FakeDOM()
        dom.add(FakeElement("#plain", tag="input", x=150, y=150, width=150, height=35, editable=True))
        page = self._make_page(dom, support_cdp=False)

        page.locator("#plain").press_sequentially("ok!")
        self.assertFalse(dom.main_world_evaluate_called)
        self.assertTrue(any(name == "move" for name, _ in page.mouse.calls))
        self.assertTrue(any(name == "down" for name, _ in page.mouse.calls))
        self.assertTrue(any(name == "down" and arg == "o" for name, arg in page.keyboard.calls))
        self.assertTrue(any(name == "insert_text" and arg == "!" for name, arg in page.keyboard.calls))

    def test_browser_and_context_auto_humanize_and_no_viewport_default(self):
        dom = FakeDOM()
        dom.add(FakeElement("#go", x=120, y=120, width=80, height=30))
        browser = FakeBrowser(dom, is_async=False)
        humanize_browser(browser, config=FAST_CFG)

        ctx = browser.new_context()
        self.assertEqual(browser.context_kwargs_log[-1], {"no_viewport": True})
        page = ctx.new_page()
        self.assertTrue(hasattr(page, "_human_driver"))
        page.click("#go")
        self.assertTrue(any(e["type"] == "mousePressed" for e in dom.mouse_events))

        # Explicit viewport is preserved and does not inject no_viewport
        browser.new_context(viewport={"width": 1440, "height": 900})
        self.assertEqual(browser.context_kwargs_log[-1], {"viewport": {"width": 1440, "height": 900}})

        # browser.new_page also defaults no_viewport=True and humanizes
        p2 = browser.new_page()
        self.assertEqual(browser.page_kwargs_log[-1], {"no_viewport": True})
        self.assertTrue(hasattr(p2, "_human_driver"))

        # Idempotent re-humanize updates config
        humanize_context(ctx, preset="careful", overrides=FAST_CFG)
        self.assertTrue(ctx._human_config.idle_between_actions)


# ---------------------------------------------------------------------------
# Tests: Async Humanization
# ---------------------------------------------------------------------------


class TestAsyncHumanPlaywright(unittest.IsolatedAsyncioTestCase):
    async def _make_page(
        self,
        dom: FakeDOM,
        *,
        support_cdp: bool = True,
        config: dict[str, Any] | None = None,
    ) -> FakePage:
        ctx = FakeContext(dom, is_async=True, support_cdp=support_cdp)
        page = await ctx.new_page()
        humanize_page_async(page, config=config if config is not None else FAST_CFG)
        return page

    async def test_async_subframe_navigation_and_grant_universal_access(self):
        dom = FakeDOM()
        dom.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        page = await self._make_page(dom)
        await page.click("#btn")
        ctx_id = page._human_world.context_id
        self.assertIsNotNone(ctx_id)
        world_calls = [p for m, p in dom.cdp_calls if m == "Page.createIsolatedWorld"]
        self.assertTrue(world_calls)
        self.assertIs(world_calls[0]["grantUniveralAccess"], False)

        page.emit("framenavigated", page.sub_frame)
        self.assertEqual(page._human_world.context_id, ctx_id)
        page.emit("framenavigated", page.main_frame)
        self.assertIsNone(page._human_world.context_id)

        await page.click("#btn")
        self.assertIsNotNone(page._human_world.context_id)
        page.emit("framenavigated")
        self.assertIsNone(page._human_world.context_id)

    async def test_async_idle_drift_and_field_switch(self):
        dom = FakeDOM()
        dom.add(FakeElement("#btn", tag="button", x=200, y=200, width=100, height=40))
        dom.add(FakeElement("#first", tag="input", x=100, y=100, width=200, height=32, editable=True))
        dom.add(FakeElement("#second", tag="input", x=100, y=150, width=200, height=32, editable=True))
        cfg = {
            **FAST_CFG,
            "idle_between_actions": True,
            "idle_drift_px": 3.0,
            "idle_duration_ms": (777.0, 778.0),
            "field_switch_ms": (555.0, 556.0),
        }
        page = await self._make_page(dom, config=cfg)
        driver = page._human_driver
        waits: list[float] = []
        orig_wait = driver._wait

        async def record_wait(delay_ms: float, c: PlaywrightHumanConfig) -> None:
            waits.append(delay_ms)
            await orig_wait(delay_ms, c)

        driver._wait = record_wait

        await page.click("#btn")
        self.assertEqual(len([w for w in waits if 777.0 <= w <= 778.0]), 1)
        self.assertEqual(dom.mouse_events[-1]["type"], "mouseMoved")
        release = [e for e in dom.mouse_events if e["type"] == "mouseReleased"][-1]
        drift = dom.mouse_events[-1]
        self.assertLessEqual(abs(drift["x"] - release["x"]), 3.0 + 1e-6)
        self.assertLessEqual(abs(drift["y"] - release["y"]), 3.0 + 1e-6)
        self.assertGreaterEqual(drift["x"], 0.0)
        self.assertGreaterEqual(drift["y"], 0.0)

        waits.clear()
        await page.fill("#first", "a")
        self.assertEqual([w for w in waits if 555.0 <= w <= 556.0], [])
        await page.fill("#second", "b")
        self.assertEqual(len([w for w in waits if 555.0 <= w <= 556.0]), 1)
        await page.fill("#second", "c")
        self.assertEqual(len([w for w in waits if 555.0 <= w <= 556.0]), 1)
        await page.type("#first", "d")
        self.assertEqual(len([w for w in waits if 555.0 <= w <= 556.0]), 2)

    async def test_async_select_option_dismisses_popup_with_escape(self):
        dom = FakeDOM()
        sel = dom.add(
            FakeElement(
                "#lang",
                tag="select",
                x=100,
                y=100,
                width=140,
                height=34,
                options=[{"value": "en", "label": "English"}, {"value": "ja", "label": "Japanese"}],
            )
        )
        page = await self._make_page(dom)
        chosen = await page.select_option("#lang", index=1)
        self.assertEqual(chosen, ["ja"])
        self.assertEqual(sel.selected_values, ["ja"])
        self.assertTrue(
            any(e["type"] == "keyDown" and e["key"] == "Escape" for e in dom.key_events)
        )
        self.assertTrue(
            any(e["type"] == "keyUp" and e["key"] == "Escape" for e in dom.key_events)
        )

    async def test_async_full_pipeline(self):
        dom = FakeDOM(platform="MacIntel")
        inp = dom.add(FakeElement("#search", tag="input", x=100, y=1300, width=240, height=36, editable=True, value="prev"))
        btn = dom.add(
            FakeElement(
                "#submit",
                tag="button",
                x=100,
                y=1360,
                width=120,
                height=40,
                occluded_box=(30, 10, 90, 30, "span.spinner"),
            )
        )
        sel = dom.add(
            FakeElement(
                "#lang",
                tag="select",
                x=100,
                y=1420,
                width=140,
                height=34,
                options=[{"value": "en", "label": "English"}, {"value": "ja", "label": "Japanese"}],
            )
        )
        dom.add(FakeElement("ul li", tag="li", x=100, y=1480, width=100, height=28, text="One"))
        dom.add(FakeElement("ul li", tag="li", x=100, y=1520, width=100, height=28, text="Two"))

        browser = FakeBrowser(dom, is_async=True)
        humanize_browser_async(browser, config=FAST_CFG)

        ctx = await browser.new_context()
        self.assertEqual(browser.context_kwargs_log[-1], {"no_viewport": True})
        page = await ctx.new_page()
        self.assertTrue(hasattr(page, "_human_driver"))

        # Fill off-screen input (scrolls smoothly, uses Meta+a on MacIntel, types shifted symbol)
        await page.fill("#search", "Test@1")
        self.assertFalse(dom.main_world_evaluate_called)
        self.assertEqual(inp.value, "Test@1")
        self.assertTrue(any(e["type"] == "mouseWheel" for e in dom.mouse_events))
        # Verify Meta modifier (4) used for select-all on macOS
        self.assertTrue(any(e.get("key") == "Meta" and e["type"] == "keyDown" for e in dom.key_events))
        self.assertTrue(any(e.get("key") == "@" and e.get("modifiers") == 8 for e in dom.key_events))

        # Partially occluded button succeeds on unoccluded retry point
        await page.click("#submit")
        self.assertIn("Page.createIsolatedWorld", [m for m, _ in dom.cdp_calls])

        # Select option
        chosen = await page.select_option("#lang", index=1)
        self.assertEqual(chosen, ["ja"])
        self.assertEqual(sel.selected_values, ["ja"])

        # Chained async locator
        loc = page.locator("ul").locator("li").filter(has_text="Two").first
        self.assertIsInstance(loc, AsyncHumanLocator)
        await loc.hover()

        # goto resets isolated world
        old_ctx = page._human_world.context_id
        await page.goto("https://example.com/async")
        self.assertIsNone(page._human_world.context_id)
        await page.hover("#submit")
        self.assertNotEqual(page._human_world.context_id, old_ctx)

    async def test_async_fallback_without_cdp(self):
        dom = FakeDOM()
        dom.add(FakeElement("#box", tag="button", x=100, y=100, width=100, height=40))
        ctx = FakeContext(dom, is_async=True, support_cdp=False)
        humanize_context_async(ctx, config=FAST_CFG)
        page = await ctx.new_page()
        await page.dblclick("#box")
        self.assertFalse(dom.main_world_evaluate_called)
        downs = [c for c in page.mouse.calls if c[0] == "down"]
        self.assertEqual(len(downs), 2)


if __name__ == "__main__":
    unittest.main()
