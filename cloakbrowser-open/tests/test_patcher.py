import hashlib
import tempfile
import unittest
from pathlib import Path

from cloakbrowser_open.patcher import (
    PatchError,
    apply_patch,
    inspect,
    revert_patch,
    sha256_file,
)
from cloakbrowser_open.target import (
    Edit,
    PersonaTableSpec,
    SupersededPatch,
    Target,
    load_target,
)


def make_synthetic_target(
    original_file: bytes,
    edit_patched: bytes,
    superseded: bytes | None = None,
):
    edit_original = original_file[8:16]
    edit = Edit(
        name="synthetic",
        file_offset=8,
        virtual_address=None,
        original=edit_original,
        patched=edit_patched,
    )
    patched_file = (
        original_file[:8] + edit_patched + original_file[8 + len(edit_original):]
    )
    sup = ()
    if superseded is not None:
        sup = (
            SupersededPatch(
                file_offset=40,
                patched=superseded,
                patched_sha256="",
                description="old",
            ),
        )
    spec = PersonaTableSpec(
        aead="AES-256-GCM",
        nonce_offset=0,
        nonce_size=12,
        data_offset=12,
        data_size=16,
        build_key_hex="00" * 32,
    )
    return Target(
        build="synthetic",
        platform="linux-x64",
        binary="chrome",
        original_sha256=hashlib.sha256(original_file).hexdigest(),
        patched_sha256=hashlib.sha256(patched_file).hexdigest(),
        edits=(edit,),
        persona_table=spec,
        superseded=sup,
    )


class TestPatcher(unittest.TestCase):
    def test_apply_revert_cycle(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            original = b"\x00" * 64
            target = make_synthetic_target(original, b"B" * 8)
            bin_path = tmp / "chrome"
            bin_path.write_bytes(original)

            self.assertEqual(inspect(bin_path, target).state, "original")
            result = apply_patch(bin_path, target=target)
            self.assertEqual(result.state, "patched")
            self.assertEqual(sha256_file(bin_path), target.patched_sha256)
            self.assertTrue((tmp / "chrome.orig").exists())
            self.assertEqual(apply_patch(bin_path, target=target).state, "patched")
            self.assertEqual(revert_patch(bin_path), target.original_sha256)
            self.assertEqual(bin_path.read_bytes(), original)

    def test_hash_mismatch_refused_and_force_allowed(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            original = bytearray(b"\x00" * 64)
            target = make_synthetic_target(bytes(original), b"Y" * 8)
            original[-1] ^= 0x7F  # change outside edit site
            bin_path = tmp / "chrome"
            bin_path.write_bytes(original)
            self.assertEqual(inspect(bin_path, target).state, "hash_mismatch")
            with self.assertRaises(PatchError):
                apply_patch(bin_path, target=target)
            self.assertEqual(sha256_file(bin_path), hashlib.sha256(original).hexdigest())
            result = apply_patch(bin_path, target=target, force=True)
            self.assertEqual(result.state, "patched")
            self.assertEqual(bin_path.read_bytes()[8:16], b"Y" * 8)

    def test_unknown_site_refused(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            target = make_synthetic_target(b"\x00" * 64, b"Z" * 8)
            data = bytearray(b"\x00" * 64)
            data[8] = 1
            bin_path = tmp / "chrome"
            bin_path.write_bytes(data)
            self.assertEqual(inspect(bin_path, target).state, "unknown")
            with self.assertRaises(PatchError):
                apply_patch(bin_path, target=target)

    def test_superseded_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            original = b"\x00" * 64
            sup_bytes = b"Q" * 8
            target = make_synthetic_target(original, b"B" * 8, superseded=sup_bytes)
            sup_file = bytearray(original)
            sup_file[40:48] = sup_bytes
            bin_path = tmp / "chrome"
            bin_path.write_bytes(sup_file)
            (tmp / "chrome.orig").write_bytes(original)
            self.assertEqual(inspect(bin_path, target).state, "superseded")
            result = apply_patch(bin_path, target=target)
            self.assertEqual(result.state, "patched")
            self.assertEqual(sha256_file(bin_path), target.patched_sha256)

    def test_real_target_is_patched_on_workspace_binary_if_present(self):
        roots = list(Path(__file__).resolve().parents)[1:]
        candidate_names = (
            "cloakbrowser-159-linux-x64",
            "cloakbrowser-linux-x64",
            "NEW-cloakbrowser-linux-x64",
        )
        candidate = next(
            (r / name / "chrome" for r in roots for name in candidate_names
             if (r / name / "chrome").is_file()),
            None,
        )
        if candidate is None:
            self.skipTest("workspace patched binary not present")
        result = inspect(candidate, load_target())
        self.assertIn(result.state, ("patched", "original"))


if __name__ == "__main__":
    unittest.main()
