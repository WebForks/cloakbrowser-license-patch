"""Clean-room human-like input primitives (mouse, keyboard, scroll).

This is an original implementation inspired by published human-input research
(Fitts' law, minimum-jerk / log-normal stroke timing, key-rollover timing). It
provides deterministic planners that return timed event lists for testing, and
an optional ``CDPHuman`` helper that dispatches them through the Chrome
DevTools Protocol using ``Input.dispatchMouseEvent`` / ``Input.dispatchKeyEvent``
(requires the optional ``websockets`` package).

No Playwright internals are wrapped; users can call the planners from any
automation stack or use ``CDPHuman`` directly over a page websocket URL.
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HumanConfig:
    """Timing/path parameters (milliseconds / pixels)."""

    # Keyboard (rough medians from published keystroke-timing studies).
    typing_delay_ms: float = 150.0
    typing_spread: float = 0.48       # lognormal sigma (~1/2.1)
    key_hold_ms: tuple[float, float] = (55.0, 165.0)
    shift_down_ms: tuple[float, float] = (45.0, 160.0)
    shift_up_ms: tuple[float, float] = (-45.0, 25.0)
    typing_pause_chance: float = 0.12
    typing_pause_ms: tuple[float, float] = (280.0, 900.0)
    mistype_chance: float = 0.0       # opt-in; deterministic when rng is seeded

    # Mouse.
    mouse_steps: tuple[int, int] = (12, 34)
    mouse_wobble_px: float = 2.0
    mouse_overshoot_chance: float = 0.10
    mouse_overshoot_px: tuple[float, float] = (1.0, 8.0)
    click_hold_ms: tuple[float, float] = (45.0, 135.0)
    click_aim_ms: tuple[float, float] = (40.0, 180.0)

    # Scroll.
    scroll_notch_px: float = 100.0
    scroll_pause_ms: tuple[float, float] = (25.0, 95.0)
    scroll_accel_notches: tuple[int, int] = (2, 5)
    scroll_settle_ms: tuple[float, float] = (80.0, 220.0)


# ---------------------------------------------------------------------------
# Mouse planner
# ---------------------------------------------------------------------------


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _ease_in_out_cubic(t: float) -> float:
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - pow(-2.0 * t + 2.0, 3) / 2.0


def _bezier(p0, p1, p2, p3, t: float) -> tuple[float, float]:
    u = 1.0 - t
    uu, uuu = u * u, u * u * u
    tt, ttt = t * t, t * t * t
    x = uuu * p0[0] + 3 * uu * t * p1[0] + 3 * u * tt * p2[0] + ttt * p3[0]
    y = uuu * p0[1] + 3 * uu * t * p1[1] + 3 * u * tt * p2[1] + ttt * p3[1]
    return x, y


def _rand_range(rng: random.Random, pair: tuple[float, float]) -> float:
    return rng.uniform(pair[0], pair[1])


def _lognormal_ms(rng: random.Random, median: float, sigma: float, lo: float, hi: float) -> float:
    value = median * math.exp(rng.gauss(0.0, sigma))
    return _clamp(value, lo, hi)


def plan_mouse_stroke(
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    cfg: HumanConfig | None = None,
    rng: random.Random | None = None,
) -> list[tuple[float, float, float]]:
    """Return ``[(x, y, dt_ms), ...]`` for one pointer stroke, ending at *end*."""
    cfg = cfg or HumanConfig()
    rng = rng or random.Random()
    sx, sy = start
    ex, ey = end
    dist = math.hypot(ex - sx, ey - sy)
    if dist < 0.5:
        return []

    total_ms = _lognormal_ms(
        rng,
        median=120.0 + 95.0 * math.log2(1.0 + dist / 8.0),
        sigma=0.28,
        lo=33.0,
        hi=1400.0,
    )
    steps = int(round(total_ms / 16.6))
    steps = max(cfg.mouse_steps[0], min(cfg.mouse_steps[1], steps))
    steps = max(1, steps)

    dx, dy = ex - sx, ey - sy
    px, py = -dy / dist, dx / dist
    curvature = _rand_range(rng, (-0.16, 0.16)) * dist
    bend2 = curvature * rng.uniform(0.2, 1.1)
    cp1 = (sx + dx * 0.25 + px * curvature, sy + dy * 0.25 + py * curvature)
    cp2 = (sx + dx * 0.72 + px * bend2, sy + dy * 0.72 + py * bend2)

    peak = rng.uniform(0.24, 0.38)
    k = math.log(0.5) / math.log(peak)
    wobble_amp = min(cfg.mouse_wobble_px, dist * 0.015) * rng.uniform(-1.0, 1.0)
    waves = rng.uniform(0.5, 1.4)
    phase = rng.uniform(0.0, math.pi)

    points: list[tuple[float, float, float]] = []
    last_x, last_y = sx, sy
    prev_t = 0.0
    for i in range(1, steps + 1):
        if i == steps:
            x, y = round(ex), round(ey)
            if x == last_x and y == last_y and points:
                _, _, prev_dt = points.pop()
                points.append((x, y, prev_dt + (1.0 - prev_t) * total_ms))
                break
            if x == last_x and y == last_y:
                break
        else:
            jitter = rng.uniform(-0.18, 0.18) if i < steps else 0.0
            t = _clamp((i + jitter) / steps, 0.0, 1.0)
            progress_t = _ease_in_out_cubic(t)
            u = progress_t ** k if progress_t > 0 else 0.0
            # distance progress eases toward target while speed peaks early
            p = _ease_in_out_cubic(u) if peak < 0.5 else (3 * u * u - 2 * u * u * u)
            bx, by = _bezier((sx, sy), cp1, cp2, (ex, ey), p)
            w = wobble_amp * math.sin(math.pi * t) * math.sin(phase + 2 * math.pi * waves * t)
            x, y = round(bx - py * w), round(by + px * w)
            if x == last_x and y == last_y:
                continue
        dt_ms = max(1.0, (t - prev_t) * total_ms)
        prev_t = t
        points.append((float(x), float(y), dt_ms))
        last_x, last_y = x, y
    return points


def plan_mouse_move(
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    cfg: HumanConfig | None = None,
    rng: random.Random | None = None,
) -> list[tuple[float, float, float]]:
    """Plan a move, optionally overshooting slightly then correcting onto target."""
    cfg = cfg or HumanConfig()
    rng = rng or random.Random()
    sx, sy = start
    ex, ey = end
    dist = math.hypot(ex - sx, ey - sy)
    if dist < 0.5:
        return []
    if dist > 40 and rng.random() < cfg.mouse_overshoot_chance:
        angle = math.atan2(ey - sy, ex - sx) + rng.uniform(-0.22, 0.22)
        magnitude = dist * rng.uniform(0.01, 0.04) + rng.uniform(*cfg.mouse_overshoot_px)
        if rng.random() < 0.3:
            magnitude = -magnitude
        mx = round(ex + math.cos(angle) * magnitude)
        my = round(ey + math.sin(angle) * magnitude)
        first = plan_mouse_stroke((sx, sy), (mx, my), cfg=cfg, rng=rng)
        pause = rng.uniform(35.0, 120.0)
        correction = plan_mouse_stroke((mx, my), (ex, ey), cfg=cfg, rng=rng)
        if first and correction:
            x0, y0, dt0 = correction[0]
            correction[0] = (x0, y0, dt0 + pause)
            return first + correction
        return plan_mouse_stroke((sx, sy), (ex, ey), cfg=cfg, rng=rng)
    return plan_mouse_stroke((sx, sy), (ex, ey), cfg=cfg, rng=rng)


def plan_click_timing(cfg: HumanConfig | None = None, rng: random.Random | None = None) -> tuple[float, float]:
    """Return ``(aim_delay_ms, hold_ms)`` for a click."""
    cfg = cfg or HumanConfig()
    rng = rng or random.Random()
    return (
        _lognormal_ms(rng, _rand_range(rng, cfg.click_aim_ms), 0.35, 15.0, 500.0),
        _lognormal_ms(rng, _rand_range(rng, cfg.click_hold_ms), 0.35, 20.0, 350.0),
    )


# ---------------------------------------------------------------------------
# Scroll planner
# ---------------------------------------------------------------------------


def plan_scroll(
    delta_y: float,
    *,
    cfg: HumanConfig | None = None,
    rng: random.Random | None = None,
) -> list[tuple[float, float]]:
    """Return ``[(delta_y, delay_ms), ...]`` wheel notches summing to *delta_y*."""
    cfg = cfg or HumanConfig()
    rng = rng or random.Random()
    if delta_y == 0:
        return []
    sign = 1.0 if delta_y > 0 else -1.0
    remaining = abs(delta_y)
    notch = max(1.0, cfg.scroll_notch_px)
    notches: list[float] = []
    while remaining > 0:
        step = min(notch * rng.uniform(0.85, 1.15), remaining)
        notches.append(sign * step)
        remaining -= step
    accel = max(1, rng.randint(*cfg.scroll_accel_notches))
    out: list[tuple[float, float]] = []
    for i, step in enumerate(notches):
        if i < accel:
            delay = rng.uniform(cfg.scroll_pause_ms[0] * 0.7, cfg.scroll_pause_ms[1] * 0.7)
        else:
            delay = _lognormal_ms(
                rng,
                (cfg.scroll_pause_ms[0] + cfg.scroll_pause_ms[1]) / 2.0,
                0.35,
                cfg.scroll_pause_ms[0] / 2.0,
                cfg.scroll_pause_ms[1] * 2.0,
            )
        out.append((round(step, 2), delay))
    if out:
        dy, delay = out[-1]
        out[-1] = (dy, delay + rng.uniform(*cfg.scroll_settle_ms))
    return out


# ---------------------------------------------------------------------------
# Keyboard planner
# ---------------------------------------------------------------------------

SHIFT_SYMBOLS = frozenset('~!@#$%^&*()_+{}|:"<>?')
NEARBY_KEYS: dict[str, str] = {
    "a": "sqwz", "b": "vghn", "c": "xdfv", "d": "sfecx", "e": "wrsdf",
    "f": "dgrtcv", "g": "fhtyb", "h": "gjybn", "i": "ujko", "j": "hkunm",
    "k": "jloi", "l": "kop", "m": "njk", "n": "bhjm", "o": "iklp",
    "p": "ol", "q": "wa", "r": "edft", "s": "awedxz", "t": "rfgy",
    "u": "yhji", "v": "cfgb", "w": "qase", "x": "zsdc", "y": "tghu",
    "z": "asx",
}

_BASE_KEYCODES: dict[str, tuple[str, int]] = {
    "1": ("Digit1", 49), "2": ("Digit2", 50), "3": ("Digit3", 51),
    "4": ("Digit4", 52), "5": ("Digit5", 53), "6": ("Digit6", 54),
    "7": ("Digit7", 55), "8": ("Digit8", 56), "9": ("Digit9", 57),
    "0": ("Digit0", 48), "-": ("Minus", 189), "=": ("Equal", 187),
    "[": ("BracketLeft", 219), "]": ("BracketRight", 221),
    "\\": ("Backslash", 220), ";": ("Semicolon", 186),
    "'": ("Quote", 222), ",": ("Comma", 188), ".": ("Period", 190),
    "/": ("Slash", 191), "`": ("Backquote", 192),
}
_SHIFT_BASE: dict[str, str] = {
    "~": "`", "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
    "&": "7", "*": "8", "(": "9", ")": "0", "_": "-", "+": "=", "{": "[",
    "}": "]", "|": "\\", ":": ";", '"': "'", "<": ",", ">": ".", "?": "/",
}


@dataclass(frozen=True)
class KeyEvent:
    action: str  # down | up
    key: str
    code: str
    vk: int
    shift: bool
    delay_ms: float
    text: str = ""


def key_info(ch: str) -> tuple[str, str, int, bool, str]:
    """Return ``(key, code, vk, needs_shift, text)`` for a US-layout character."""
    if ch == " ":
        return " ", "Space", 32, False, " "
    if ch == "\n":
        return "Enter", "Enter", 13, False, "\r"
    if ch == "\t":
        return "Tab", "Tab", 9, False, "\t"
    if ch == "\b":
        return "Backspace", "Backspace", 8, False, ""
    base = _SHIFT_BASE.get(ch, ch)
    shift = ch in SHIFT_SYMBOLS or (ch.isalpha() and ch.isupper())
    if base.isalpha():
        code = "Key" + base.upper()
        vk = ord(base.upper())
    elif base in _BASE_KEYCODES:
        code, vk = _BASE_KEYCODES[base]
    else:
        code, vk = "", 0
    key = ch if shift else base
    return key, code, vk, shift, ch


def _key_down_up(
    ch: str,
    *,
    hold_ms: float,
    shift: bool | None = None,
    shift_gap_ms: float = 0.0,
) -> list[KeyEvent]:
    key, code, vk, needs_shift, text = key_info(ch)
    if shift is None:
        shift = needs_shift
    events: list[KeyEvent] = []
    if shift:
        events.append(KeyEvent("down", "Shift", "ShiftLeft", 16, True, 0.0))
    events.append(
        KeyEvent(
            "down", key, code, vk, shift,
            shift_gap_ms if shift else 0.0,
            text if not shift else ch,
        )
    )
    events.append(KeyEvent("up", key, code, vk, shift, hold_ms, ""))
    if shift:
        events.append(KeyEvent("up", "Shift", "ShiftLeft", 16, False, 0.0))
    return events


def typing_schedule(
    text: str,
    *,
    cfg: HumanConfig | None = None,
    rng: random.Random | None = None,
) -> list[KeyEvent]:
    """Return a timed key-down/up schedule for typing *text*."""
    cfg = cfg or HumanConfig()
    rng = rng or random.Random()
    events: list[KeyEvent] = []
    prev_char = ""
    for ch in text:
        # Optional thinking pause before a word / occasionally mid-word.
        if events and rng.random() < cfg.typing_pause_chance * (0.1 if prev_char != " " else 1.0):
            pause = rng.uniform(*cfg.typing_pause_ms)
            last = events[-1]
            events[-1] = KeyEvent(
                last.action, last.key, last.code, last.vk, last.shift,
                last.delay_ms + pause, last.text,
            )
        # Optional simple mistype: nearby letter + backspace + correction.
        lower = ch.lower()
        if cfg.mistype_chance > 0 and lower in NEARBY_KEYS and rng.random() < cfg.mistype_chance:
            wrong = rng.choice(NEARBY_KEYS[lower])
            if ch.isupper():
                wrong = wrong.upper()
            for ev in _key_down_up(wrong, hold_ms=rng.uniform(*cfg.key_hold_ms)):
                events.append(ev)
            notice = rng.uniform(90.0, 320.0)
            if events:
                last = events[-1]
                events[-1] = KeyEvent(last.action, last.key, last.code, last.vk, last.shift, last.delay_ms + notice, last.text)
            for ev in _key_down_up("\b", hold_ms=rng.uniform(35.0, 90.0)):
                events.append(ev)
        hold = _lognormal_ms(
            rng,
            median=(cfg.key_hold_ms[0] + cfg.key_hold_ms[1]) / 2.0,
            sigma=0.32,
            lo=cfg.key_hold_ms[0],
            hi=cfg.key_hold_ms[1],
        )
        if ch in SHIFT_SYMBOLS or (ch.isalpha() and ch.isupper()):
            shift_delay = _lognormal_ms(
                rng,
                median=(cfg.shift_down_ms[0] + cfg.shift_down_ms[1]) / 2.0,
                sigma=0.35,
                lo=cfg.shift_down_ms[0],
                hi=cfg.shift_down_ms[1],
            )
        else:
            shift_delay = 0.0
        if prev_char:
            gap = _lognormal_ms(
                rng,
                median=cfg.typing_delay_ms,
                sigma=cfg.typing_spread,
                lo=35.0,
                hi=650.0,
            )
        else:
            gap = _lognormal_ms(rng, median=cfg.typing_delay_ms, sigma=0.25, lo=60.0, hi=300.0)
        chunk = _key_down_up(ch, hold_ms=hold, shift_gap_ms=shift_delay)
        if chunk:
            first = chunk[0]
            chunk[0] = KeyEvent(
                first.action, first.key, first.code, first.vk, first.shift,
                gap, first.text,
            )
        events.extend(chunk)
        prev_char = ch
    return events


# ---------------------------------------------------------------------------
# Optional CDP dispatcher
# ---------------------------------------------------------------------------


class CDPHuman:
    """Dispatch humanized input over a CDP page websocket (needs websockets).

    Usage::

        with CDPHuman(ws_url) as human:
            human.click(200, 300)
            human.type_text("hello@example.com")
            human.scroll(400, 300, 600)
    """

    def __init__(
        self,
        ws_url: str,
        *,
        cfg: HumanConfig | None = None,
        rng: random.Random | None = None,
        time_scale: float = 1.0,
        sleep: bool = True,
    ) -> None:
        self.ws_url = ws_url
        self.cfg = cfg or HumanConfig()
        self.rng = rng or random.Random()
        self.time_scale = time_scale
        self.sleep = sleep
        self._ws = None
        self._id = 0
        self._x = 0.0
        self._y = 0.0

    def __enter__(self) -> "CDPHuman":
        try:
            from websockets.sync.client import connect
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError(
                "CDPHuman requires the optional 'websockets' package"
            ) from exc
        self._ws = connect(self.ws_url, max_size=8 * 1024 * 1024, open_timeout=10)
        return self

    def __exit__(self, *exc) -> None:
        if self._ws is not None:
            self._ws.close()
            self._ws = None

    def _wait(self, delay_ms: float) -> None:
        if self.sleep and delay_ms > 0:
            time.sleep(delay_ms * self.time_scale / 1000.0)

    def _cdp(self, method: str, params: dict) -> None:
        assert self._ws is not None, "use CDPHuman as a context manager"
        self._id += 1
        self._ws.send(json.dumps({"id": self._id, "method": method, "params": params}))
        # Ignore unrelated event frames until our response arrives.
        while True:
            msg = json.loads(self._ws.recv(timeout=30))
            if msg.get("id") == self._id:
                return

    def move_to(self, x: float, y: float) -> None:
        for px, py, dt_ms in plan_mouse_move(
            (self._x, self._y), (x, y), cfg=self.cfg, rng=self.rng
        ):
            self._wait(dt_ms)
            self._cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": px, "y": py})
            self._x, self._y = px, py

    def click(self, x: float, y: float, *, button: str = "left", click_count: int = 1) -> None:
        self.move_to(x, y)
        aim, hold = plan_click_timing(self.cfg, self.rng)
        self._wait(aim)
        buttons = {"left": 1, "right": 2, "middle": 4}.get(button, 1)
        self._cdp(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": button,
             "buttons": buttons, "clickCount": click_count},
        )
        self._wait(hold)
        self._cdp(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": button,
             "buttons": 0, "clickCount": click_count},
        )

    def type_text(self, text: str) -> None:
        for ev in typing_schedule(text, cfg=self.cfg, rng=self.rng):
            self._wait(ev.delay_ms)
            params: dict = {
                "type": "keyDown" if ev.action == "down" else "keyUp",
                "key": ev.key,
                "code": ev.code,
                "windowsVirtualKeyCode": ev.vk,
                "nativeVirtualKeyCode": ev.vk,
                "modifiers": 8 if ev.shift else 0,
            }
            if ev.action == "down" and ev.text and len(ev.text) == 1:
                params["text"] = ev.text
                params["unmodifiedText"] = ev.text
            self._cdp("Input.dispatchKeyEvent", params)

    def scroll(self, x: float, y: float, delta_y: float) -> None:
        if self._x != x or self._y != y:
            self.move_to(x, y)
        for dy, delay in plan_scroll(delta_y, cfg=self.cfg, rng=self.rng):
            self._wait(delay)
            self._cdp(
                "Input.dispatchMouseEvent",
                {"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": dy},
            )
