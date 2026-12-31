import json
import tempfile
import unittest
from pathlib import Path

from cloakbrowser_open.persona import generate_persona, persona_summary


class TestPersona(unittest.TestCase):
    def test_deterministic(self):
        a = generate_persona("42424", "windows")
        b = generate_persona("42424", "windows")
        self.assertEqual(a, b)

    def test_coherence_windows(self):
        p = generate_persona("42424", "windows")
        self.assertEqual(p["platform"], "windows")
        self.assertIn("Windows NT 10.0", p["user_agent"])
        self.assertEqual(p["navigator_platform"], "Win32")
        scr = p["screen"]
        self.assertEqual(scr["avail_height"], scr["height"] - scr["taskbar_height"])
        self.assertEqual(p["window"]["outer_height"], scr["avail_height"])
        self.assertLessEqual(p["window"]["inner_height"], p["window"]["outer_height"])
        self.assertTrue(p["fonts"])
        self.assertTrue(p["voices"])
        self.assertTrue(p["gpu"]["webgl_renderer"].startswith("ANGLE ("))
        self.assertNotIn("SwiftShader", p["gpu"]["webgl_renderer"])

    def test_macos_and_linux(self):
        mac = generate_persona("42424", "macos")
        self.assertEqual(mac["navigator_platform"], "MacIntel")
        self.assertIn("ANGLE Metal Renderer", mac["gpu"]["webgl_renderer"])
        self.assertGreater(mac["screen"]["dpr"], 1)
        linux = generate_persona("42424", "linux")
        self.assertEqual(linux["navigator_platform"], "Linux x86_64")
        self.assertIn("ANGLE (", linux["gpu"]["webgl_renderer"])

    def test_seed_variation(self):
        personas = {persona_summary(generate_persona(str(s), "windows")) for s in range(10050, 10100)}
        self.assertGreater(len(personas), 5)

    def test_v2_fields_and_cross_domain_coherence(self):
        expected_new = (
            "webgpu",
            "media_devices",
            "battery",
            "network",
            "bluetooth",
            "storage_quota",
            "client_hints",
            "audio_profile",
            "canvas_profile",
        )
        for plat, ch_plat, arch in (
            ("windows", "Windows", "x86"),
            ("macos", "macOS", "arm"),
            ("linux", "Linux", "x86"),
        ):
            p = generate_persona("55555", plat)
            for key in expected_new:
                self.assertIn(key, p)
            self.assertEqual(p["webgpu"]["vendor"], p["gpu"]["vendor_key"])
            self.assertEqual(p["webgpu"]["device"], p["gpu"]["model"])
            self.assertGreaterEqual(p["webgpu"]["max_texture_2d"], 16384)
            self.assertEqual(p["client_hints"]["platform"], ch_plat)
            self.assertEqual(p["client_hints"]["architecture"], arch)
            kinds = {d["kind"] for d in p["media_devices"]}
            self.assertEqual(kinds, {"audioinput", "audiooutput", "videoinput"})
            self.assertTrue(0.0 <= p["battery"]["level"] <= 1.0)
            self.assertGreater(p["network"]["downlink"], 0)
            self.assertIn("available", p["bluetooth"])
            self.assertGreater(p["storage_quota"]["quota_bytes"], p["storage_quota"]["usage_bytes"])
            self.assertIn(p["audio_profile"]["sample_rate"], (44100, 48000))
            self.assertTrue(p["canvas_profile"]["seed_hash"])

        # Verify AMD GPUs are reachable across seeds on Windows and Linux
        win_vendors = {generate_persona(str(s), "windows")["gpu"]["vendor_key"] for s in range(20000, 20060)}
        self.assertTrue({"intel", "nvidia", "amd"}.issubset(win_vendors))

    def test_v1_schema_backwards_compatibility(self):
        v1_data = {
            "schema_version": 1,
            "platforms": {
                "windows": {
                    "major_version": 159,
                    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/159.0.0.0",
                    "navigator_platform": "Win32",
                    "screens": [[1920, 1080]],
                    "taskbar_heights": [48],
                    "dprs": [1],
                    "hardware_concurrency": [8],
                    "device_memory": [16],
                    "gpus": {"intel": [["Intel(R) UHD Graphics 630", "0x00003E9B"]]},
                    "gpu_vendor_weights": {"intel": 1.0},
                    "fonts": ["Arial", "Segoe UI", "Calibri", "Tahoma", "Verdana", "Consolas"],
                    "voices": [{"name": "Microsoft David", "lang": "en-US", "local": True}],
                    "locale_profiles": [{"locale": "en-US", "languages": ["en-US", "en"], "timezone": "America/New_York"}],
                }
            },
        }
        with tempfile.TemporaryDirectory() as td:
            p_path = Path(td) / "v1.json"
            p_path.write_text(json.dumps(v1_data), encoding="utf-8")
            persona = generate_persona("12345", "windows", dataset_path=p_path)
            self.assertEqual(persona["gpu"]["model"], "Intel(R) UHD Graphics 630")
            self.assertEqual(persona["webgpu"]["vendor"], "intel")
            self.assertEqual(persona["client_hints"]["platform"], "Windows")
            self.assertIn("media_devices", persona)


if __name__ == "__main__":
    unittest.main()
