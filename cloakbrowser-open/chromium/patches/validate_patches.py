#!/usr/bin/env python3
"""Validate the clean-room Chromium patch series and C++ core for integrity.

Checks performed:
  1. `series` lists valid, ascending `NNNN-*.patch` files and matches every
     `*.patch` file on disk (no missing or orphaned patches).
  2. Every patch parses cleanly as a strict unified diff (`diff --git`,
     `--- a/...`, `+++ b/...`) and EVERY `@@ -a,b +c,d @@` hunk header matches
     the exact count of old (` ` + `-`) and new (` ` + `+`) lines.
  3. Zero forbidden proprietary/vendor strings appear in any patch file or in
     `chromium/src/components/cloakbrowser/`.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PATCHES_DIR = Path(__file__).resolve().parent
CHROMIUM_DIR = PATCHES_DIR.parent
CORE_DIR = CHROMIUM_DIR / "src" / "components" / "cloakbrowser"
SERIES_FILE = PATCHES_DIR / "series"

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
PATCH_NAME_RE = re.compile(r"^(\d{4})-[a-z0-9-]+\.patch$")

FORBIDDEN_TOKENS = (
    "cloakbrowser.dev",
    "license_runtime",
    "LicenseRuntime",
    "K_wrapped",
    "Sec-CloakBrowser",
    "--license-route",
    "--license-through-proxy",
)


def parse_series(path: Path) -> list[str]:
    if not path.is_file():
        raise RuntimeError(f"missing series file: {path}")
    entries: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        entries.append(line)
    return entries


def validate_unified_diff(patch_path: Path) -> list[str]:
    errors: list[str] = []
    lines = patch_path.read_text(encoding="utf-8").splitlines()
    i = 0
    file_diffs = 0
    total_hunks = 0

    while i < len(lines):
        line = lines[i]
        if not line.startswith("diff --git "):
            i += 1
            continue

        parts = line.split()
        if len(parts) != 4 or not parts[2].startswith("a/") or not parts[3].startswith("b/"):
            errors.append(f"{patch_path.name}:{i + 1}: malformed diff --git header: {line!r}")
            i += 1
            continue

        expected_a = parts[2]
        expected_b = parts[3]
        i += 1

        # Optional git metadata lines (index, mode, etc.)
        while i < len(lines) and not lines[i].startswith("--- "):
            if lines[i].startswith("diff --git ") or lines[i].startswith("@@ "):
                break
            i += 1

        if i + 1 >= len(lines) or not lines[i].startswith("--- ") or not lines[i + 1].startswith("+++ "):
            errors.append(f"{patch_path.name}:{i + 1}: missing --- / +++ headers after diff --git {expected_a}")
            continue

        old_hdr = lines[i][4:].strip()
        new_hdr = lines[i + 1][4:].strip()
        if old_hdr != expected_a and old_hdr != "/dev/null":
            errors.append(f"{patch_path.name}:{i + 1}: --- header {old_hdr!r} != {expected_a!r}")
        if new_hdr != expected_b and new_hdr != "/dev/null":
            errors.append(f"{patch_path.name}:{i + 2}: +++ header {new_hdr!r} != {expected_b!r}")
        i += 2
        file_diffs += 1

        file_hunks = 0
        while i < len(lines) and not lines[i].startswith("diff --git "):
            m = HUNK_RE.match(lines[i])
            if not m:
                errors.append(f"{patch_path.name}:{i + 1}: expected @@ hunk header, got {lines[i]!r}")
                i += 1
                continue
            hunk_line_no = i + 1
            expected_old = int(m.group(2)) if m.group(2) is not None else 1
            expected_new = int(m.group(4)) if m.group(4) is not None else 1
            i += 1
            file_hunks += 1
            total_hunks += 1

            actual_old = 0
            actual_new = 0
            while i < len(lines):
                hl = lines[i]
                if hl.startswith("diff --git ") or hl.startswith("@@ "):
                    break
                if hl.startswith("\\ No newline at end of file"):
                    i += 1
                    continue
                if hl.startswith(" "):
                    actual_old += 1
                    actual_new += 1
                elif hl.startswith("-"):
                    actual_old += 1
                elif hl.startswith("+"):
                    actual_new += 1
                else:
                    errors.append(
                        f"{patch_path.name}:{i + 1}: invalid hunk line prefix (expected ' ', '+', or '-'): {hl!r}"
                    )
                    break
                i += 1

            if actual_old != expected_old or actual_new != expected_new:
                errors.append(
                    f"{patch_path.name}:{hunk_line_no}: hunk count mismatch "
                    f"(header -{expected_old},+{expected_new} vs actual -{actual_old},+{actual_new})"
                )

        if file_hunks == 0:
            errors.append(f"{patch_path.name}: file diff {expected_a} contains zero hunks")

    if file_diffs == 0:
        errors.append(f"{patch_path.name}: contains no diff --git sections")
    if total_hunks == 0:
        errors.append(f"{patch_path.name}: contains no @@ hunks")
    return errors


def check_forbidden_tokens(path: Path) -> list[str]:
    errors: list[str] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    lower_text = text.lower()
    for token in FORBIDDEN_TOKENS:
        if token.lower() in lower_text:
            errors.append(f"{path}: contains forbidden vendor token {token!r}")
    return errors


def main() -> int:
    errors: list[str] = []
    series = parse_series(SERIES_FILE)
    if not series:
        print("[FAIL] series file is empty", file=sys.stderr)
        return 1

    # Check series ordering & existence.
    seen: set[str] = set()
    prev_num = 0
    for name in series:
        if name in seen:
            errors.append(f"series: duplicate entry {name!r}")
        seen.add(name)
        m = PATCH_NAME_RE.match(name)
        if not m:
            errors.append(f"series: patch name {name!r} does not match NNNN-short-name.patch")
        else:
            num = int(m.group(1))
            if num <= prev_num:
                errors.append(f"series: non-ascending patch number in {name!r} (prev {prev_num:04d})")
            prev_num = num
        patch_path = PATCHES_DIR / name
        if not patch_path.is_file():
            errors.append(f"series: missing patch file {name!r}")
            continue
        errors.extend(validate_unified_diff(patch_path))
        errors.extend(check_forbidden_tokens(patch_path))

    # Check for orphaned *.patch files not listed in series.
    disk_patches = sorted(p.name for p in PATCHES_DIR.glob("*.patch"))
    for name in disk_patches:
        if name not in seen:
            errors.append(f"orphaned patch file not listed in series: {name!r}")

    # Scan clean-room C++ core for forbidden vendor tokens as well.
    if not CORE_DIR.is_dir():
        errors.append(f"missing C++ core component directory: {CORE_DIR}")
    else:
        for src in sorted(CORE_DIR.rglob("*")):
            if src.is_file() and src.suffix in (".h", ".cc", ".gn", ""):
                if src.name == "cloakbrowser_core_test":
                    continue
                errors.extend(check_forbidden_tokens(src))

    if errors:
        print(f"[FAIL] Patch validation failed with {len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"[PASS] Validated {len(series)} ordered patches in {SERIES_FILE.name} "
        f"and scanned {CORE_DIR.relative_to(CHROMIUM_DIR)} (0 errors, 0 forbidden tokens)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
