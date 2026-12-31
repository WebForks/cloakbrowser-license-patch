import tempfile
import unittest
from xml.dom import minidom
from pathlib import Path
from unittest.mock import patch

from cloakbrowser_open.fonts import (
    has_windows_font_files,
    render_macos_fontconfig,
    render_windows_fontconfig,
    setup_fontconfig_env,
)
from cloakbrowser_open.launcher import LaunchConfig, prepare_launch
from cloakbrowser_open.profiles import (
    DEFAULT_BLINK_SETTINGS,
    VALID_GPU_BACKENDS,
    build_chrome_args,
    detect_hardware_gpu,
    read_seed,
    resolve_seed,
    write_seed,
)


class TestProfiles(unittest.TestCase):
    def test_seed_persistence_and_override(self):
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            self.assertIsNone(read_seed(profile))
            seed1 = resolve_seed(profile)
            self.assertTrue(seed1.isdigit() and len(seed1) == 5)
            self.assertEqual(read_seed(profile), int(seed1))
            self.assertEqual(resolve_seed(profile), seed1)
            # Explicit seed does not touch file
            before = (profile / ".cloakbrowser-seed").read_text()
            self.assertEqual(resolve_seed(profile, explicit="42424"), "42424")
            self.assertEqual((profile / ".cloakbrowser-seed").read_text(), before)

    def test_write_seed_validation(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                write_seed(td, 9999)
            path = write_seed(td, 12345)
            self.assertEqual(path.read_text(), "12345\n")

    def test_chrome_args(self):
        args = build_chrome_args("/bin/chrome", "/tmp/p", "42424", "macos", headless=False, screen_width=1920, screen_height=1080)
        self.assertIn("--fingerprint=42424", args)
        self.assertIn("--fingerprint-platform=macos", args)
        self.assertIn("--use-fake-device-for-media-stream", args)
        self.assertIn(f"--blink-settings={DEFAULT_BLINK_SETTINGS}", args)
        self.assertIn("--ignore-gpu-blocklist", args)
        self.assertIn("--fingerprint-screen-width=1920", args)
        self.assertIn("--fingerprint-screen-height=1080", args)
        self.assertIn("--start-maximized", args)
        self.assertNotIn("--headless=new", args)
        self.assertEqual(args[-1], "about:blank")

    def test_prepare_launch_dry_run(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            binary = tmp / "chrome"
            binary.write_bytes(b"")
            cfg = LaunchConfig(binary=binary, profile_dir=tmp / "profile", platform="windows", seed="42424", headless=True, remote_debugging_port=9222)
            args, env, seed = prepare_launch(cfg)
            self.assertEqual(seed, "42424")
            self.assertIn("--headless=new", args)
            self.assertIn("--remote-debugging-port=9222", args)
            self.assertEqual(args[-1], "about:blank")
            self.assertNotIn("CLOAKBROWSER_LICENSE_KEY", env)

    def test_detect_hardware_gpu(self):
        self.assertEqual(VALID_GPU_BACKENDS, ("gl", "vulkan"))
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            self.assertFalse(detect_hardware_gpu(tmp / "missing"))
            empty = tmp / "empty"
            empty.mkdir()
            self.assertFalse(detect_hardware_gpu(empty))
            card_only = tmp / "cardonly"
            card_only.mkdir()
            (card_only / "card0").write_bytes(b"")
            self.assertFalse(detect_hardware_gpu(card_only))
            render = tmp / "render"
            render.mkdir()
            (render / "renderD128").write_bytes(b"")
            self.assertTrue(detect_hardware_gpu(render))
            self.assertTrue(detect_hardware_gpu(str(render)))

    def test_chrome_args_hardware_gpu(self):
        base = build_chrome_args("/bin/chrome", "/tmp/p", "42424", "linux")
        self.assertIn("--ignore-gpu-blocklist", base)
        self.assertNotIn("--use-gl=angle", base)
        self.assertFalse(any(a.startswith("--use-angle=") for a in base))

        gl = build_chrome_args(
            "/bin/chrome", "/tmp/p", "42424", "linux", hardware_gpu=True
        )
        self.assertIn("--ignore-gpu-blocklist", gl)
        self.assertIn("--use-gl=angle", gl)
        self.assertIn("--use-angle=gl", gl)

        vulkan = build_chrome_args(
            "/bin/chrome", "/tmp/p", "42424", "linux",
            hardware_gpu=True, gpu_backend="vulkan",
        )
        self.assertIn("--use-gl=angle", vulkan)
        self.assertIn("--use-angle=vulkan", vulkan)
        self.assertNotIn("--use-angle=gl", vulkan)

        for bad in ("metal", "", "GL", "vulkan "):
            with self.assertRaises(ValueError):
                build_chrome_args(
                    "/bin/chrome", "/tmp/p", "42424", "linux",
                    hardware_gpu=True, gpu_backend=bad,
                )
        with self.assertRaises(ValueError):
            build_chrome_args(
                "/bin/chrome", "/tmp/p", "42424", "linux", gpu_backend="invalid"
            )

    def test_prepare_launch_hardware_gpu(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            binary = tmp / "chrome"
            binary.write_bytes(b"")

            def run(**kwargs):
                cfg = LaunchConfig(
                    binary=binary,
                    profile_dir=tmp / "profile",
                    platform="linux",
                    seed="42424",
                    **kwargs,
                )
                return prepare_launch(cfg)

            args, _, _ = run(hardware_gpu=False)
            self.assertNotIn("--use-gl=angle", args)
            self.assertFalse(any(a.startswith("--use-angle=") for a in args))

            args, _, _ = run(hardware_gpu=True)
            self.assertIn("--use-gl=angle", args)
            self.assertIn("--use-angle=gl", args)

            args, _, _ = run(hardware_gpu=True, gpu_backend="vulkan")
            self.assertIn("--use-gl=angle", args)
            self.assertIn("--use-angle=vulkan", args)

            with patch(
                "cloakbrowser_open.launcher.detect_hardware_gpu", return_value=True
            ) as probe:
                args, _, _ = run(hardware_gpu="auto")
                probe.assert_called_once_with()
                self.assertIn("--use-gl=angle", args)
                self.assertIn("--use-angle=gl", args)

            with patch(
                "cloakbrowser_open.launcher.detect_hardware_gpu", return_value=False
            ):
                args, _, _ = run(hardware_gpu="auto")
                self.assertNotIn("--use-gl=angle", args)
                self.assertFalse(any(a.startswith("--use-angle=") for a in args))

    def test_prepare_launch_timezone_env(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            binary = tmp / "chrome"
            binary.write_bytes(b"")

            def run(**kwargs):
                cfg = LaunchConfig(
                    binary=binary,
                    profile_dir=tmp / "profile",
                    platform="linux",
                    seed="42424",
                    timezone="America/Los_Angeles",
                    **kwargs,
                )
                return prepare_launch(cfg)

            args, env, _ = run()
            self.assertIn("--fingerprint-timezone=America/Los_Angeles", args)
            self.assertEqual(env["TZ"], "America/Los_Angeles")

            _, env, _ = run(extra_env={"TZ": "UTC"})
            self.assertEqual(env["TZ"], "UTC")

            _, env, _ = run(env={"TZ": "Europe/Berlin"})
            self.assertEqual(env["TZ"], "Europe/Berlin")

            _, env, _ = run(env={"TZ": "Europe/Berlin"}, extra_env={"TZ": "UTC"})
            self.assertEqual(env["TZ"], "UTC")


class TestFonts(unittest.TestCase):
    def test_windows_fontconfig_xml_and_aliases(self):
        xml_text = render_windows_fontconfig("/usr/share/fonts/windows", "/tmp/cache")
        dom = minidom.parseString(xml_text)
        self.assertEqual(dom.documentElement.tagName, "fontconfig")
        for generic in ("sans", "sans-serif", "serif", "mono", "monospace", "system-ui", "ui-sans-serif", "emoji"):
            self.assertIn(f"<family>{generic}</family>", xml_text)
        self.assertIn('binding="strong"', xml_text)
        self.assertIn("<dir>/usr/share/fonts/windows</dir>", xml_text)

    def test_macos_fontconfig_rejects_crosextra(self):
        xml_text = render_macos_fontconfig("/tmp/cache")
        minidom.parseString(xml_text)
        self.assertIn("/usr/share/fonts/truetype/crosextra/*", xml_text)

    def test_font_detection(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            self.assertFalse(has_windows_font_files(tmp))
            (tmp / "readme.txt").write_text("x")
            self.assertFalse(has_windows_font_files(tmp))
            (tmp / "sub").mkdir()
            (tmp / "sub" / "segoeui.ttf").write_bytes(b"x")
            self.assertTrue(has_windows_font_files(tmp))

    def test_setup_fontconfig_windows(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fonts = tmp / "fonts"
            fonts.mkdir()
            (fonts / "arial.ttf").write_bytes(b"x")
            env = setup_fontconfig_env(
                platform="windows",
                windows_fonts_dir=fonts,
                config_path=tmp / "fonts.conf",
                cache_dir=tmp / "cache",
            )
            self.assertIn("FONTCONFIG_FILE", env)
            self.assertIn("<alias binding=\"strong\">", Path(env["FONTCONFIG_FILE"]).read_text())
            empty_env = setup_fontconfig_env(
                platform="windows",
                windows_fonts_dir=tmp / "missing",
                config_path=tmp / "fonts2.conf",
                cache_dir=tmp / "cache",
            )
            self.assertEqual(empty_env, {})


if __name__ == "__main__":
    unittest.main()
