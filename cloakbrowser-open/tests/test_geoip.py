from __future__ import annotations

import base64
import http.server
import ipaddress
import os
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from cloakbrowser_open import geoip
from cloakbrowser_open.geoip import (
    COUNTRY_LOCALE,
    DEFAULT_IP_ECHO_URLS,
    DEFAULT_MMDB_URL,
    METADATA_START_MARKER,
    GeoIPUnavailable,
    PurePythonMMDBReader,
    download_mmdb,
    resolve_exit_ip,
    resolve_geoip_from_db,
    resolve_proxy_geo,
)


# ---------------------------------------------------------------------------
# Minimal MaxMind DB v2 binary encoder for clean-room tests
# ---------------------------------------------------------------------------


class _TypedValue:
    """Wrapper to force a specific MMDB binary type during test encoding."""

    def __init__(self, mmdb_type: int, value: Any) -> None:
        self.mmdb_type = mmdb_type
        self.value = value


class _PointerTo:
    """Wrapper instructing the encoder to emit an MMDB pointer to a label."""

    def __init__(self, label: str, *, force_ptr_size: int | None = None) -> None:
        self.label = label
        self.force_ptr_size = force_ptr_size


def _encode_ctrl_and_size(mmdb_type: int, size: int) -> bytes:
    out = bytearray()
    if size < 29:
        size_bits = size
        extra = b""
    elif size < 285:
        size_bits = 29
        extra = bytes([size - 29])
    elif size < 65821:
        size_bits = 30
        extra = struct.pack(">H", size - 285)
    else:
        size_bits = 31
        v = size - 65821
        extra = bytes([(v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF])

    if mmdb_type < 8:
        out.append((mmdb_type << 5) | size_bits)
    else:
        out.append(size_bits)  # extended type indicator (top 3 bits = 0)
        out.append(mmdb_type - 7)
    out.extend(extra)
    return bytes(out)


def _encode_pointer(offset: int, *, force_ptr_size: int | None = None) -> bytes:
    if force_ptr_size == 0 or (force_ptr_size is None and offset < 2048):
        ctrl = (1 << 5) | (0 << 3) | ((offset >> 8) & 0x07)
        return bytes([ctrl, offset & 0xFF])
    if force_ptr_size == 1 or (force_ptr_size is None and offset < 526336):
        adj = offset - 2048
        ctrl = (1 << 5) | (1 << 3) | ((adj >> 16) & 0x07)
        return bytes([ctrl, (adj >> 8) & 0xFF, adj & 0xFF])
    if force_ptr_size == 2 or (force_ptr_size is None and offset < 134744064):
        adj = offset - 526336
        ctrl = (1 << 5) | (2 << 3) | ((adj >> 24) & 0x07)
        return bytes([ctrl, (adj >> 16) & 0xFF, (adj >> 8) & 0xFF, adj & 0xFF])
    ctrl = (1 << 5) | (3 << 3)
    return bytes([ctrl]) + struct.pack(">I", offset)


def _encode_uint(value: int, max_bytes: int) -> bytes:
    if value == 0:
        return b""
    length = (value.bit_length() + 7) // 8
    assert length <= max_bytes
    return value.to_bytes(length, "big")


class _MMDBDataEncoder:
    def __init__(self) -> None:
        self.buf = bytearray()
        self.labels: dict[str, int] = {}

    def define(self, label: str, value: Any) -> int:
        offset = len(self.buf)
        self.labels[label] = offset
        self.encode(value)
        return offset

    def encode(self, value: Any) -> int:
        start = len(self.buf)
        if isinstance(value, _PointerTo):
            target = self.labels[value.label]
            self.buf.extend(
                _encode_pointer(target, force_ptr_size=value.force_ptr_size)
            )
            return start

        if isinstance(value, _TypedValue):
            t, v = value.mmdb_type, value.value
            if t == 3:  # double
                self.buf.extend(_encode_ctrl_and_size(3, 8))
                self.buf.extend(struct.pack(">d", v))
            elif t == 4:  # bytes
                self.buf.extend(_encode_ctrl_and_size(4, len(v)))
                self.buf.extend(v)
            elif t == 5:  # uint16
                raw = _encode_uint(v, 2)
                self.buf.extend(_encode_ctrl_and_size(5, len(raw)))
                self.buf.extend(raw)
            elif t == 6:  # uint32
                raw = _encode_uint(v, 4)
                self.buf.extend(_encode_ctrl_and_size(6, len(raw)))
                self.buf.extend(raw)
            elif t == 8:  # int32
                if v == 0:
                    raw = b""
                elif v < 0:
                    raw = struct.pack(">i", v)
                else:
                    raw = _encode_uint(v, 4)
                self.buf.extend(_encode_ctrl_and_size(8, len(raw)))
                self.buf.extend(raw)
            elif t == 9:  # uint64
                raw = _encode_uint(v, 8)
                self.buf.extend(_encode_ctrl_and_size(9, len(raw)))
                self.buf.extend(raw)
            elif t == 10:  # uint128
                raw = _encode_uint(v, 16)
                self.buf.extend(_encode_ctrl_and_size(10, len(raw)))
                self.buf.extend(raw)
            elif t == 15:  # float
                self.buf.extend(_encode_ctrl_and_size(15, 4))
                self.buf.extend(struct.pack(">f", v))
            else:
                raise ValueError(f"Unsupported test typed value: {t}")
            return start

        if isinstance(value, bool):
            # Extended type 14 (ext=7); value is encoded in the 5-bit size field.
            self.buf.extend(_encode_ctrl_and_size(14, 1 if value else 0))
        elif isinstance(value, int):
            if value < 0:
                self.encode(_TypedValue(8, value))
            elif value <= 0xFFFF:
                self.encode(_TypedValue(5, value))
            elif value <= 0xFFFFFFFF:
                self.encode(_TypedValue(6, value))
            elif value <= 0xFFFFFFFFFFFFFFFF:
                self.encode(_TypedValue(9, value))
            else:
                self.encode(_TypedValue(10, value))
        elif isinstance(value, float):
            self.encode(_TypedValue(3, value))
        elif isinstance(value, str):
            raw = value.encode("utf-8")
            self.buf.extend(_encode_ctrl_and_size(2, len(raw)))
            self.buf.extend(raw)
        elif isinstance(value, (bytes, bytearray)):
            self.buf.extend(_encode_ctrl_and_size(4, len(value)))
            self.buf.extend(value)
        elif isinstance(value, list):
            self.buf.extend(_encode_ctrl_and_size(11, len(value)))
            for item in value:
                self.encode(item)
        elif isinstance(value, dict):
            self.buf.extend(_encode_ctrl_and_size(7, len(value)))
            for k, v in value.items():
                self.encode(k)
                self.encode(v)
        else:
            raise TypeError(f"Unsupported value in test encoder: {type(value)}")
        return start


def build_test_mmdb(
    entries: list[tuple[str, Any]],
    *,
    record_size: int = 24,
    ip_version: int = 6,
    database_type: str = "GeoLite2-City-Test",
    shared_strings: dict[str, Any] | None = None,
) -> bytes:
    """Build a spec-compliant binary MaxMind DB v2 file in memory."""
    assert record_size in (24, 28, 32)
    assert ip_version in (4, 6)

    data_enc = _MMDBDataEncoder()
    if shared_strings:
        for label, val in shared_strings.items():
            data_enc.define(label, val)

    # Encode each record and store its offset in the data section.
    encoded_entries: list[tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, int]] = []
    for cidr, record in entries:
        net = ipaddress.ip_network(cidr, strict=False)
        data_offset = data_enc.encode(record)
        encoded_entries.append((net, data_offset))

    # Build a binary trie of nodes. Each node is [left_ref, right_ref]:
    # None -> empty (will become node_count)
    # ("node", idx) -> child node index
    # ("data", data_offset) -> pointer to data section
    nodes: list[list[Any]] = [[None, None]]

    def insert(bits: list[int], data_offset: int) -> None:
        idx = 0
        for depth, bit in enumerate(bits):
            is_last = depth == len(bits) - 1
            if is_last:
                nodes[idx][bit] = ("data", data_offset)
            else:
                nxt = nodes[idx][bit]
                if nxt is None or nxt[0] != "node":
                    new_idx = len(nodes)
                    nodes.append([None, None])
                    nodes[idx][bit] = ("node", new_idx)
                    idx = new_idx
                else:
                    idx = nxt[1]

    for net, data_offset in encoded_entries:
        if ip_version == 6 and net.version == 4:
            # Place IPv4 networks under ::/96 as required by MaxMind DB v2.
            packed = (b"\x00" * 12) + net.network_address.packed
            prefix = 96 + net.prefixlen
        elif ip_version == 4 and net.version == 4:
            packed = net.network_address.packed
            prefix = net.prefixlen
        elif ip_version == 6 and net.version == 6:
            packed = net.network_address.packed
            prefix = net.prefixlen
        else:
            raise ValueError("Cannot insert IPv6 entry into IPv4 database")

        bits = [
            (packed[i >> 3] >> (7 - (i & 7))) & 1
            for i in range(prefix)
        ]
        insert(bits, data_offset)

    node_count = len(nodes)
    tree = bytearray()
    for left, right in nodes:
        def resolve_ref(ref: Any) -> int:
            if ref is None:
                return node_count
            if ref[0] == "node":
                return ref[1]
            return node_count + 16 + ref[1]

        lval = resolve_ref(left)
        rval = resolve_ref(right)
        if record_size == 24:
            tree.extend(lval.to_bytes(3, "big"))
            tree.extend(rval.to_bytes(3, "big"))
        elif record_size == 28:
            mid = (((lval >> 24) & 0x0F) << 4) | ((rval >> 24) & 0x0F)
            tree.extend((lval & 0xFFFFFF).to_bytes(3, "big"))
            tree.append(mid)
            tree.extend((rval & 0xFFFFFF).to_bytes(3, "big"))
        else:
            tree.extend(lval.to_bytes(4, "big"))
            tree.extend(rval.to_bytes(4, "big"))

    meta_enc = _MMDBDataEncoder()
    meta_enc.encode(
        {
            "binary_format_major_version": _TypedValue(5, 2),
            "binary_format_minor_version": _TypedValue(5, 0),
            "build_epoch": _TypedValue(9, 1735600000),
            "database_type": database_type,
            "description": {"en": "Clean-room test MMDB"},
            "ip_version": _TypedValue(5, ip_version),
            "languages": ["en"],
            "node_count": _TypedValue(6, node_count),
            "record_size": _TypedValue(5, record_size),
        }
    )

    return bytes(tree) + (b"\x00" * 16) + bytes(data_enc.buf) + METADATA_START_MARKER + bytes(meta_enc.buf)


# ---------------------------------------------------------------------------
# Local mock servers for opt-in network tests
# ---------------------------------------------------------------------------


def _start_http_server(handler_cls: type[http.server.BaseHTTPRequestHandler]):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(
        target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return srv, srv.server_address[1], thread


class _MockSOCKS5Server:
    """Tiny local RFC 1928 / RFC 1929 SOCKS5 server for unit testing."""

    def __init__(self, *, username: str | None = None, password: str | None = None) -> None:
        self.username = username
        self.password = password
        self.connections = 0
        self.last_target: tuple[str, int] | None = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                client, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _recv_exact(self, conn: socket.socket, n: int) -> bytes:
        data = bytearray()
        while len(data) < n:
            chunk = conn.recv(n - len(data))
            if not chunk:
                raise EOFError
            data.extend(chunk)
        return bytes(data)

    def _handle(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            ver, nmethods = self._recv_exact(client, 2)
            if ver != 5:
                return
            methods = self._recv_exact(client, nmethods)
            if self.username is not None:
                if 2 not in methods:
                    client.sendall(b"\x05\xff")
                    return
                client.sendall(b"\x05\x02")
                _aver, ulen = self._recv_exact(client, 2)
                user = self._recv_exact(client, ulen).decode("utf-8")
                plen = self._recv_exact(client, 1)[0]
                pwd = self._recv_exact(client, plen).decode("utf-8")
                if user != self.username or pwd != (self.password or ""):
                    client.sendall(b"\x01\x01")
                    return
                client.sendall(b"\x01\x00")
            else:
                client.sendall(b"\x05\x00")

            ver, cmd, _rsv, atyp = self._recv_exact(client, 4)
            if ver != 5 or cmd != 1:
                client.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            if atyp == 1:
                host = str(ipaddress.IPv4Address(self._recv_exact(client, 4)))
            elif atyp == 4:
                host = str(ipaddress.IPv6Address(self._recv_exact(client, 16)))
            elif atyp == 3:
                alen = self._recv_exact(client, 1)[0]
                host = self._recv_exact(client, alen).decode("ascii")
            else:
                client.sendall(b"\x05\x08\x00\x01\x00\x00\x00\x00\x00\x00")
                return
            port = struct.unpack("!H", self._recv_exact(client, 2))[0]
            self.connections += 1
            self.last_target = (host, port)

            upstream = socket.create_connection((host, port), timeout=5)
            client.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")

            def relay(src: socket.socket, dst: socket.socket) -> None:
                try:
                    while True:
                        chunk = src.recv(4096)
                        if not chunk:
                            break
                        dst.sendall(chunk)
                except OSError:
                    pass
                finally:
                    try:
                        dst.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass

            t1 = threading.Thread(target=relay, args=(client, upstream), daemon=True)
            t2 = threading.Thread(target=relay, args=(upstream, client), daemon=True)
            t1.start()
            t2.start()
            t1.join(timeout=5)
            t2.join(timeout=5)
        except Exception:
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass
            if upstream is not None:
                try:
                    upstream.close()
                except OSError:
                    pass


# ---------------------------------------------------------------------------
# Unit tests
# ---------------------------------------------------------------------------


class TestPurePythonMMDBReader(unittest.TestCase):
    def test_ipv6_db_24bit_ipv4_and_ipv6_and_pointers(self):
        mmdb_bytes = build_test_mmdb(
            [
                (
                    "8.8.8.0/24",
                    {
                        _PointerTo("k_country"): {_PointerTo("k_iso"): "US"},
                        _PointerTo("k_location"): {
                            _PointerTo("k_tz"): "America/New_York",
                            "latitude": _TypedValue(3, 37.751),
                            "accuracy": _TypedValue(15, 25.5),
                        },
                    },
                ),
                (
                    "185.220.101.0/24",
                    {
                        _PointerTo("k_country"): {_PointerTo("k_iso"): "DE"},
                        _PointerTo("k_location"): {_PointerTo("k_tz"): "Europe/Berlin"},
                    },
                ),
                (
                    "2001:4860:4860::/48",
                    {
                        "country": {"iso_code": "JP"},
                        "location": {"time_zone": "Asia/Tokyo"},
                    },
                ),
            ],
            record_size=24,
            ip_version=6,
            shared_strings={
                "k_country": "country",
                "k_iso": "iso_code",
                "k_location": "location",
                "k_tz": "time_zone",
            },
        )
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "test24.mmdb"
            db.write_bytes(mmdb_bytes)

            with PurePythonMMDBReader(db) as reader:
                self.assertEqual(reader.metadata.record_size, 24)
                self.assertEqual(reader.metadata.ip_version, 6)
                self.assertEqual(reader.metadata.database_type, "GeoLite2-City-Test")

                rec_us, prefix_us = reader.get_with_prefix_len("8.8.8.8")
                self.assertEqual(prefix_us, 24)
                self.assertEqual(rec_us["country"]["iso_code"], "US")
                self.assertEqual(rec_us["location"]["time_zone"], "America/New_York")
                self.assertAlmostEqual(rec_us["location"]["latitude"], 37.751, places=5)
                self.assertAlmostEqual(rec_us["location"]["accuracy"], 25.5, places=4)

                rec_de = reader.get("185.220.101.42")
                self.assertEqual(rec_de["country"]["iso_code"], "DE")
                self.assertEqual(rec_de["location"]["time_zone"], "Europe/Berlin")

                rec_v6, prefix_v6 = reader.get_with_prefix_len("2001:4860:4860::8888")
                self.assertEqual(prefix_v6, 48)
                self.assertEqual(rec_v6["country"]["iso_code"], "JP")
                self.assertEqual(rec_v6["location"]["time_zone"], "Asia/Tokyo")

                self.assertIsNone(reader.get("1.1.1.1"))
                self.assertIsNone(reader.get("2606:4700:4700::1111"))

            # Verify resolve_geoip_from_db works strictly through PurePythonMMDBReader
            with mock.patch.object(geoip, "_open_reader", side_effect=PurePythonMMDBReader):
                self.assertEqual(
                    resolve_geoip_from_db("8.8.8.8", db),
                    ("America/New_York", "en-US"),
                )
                self.assertEqual(
                    resolve_geoip_from_db("185.220.101.5", db),
                    ("Europe/Berlin", "de-DE"),
                )
                self.assertEqual(
                    resolve_geoip_from_db("2001:4860:4860::8844", db),
                    ("Asia/Tokyo", "ja-JP"),
                )
                self.assertEqual(resolve_geoip_from_db("9.9.9.9", db), (None, None))

    def test_28bit_and_32bit_trees_and_all_data_types(self):
        long_str = "A" * 350  # Exercises size == 30 (285 + u16)
        medium_str = "B" * 40  # Exercises size == 29 (29 + u8)
        rich_record = {
            "country": {"iso_code": "GB"},
            "location": {"time_zone": "Europe/London"},
            "str_short": "hello-utf8-\u2603",
            "str_med": medium_str,
            "str_long": long_str,
            "raw_bytes": _TypedValue(4, b"\x00\x01\xfe\xff"),
            "u16": _TypedValue(5, 65000),
            "u32": _TypedValue(6, 0xDEADBEEF),
            "u64": _TypedValue(9, 0x123456789ABCDEF0),
            "u128": _TypedValue(10, (1 << 120) + 42),
            "i32_pos": _TypedValue(8, 123456),
            "i32_zero": _TypedValue(8, 0),
            "i32_neg": _TypedValue(8, -98765),
            "dbl": _TypedValue(3, -123.456789),
            "flt": _TypedValue(15, 3.25),
            "flag_t": True,
            "flag_f": False,
            "arr": [1, "two", True, False, {"nested": "ok"}],
        }

        for record_size in (28, 32):
            with self.subTest(record_size=record_size):
                mmdb_bytes = build_test_mmdb(
                    [
                        ("203.0.113.0/24", rich_record),
                        ("2001:db8:abcd::/48", {"registered_country": {"iso_code": "FR"}, "location": {"time_zone": "Europe/Paris"}}),
                    ],
                    record_size=record_size,
                    ip_version=6,
                )
                with tempfile.TemporaryDirectory() as td:
                    db = Path(td) / f"test{record_size}.mmdb"
                    db.write_bytes(mmdb_bytes)
                    with PurePythonMMDBReader(db) as reader:
                        self.assertEqual(reader.metadata.record_size, record_size)
                        rec = reader.get("203.0.113.77")
                        self.assertEqual(rec["str_short"], "hello-utf8-\u2603")
                        self.assertEqual(rec["str_med"], medium_str)
                        self.assertEqual(rec["str_long"], long_str)
                        self.assertEqual(rec["raw_bytes"], b"\x00\x01\xfe\xff")
                        self.assertEqual(rec["u16"], 65000)
                        self.assertEqual(rec["u32"], 0xDEADBEEF)
                        self.assertEqual(rec["u64"], 0x123456789ABCDEF0)
                        self.assertEqual(rec["u128"], (1 << 120) + 42)
                        self.assertEqual(rec["i32_pos"], 123456)
                        self.assertEqual(rec["i32_zero"], 0)
                        self.assertEqual(rec["i32_neg"], -98765)
                        self.assertAlmostEqual(rec["dbl"], -123.456789, places=6)
                        self.assertAlmostEqual(rec["flt"], 3.25, places=5)
                        self.assertIs(rec["flag_t"], True)
                        self.assertIs(rec["flag_f"], False)
                        self.assertEqual(rec["arr"], [1, "two", True, False, {"nested": "ok"}])

                        tz_v4, loc_v4 = resolve_geoip_from_db("203.0.113.77", db)
                        self.assertEqual((tz_v4, loc_v4), ("Europe/London", "en-GB"))
                        tz_v6, loc_v6 = resolve_geoip_from_db("2001:db8:abcd::1", db)
                        self.assertEqual((tz_v6, loc_v6), ("Europe/Paris", "fr-FR"))

    def test_ipv4_only_db_rejects_ipv6_lookup(self):
        mmdb_bytes = build_test_mmdb(
            [("198.51.100.0/24", {"country": {"iso_code": "CA"}, "location": {"time_zone": "America/Toronto"}})],
            record_size=32,
            ip_version=4,
        )
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "v4only.mmdb"
            db.write_bytes(mmdb_bytes)
            with PurePythonMMDBReader(db) as reader:
                self.assertEqual(reader.metadata.ip_version, 4)
                self.assertEqual(reader.get("198.51.100.1")["country"]["iso_code"], "CA")
                with self.assertRaises(ValueError):
                    reader.get("2001:db8::1")

    def test_pointer_cycle_detected_safely(self):
        # Craft a tiny MMDB whose data section offset 0 is a pointer to offset 0.
        node_count = 1
        # Node 0: left -> data offset 0 (node_count + 16), right -> empty (node_count)
        tree = (node_count + 16).to_bytes(3, "big") + node_count.to_bytes(3, "big")
        # Data section byte 0: pointer with ptr_size=0, value=0 -> points to offset 0 (self-cycle)
        data = bytes([(1 << 5) | 0, 0])
        meta_enc = _MMDBDataEncoder()
        meta_enc.encode(
            {
                "binary_format_major_version": _TypedValue(5, 2),
                "binary_format_minor_version": _TypedValue(5, 0),
                "database_type": "CycleTest",
                "ip_version": _TypedValue(5, 4),
                "node_count": _TypedValue(6, node_count),
                "record_size": _TypedValue(5, 24),
            }
        )
        raw = tree + (b"\x00" * 16) + data + METADATA_START_MARKER + bytes(meta_enc.buf)
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "cycle.mmdb"
            db.write_bytes(raw)
            with PurePythonMMDBReader(db) as reader:
                with self.assertRaises(ValueError):
                    reader.get("1.2.3.4")

    def test_pointer_size1_above_2048_offset(self):
        # Pad the start of the data section beyond 2048 bytes so ptr_size=1 is used.
        mmdb_bytes = build_test_mmdb(
            [
                (
                    "45.55.10.0/24",
                    {
                        "country": {"iso_code": _PointerTo("far_iso")},
                        "location": {"time_zone": _PointerTo("far_tz")},
                    },
                )
            ],
            record_size=24,
            ip_version=6,
            shared_strings={
                "padding": "X" * 2200,
                "far_iso": "NL",
                "far_tz": "Europe/Amsterdam",
            },
        )
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "ptr1.mmdb"
            db.write_bytes(mmdb_bytes)
            with PurePythonMMDBReader(db) as reader:
                rec = reader.get("45.55.10.99")
                self.assertEqual(rec["country"]["iso_code"], "NL")
                self.assertEqual(rec["location"]["time_zone"], "Europe/Amsterdam")
            self.assertEqual(
                resolve_geoip_from_db("45.55.10.99", db),
                ("Europe/Amsterdam", "nl-NL"),
            )

    def test_public_api_symbols_preserved(self):
        self.assertIn("US", COUNTRY_LOCALE)
        self.assertEqual(COUNTRY_LOCALE["DE"], "de-DE")
        self.assertTrue(issubclass(GeoIPUnavailable, RuntimeError))
        self.assertTrue(DEFAULT_MMDB_URL.startswith("https://"))
        self.assertTrue(len(DEFAULT_IP_ECHO_URLS) >= 3)


class TestGeoIPNetworkOptIn(unittest.TestCase):
    def test_network_disabled_by_default(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "out.mmdb"
            with self.assertRaises(PermissionError):
                resolve_exit_ip()
            with self.assertRaises(PermissionError):
                resolve_exit_ip("http://127.0.0.1:9999")
            with self.assertRaises(PermissionError):
                download_mmdb(dest)
            with self.assertRaises(PermissionError):
                resolve_proxy_geo(db_path=dest)
            with self.assertRaises(PermissionError):
                resolve_proxy_geo(
                    ip="8.8.8.8",
                    db_path=dest,
                    allow_download=True,
                    allow_network=False,
                )
            self.assertFalse(dest.exists())

    def test_resolve_exit_ip_direct_and_fallback(self):
        class EchoHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/bad":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"not-an-ip\n")
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"203.0.113.42\n")

            def log_message(self, format, *args):
                pass

        srv, port, _ = _start_http_server(EchoHandler)
        try:
            ip = resolve_exit_ip(
                allow_network=True,
                endpoints=(
                    f"http://127.0.0.1:{port}/bad",
                    f"http://127.0.0.1:{port}/ip",
                ),
                timeout=5.0,
            )
            self.assertEqual(ip, "203.0.113.42")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_resolve_exit_ip_strict_http_proxy_with_auth(self):
        seen_auth: list[str | None] = []
        seen_paths: list[str] = []
        expected_auth = "Basic " + base64.b64encode(b"alice:s3cr@t").decode("ascii")

        class ProxyHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen_paths.append(self.path)
                auth = self.headers.get("Proxy-Authorization")
                seen_auth.append(auth)
                if auth != expected_auth:
                    self.send_response(407)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"185.220.101.9\n")

            def log_message(self, format, *args):
                pass

        srv, proxy_port, _ = _start_http_server(ProxyHandler)
        try:
            ip = resolve_exit_ip(
                f"http://alice:s3cr%40t@127.0.0.1:{proxy_port}",
                allow_network=True,
                endpoints=("http://echo.invalid/ip",),
                timeout=5.0,
            )
            self.assertEqual(ip, "185.220.101.9")
            self.assertEqual(seen_auth, [expected_auth])
            self.assertEqual(seen_paths, ["http://echo.invalid/ip"])

            # Bad credentials MUST fail (never fall back to direct egress).
            with self.assertRaises(RuntimeError):
                resolve_exit_ip(
                    f"http://alice:wrong@127.0.0.1:{proxy_port}",
                    allow_network=True,
                    endpoints=("http://echo.invalid/ip",),
                    timeout=5.0,
                )
        finally:
            srv.shutdown()
            srv.server_close()

    def test_resolve_exit_ip_strict_socks5_proxy(self):
        class EchoHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"198.51.100.77\n")

            def log_message(self, format, *args):
                pass

        echo_srv, echo_port, _ = _start_http_server(EchoHandler)
        socks_open = _MockSOCKS5Server()
        socks_auth = _MockSOCKS5Server(username="bob", password="pw!")
        try:
            ip1 = resolve_exit_ip(
                f"socks5://127.0.0.1:{socks_open.port}",
                allow_network=True,
                endpoints=(f"http://127.0.0.1:{echo_port}/ip",),
                timeout=5.0,
            )
            self.assertEqual(ip1, "198.51.100.77")
            self.assertEqual(socks_open.connections, 1)

            ip2 = resolve_exit_ip(
                f"socks5h://bob:pw!@127.0.0.1:{socks_auth.port}",
                allow_network=True,
                endpoints=(f"http://localhost:{echo_port}/ip",),
                timeout=5.0,
            )
            self.assertEqual(ip2, "198.51.100.77")
            self.assertEqual(socks_auth.connections, 1)
            self.assertEqual(socks_auth.last_target, ("localhost", echo_port))

            # Wrong SOCKS5 password must fail and NEVER fall back to direct echo server!
            with self.assertRaises(RuntimeError):
                resolve_exit_ip(
                    f"socks5://bob:wrong@127.0.0.1:{socks_auth.port}",
                    allow_network=True,
                    endpoints=(f"http://127.0.0.1:{echo_port}/ip",),
                    timeout=5.0,
                )
            self.assertEqual(socks_auth.connections, 1)
        finally:
            socks_open.close()
            socks_auth.close()
            echo_srv.shutdown()
            echo_srv.server_close()

    def test_download_mmdb_atomic_and_verified(self):
        valid_mmdb = build_test_mmdb(
            [("8.8.8.0/24", {"country": {"iso_code": "US"}, "location": {"time_zone": "America/Chicago"}})],
            record_size=24,
            ip_version=6,
        )

        class FileHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                if self.path == "/valid.mmdb":
                    self.wfile.write(valid_mmdb)
                else:
                    self.wfile.write(b"this is definitely not an mmdb file")

            def log_message(self, format, *args):
                pass

        srv, port, _ = _start_http_server(FileHandler)
        try:
            with tempfile.TemporaryDirectory() as td:
                dest = Path(td) / "sub" / "GeoLite2-City.mmdb"
                got = download_mmdb(
                    dest,
                    allow_network=True,
                    url=f"http://127.0.0.1:{port}/valid.mmdb",
                    timeout=5.0,
                )
                self.assertEqual(got, dest)
                self.assertTrue(dest.is_file())
                self.assertEqual(
                    resolve_proxy_geo(ip="8.8.8.8", db_path=dest),
                    {
                        "ip": "8.8.8.8",
                        "timezone": "America/Chicago",
                        "locale": "en-US",
                        "country": "US",
                    },
                )

                bad_dest = Path(td) / "bad.mmdb"
                with self.assertRaises(ValueError):
                    download_mmdb(
                        bad_dest,
                        allow_network=True,
                        url=f"http://127.0.0.1:{port}/corrupt.mmdb",
                        timeout=5.0,
                    )
                self.assertFalse(bad_dest.exists())
                # Verify no leftover .tmp files
                self.assertEqual([p.name for p in Path(td).glob("*.tmp")], [])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_resolve_proxy_geo_via_mock_proxy_and_mmdb(self):
        mmdb_bytes = build_test_mmdb(
            [
                (
                    "185.220.101.0/24",
                    {
                        "country": {"iso_code": "DE"},
                        "location": {"time_zone": "Europe/Berlin"},
                    },
                )
            ],
            record_size=24,
            ip_version=6,
        )

        class ProxyHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"185.220.101.44\n")

            def log_message(self, format, *args):
                pass

        srv, proxy_port, _ = _start_http_server(ProxyHandler)
        try:
            with tempfile.TemporaryDirectory() as td:
                db = Path(td) / "geo.mmdb"
                db.write_bytes(mmdb_bytes)
                with mock.patch.object(
                    geoip,
                    "DEFAULT_IP_ECHO_URLS",
                    ("http://echo.invalid/ip",),
                ):
                    result = resolve_proxy_geo(
                        f"http://127.0.0.1:{proxy_port}",
                        db_path=db,
                        allow_network=True,
                        timeout=5.0,
                    )
                self.assertEqual(
                    result,
                    {
                        "ip": "185.220.101.44",
                        "timezone": "Europe/Berlin",
                        "locale": "de-DE",
                        "country": "DE",
                    },
                )
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
