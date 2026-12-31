#!/usr/bin/env python3
"""Patch the CloakBrowser Linux x64 `chrome` binary to unlock the licensed runtime.

Known build:
  - 159.0.8154.58.4: hardened 3-edit patch
      1. LicenseRuntime::Start hook at file offset 0xEDC4E17 (virtual 0xEDC5E17)
      2. Code cave + embedded build key at file offset 0x3F8DBC0 (virtual 0x3F8EBC0)
      3. Vendor header predicate at file offset 0xA7557B0 (virtual 0xA7567B0)

The 159 patch:
  * hooks LicenseRuntime::Start after the prologue and jumps to a stub in alignment
    padding inside .text;
  * stores the 32-byte build-wide persona-table key into a std::vector at
    LicenseRuntime+0xb0 (forwarded by the browser to renderer processes), decrypts
    the fingerprint tables, marks licensed/started, resolves tables, and jumps to
    the original early-return cleanup path (proper scoped_refptr release);
  * disables the predicate that injects `Sec-CloakBrowser: 1` headers.

The embedded 32-byte build key is the build-wide persona-table key recovered from a
licensed launch of this exact 159 binary; it is not a license key. The stub bytes
are generated from cloakbrowser-open/cloakbrowser_open/data/stub159.s (linked at virtual 0x3f8ebc0 with
NEW=0xd6c5d78, DECRYPT=0xedc0dc0, RESOLVE=0xedc52d0, CLEANUP=0xedc5e24) and are
embedded below so patching needs only the Python standard library.

The superseded 21-byte 159 patch replaced the prologue of LicenseRuntime::Start
with `mov word ptr [rdi+0x121],0x0101; mov byte ptr [rdi+0xe0],1; ret`; it is
still detected and upgraded automatically from a verified `.orig` backup.

State detection / safety:
  * Full-file SHA-256 is checked against the known original before patching; a
    mismatch refuses unless --force is given.
  * A binary already carrying the current patch is reported as already patched.
  * An old 21-byte-patched 159 binary is upgraded in place: its verified `<bin>.orig`
    backup is restored and the hardened patch is applied.
  * Partial/unknown states are refused.

Usage:
    ./apply_license_patch.py [--revert] [--force] [path-to-chrome]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

BACKUP_SUFFIX = ".orig"
HASH_CHUNK = 1 << 20

# The superseded 21-byte 159 patch (kept only for detection/auto-upgrade).
OLD_159_PATCHED = bytes.fromhex(
    "66c787210100000101c687e000000001c390909090"
)

# 159 code cave: 144 bytes from cloakbrowser-open/cloakbrowser_open/data/stub159.s, including the 32-byte build key.
# Layout: 112 bytes of stub code (padded to 16) followed by 32 key bytes at +0x70.
CAVE_159_PATCHED = bytes.fromhex(
    "4989d44889fbbf30000000e8a8717309488d3559000000f30f6f06f30f6f4e10"
    "f30f7f00f30f7f4810488983b000000048c783b80000002000000048c783c00000"
    "00300000004889c7be20000000e8ad21e30a66c7832101000001014889dfe8ac66"
    "e30a4c89e2e9f871e30a0f1f4000"
    "b7aa459e2aeebbbc5577944c1b46fbb4"
    "f44966444d00cbbbfe744deda61443fd"
)

# Superseded 159 patch (21-byte skip) — used to detect and auto-upgrade old binaries.
OLD_159_PATCH_OFFSET = 0xEDC4E00
OLD_159_PATCHED_SHA256 = (
    "149a0028d86f0c2644c0436aecb410124f193bd2cc5e37bda6a42121e48ae339"
)


@dataclass(frozen=True)
class Edit:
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


@dataclass(frozen=True)
class Build:
    build: str
    original_sha256: str
    patched_sha256: str
    edits: tuple[Edit, ...]
    latest: bool = False
    notes: str = ""


BUILD_159 = Build(
    build="159.0.8154.58.4",
    original_sha256="c1fd17e239b88e6222c366157e415e669118d6a080b05dd79a792e95c8005be8",
    patched_sha256="7239c73772d108906887117aa814f04b1b22c456fae2184ad64a0040619c7c62",
    latest=True,
    notes=(
        "Hardened 3-edit patch: hooks LicenseRuntime::Start, decrypts persona tables "
        "with the embedded build-wide key (stored into LicenseRuntime+0xb0 for renderer "
        "forwarding), releases both scoped_refptr arguments via the original cleanup "
        "path at 0xedc5e24, and disables Sec-CloakBrowser header injection."
    ),
    edits=(
        Edit(
            name="license_start_hook",
            file_offset=0xEDC4E17,
            virtual_address=0xEDC5E17,
            original=bytes.fromhex("80bf22010000000f8480000000"),
            patched=bytes.fromhex("e9a48d1cf59090909090909090"),
            semantics=(
                "jmp 0x3f8ebc0 (LicenseRuntime::Start code cave)",
                "8x nop",
            ),
            notes=(
                "Replaces `cmp byte ptr [rdi+0x122], 0; je 0xedc5ea4` after the "
                "LicenseRuntime::Start prologue; jumps to the code cave stub."
            ),
        ),
        Edit(
            name="license_start_code_cave",
            file_offset=0x3F8DBC0,
            virtual_address=0x3F8EBC0,
            original=b"\xcc" * 144,
            patched=CAVE_159_PATCHED,
            semantics=(
                "mov r12, rdx; mov rbx, rdi (save scoped_refptr arg and `this`)",
                "mov edi, 0x30; call _Znwm (0xd6c5d78); copy 32-byte build key into allocation",
                "store std::vector {ptr, size=0x20, capacity=0x30} at [this+0xb0..0xc0] "
                "(forwarded to renderer processes so they decrypt persona tables)",
                "call 0xedc0dc0(key_ptr, 0x20) (DecryptAndLoadFingerprintTables)",
                "mov word ptr [this+0x121], 0x0101 (licensed=1, started=1)",
                "call 0xedc52d0(this) (resolve fingerprint tables, flush waiters)",
                "mov rdx, r12; jmp 0xedc5e24 (original early-return cleanup; releases both scoped_refptr args)",
                "padding (0f 1f 40 00) + embedded 32-byte build key at +0x70",
            ),
            notes=(
                "144 bytes of 0xCC alignment padding inside .text. Stub source: "
                "cloakbrowser-open/cloakbrowser_open/data/stub159.s (vaddr 0x3f8ebc0; NEW=0xd6c5d78, DECRYPT=0xedc0dc0, "
                "RESOLVE=0xedc52d0, CLEANUP=0xedc5e24). Embedded build-wide persona-table "
                "key (not a license key): "
                "b7aa459e2aeebbbc5577944c1b46fbb4f44966444d00cbbbfe744deda61443fd"
            ),
        ),
        Edit(
            name="vendor_header_predicate",
            file_offset=0xA7557B0,
            virtual_address=0xA7567B0,
            original=bytes.fromhex("554889"),
            patched=bytes.fromhex("31c0c3"),
            semantics=(
                "xor eax, eax",
                "ret",
            ),
            notes=(
                "Disables the function that returns true only for https://cloakbrowser.dev, "
                "so all `Sec-CloakBrowser: 1` header injections are skipped."
            ),
        ),
    ),
)

TARGETS = (BUILD_159,)
LATEST_TARGET = TARGETS[0]

# Exact full-file hash index for canonical original/patched binaries.
SHA_INDEX = {
    BUILD_159.original_sha256: (BUILD_159, "original"),
    BUILD_159.patched_sha256: (BUILD_159, "patched"),
    OLD_159_PATCHED_SHA256: (BUILD_159, "old_patched"),
}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(HASH_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def read_at(f, offset: int, size: int) -> bytes:
    f.seek(offset)
    data = f.read(size)
    if len(data) != size:
        raise ValueError(
            f"short read at {offset:#x} (wanted {size} bytes, got {len(data)})"
        )
    return data


def metadata_warning() -> str | None:
    """Warn if patch.json does not track the latest build/edits in this script."""
    meta_path = Path(__file__).with_name("patch.json")
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text())
    except Exception as exc:
        return f"warning: could not read {meta_path.name}: {exc}"

    target = LATEST_TARGET
    problems: list[str] = []

    if meta.get("build") != target.build:
        problems.append(f"build {meta.get('build')!r} != {target.build!r}")
    for key, expected in (
        ("original_sha256", target.original_sha256),
        ("patched_sha256", target.patched_sha256),
    ):
        got = str(meta.get(key, "")).lower()
        if got != expected:
            problems.append(f"{key} {got or '<missing>'} != {expected}")

    meta_edits = meta.get("edits")
    if not isinstance(meta_edits, list):
        problems.append("missing edits list (old single-edit schema?)")
    elif len(meta_edits) != len(target.edits):
        problems.append(f"edits count {len(meta_edits)} != {len(target.edits)}")
    else:
        for i, (me, edit) in enumerate(zip(meta_edits, target.edits)):
            label = f"edits[{i}] ({edit.name})"
            if not isinstance(me, dict):
                problems.append(f"{label}: not an object")
                continue
            if me.get("name") != edit.name:
                problems.append(f"{label}: name {me.get('name')!r} != {edit.name!r}")
            try:
                meta_offset = int(me["file_offset"], 16)
            except Exception:
                problems.append(
                    f"{label}: bad file_offset {me.get('file_offset')!r}"
                )
            else:
                if meta_offset != edit.file_offset:
                    problems.append(
                        f"{label}: file_offset {meta_offset:#x} != {edit.file_offset:#x}"
                    )
            if edit.virtual_address is not None:
                try:
                    meta_vaddr = int(me["virtual_address"], 16)
                except Exception:
                    problems.append(
                        f"{label}: bad virtual_address {me.get('virtual_address')!r}"
                    )
                else:
                    if meta_vaddr != edit.virtual_address:
                        problems.append(
                            f"{label}: virtual_address {meta_vaddr:#x} != "
                            f"{edit.virtual_address:#x}"
                        )
            if me.get("size") != edit.size:
                problems.append(f"{label}: size {me.get('size')!r} != {edit.size}")
            if str(me.get("original_bytes", "")).lower() != edit.original.hex():
                problems.append(f"{label}: original_bytes mismatch")
            if str(me.get("patched_bytes", "")).lower() != edit.patched.hex():
                problems.append(f"{label}: patched_bytes mismatch")

    if problems:
        return (
            f"warning: {meta_path.name} disagrees with this script's latest target "
            f"{target.build}: " + "; ".join(problems) + "; update patch.json"
        )
    return None


def site_state(site: bytes, edit: Edit) -> str:
    if site == edit.original:
        return "original"
    if site == edit.patched:
        return "patched"
    return f"unexpected({site.hex()})"


def inspect(path: Path) -> tuple[Build | None, str, str, dict]:
    """Return (build, sha256, state, detail).

    States: original, patched, old_patched, hash_mismatch, unknown.
    """
    sha = sha256_file(path)

    # Fast path: exact full-file hash match.
    if sha in SHA_INDEX:
        build, state = SHA_INDEX[sha]
        return build, sha, state, {"sha_matches_expected": True}

    with open(path, "rb") as f:
        try:
            sites_159 = [
                read_at(f, e.file_offset, e.size) for e in BUILD_159.edits
            ]
            old_159_site = read_at(f, OLD_159_PATCH_OFFSET, len(OLD_159_PATCHED))
        except ValueError as exc:
            return None, sha, "unknown", {"reason": str(exc)}

    all_159_patched = all(
        data == edit.patched for data, edit in zip(sites_159, BUILD_159.edits)
    )
    all_159_original = all(
        data == edit.original for data, edit in zip(sites_159, BUILD_159.edits)
    )
    has_old_159 = old_159_site == OLD_159_PATCHED

    if all_159_patched and not has_old_159:
        return BUILD_159, sha, "patched", {"sha_matches_expected": False}

    if has_old_159:
        if all_159_patched:
            return None, sha, "unknown", {
                "reason": "both superseded 21-byte patch bytes and new 159 edits present",
            }
        return BUILD_159, sha, "old_patched", {"sha_matches_expected": False}

    if all_159_original:
        return BUILD_159, sha, "hash_mismatch", {
            "reason": (
                f"159 edit sites are original but file SHA-256 is {sha}, "
                f"expected {BUILD_159.original_sha256}"
            ),
            "sites": [
                f"{edit.name}: {site_state(data, edit)}"
                for data, edit in zip(sites_159, BUILD_159.edits)
            ],
        }

    diagnostics = []
    for edit, data in zip(BUILD_159.edits, sites_159):
        diagnostics.append(
            f"159 {edit.name} @ {edit.file_offset:#x}: {site_state(data, edit)}"
        )
    diagnostics.append(
        f"159 old 21-byte site @ {OLD_159_PATCH_OFFSET:#x}: {old_159_site.hex()}"
    )
    return None, sha, "unknown", {
        "reason": "binary matches no known original/patched state",
        "sites": diagnostics,
    }


def print_unknown(path: Path, sha: str, detail: dict) -> None:
    print(
        f"error: {path} is not a supported CloakBrowser build in a recognized state "
        f"(sha256 {sha}).",
        file=sys.stderr,
    )
    if detail.get("reason"):
        print(f"  {detail['reason']}", file=sys.stderr)
    for line in detail.get("sites", []):
        print(f"  {line}", file=sys.stderr)
    print(
        "  supported: 159.0.8154.58.4 (original/new/old-21-byte patch)",
        file=sys.stderr,
    )


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument(
        "binary",
        nargs="?",
        default="chrome",
        help="path to the chrome binary (default: ./chrome)",
    )
    ap.add_argument(
        "--revert", action="store_true", help="restore the binary from <binary>.orig"
    )
    ap.add_argument(
        "--force",
        action="store_true",
        help=(
            "override full-file SHA-256 checks (edit sites must still contain original "
            "bytes); skips the expected patched-hash check"
        ),
    )
    args = ap.parse_args()

    warning = metadata_warning()
    if warning:
        print(warning, file=sys.stderr)

    path = Path(args.binary)
    backup = path.with_name(path.name + BACKUP_SUFFIX)

    if args.revert:
        if not backup.exists():
            print(f"error: backup not found: {backup}", file=sys.stderr)
            return 1
        shutil.copyfile(backup, path)
        shutil.copymode(backup, path)
        print(f"restored {path} from {backup} (sha256 {sha256_file(path)})")
        return 0

    if not path.is_file():
        print(f"error: not a file: {path}", file=sys.stderr)
        return 1

    build, sha, state, detail = inspect(path)

    if state == "patched":
        assert build is not None
        print(
            f"already patched ({build.build}, {len(build.edits)} edit(s)); nothing to do"
        )
        if not detail.get("sha_matches_expected", False):
            print(
                f"note: sha256 is {sha} (expected {build.patched_sha256})",
                file=sys.stderr,
            )
        return 0

    if state == "old_patched":
        build = BUILD_159
        if not backup.exists():
            print(
                f"error: detected the superseded 21-byte 159 patch in {path}, but backup "
                f"{backup} is missing; restore the original binary or run --revert with a "
                "valid backup first.",
                file=sys.stderr,
            )
            return 1
        backup_sha = sha256_file(backup)
        if backup_sha != build.original_sha256:
            print(
                f"error: detected the superseded 21-byte 159 patch in {path}, but backup "
                f"{backup} has sha256 {backup_sha} (expected original "
                f"{build.original_sha256}); run --revert with a verified original backup "
                "first.",
                file=sys.stderr,
            )
            return 1
        print(
            f"detected superseded 21-byte 159 patch; restoring verified original from "
            f"{backup} and applying hardened {len(build.edits)}-edit patch"
        )
        shutil.copyfile(backup, path)
        shutil.copymode(backup, path)
        sha = sha256_file(path)
        state = "original"

    if state == "hash_mismatch":
        assert build is not None
        if not args.force:
            print(
                f"error: {path} does not match the known original SHA-256 for "
                f"{build.build}:",
                file=sys.stderr,
            )
            print(f"  actual:   {sha}", file=sys.stderr)
            print(f"  expected: {build.original_sha256}", file=sys.stderr)
            if detail.get("reason"):
                print(f"  {detail['reason']}", file=sys.stderr)
            for line in detail.get("sites", []):
                print(f"  {line}", file=sys.stderr)
            print(
                "refusing to patch (use --force only if you know the edit sites are "
                "the expected original bytes)",
                file=sys.stderr,
            )
            return 1
        print(
            f"warning: --force overriding original SHA-256 mismatch for {path} "
            f"({sha})",
            file=sys.stderr,
        )
        state = "original"

    if state != "original" or build is None:
        print_unknown(path, sha, detail)
        return 1

    # Verify full original hash and every edit site's original bytes before writing.
    if not args.force:
        sha_now = sha256_file(path)
        if sha_now != build.original_sha256:
            print(
                f"error: SHA-256 changed unexpectedly before patching: {sha_now} "
                f"(expected {build.original_sha256}); refusing to patch",
                file=sys.stderr,
            )
            return 1

    with open(path, "rb") as f:
        for edit in build.edits:
            try:
                actual = read_at(f, edit.file_offset, edit.size)
            except ValueError as exc:
                print(f"error: {edit.name}: {exc}; refusing to patch", file=sys.stderr)
                return 1
            if actual != edit.original:
                print(
                    f"error: {build.build} edit {edit.name} @ {edit.file_offset:#x}: "
                    f"expected original {edit.original.hex()}, found {actual.hex()}; "
                    "refusing to patch",
                    file=sys.stderr,
                )
                return 1

    if backup.exists():
        backup_sha = sha256_file(backup)
        if backup_sha != build.original_sha256:
            print(
                f"error: existing backup {backup} has sha256 {backup_sha}, expected "
                f"original {build.original_sha256}; refusing to overwrite it",
                file=sys.stderr,
            )
            return 1
    else:
        shutil.copyfile(path, backup)
        shutil.copymode(path, backup)
        print(f"backup written: {backup}")

    with open(path, "r+b") as f:
        for edit in build.edits:
            f.seek(edit.file_offset)
            f.write(edit.patched)
        f.flush()
        os.fsync(f.fileno())

    new_sha = sha256_file(path)
    if new_sha != build.patched_sha256:
        if not args.force:
            shutil.copyfile(backup, path)
            shutil.copymode(backup, path)
            print(
                f"error: patched SHA-256 mismatch for {build.build}: got {new_sha}, "
                f"expected {build.patched_sha256}; restored original from {backup}",
                file=sys.stderr,
            )
            return 1
        print(
            f"warning: patched SHA-256 is {new_sha} (expected {build.patched_sha256}); "
            "mismatch ignored due to --force",
            file=sys.stderr,
        )

    edits_desc = ", ".join(
        f"{edit.name}@{edit.file_offset:#x} ({edit.size}B)" for edit in build.edits
    )
    print(f"patched {path} ({build.build}): {len(build.edits)} edit(s): {edits_desc}")
    print(f"sha256: {new_sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
