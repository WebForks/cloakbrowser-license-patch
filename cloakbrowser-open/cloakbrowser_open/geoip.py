"""GeoIP lookup engine with a dependency-free pure-Python MaxMind DB v2 reader.

Local MMDB lookups work out of the box with zero external packages: ``maxminddb``
or ``geoip2`` is used when installed, falling back seamlessly to
:class:`PurePythonMMDBReader`.

All network helpers (:func:`resolve_exit_ip`, :func:`download_mmdb`, and network
steps in :func:`resolve_proxy_geo`) are strictly opt-in and disabled by default:
they raise :class:`PermissionError` unless ``allow_network=True`` is explicitly
passed.
"""

from __future__ import annotations

import ipaddress
import mmap
import os
import socket
import ssl
import struct
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from .profiles import normalize_proxy_url

# Small public country -> BCP-47 locale map for common egress countries.
COUNTRY_LOCALE = {
    "US": "en-US", "GB": "en-GB", "AU": "en-AU", "CA": "en-CA", "NZ": "en-NZ",
    "IE": "en-IE", "ZA": "en-ZA", "SG": "en-SG", "DE": "de-DE", "AT": "de-AT",
    "CH": "de-CH", "FR": "fr-FR", "BE": "fr-BE", "ES": "es-ES", "MX": "es-MX",
    "AR": "es-AR", "CO": "es-CO", "CL": "es-CL", "BR": "pt-BR", "PT": "pt-PT",
    "IT": "it-IT", "NL": "nl-NL", "JP": "ja-JP", "KR": "ko-KR", "CN": "zh-CN",
    "TW": "zh-TW", "HK": "zh-HK", "RU": "ru-RU", "UA": "uk-UA", "PL": "pl-PL",
    "CZ": "cs-CZ", "RO": "ro-RO", "IL": "he-IL", "TR": "tr-TR", "SA": "ar-SA",
    "AE": "ar-AE", "EG": "ar-EG", "IN": "hi-IN", "ID": "id-ID", "TH": "th-TH",
    "VN": "vi-VN", "MY": "ms-MY", "SE": "sv-SE", "NO": "nb-NO", "DK": "da-DK",
    "FI": "fi-FI", "GR": "el-GR", "HU": "hu-HU", "BG": "bg-BG",
}

METADATA_START_MARKER = b"\xab\xcd\xefMaxMind.com"
METADATA_MAX_SIZE = 128 * 1024
DATA_SECTION_SEPARATOR_SIZE = 16
MAX_DECODE_DEPTH = 64
MAX_SCALAR_CACHE = 4096

DEFAULT_MMDB_URL = (
    "https://github.com/P3TERX/GeoLite.mmdb/raw/download/GeoLite2-City.mmdb"
)
DEFAULT_IP_ECHO_URLS = (
    "https://api.ipify.org",
    "https://checkip.amazonaws.com",
    "https://ifconfig.me/ip",
)
DEFAULT_MMDB_PATH = Path.home() / ".cloakbrowser-open" / "GeoLite2-City.mmdb"


class GeoIPUnavailable(RuntimeError):
    """Raised when GeoIP lookup support cannot be initialized."""


@dataclass(frozen=True)
class MMDBMetadata:
    """Decoded metadata header from a MaxMind DB v2 file."""

    node_count: int
    record_size: int
    ip_version: int
    database_type: str
    binary_format_major_version: int = 2
    binary_format_minor_version: int = 0
    build_epoch: int = 0
    languages: tuple[str, ...] = ()
    description: dict[str, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def node_byte_size(self) -> int:
        return (self.record_size * 2) // 8

    @property
    def search_tree_size(self) -> int:
        return self.node_count * self.node_byte_size


class PurePythonMMDBReader:
    """Dependency-free pure-Python MaxMind DB v2 (``.mmdb``) binary reader.

    Supports 24-, 28-, and 32-bit search tree records, IPv4 and IPv6 databases
    (including IPv4-in-IPv6 ``::/96`` traversal), and all MMDB v2 data section
    types with cycle/depth protection.
    """

    def __init__(self, db_path: str | os.PathLike[str]) -> None:
        self._path = Path(db_path)
        if not self._path.is_file():
            raise FileNotFoundError(f"GeoIP database not found: {self._path}")
        self._fh = open(self._path, "rb")
        self._mmap: mmap.mmap | None = None
        self._buf: mmap.mmap | bytes
        try:
            file_size = os.fstat(self._fh.fileno()).st_size
            if file_size == 0:
                raise ValueError(f"Empty MMDB file: {self._path}")
            self._mmap = mmap.mmap(self._fh.fileno(), 0, access=mmap.ACCESS_READ)
            self._buf = self._mmap
            self._size = file_size
            self._scalar_cache: dict[tuple[int, int], Any] = {}
            self._metadata_marker_offset, self._metadata = self._parse_metadata()
            self._node_count = self._metadata.node_count
            self._record_size = self._metadata.record_size
            self._ip_version = self._metadata.ip_version
            self._node_byte_size = self._metadata.node_byte_size
            self._search_tree_size = self._metadata.search_tree_size
            self._data_section_start = (
                self._search_tree_size + DATA_SECTION_SEPARATOR_SIZE
            )
            if self._data_section_start > self._metadata_marker_offset:
                raise ValueError(
                    "Invalid MMDB file: search tree extends past metadata marker"
                )
            self._ipv4_start_node = self._compute_ipv4_start_node()
        except Exception:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._fh is None or self._fh.closed

    @property
    def metadata(self) -> MMDBMetadata:
        return self._metadata

    def close(self) -> None:
        if getattr(self, "_mmap", None) is not None:
            try:
                self._mmap.close()
            finally:
                self._mmap = None
        if getattr(self, "_fh", None) is not None:
            try:
                self._fh.close()
            finally:
                self._fh = None

    def __enter__(self) -> PurePythonMMDBReader:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _parse_metadata(self) -> tuple[int, MMDBMetadata]:
        search_start = max(0, self._size - METADATA_MAX_SIZE)
        marker_pos = self._buf.rfind(METADATA_START_MARKER, search_start)
        if marker_pos == -1:
            raise ValueError(
                f"Invalid MMDB file {self._path}: metadata marker not found"
            )
        meta_start = marker_pos + len(METADATA_START_MARKER)
        raw, _ = self._decode(
            meta_start,
            meta_start,
            self._size,
            depth=0,
            active_pointers=frozenset(),
        )
        if not isinstance(raw, dict):
            raise ValueError("Invalid MMDB metadata: expected map")

        major = int(raw.get("binary_format_major_version", 2))
        if major != 2:
            raise ValueError(f"Unsupported MMDB major version: {major}")
        minor = int(raw.get("binary_format_minor_version", 0))

        for required in ("node_count", "record_size", "ip_version"):
            if required not in raw:
                raise ValueError(f"Invalid MMDB metadata: missing {required!r}")

        node_count = int(raw["node_count"])
        record_size = int(raw["record_size"])
        ip_version = int(raw["ip_version"])
        if record_size not in (24, 28, 32):
            raise ValueError(f"Unsupported MMDB record_size: {record_size}")
        if ip_version not in (4, 6):
            raise ValueError(f"Unsupported MMDB ip_version: {ip_version}")
        if node_count < 0:
            raise ValueError(f"Invalid MMDB node_count: {node_count}")

        metadata = MMDBMetadata(
            node_count=node_count,
            record_size=record_size,
            ip_version=ip_version,
            database_type=str(raw.get("database_type", "")),
            binary_format_major_version=major,
            binary_format_minor_version=minor,
            build_epoch=int(raw.get("build_epoch", 0)),
            languages=tuple(str(x) for x in (raw.get("languages") or ())),
            description={
                str(k): str(v) for k, v in (raw.get("description") or {}).items()
            },
            raw=raw,
        )
        return marker_pos, metadata

    def _read_node(self, node_number: int, bit: int) -> int:
        base = node_number * self._node_byte_size
        buf = self._buf
        if self._record_size == 24:
            offset = base + (3 if bit else 0)
            return (buf[offset] << 16) | (buf[offset + 1] << 8) | buf[offset + 2]
        if self._record_size == 28:
            middle = buf[base + 3]
            if bit == 0:
                return (
                    ((middle & 0xF0) << 20)
                    | (buf[base] << 16)
                    | (buf[base + 1] << 8)
                    | buf[base + 2]
                )
            return (
                ((middle & 0x0F) << 24)
                | (buf[base + 4] << 16)
                | (buf[base + 5] << 8)
                | buf[base + 6]
            )
        offset = base + (4 if bit else 0)
        return (
            (buf[offset] << 24)
            | (buf[offset + 1] << 16)
            | (buf[offset + 2] << 8)
            | buf[offset + 3]
        )

    def _compute_ipv4_start_node(self) -> int:
        if self._ip_version != 6:
            return 0
        node = 0
        for _ in range(96):
            if node >= self._node_count:
                break
            node = self._read_node(node, 0)
        return node

    def _require_bytes(self, offset: int, count: int, end_offset: int) -> bytes:
        end = offset + count
        if offset < 0 or count < 0 or end > end_offset:
            raise ValueError(
                f"MMDB read out of bounds: offset={offset}, count={count}, limit={end_offset}"
            )
        return self._buf[offset:end]

    def _decode(
        self,
        offset: int,
        base_offset: int,
        end_offset: int,
        *,
        depth: int,
        active_pointers: frozenset[int],
    ) -> tuple[Any, int]:
        if depth > MAX_DECODE_DEPTH:
            raise ValueError("MMDB maximum recursion depth exceeded")
        if offset < base_offset or offset >= end_offset:
            raise ValueError(f"MMDB decode offset out of bounds: {offset}")

        buf = self._buf
        ctrl = buf[offset]
        offset += 1
        type_num = ctrl >> 5

        if type_num == 1:
            # Pointer into the current section (relative to base_offset).
            ptr_size = (ctrl >> 3) & 0x03
            ptr_base = ctrl & 0x07
            if ptr_size == 0:
                b = self._require_bytes(offset, 1, end_offset)
                pointer = (ptr_base << 8) + b[0]
                offset += 1
            elif ptr_size == 1:
                b = self._require_bytes(offset, 2, end_offset)
                pointer = (ptr_base << 16) + int.from_bytes(b, "big") + 2048
                offset += 2
            elif ptr_size == 2:
                b = self._require_bytes(offset, 3, end_offset)
                pointer = (ptr_base << 24) + int.from_bytes(b, "big") + 526336
                offset += 3
            else:
                b = self._require_bytes(offset, 4, end_offset)
                pointer = int.from_bytes(b, "big")
                offset += 4

            target = base_offset + pointer
            if target in active_pointers:
                raise ValueError(f"MMDB pointer cycle detected at offset {target}")
            cache_key = (base_offset, target)
            if cache_key in self._scalar_cache:
                return self._scalar_cache[cache_key], offset

            value, _ = self._decode(
                target,
                base_offset,
                end_offset,
                depth=depth + 1,
                active_pointers=active_pointers | {target},
            )
            if (
                isinstance(value, (str, bytes, int, float, bool, type(None)))
                and len(self._scalar_cache) < MAX_SCALAR_CACHE
            ):
                self._scalar_cache[cache_key] = value
            return value, offset

        if type_num == 0:
            ext = self._require_bytes(offset, 1, end_offset)[0]
            type_num = ext + 7
            offset += 1

        size = ctrl & 0x1F
        if size == 29:
            size = 29 + self._require_bytes(offset, 1, end_offset)[0]
            offset += 1
        elif size == 30:
            size = 285 + int.from_bytes(
                self._require_bytes(offset, 2, end_offset), "big"
            )
            offset += 2
        elif size == 31:
            size = 65821 + int.from_bytes(
                self._require_bytes(offset, 3, end_offset), "big"
            )
            offset += 3

        if type_num == 2:  # UTF-8 string
            raw = self._require_bytes(offset, size, end_offset)
            return raw.decode("utf-8"), offset + size
        if type_num == 3:  # IEEE-754 double (64-bit)
            if size != 8:
                raise ValueError(f"Invalid MMDB double size: {size}")
            raw = self._require_bytes(offset, 8, end_offset)
            return struct.unpack(">d", raw)[0], offset + 8
        if type_num == 4:  # bytes
            raw = self._require_bytes(offset, size, end_offset)
            return bytes(raw), offset + size
        if type_num == 5:  # uint16
            if size > 2:
                raise ValueError(f"Invalid MMDB uint16 size: {size}")
            raw = self._require_bytes(offset, size, end_offset)
            return int.from_bytes(raw, "big"), offset + size
        if type_num == 6:  # uint32
            if size > 4:
                raise ValueError(f"Invalid MMDB uint32 size: {size}")
            raw = self._require_bytes(offset, size, end_offset)
            return int.from_bytes(raw, "big"), offset + size
        if type_num == 7:  # map
            mapping: dict[str, Any] = {}
            for _ in range(size):
                key, offset = self._decode(
                    offset,
                    base_offset,
                    end_offset,
                    depth=depth + 1,
                    active_pointers=active_pointers,
                )
                if not isinstance(key, str):
                    raise ValueError(
                        f"MMDB map key must be string, got {type(key).__name__}"
                    )
                val, offset = self._decode(
                    offset,
                    base_offset,
                    end_offset,
                    depth=depth + 1,
                    active_pointers=active_pointers,
                )
                mapping[key] = val
            return mapping, offset
        if type_num == 8:  # int32 (signed)
            if size > 4:
                raise ValueError(f"Invalid MMDB int32 size: {size}")
            raw = self._require_bytes(offset, size, end_offset)
            val = struct.unpack(">i", raw.rjust(4, b"\x00"))[0]
            return val, offset + size
        if type_num == 9:  # uint64
            if size > 8:
                raise ValueError(f"Invalid MMDB uint64 size: {size}")
            raw = self._require_bytes(offset, size, end_offset)
            return int.from_bytes(raw, "big"), offset + size
        if type_num == 10:  # uint128
            if size > 16:
                raise ValueError(f"Invalid MMDB uint128 size: {size}")
            raw = self._require_bytes(offset, size, end_offset)
            return int.from_bytes(raw, "big"), offset + size
        if type_num == 11:  # array
            items: list[Any] = []
            for _ in range(size):
                item, offset = self._decode(
                    offset,
                    base_offset,
                    end_offset,
                    depth=depth + 1,
                    active_pointers=active_pointers,
                )
                items.append(item)
            return items, offset
        if type_num == 13:  # end marker
            return None, offset
        if type_num == 14:  # boolean (value encoded directly in size)
            return bool(size), offset
        if type_num == 15:  # IEEE-754 float (32-bit)
            if size != 4:
                raise ValueError(f"Invalid MMDB float size: {size}")
            raw = self._require_bytes(offset, 4, end_offset)
            return struct.unpack(">f", raw)[0], offset + 4
        raise ValueError(f"Unsupported MMDB data type: {type_num}")

    def get_with_prefix_len(
        self,
        ip_address: str | ipaddress.IPv4Address | ipaddress.IPv6Address,
    ) -> tuple[Any, int]:
        """Look up *ip_address* and return ``(record_or_None, prefix_length)``."""
        if self.closed:
            raise ValueError("MMDB reader is closed")
        addr = (
            ipaddress.ip_address(ip_address)
            if isinstance(ip_address, str)
            else ip_address
        )
        if addr.version == 6 and self._ip_version == 4:
            raise ValueError(
                f"Cannot look up IPv6 address {addr} in an IPv4-only MMDB database"
            )
        packed = addr.packed
        bit_count = len(packed) * 8
        node = self._ipv4_start_node if addr.version == 4 else 0
        prefix_len = 0
        for i in range(bit_count):
            if node >= self._node_count:
                break
            bit = (packed[i >> 3] >> (7 - (i & 7))) & 1
            node = self._read_node(node, bit)
            prefix_len = i + 1

        if node == self._node_count or node < self._node_count:
            return None, prefix_len

        data_offset = (node - self._node_count) - DATA_SECTION_SEPARATOR_SIZE
        if data_offset < 0:
            raise ValueError(f"Invalid MMDB data section pointer: {node}")
        abs_offset = self._data_section_start + data_offset
        if abs_offset >= self._metadata_marker_offset:
            raise ValueError(
                f"MMDB data section pointer out of bounds: {abs_offset}"
            )
        value, _ = self._decode(
            abs_offset,
            self._data_section_start,
            self._metadata_marker_offset,
            depth=0,
            active_pointers=frozenset(),
        )
        return value, prefix_len

    def get(
        self,
        ip_address: str | ipaddress.IPv4Address | ipaddress.IPv6Address,
    ) -> Any:
        """Look up *ip_address* and return the decoded record or ``None``."""
        value, _ = self.get_with_prefix_len(ip_address)
        return value


def _open_reader(db_path: str | Path) -> Any:
    """Open an MMDB database using ``maxminddb`` / ``geoip2`` or pure Python."""
    try:
        import maxminddb

        return maxminddb.open_database(str(db_path))
    except ImportError:
        pass
    try:
        import geoip2.database

        return geoip2.database.Reader(str(db_path))
    except ImportError:
        pass
    return PurePythonMMDBReader(db_path)


def _lookup_geo_fields(
    ip: str,
    db_path: str | Path,
) -> tuple[str | None, str | None, str | None]:
    """Return ``(timezone, locale, country_iso)`` for *ip* from a local MMDB."""
    try:
        ipaddress.ip_address(ip)
    except ValueError as exc:
        raise ValueError(f"invalid IP address: {ip!r}") from exc
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f"GeoIP database not found: {path}")
    reader = _open_reader(path)
    try:
        if hasattr(reader, "city"):
            record = reader.city(ip)
            tz = record.location.time_zone
            country = record.country.iso_code or record.registered_country.iso_code
        else:
            record = reader.get(ip) or {}
            tz = (record.get("location") or {}).get("time_zone")
            country = (record.get("country") or {}).get("iso_code") or (
                (record.get("registered_country") or {}).get("iso_code")
            )
    except Exception as exc:  # noqa: BLE001 - normalize reader-specific errors
        raise ValueError(f"GeoIP lookup failed for {ip}: {exc}") from exc
    finally:
        close = getattr(reader, "close", None)
        if close is not None:
            close()
    locale = COUNTRY_LOCALE.get(country or "")
    return tz, locale, country


def resolve_geoip_from_db(
    ip: str,
    db_path: str | Path,
) -> tuple[str | None, str | None]:
    """Return ``(timezone, locale)`` for *ip* using a local MMDB file."""
    tz, locale, _ = _lookup_geo_fields(ip, db_path)
    return tz, locale


# ---------------------------------------------------------------------------
# Explicitly opt-in network helpers (STRICTLY disabled by default)
# ---------------------------------------------------------------------------


def _require_network_opt_in(allow_network: bool, action: str) -> None:
    if not allow_network:
        raise PermissionError(
            f"Network access is disabled by default for {action}; "
            "pass allow_network=True to explicitly opt in."
        )


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < n:
        chunk = sock.recv(n - len(chunks))
        if not chunk:
            raise ConnectionError("Unexpected EOF from proxy/server")
        chunks.extend(chunk)
    return bytes(chunks)


def _decode_chunked_body(raw: bytes) -> bytes:
    out = bytearray()
    pos = 0
    length = len(raw)
    while pos < length:
        line_end = raw.find(b"\r\n", pos)
        if line_end == -1:
            break
        size_token = raw[pos:line_end].split(b";", 1)[0].strip()
        chunk_size = int(size_token, 16)
        pos = line_end + 2
        if chunk_size == 0:
            break
        out.extend(raw[pos : pos + chunk_size])
        pos += chunk_size + 2
    return bytes(out)


def _socks5_http_get(
    proxy_url: str,
    endpoint_url: str,
    *,
    timeout: float = 10.0,
) -> bytes:
    """Perform an HTTP(S) GET strictly through a SOCKS5/SOCKS5H proxy."""
    proxy = urllib.parse.urlparse(proxy_url)
    if proxy.scheme.lower() not in ("socks5", "socks5h"):
        raise ValueError(f"Expected socks5/socks5h proxy URL, got {proxy.scheme!r}")
    if not proxy.hostname:
        raise ValueError(f"Invalid SOCKS5 proxy URL (missing host): {proxy_url!r}")
    proxy_port = proxy.port or 1080
    username = (
        urllib.parse.unquote(proxy.username) if proxy.username is not None else None
    )
    password = (
        urllib.parse.unquote(proxy.password) if proxy.password is not None else ""
    )

    target = urllib.parse.urlparse(endpoint_url)
    scheme = target.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported endpoint URL scheme: {scheme!r}")
    target_host = target.hostname
    if not target_host:
        raise ValueError(f"Invalid endpoint URL: {endpoint_url!r}")
    target_port = target.port or (443 if scheme == "https" else 80)
    target_path = target.path or "/"
    if target.query:
        target_path = f"{target_path}?{target.query}"

    raw_sock = socket.create_connection((proxy.hostname, proxy_port), timeout=timeout)
    sock: socket.socket = raw_sock
    try:
        sock.settimeout(timeout)
        # RFC 1928 greeting
        if username is not None:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")
        ver, method = _recv_exact(sock, 2)
        if ver != 5:
            raise ConnectionError(f"Invalid SOCKS5 version reply: {ver}")
        if method == 0x02:
            if username is None:
                raise ConnectionError("SOCKS5 proxy requires authentication")
            u_bytes = username.encode("utf-8")
            p_bytes = password.encode("utf-8")
            if len(u_bytes) > 255 or len(p_bytes) > 255:
                raise ValueError("SOCKS5 credentials exceed 255-byte limit")
            sock.sendall(
                b"\x01"
                + bytes([len(u_bytes)])
                + u_bytes
                + bytes([len(p_bytes)])
                + p_bytes
            )
            auth_ver, auth_status = _recv_exact(sock, 2)
            if auth_ver != 1 or auth_status != 0:
                raise ConnectionError("SOCKS5 username/password authentication failed")
        elif method != 0x00:
            raise ConnectionError(
                f"SOCKS5 proxy rejected authentication methods (reply={method:#x})"
            )

        # RFC 1928 CONNECT request
        addr_payload: bytes
        try:
            ip_obj = ipaddress.ip_address(target_host)
        except ValueError:
            ip_obj = None

        if ip_obj is not None and proxy.scheme.lower() != "socks5h":
            if ip_obj.version == 4:
                addr_payload = b"\x01" + ip_obj.packed
            else:
                addr_payload = b"\x04" + ip_obj.packed
        elif ip_obj is not None:
            # Literal IP addresses can always be sent directly by ATYP even on socks5h.
            addr_payload = (
                (b"\x01" if ip_obj.version == 4 else b"\x04") + ip_obj.packed
            )
        else:
            host_bytes = target_host.encode("idna")
            if len(host_bytes) > 255:
                raise ValueError("Target hostname exceeds SOCKS5 255-byte limit")
            addr_payload = b"\x03" + bytes([len(host_bytes)]) + host_bytes

        sock.sendall(b"\x05\x01\x00" + addr_payload + struct.pack("!H", target_port))
        r_ver, rep, _rsv, atyp = _recv_exact(sock, 4)
        if r_ver != 5:
            raise ConnectionError(f"Invalid SOCKS5 CONNECT reply version: {r_ver}")
        if rep != 0:
            raise ConnectionError(f"SOCKS5 CONNECT failed with reply code {rep:#x}")
        if atyp == 0x01:
            _recv_exact(sock, 4 + 2)
        elif atyp == 0x04:
            _recv_exact(sock, 16 + 2)
        elif atyp == 0x03:
            alen = _recv_exact(sock, 1)[0]
            _recv_exact(sock, alen + 2)
        else:
            raise ConnectionError(f"Invalid SOCKS5 reply ATYP: {atyp:#x}")

        if scheme == "https":
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(sock, server_hostname=target_host)
            sock.settimeout(timeout)

        host_header = target_host
        if ":" in host_header and not host_header.startswith("["):
            host_header = f"[{host_header}]"
        default_port = 443 if scheme == "https" else 80
        if target_port != default_port:
            host_header = f"{host_header}:{target_port}"

        req = (
            f"GET {target_path} HTTP/1.1\r\n"
            f"Host: {host_header}\r\n"
            "User-Agent: cloakbrowser-open\r\n"
            "Accept: text/plain\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        sock.sendall(req)

        response = bytearray()
        max_bytes = 64 * 1024
        while len(response) < max_bytes:
            chunk = sock.recv(4096)
            if not chunk:
                break
            response.extend(chunk)
    finally:
        try:
            sock.close()
        except OSError:
            pass

    header_end = response.find(b"\r\n\r\n")
    if header_end == -1:
        raise ConnectionError("Malformed HTTP response via SOCKS5 proxy")
    head = response[:header_end].decode("latin1")
    body = bytes(response[header_end + 4 :])
    lines = head.split("\r\n")
    status_parts = lines[0].split(" ", 2)
    if len(status_parts) < 2 or not status_parts[1].isdigit():
        raise ConnectionError(f"Invalid HTTP status line: {lines[0]!r}")
    status_code = int(status_parts[1])
    if not (200 <= status_code < 300):
        raise ConnectionError(f"HTTP {status_code} from {endpoint_url}")

    headers = {
        k.strip().lower(): v.strip()
        for line in lines[1:]
        if ":" in line
        for k, v in [line.split(":", 1)]
    }
    if "chunked" in headers.get("transfer-encoding", "").lower():
        body = _decode_chunked_body(body)
    return body


def _fetch_endpoint(
    endpoint_url: str,
    *,
    proxy_url: str | None,
    timeout: float,
) -> bytes:
    parsed_ep = urllib.parse.urlparse(endpoint_url)
    if parsed_ep.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported echo endpoint scheme: {parsed_ep.scheme!r}")

    if proxy_url is not None:
        normalized = normalize_proxy_url(proxy_url)
        scheme = urllib.parse.urlparse(normalized).scheme.lower()
        if scheme in ("socks5", "socks5h"):
            return _socks5_http_get(normalized, endpoint_url, timeout=timeout)
        if scheme in ("http", "https"):
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": normalized, "https": normalized})
            )
        else:
            raise ValueError(f"Unsupported proxy scheme: {scheme!r}")
    else:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    req = urllib.request.Request(
        endpoint_url,
        headers={
            "User-Agent": "cloakbrowser-open",
            "Accept": "text/plain",
        },
    )
    with opener.open(req, timeout=timeout) as resp:
        return resp.read(64 * 1024)


def resolve_exit_ip(
    proxy_url: str | None = None,
    *,
    allow_network: bool = False,
    endpoints: Sequence[str] = DEFAULT_IP_ECHO_URLS,
    timeout: float = 10.0,
) -> str:
    """Resolve the public egress IP (strictly through *proxy_url* if given).

    Disabled by default: raises :class:`PermissionError` unless
    ``allow_network=True`` is explicitly provided. Never falls back to direct
    host egress when *proxy_url* is supplied.
    """
    _require_network_opt_in(allow_network, "resolve_exit_ip()")
    if not endpoints:
        raise ValueError("endpoints must not be empty")

    # Validate proxy scheme upfront so bad proxy URLs fail immediately.
    if proxy_url is not None:
        normalized = normalize_proxy_url(proxy_url)
        scheme = urllib.parse.urlparse(normalized).scheme.lower()
        if scheme not in ("http", "https", "socks5", "socks5h"):
            raise ValueError(f"Unsupported proxy scheme: {scheme!r}")

    errors: list[str] = []
    for url in endpoints:
        try:
            raw = _fetch_endpoint(url, proxy_url=proxy_url, timeout=timeout)
            candidate = raw.decode("utf-8", errors="replace").strip()
            # Handle occasional single-line responses with trailing whitespace/newlines.
            first_line = candidate.splitlines()[0].strip() if candidate else ""
            validated = str(ipaddress.ip_address(first_line))
            return validated
        except Exception as exc:  # noqa: BLE001
            close = getattr(exc, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            errors.append(f"{url}: {exc}")

    raise RuntimeError(
        "Failed to resolve exit IP from all endpoints: " + "; ".join(errors)
    )


def download_mmdb(
    dest_path: str | os.PathLike[str],
    *,
    allow_network: bool = False,
    url: str = DEFAULT_MMDB_URL,
    timeout: float = 60.0,
) -> Path:
    """Atomically download and verify a MaxMind DB v2 file.

    Disabled by default: raises :class:`PermissionError` unless
    ``allow_network=True`` is explicitly provided.
    """
    _require_network_opt_in(allow_network, "download_mmdb()")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"Unsupported download URL scheme: {parsed.scheme!r}")

    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.{uuid.uuid4().hex}.tmp"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "cloakbrowser-open"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            with open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())

        # Verify MaxMind metadata marker and parseability before committing.
        with open(tmp, "rb") as fh:
            size = os.fstat(fh.fileno()).st_size
            fh.seek(max(0, size - METADATA_MAX_SIZE))
            tail = fh.read()
            if METADATA_START_MARKER not in tail:
                raise ValueError(
                    "Downloaded file does not contain a valid MaxMind DB v2 metadata marker"
                )
        with PurePythonMMDBReader(tmp):
            pass

        os.replace(tmp, dest)
        return dest
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def resolve_proxy_geo(
    proxy_url: str | None = None,
    *,
    db_path: str | os.PathLike[str] | None = None,
    ip: str | None = None,
    allow_network: bool = False,
    allow_download: bool = False,
    timeout: float = 10.0,
) -> dict[str, str | None]:
    """Resolve ``{"ip", "timezone", "locale", "country"}`` for an IP or proxy.

    When *ip* and an existing local *db_path* are supplied, performs a purely
    local lookup with zero network activity. Resolving an exit IP via echo
    endpoints requires ``allow_network=True``; downloading a missing database
    requires both ``allow_download=True`` and ``allow_network=True``.
    """
    if ip is not None:
        try:
            resolved_ip = str(ipaddress.ip_address(ip))
        except ValueError as exc:
            raise ValueError(f"invalid IP address: {ip!r}") from exc
    else:
        resolved_ip = resolve_exit_ip(
            proxy_url,
            allow_network=allow_network,
            endpoints=DEFAULT_IP_ECHO_URLS,
            timeout=timeout,
        )

    path = Path(db_path) if db_path is not None else DEFAULT_MMDB_PATH
    if not path.is_file():
        if allow_download:
            download_mmdb(
                path,
                allow_network=allow_network,
                timeout=max(timeout, 60.0),
            )
        else:
            raise FileNotFoundError(f"GeoIP database not found: {path}")

    tz, locale, country = _lookup_geo_fields(resolved_ip, path)
    return {
        "ip": resolved_ip,
        "timezone": tz,
        "locale": locale,
        "country": country,
    }
