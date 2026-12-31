"""Fingerprint probe over CDP for a patched Chrome binary.

Requires the optional ``websockets`` package. The probe starts the binary on a
temporary profile, evaluates a fingerprint snapshot in a page target, and
cleans up.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

from .profiles import build_chrome_args, resolve_seed

PROBE_JS = r"""
(async () => {
  const out = {};
  const safe = async (k, fn) => { try { out[k] = await fn(); } catch (e) { out[k] = "ERR:" + e; } };
  await safe("ua", () => navigator.userAgent);
  await safe("platform", () => navigator.platform);
  await safe("webdriver", () => navigator.webdriver);
  await safe("chromeKeys", () => window.chrome ? Object.keys(window.chrome) : null);
  await safe("plugins", () => navigator.plugins.length);
  await safe("mimes", () => navigator.mimeTypes.length);
  await safe("languages", () => navigator.languages);
  await safe("hardwareConcurrency", () => navigator.hardwareConcurrency);
  await safe("deviceMemory", () => navigator.deviceMemory);
  await safe("screen", () => [screen.width, screen.height, screen.availWidth, screen.availHeight, screen.colorDepth, devicePixelRatio]);
  await safe("window", () => [innerWidth, innerHeight, outerWidth, outerHeight]);
  await safe("tz", () => Intl.DateTimeFormat().resolvedOptions().timeZone);
  await safe("webgl", () => {
    const gl = document.createElement('canvas').getContext('webgl');
    if (!gl) return null;
    const dbg = gl.getExtension('WEBGL_debug_renderer_info');
    return {vendor: dbg ? gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR),
            renderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
            version: gl.getParameter(gl.VERSION),
            maxTex: gl.getParameter(gl.MAX_TEXTURE_SIZE)};
  });
  await safe("canvas", () => {
    const c = document.createElement('canvas'); c.width=220; c.height=60;
    const ctx = c.getContext('2d');
    ctx.textBaseline='top'; ctx.font='16px Arial'; ctx.fillStyle='#f60'; ctx.fillRect(4,4,120,30);
    ctx.fillStyle='#069'; ctx.fillText('CloakBrowser fingerprint 12345', 8, 10);
    ctx.strokeStyle='#090'; ctx.beginPath(); ctx.arc(180,30,18,0,Math.PI*2); ctx.stroke();
    const data = c.toDataURL();
    let h = 0; for (let i=0;i<data.length;i++) h = (Math.imul(h,31) + data.charCodeAt(i))|0;
    return [h, data.length, data.slice(-40)];
  });
  await safe("textmetrics", () => {
    const c = document.createElement('canvas'); const ctx = c.getContext('2d');
    const res = {};
    for (const f of ['16px Calibri','16px Segoe UI','16px Consolas','16px Arial','16px Times New Roman','16px Marlett']) {
      ctx.font = f; res[f] = [ctx.measureText('The quick brown fox jumps over the lazy dog 0123456789').width,
                               ctx.measureText('mmmmmmmmmmlli').width, ctx.measureText('mmmmmmmmmmlli').actualBoundingBoxAscent];
    }
    return res;
  });
  await safe("voices", async () => { let v = speechSynthesis.getVoices(); if (!v.length) { await new Promise(r => { speechSynthesis.onvoiceschanged = r; setTimeout(r, 1500); }); v = speechSynthesis.getVoices(); } return {n: v.length, sample: v.slice(0,5).map(x=>[x.name,x.lang,x.localService]), all: v.map(x=>x.name)}; });
  await safe("audio", async () => {
    const ctx = new OfflineAudioContext(1, 44100, 44100);
    const osc = ctx.createOscillator(); osc.type='triangle'; osc.frequency.value=10000;
    const comp = ctx.createDynamicsCompressor();
    osc.connect(comp); comp.connect(ctx.destination); osc.start(0);
    const buf = await ctx.startRendering();
    const d = buf.getChannelData(0); let s=0; for (let i=5000;i<5500;i++) s += Math.abs(d[i]);
    return s;
  });
  await safe("mediaDevices", async () => {
    const ds = await navigator.mediaDevices.enumerateDevices();
    return ds.map(d => [d.kind, d.label, d.deviceId.slice(0,12), d.groupId.slice(0,12)]);
  });
  await safe("battery", async () => { if (!navigator.getBattery) return null; const b = await navigator.getBattery(); return {charging:b.charging, level:b.level, cd:b.chargingTime, dt:b.dischargingTime}; });
  await safe("connection", () => navigator.connection ? {type:navigator.connection.type, effectiveType:navigator.connection.effectiveType, rtt:navigator.connection.rtt, downlink:navigator.connection.downlink, saveData:navigator.connection.saveData} : null);
  await safe("fontsCheck", () => {
    const fs = ['Calibri','Segoe UI','Consolas','Marlett','Arial','Courier New','MS UI Gothic','Franklin Gothic'];
    return Object.fromEntries(fs.map(f => [f, document.fonts.check('16px "'+f+'"')]));
  });
  await safe("mediaQueries", () => ({
    pointerFine: matchMedia('(pointer: fine)').matches,
    pointerNone: matchMedia('(pointer: none)').matches,
    hoverHover: matchMedia('(hover: hover)').matches,
    hoverNone: matchMedia('(hover: none)').matches,
    colorGamutP3: matchMedia('(color-gamut: p3)').matches,
    colorGamutSrgb: matchMedia('(color-gamut: srgb)').matches,
  }));
  await safe("perf", () => ({tzOffset: new Date().getTimezoneOffset(), tz: Intl.DateTimeFormat().resolvedOptions().timeZone, locale: navigator.language, dnt: navigator.doNotTrack}));
  return out;
})()
"""


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def probe_binary(
    binary: str | os.PathLike[str],
    *,
    seed: str = "42424",
    platform: str = "windows",
    work_dir: str | os.PathLike[str] | None = None,
    extra_args: list[str] | None = None,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Launch *binary*, evaluate :data:`PROBE_JS` over CDP, and return its result."""
    try:
        from websockets.sync.client import connect
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "the probe requires the optional 'websockets' package "
            "(pip install websockets)"
        ) from exc

    binary_path = Path(binary).resolve()
    if not binary_path.is_file():
        raise FileNotFoundError(f"binary not found: {binary_path}")
    base = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="cb-probe-"))
    base.mkdir(parents=True, exist_ok=True)
    profile = base / f"profile-{os.getpid()}"
    home = base / "home"
    profile.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=True)
    port = _free_port()
    env = dict(os.environ)
    env.pop("CLOAKBROWSER_LICENSE_KEY", None)
    env["HOME"] = str(home)
    args = build_chrome_args(
        binary_path,
        profile,
        seed,
        platform,
        headless=True,
        no_sandbox=True,
        remote_debugging_port=port,
        extra_args=extra_args or [],
    )
    proc = subprocess.Popen(
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    try:
        ws_url = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"browser exited early with code {proc.returncode}")
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/json", timeout=2
                ) as resp:
                    tabs = json.load(resp)
                for tab in tabs:
                    if tab.get("type") == "page":
                        ws_url = tab["webSocketDebuggerUrl"]
                        break
                if ws_url:
                    break
            except Exception:
                pass
            time.sleep(0.25)
        if not ws_url:
            raise TimeoutError("CDP page target did not become ready")
        with connect(ws_url, max_size=16 * 1024 * 1024, open_timeout=10) as ws:
            ws.send(
                json.dumps(
                    {
                        "id": 1,
                        "method": "Runtime.evaluate",
                        "params": {
                            "expression": PROBE_JS,
                            "awaitPromise": True,
                            "returnByValue": True,
                        },
                    }
                )
            )
            while True:
                msg = json.loads(ws.recv(timeout=timeout))
                if msg.get("id") == 1:
                    result = msg.get("result", {})
                    if "exceptionDetails" in result:
                        raise RuntimeError(
                            f"probe JS failed: {result['exceptionDetails']}"
                        )
                    return result.get("result", {}).get("value", {})
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
        shutil.rmtree(home, ignore_errors=True)
        if work_dir is None:
            shutil.rmtree(base, ignore_errors=True)
