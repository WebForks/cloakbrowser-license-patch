"""Target manifests for the open-source offline patcher."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_TARGET = DATA_DIR / "target-159.0.8154.58.4.json"


def _hex(value: str, *, name: str = "value") -> bytes:
    try:
        return bytes.fromhex(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}: invalid hex string") from exc


def _int(value: str | int, *, name: str = "value") -> int:
    if isinstance(value, int):
        return value
    try:
        return int(value, 0)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}: invalid integer {value!r}") from exc


@dataclass(frozen=True)
class Edit:
    """A single contiguous byte replacement."""

    name: str
    file_offset: int
    virtual_address: int | None
    original: bytes
    patched: bytes
    semantics: tuple[str, ...] = ()
    notes: str = ""

    @property
    def size(self) -> int:
        if len(self.original) != len(self.patched):
            raise ValueError(f"edit {self.name}: original/patched size mismatch")
        return len(self.original)

    @classmethod
    def from_dict(cls, data: dict[str, Any], index: int = 0) -> "Edit":
        name = str(data.get("name") or f"edit-{index}")
        original = _hex(data["original_bytes"], name=f"{name}.original_bytes")
        patched = _hex(data["patched_bytes"], name=f"{name}.patched_bytes")
        if len(original) != len(patched):
            raise ValueError(f"{name}: original/patched size mismatch")
        va = data.get("virtual_address")
        return cls(
            name=name,
            file_offset=_int(data["file_offset"], name=f"{name}.file_offset"),
            virtual_address=_int(va, name=f"{name}.virtual_address") if va is not None else None,
            original=original,
            patched=patched,
            semantics=tuple(str(s) for s in data.get("semantics", [])),
            notes=str(data.get("notes", "")),
        )


@dataclass(frozen=True)
class PersonaTableSpec:
    aead: str
    nonce_offset: int
    nonce_size: int
    data_offset: int
    data_size: int
    build_key_hex: str
    notes: str = ""

    @property
    def build_key(self) -> bytes:
        return _hex(self.build_key_hex, name="persona_table.build_key_hex")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PersonaTableSpec":
        return cls(
            aead=str(data.get("aead", "AES-256-GCM")),
            nonce_offset=_int(data["nonce_offset"], name="persona_table.nonce_offset"),
            nonce_size=_int(data["nonce_size"], name="persona_table.nonce_size"),
            data_offset=_int(data["data_offset"], name="persona_table.data_offset"),
            data_size=_int(data["data_size"], name="persona_table.data_size"),
            build_key_hex=str(data["build_key_hex"]),
            notes=str(data.get("notes", "")),
        )


@dataclass(frozen=True)
class SupersededPatch:
    """An older patch state that may be detected and upgraded."""

    file_offset: int
    patched: bytes
    patched_sha256: str
    description: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SupersededPatch":
        return cls(
            file_offset=_int(data["file_offset"], name="superseded.file_offset"),
            patched=_hex(data["patched_bytes"], name="superseded.patched_bytes"),
            patched_sha256=str(data.get("patched_sha256", "")).lower(),
            description=str(data.get("description", "")),
        )


@dataclass(frozen=True)
class Target:
    build: str
    platform: str
    binary: str
    original_sha256: str
    patched_sha256: str
    edits: tuple[Edit, ...]
    persona_table: PersonaTableSpec
    superseded: tuple[SupersededPatch, ...] = field(default_factory=tuple)
    notes: str = ""

    @property
    def size(self) -> int:
        """Total patched byte count across edits."""
        return sum(edit.size for edit in self.edits)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Target":
        edits = tuple(Edit.from_dict(e, i) for i, e in enumerate(data.get("edits", [])))
        if not edits:
            raise ValueError("target manifest has no edits")
        superseded = tuple(SupersededPatch.from_dict(s) for s in data.get("superseded", []))
        return cls(
            build=str(data["build"]),
            platform=str(data.get("platform", "linux-x64")),
            binary=str(data.get("binary", "chrome")),
            original_sha256=str(data["original_sha256"]).lower(),
            patched_sha256=str(data["patched_sha256"]).lower(),
            edits=edits,
            persona_table=PersonaTableSpec.from_dict(data["persona_table"]),
            superseded=superseded,
            notes=str(data.get("notes", "")),
        )


def load_target(path: str | Path | None = None) -> Target:
    """Load a target manifest from *path* (or the bundled 159 manifest)."""
    manifest = Path(path) if path is not None else DEFAULT_TARGET
    with open(manifest, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    return Target.from_dict(data)
