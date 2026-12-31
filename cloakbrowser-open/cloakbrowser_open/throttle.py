"""Verify that the patched binary does not add `Sec-CloakBrowser` headers.

Runs a local TLS-intercepting HTTP CONNECT proxy for a single request to
``https://cloakbrowser.dev/`` and records whether the header was sent. Requires
the ``openssl`` CLI to generate a temporary self-signed certificate.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .profiles import build_chrome_args


def _make_cert(directory: Path) -> tuple[Path, Path]:
    crt, key = directory / "proxy.crt", directory / "proxy.key"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-keyout",
            str(key),
            "-out",
            str(crt),
            "-days",
            "2",
            "-subj",
            "/CN=cloakbrowser.dev",
            "-addext",
            "subjectAltName=DNS:cloakbrowser.dev",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return crt, key


def check_throttle(
    binary: str | os.PathLike[str],
    *,
    seed: str = "42424",
    platform: str = "windows",
    timeout: float = 30.0,
) -> dict:
    """Return ``{"requests": [...], "sec_cloakbrowser": bool, "exit_code": int}``."""
    binary_path = Path(binary).resolve()
    if not binary_path.is_file():
        raise FileNotFoundError(f"binary not found: {binary_path}")
    work = Path(tempfile.mkdtemp(prefix="cb-throttle-"))
    try:
        crt, key = _make_cert(work)
        srv = socket.socket()
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        port = srv.getsockname()[1]
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(crt), str(key))
        seen: list[dict] = []
        lock = threading.Lock()

        def handle(conn: socket.socket) -> None:
            try:
                raw = b""
                while b"\r\n\r\n" not in raw:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    raw += chunk
                line = raw.split(b"\r\n", 1)[0].decode("latin1")
                if not line.startswith("CONNECT"):
                    return
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                tls = ctx.wrap_socket(conn, server_side=True)
                req = b""
                while b"\r\n\r\n" not in req:
                    chunk = tls.recv(4096)
                    if not chunk:
                        break
                    req += chunk
                headers = req.decode("latin1")
                with lock:
                    seen.append(
                        {
                            "request_line": headers.split("\r\n", 1)[0],
                            "sec_cloakbrowser": any(
                                h.lower().startswith("sec-cloakbrowser:")
                                for h in headers.split("\r\n")
                            ),
                        }
                    )
                body = b"<!doctype html><title>ok</title><h1>hello</h1>"
                tls.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\nConnection: close\r\n\r\n"
                    + body
                )
                try:
                    tls.close()
                except OSError:
                    pass
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

        def serve() -> None:
            while True:
                try:
                    conn, _ = srv.accept()
                except OSError:
                    return
                threading.Thread(target=handle, args=(conn,), daemon=True).start()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        profile = work / "profile"
        home = work / "home"
        profile.mkdir(parents=True, exist_ok=True)
        home.mkdir(parents=True, exist_ok=True)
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
            extra_args=[
                f"--proxy-server=http://127.0.0.1:{port}",
                "--ignore-certificate-errors",
                "--virtual-time-budget=3000",
                "--dump-dom",
            ],
            url="https://cloakbrowser.dev/",
        )
        try:
            proc = subprocess.run(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=timeout,
                check=False,
            )
            exit_code = proc.returncode
        finally:
            srv.close()
        return {
            "requests": seen,
            "sec_cloakbrowser": any(item["sec_cloakbrowser"] for item in seen),
            "exit_code": exit_code,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)
