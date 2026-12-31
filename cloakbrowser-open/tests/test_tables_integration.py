"""Optional integration tests against a local 159 binary.

Set ``CLOAKBROWSER_ORIG=/path/to/chrome.orig`` to enable. Without a vendor
binary these tests skip, keeping the open-source test suite self-contained.
"""

import os
import unittest
from pathlib import Path

from cloakbrowser_open.tables import PERSONA_KEYS, decrypt_tables, summarize_tables


@unittest.skipUnless(os.environ.get("CLOAKBROWSER_ORIG"), "CLOAKBROWSER_ORIG not set")
class TestTablesIntegration(unittest.TestCase):
    def test_decrypt_159_tables(self):
        path = Path(os.environ["CLOAKBROWSER_ORIG"])
        if not path.is_file():
            self.skipTest(f"binary not found: {path}")
        tables = decrypt_tables(path, backend="python")
        self.assertEqual(set(PERSONA_KEYS).issubset(tables), True)
        summary = summarize_tables(tables)
        self.assertGreater(summary.counts["nvidia"], 10)
        self.assertGreater(summary.counts["intel"], 5)
        self.assertGreater(summary.counts["fonts"], 0)


if __name__ == "__main__":
    unittest.main()
