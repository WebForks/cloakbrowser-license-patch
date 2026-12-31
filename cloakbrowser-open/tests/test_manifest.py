import json
import unittest
from pathlib import Path

from cloakbrowser_open.target import DATA_DIR, DEFAULT_TARGET, load_target


class TestManifest(unittest.TestCase):
    def setUp(self):
        self.target = load_target()

    def test_hashes_and_sizes(self):
        self.assertEqual(self.target.build, "159.0.8154.58.4")
        self.assertEqual(
            self.target.original_sha256,
            "c1fd17e239b88e6222c366157e415e669118d6a080b05dd79a792e95c8005be8",
        )
        self.assertEqual(
            self.target.patched_sha256,
            "7239c73772d108906887117aa814f04b1b22c456fae2184ad64a0040619c7c62",
        )
        self.assertEqual(len(self.target.edits), 3)
        self.assertEqual(self.target.size, 160)

    def test_edit_layout(self):
        edits = {e.name: e for e in self.target.edits}
        self.assertEqual(edits["license_start_hook"].file_offset, 0xEDC4E17)
        self.assertEqual(edits["license_start_hook"].size, 13)
        cave = edits["license_start_code_cave"]
        self.assertEqual(cave.file_offset, 0x3F8DBC0)
        self.assertEqual(cave.size, 144)
        self.assertEqual(cave.original, b"\xcc" * 144)
        self.assertEqual(cave.patched[-32:].hex(), self.target.persona_table.build_key_hex)
        self.assertEqual(edits["vendor_header_predicate"].patched, b"\x31\xc0\xc3")

    def test_persona_blob_spec(self):
        spec = self.target.persona_table
        self.assertEqual(spec.aead, "AES-256-GCM")
        self.assertEqual(spec.nonce_offset, 0x2D66860)
        self.assertEqual(spec.nonce_size, 12)
        self.assertEqual(spec.data_offset, 0x2D6686C)
        self.assertEqual(spec.data_size, 3716045)
        self.assertEqual(len(spec.build_key), 32)

    def test_data_files_exist(self):
        self.assertTrue(DEFAULT_TARGET.is_file())
        self.assertTrue((DATA_DIR / "stub159.s").is_file())
        raw = json.loads(DEFAULT_TARGET.read_text())
        self.assertEqual(raw["schema_version"], 1)


if __name__ == "__main__":
    unittest.main()
