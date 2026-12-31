"""Reproducible offline binary patcher for CloakBrowser 159.0.8154.58.4.

The patcher performs three byte-range edits on a user-supplied original binary:
  1. hook `LicenseRuntime::Start` into a code cave;
  2. install the code cave with the embedded persona-table build key;
  3. disable the vendor-only `Sec-CloakBrowser` header predicate.

Every original/patched full-file SHA-256 and every edit site is verified. The
tool never touches the network and never stores license keys.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .target import Edit, Target, load_target

BACKUP_SUFFIX = ".orig"
HASH_CHUNK = 1 << 20


class PatchError(RuntimeError):
    """Raised when a binary cannot be safely patched or reverted."""


@dataclass
class Inspection:
    path: Path
    sha256: str
    state: str  # original | patched | superseded | hash_mismatch | unknown
    target: Target | None = None
    reason: str = ""
    sites: list[str] = field(default_factory=list)
    superseded: object | None = None

    @property
    def ok(self) -> bool:
        return self.state in ("original", "patched")


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_at(fh, offset: int, size: int) -> bytes:
    fh.seek(offset)
    data = fh.read(size)
    if len(data) != size:
        raise PatchError(f"short read at {offset:#x}: wanted {size} bytes, got {len(data)}")
    return data


def inspect(path: str | os.PathLike[str], target: Target | None = None) -> Inspection:
    """Inspect *path* and classify its patch state without modifying it."""
    target = target or load_target()
    p = Path(path)
    if not p.is_file():
        raise PatchError(f"not a file: {p}")
    sha = sha256_file(p)

    if sha == target.original_sha256:
        return Inspection(p, sha, "original", target)
    if sha == target.patched_sha256:
        return Inspection(p, sha, "patched", target)
    for old in target.superseded:
        if old.patched_sha256 and sha == old.patched_sha256:
            return Inspection(p, sha, "superseded", target, superseded=old)

    with open(p, "rb") as fh:
        try:
            sites = [read_at(fh, e.file_offset, e.size) for e in target.edits]
            old_sites = [
                read_at(fh, old.file_offset, len(old.patched)) for old in target.superseded
            ]
        except PatchError as exc:
            return Inspection(p, sha, "unknown", target, reason=str(exc))

    all_patched = all(data == edit.patched for data, edit in zip(sites, target.edits))
    all_original = all(data == edit.original for data, edit in zip(sites, target.edits))
    matching_old = next(
        (
            old
            for old, data in zip(target.superseded, old_sites)
            if data == old.patched
        ),
        None,
    )

    if matching_old is not None and not all_patched:
        return Inspection(p, sha, "superseded", target, superseded=matching_old)
    if all_patched:
        return Inspection(
            p,
            sha,
            "patched",
            target,
            reason="edit sites match the patched bytes; full-file hash differs",
        )

    diagnostics = [
        f"{edit.name} @ {edit.file_offset:#x}: "
        + ("original" if data == edit.original else f"unexpected({data.hex()})")
        for edit, data in zip(target.edits, sites)
    ]
    for old, data in zip(target.superseded, old_sites):
        diagnostics.append(f"superseded site @ {old.file_offset:#x}: {data.hex()}")

    if all_original:
        return Inspection(
            p,
            sha,
            "hash_mismatch",
            target,
            reason=(
                f"edit sites are original but full-file SHA-256 is {sha}, "
                f"expected {target.original_sha256}"
            ),
            sites=diagnostics,
        )
    return Inspection(
        p,
        sha,
        "unknown",
        target,
        reason="binary matches no known original/patched state",
        sites=diagnostics,
    )


def _verify_original_sites(path: Path, target: Target) -> None:
    with open(path, "rb") as fh:
        for edit in target.edits:
            actual = read_at(fh, edit.file_offset, edit.size)
            if actual != edit.original:
                raise PatchError(
                    f"edit {edit.name} @ {edit.file_offset:#x}: expected original "
                    f"{edit.original.hex()}, found {actual.hex()}; refusing to patch"
                )


def _restore_backup(path: Path, backup: Path) -> None:
    shutil.copyfile(backup, path)
    shutil.copymode(backup, path)


def apply_patch(
    path: str | os.PathLike[str],
    *,
    target: Target | None = None,
    force: bool = False,
    upgrade: bool = True,
) -> Inspection:
    """Apply the hardened patch to *path*.

    Refuses hash mismatches unless *force* is set; auto-upgrades a superseded
    21-byte patched 159 binary when a verified ``.orig`` backup exists.
    """
    target = target or load_target()
    p = Path(path)
    backup = p.with_name(p.name + BACKUP_SUFFIX)
    result = inspect(p, target)

    if result.state == "patched":
        return result

    if result.state == "superseded":
        if not upgrade:
            raise PatchError(
                "binary carries the superseded 21-byte patch; pass revert first or "
                "enable upgrade"
            )
        if not backup.exists():
            raise PatchError(
                f"binary carries the superseded 21-byte patch but backup {backup} is "
                "missing; restore the original binary first"
            )
        backup_sha = sha256_file(backup)
        if backup_sha != target.original_sha256:
            raise PatchError(
                f"backup {backup} has SHA-256 {backup_sha}, expected original "
                f"{target.original_sha256}; refusing to upgrade"
            )
        _restore_backup(p, backup)
        result = inspect(p, target)

    if result.state == "hash_mismatch":
        if not force:
            details = "\n".join(f"  {line}" for line in result.sites)
            raise PatchError(
                f"{p} does not match the known original SHA-256 for {target.build}:\n"
                f"  actual:   {result.sha256}\n"
                f"  expected: {target.original_sha256}\n"
                f"  {result.reason}\n{details}\n"
                "refusing to patch (use --force only if the edit sites are known-good)"
            )
        result = Inspection(p, result.sha256, "original", target)

    if result.state != "original":
        details = "\n".join(f"  {line}" for line in result.sites)
        raise PatchError(
            f"{p} is not a supported {target.build} binary in a recognized state "
            f"(sha256 {result.sha256}): {result.reason}\n{details}".rstrip()
        )

    if not force and sha256_file(p) != target.original_sha256:
        raise PatchError("SHA-256 changed unexpectedly while preparing to patch")
    _verify_original_sites(p, target)

    if backup.exists():
        backup_sha = sha256_file(backup)
        if backup_sha != target.original_sha256:
            raise PatchError(
                f"existing backup {backup} has SHA-256 {backup_sha}, expected original "
                f"{target.original_sha256}; refusing to overwrite it"
            )
    else:
        shutil.copyfile(p, backup)
        shutil.copymode(p, backup)

    with open(p, "r+b") as fh:
        for edit in target.edits:
            fh.seek(edit.file_offset)
            fh.write(edit.patched)
        fh.flush()
        os.fsync(fh.fileno())

    new_sha = sha256_file(p)
    if new_sha != target.patched_sha256:
        if not force:
            _restore_backup(p, backup)
            raise PatchError(
                f"patched SHA-256 mismatch: got {new_sha}, expected "
                f"{target.patched_sha256}; restored original from {backup}"
            )
    return Inspection(p, new_sha, "patched", target)


def revert_patch(path: str | os.PathLike[str]) -> str:
    """Restore *path* from ``<path>.orig`` and return the restored SHA-256."""
    p = Path(path)
    backup = p.with_name(p.name + BACKUP_SUFFIX)
    if not backup.exists():
        raise PatchError(f"backup not found: {backup}")
    shutil.copyfile(backup, p)
    shutil.copymode(backup, p)
    return sha256_file(p)


def edit_by_name(target: Target, name: str) -> Edit:
    for edit in target.edits:
        if edit.name == name:
            return edit
    raise KeyError(name)
