"""Decrypt and inspect the embedded persona table of a user-supplied 159 binary.

This module does not ship any decrypted vendor data. It reads the static blob
from the supplied binary (or a raw blob file), decrypts it with AES-256-GCM,
and validates the JSON schema. The bundled target manifest supplies the
build-wide table key and blob offsets; pass ``key_hex`` to override.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .aes_gcm import AESGCMError, aes_gcm_decrypt
from .target import PersonaTableSpec, Target, load_target

PERSONA_KEYS = (
    "apple",
    "audio",
    "canvas",
    "fonts",
    "intel",
    "media_devices",
    "nvidia",
    "textmetrics_macos",
    "textmetrics_windows",
    "voices_macos",
    "voices_windows",
)


class TableError(RuntimeError):
    """Raised when the persona table blob cannot be read, decrypted, or parsed."""


@dataclass(frozen=True)
class TableSummary:
    build: str
    plaintext_bytes: int
    keys: tuple[str, ...]
    counts: dict[str, int]


def read_blob(binary_path: str | Path, spec: PersonaTableSpec) -> tuple[bytes, bytes]:
    """Return (nonce, ciphertext_with_tag) from a binary at the manifest offsets."""
    p = Path(binary_path)
    if not p.is_file():
        raise TableError(f"not a file: {p}")
    size = p.stat().st_size
    nonce_end = spec.nonce_offset + spec.nonce_size
    data_end = spec.data_offset + spec.data_size
    if nonce_end > size or data_end > size:
        raise TableError(
            f"{p} is too small ({size} bytes) for persona blob offsets "
            f"(needs at least {max(nonce_end, data_end)} bytes)"
        )
    with open(p, "rb") as fh:
        fh.seek(spec.nonce_offset)
        nonce = fh.read(spec.nonce_size)
        fh.seek(spec.data_offset)
        data = fh.read(spec.data_size)
    return nonce, data


def decrypt_blob(
    nonce: bytes,
    data: bytes,
    key: bytes,
    *,
    backend: str = "auto",
) -> bytes:
    try:
        return aes_gcm_decrypt(key, nonce, data, backend=backend)  # type: ignore[arg-type]
    except (AESGCMError, ValueError) as exc:
        raise TableError(f"persona table decryption failed: {exc}") from exc


def validate_tables(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise TableError("persona table JSON root is not an object")
    missing = [k for k in PERSONA_KEYS if k not in obj]
    if missing:
        raise TableError(f"persona table missing keys: {', '.join(missing)}")
    return obj


def decrypt_tables(
    binary_path: str | Path,
    *,
    key_hex: str | None = None,
    target: Target | None = None,
    backend: str = "auto",
) -> dict[str, Any]:
    """Decrypt the persona table from *binary_path* and return the parsed JSON."""
    target = target or load_target()
    spec = target.persona_table
    nonce, data = read_blob(binary_path, spec)
    key = bytes.fromhex(key_hex) if key_hex else spec.build_key
    if len(key) != 32:
        raise TableError("persona table key must be 32 bytes")
    plaintext = decrypt_blob(nonce, data, key, backend=backend)
    try:
        obj = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TableError(f"decrypted persona table is not valid JSON: {exc}") from exc
    return validate_tables(obj)


def summarize_tables(tables: dict[str, Any], *, build: str = "") -> TableSummary:
    counts: dict[str, int] = {}
    for key in PERSONA_KEYS:
        value = tables.get(key)
        if isinstance(value, (list, dict, str)):
            counts[key] = len(value)
    return TableSummary(
        build=build,
        plaintext_bytes=len(json.dumps(tables).encode("utf-8")),
        keys=PERSONA_KEYS,
        counts=counts,
    )
