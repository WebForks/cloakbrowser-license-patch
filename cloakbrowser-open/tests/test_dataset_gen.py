import copy
import json
import tempfile
import unittest
from pathlib import Path

from cloakbrowser_open.dataset_gen import (
    DEFAULT_OUTPUT_PATH,
    REQUIRED_PLATFORMS,
    REQUIRED_TABLE_DOMAINS,
    dataset_digest,
    generate_open_dataset,
    validate_open_dataset,
    write_open_dataset,
)


class TestDatasetGen(unittest.TestCase):
    def test_deterministic_generation_and_validation(self):
        a = generate_open_dataset()
        b = generate_open_dataset()
        self.assertEqual(a, b)
        self.assertEqual(dataset_digest(a), dataset_digest(b))
        self.assertEqual(a["schema_version"], 2)
        self.assertEqual(validate_open_dataset(a), [])

    def test_bundled_open_personas_matches_generator(self):
        self.assertTrue(DEFAULT_OUTPUT_PATH.is_file())
        bundled = json.loads(DEFAULT_OUTPUT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(validate_open_dataset(bundled), [])
        generated = generate_open_dataset()
        self.assertEqual(dataset_digest(bundled), dataset_digest(generated))

    def test_all_11_table_domains_and_gpu_coverage(self):
        ds = generate_open_dataset()
        tables = ds["tables"]
        for domain in REQUIRED_TABLE_DOMAINS:
            self.assertIn(domain, tables)
            self.assertTrue(tables[domain], f"domain {domain} should not be empty")

        gpus = tables["gpus"]
        for vendor in ("intel", "nvidia", "amd", "apple"):
            self.assertIn(vendor, gpus)
            self.assertTrue(gpus[vendor])
        total_gpus = sum(len(v) for v in gpus.values())
        self.assertGreaterEqual(total_gpus, 45)
        for vendor, items in gpus.items():
            for item in items:
                self.assertEqual(item["webgpu"]["vendor"], vendor)
                self.assertGreaterEqual(item["webgpu"]["max_texture_2d"], 16384)
                if vendor != "apple":
                    self.assertTrue(item["device_id"].startswith("0x"))

        # Voices across all 3 platforms with catalog/locales/profiles
        for os_name in REQUIRED_PLATFORMS:
            vc = tables["voices"][os_name]
            self.assertGreaterEqual(len(vc["catalog"]), 10)
            self.assertTrue(vc["locales"])
            self.assertTrue(vc["profiles"])

        # Fonts structured groups across all 3 platforms
        self.assertTrue(tables["fonts"]["windows"]["base"])
        self.assertTrue(tables["fonts"]["windows"]["win11"])
        self.assertTrue(tables["fonts"]["windows"]["office_core"])
        self.assertTrue(tables["fonts"]["windows"]["locale_packs"])
        self.assertTrue(tables["fonts"]["macos"]["standard"])
        self.assertTrue(tables["fonts"]["macos"]["groups"]["cjk"])
        self.assertTrue(tables["fonts"]["macos"]["groups"]["regional"])
        self.assertTrue(tables["fonts"]["linux"]["standard"])

        # TextMetrics ratios & probes
        tm = tables["textmetrics"]
        self.assertGreaterEqual(len(tm["probe_strings"]), 3)
        for os_name in REQUIRED_PLATFORMS:
            self.assertGreaterEqual(len(tm[os_name]["fonts"]), 8)

        # Media devices including macOS air/pro groups
        for os_name in REQUIRED_PLATFORMS:
            for kind in ("audioinput", "audiooutput", "videoinput"):
                self.assertTrue(tables["media_devices"][os_name][kind])
        self.assertIn("air", tables["media_devices"]["macos"]["by_group"])
        self.assertIn("pro", tables["media_devices"]["macos"]["by_group"])

        # Canvas, audio, battery, network_quality, bluetooth, storage_quota, client_hints
        for os_name in REQUIRED_PLATFORMS:
            self.assertTrue(tables["canvas"][os_name]["profiles"])
            self.assertTrue(tables["audio"][os_name]["profiles"])
            self.assertTrue(tables["battery"][os_name])
            self.assertTrue(tables["bluetooth"][os_name]["adapters"])
            self.assertTrue(tables["storage_quota"][os_name])
            self.assertTrue(tables["client_hints"][os_name]["brands"])
        self.assertTrue(tables["network_quality"]["profiles"])

    def test_validate_catches_incoherent_data(self):
        base = generate_open_dataset()

        # 1. Bad GPU vendor <-> WebGPU arch mismatch
        bad_arch = copy.deepcopy(base)
        bad_arch["tables"]["gpus"]["intel"][0]["webgpu"]["architecture"] = "ampere"
        with self.assertRaises(ValueError):
            validate_open_dataset(bad_arch)

        # 2. Invalid hex PCI device_id
        bad_pci = copy.deepcopy(base)
        bad_pci["tables"]["gpus"]["nvidia"][0]["device_id"] = "NOT_HEX"
        with self.assertRaises(ValueError):
            validate_open_dataset(bad_pci)

        # 3. Incoherent locale <-> timezone
        bad_tz = copy.deepcopy(base)
        bad_tz["platforms"]["windows"]["locale_profiles"][0] = {
            "locale": "ja-JP",
            "languages": ["ja-JP", "ja", "en"],
            "timezone": "Europe/London",
        }
        with self.assertRaises(ValueError):
            validate_open_dataset(bad_tz)

        # 4. Incoherent locale <-> languages[0]
        bad_lang = copy.deepcopy(base)
        bad_lang["platforms"]["macos"]["locale_profiles"][0]["languages"] = ["fr-FR", "fr"]
        with self.assertRaises(ValueError):
            validate_open_dataset(bad_lang)

        # 5. Out-of-bounds voice index
        bad_voice = copy.deepcopy(base)
        bad_voice["tables"]["voices"]["windows"]["profiles"].append([9999])
        with self.assertRaises(ValueError):
            validate_open_dataset(bad_voice)

        # 6. Missing macOS air group
        bad_md = copy.deepcopy(base)
        del bad_md["tables"]["media_devices"]["macos"]["by_group"]["air"]
        errs = validate_open_dataset(bad_md, raise_on_error=False)
        self.assertTrue(any("air" in e for e in errs))

        # 7. Too few GPUs (< 45)
        few_gpus = copy.deepcopy(base)
        for v in ("intel", "nvidia", "amd", "apple"):
            few_gpus["tables"]["gpus"][v] = few_gpus["tables"]["gpus"][v][:2]
        with self.assertRaises(ValueError):
            validate_open_dataset(few_gpus)

    def test_write_open_dataset_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "personas.json"
            written = write_open_dataset(out)
            self.assertEqual(written, out)
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(validate_open_dataset(loaded), [])


if __name__ == "__main__":
    unittest.main()
