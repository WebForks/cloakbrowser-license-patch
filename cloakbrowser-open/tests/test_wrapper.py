import json
import platform
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cloakbrowser_open.widevine import HINT_FILENAME, resolve_cdm_dir, seed_widevine_hint
from cloakbrowser_open.wrapper import (
    IGNORE_DEFAULT_ARGS,
    build_launch_options,
    humanize_browser,
    humanize_browser_async,
    launch,
    launch_async,
    launch_context,
    launch_context_async,
    launch_persistent_context,
    launch_persistent_context_async,
)


class _StubPage:
    def __init__(self, ctx):
        self.context = ctx
        self.viewport_size = {"width": 1280, "height": 720}
    def click(self, *a, **k): ...
    def goto(self, *a, **k): ...
    def locator(self, *a, **k): ...


class _StubContext:
    def __init__(self, is_async: bool = False):
        self.is_async = is_async
        self.pages = []
        self.closed = False
        self.ctx_kwargs: dict | None = None

    def new_page(self):
        p = _StubPage(self)
        self.pages.append(p)
        if self.is_async:
            async def _c():
                return p
            return _c()
        return p

    def close(self):
        self.closed = True
        if self.is_async:
            async def _c():
                return None
            return _c()
        return None


class _StubBrowser:
    def __init__(self, is_async: bool = False):
        self.is_async = is_async
        self.contexts = []
        self.ctx_kwargs = []
        self.closed = False

    def new_context(self, **kwargs):
        self.ctx_kwargs.append(dict(kwargs))
        c = _StubContext(is_async=self.is_async)
        c.ctx_kwargs = dict(kwargs)
        self.contexts.append(c)
        if self.is_async:
            async def _c():
                return c
            return _c()
        return c

    def new_page(self, **kwargs):
        c = _StubContext(is_async=self.is_async)
        p = _StubPage(c)
        if self.is_async:
            async def _c():
                return p
            return _c()
        return p

    def close(self):
        self.closed = True
        if self.is_async:
            async def _c():
                return None
            return _c()
        return None


class _StubChromium:
    def __init__(self, is_async: bool = False):
        self.is_async = is_async
        self.launch_calls = []
        self.persistent_calls = []

    def launch(self, **kwargs):
        self.launch_calls.append(dict(kwargs))
        b = _StubBrowser(is_async=self.is_async)
        if self.is_async:
            async def _c():
                return b
            return _c()
        return b

    def launch_persistent_context(self, user_data_dir, **kwargs):
        self.persistent_calls.append((user_data_dir, dict(kwargs)))
        c = _StubContext(is_async=self.is_async)
        if self.is_async:
            async def _c():
                return c
            return _c()
        return c


class _StubPlaywright:
    def __init__(self, is_async: bool = False):
        self.chromium = _StubChromium(is_async=is_async)


class TestWrapper(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.tmp = Path(self.td.name)
        self.binary = self.tmp / "chrome"
        self.binary.write_bytes(b"")

    def tearDown(self):
        self.td.cleanup()

    def test_basic_options(self):
        opts = build_launch_options(
            self.binary,
            headless=True,
            timezone="Europe/Berlin",
            locale="de-DE",
            extension_paths=[self.tmp / "ext"],
            webrtc_ip="203.0.113.5",
            search_engine="DuckDuckGo",
            allow_3p_cookies=True,
            portable_cookies=True,
        )
        self.assertEqual(opts["executable_path"], str(self.binary))
        self.assertTrue(opts["headless"])
        self.assertEqual(opts["ignore_default_args"], IGNORE_DEFAULT_ARGS)
        args = opts["args"]
        for flag in (
            "--headless=new",
            "--fingerprint-timezone=Europe/Berlin",
            "--lang=de-DE",
            "--fingerprint-locale=de-DE",
            "--fingerprint-webrtc-ip=203.0.113.5",
            "--fingerprint-search-engine=DuckDuckGo",
            "--fingerprint-allow-3p-cookies",
            "--fingerprint-portable-cookies",
        ):
            self.assertIn(flag, args)
        self.assertTrue(any(a.startswith("--load-extension=") for a in args))
        self.assertNotIn("about:blank", args)

    def test_persistent_profile_seed_and_widevine(self):
        profile = self.tmp / "profile"
        profile.mkdir()
        cdm = self.binary.parent / "WidevineCdm"
        cdm.mkdir()
        (cdm / "manifest.json").write_text(json.dumps({"version": "1.0"}))
        opts = build_launch_options(self.binary, user_data_dir=profile, persistent=True)
        seed_text = (profile / ".cloakbrowser-seed").read_text().strip()
        self.assertTrue(seed_text.isdigit() and len(seed_text) == 5)
        self.assertIn(f"--fingerprint={seed_text}", opts["args"])
        self.assertFalse(any(a.startswith("--user-data-dir=") for a in opts["args"]))
        # Explicit seed overrides without rewriting the persisted file
        before = (profile / ".cloakbrowser-seed").read_text()
        opts2 = build_launch_options(self.binary, user_data_dir=profile, persistent=True, seed="42424")
        self.assertIn("--fingerprint=42424", opts2["args"])
        self.assertEqual((profile / ".cloakbrowser-seed").read_text(), before)
        self.assertEqual(resolve_cdm_dir(self.binary), cdm.resolve())
        if platform.system() == "Linux":
            self.assertTrue(seed_widevine_hint(profile, self.binary))
            hint = profile / "WidevineCdm" / HINT_FILENAME
            self.assertEqual(json.loads(hint.read_text())["Path"], str(cdm.resolve()))

    def test_proxy_routing(self):
        creds = build_launch_options(
            self.binary, proxy="http://user:p=a@ss@proxy.example:8080"
        )
        self.assertNotIn("proxy", creds)
        self.assertTrue(
            any(a.startswith("--proxy-server=http://user:p%3Da%40ss@proxy.example:8080") for a in creds["args"])
        )
        plain = build_launch_options(self.binary, proxy="http://proxy.example:8080")
        self.assertEqual(plain["proxy"], {"server": "http://proxy.example:8080"})
        socks = build_launch_options(self.binary, proxy="socks5://u:p@127.0.0.1:1080")
        self.assertNotIn("proxy", socks)
        self.assertTrue(any("--proxy-server=socks5://u:p@127.0.0.1:1080" in a for a in socks["args"]))

    def test_geoip_hooks_and_reexports(self):
        self.assertTrue(callable(humanize_browser))
        self.assertTrue(callable(humanize_browser_async))
        db_path = self.tmp / "GeoLite2-City.mmdb"
        db_path.write_bytes(b"stub")
        with mock.patch(
            "cloakbrowser_open.wrapper.resolve_geoip_from_db",
            return_value=("Asia/Tokyo", "ja-JP"),
        ) as m_geo:
            opts = build_launch_options(self.binary, geoip_db=db_path, geoip_ip="203.0.113.10")
            m_geo.assert_called_once_with("203.0.113.10", db_path)
            self.assertIn("--fingerprint-timezone=Asia/Tokyo", opts["args"])
            self.assertIn("--fingerprint-locale=ja-JP", opts["args"])
            self.assertNotIn("geoip_db", opts)
            self.assertNotIn("humanize", opts)

        # Infer IP from literal-IP proxy when geoip_ip omitted
        with mock.patch(
            "cloakbrowser_open.wrapper.resolve_geoip_from_db",
            return_value=("Europe/Paris", "fr-FR"),
        ) as m_geo2:
            opts2 = build_launch_options(self.binary, proxy="http://198.51.100.5:8080", geoip_db=db_path)
            m_geo2.assert_called_once_with("198.51.100.5", db_path)
            self.assertIn("--fingerprint-timezone=Europe/Paris", opts2["args"])

        with self.assertRaises(ValueError):
            build_launch_options(self.binary, geoip_ip="203.0.113.10")

    def test_launch_context_strips_binary_routed_locale_and_timezone(self):
        pw = _StubPlaywright(is_async=False)
        ctx = launch_context(
            pw,
            binary=self.binary,
            timezone="Europe/Berlin",
            locale="de-DE",
            context_options={
                "timezone_id": "UTC",
                "locale": "fr-FR",
                "color_scheme": "dark",
            },
        )
        self.assertNotIn("timezone_id", ctx.ctx_kwargs)
        self.assertNotIn("locale", ctx.ctx_kwargs)
        self.assertEqual(ctx.ctx_kwargs["color_scheme"], "dark")
        self.assertTrue(ctx.ctx_kwargs["no_viewport"])
        launch_kwargs = pw.chromium.launch_calls[-1]
        self.assertIn("--fingerprint-timezone=Europe/Berlin", launch_kwargs["args"])
        self.assertIn("--lang=de-DE", launch_kwargs["args"])
        self.assertIn("--fingerprint-locale=de-DE", launch_kwargs["args"])

        # Only strip the option whose value is carried by a binary flag.
        ctx_tz_only = launch_context(
            pw,
            binary=self.binary,
            timezone="Europe/Berlin",
            context_options={"timezone_id": "UTC", "locale": "fr-FR"},
        )
        self.assertNotIn("timezone_id", ctx_tz_only.ctx_kwargs)
        self.assertEqual(ctx_tz_only.ctx_kwargs["locale"], "fr-FR")

        # Without binary flags, context emulation options are preserved.
        ctx_preserved = launch_context(
            pw,
            binary=self.binary,
            context_options={"timezone_id": "UTC", "locale": "fr-FR"},
        )
        self.assertEqual(ctx_preserved.ctx_kwargs["timezone_id"], "UTC")
        self.assertEqual(ctx_preserved.ctx_kwargs["locale"], "fr-FR")

        # GeoIP-resolved values also flow to binary flags only.
        db_path = self.tmp / "GeoLite2-City.mmdb"
        db_path.write_bytes(b"stub")
        with mock.patch(
            "cloakbrowser_open.wrapper.resolve_geoip_from_db",
            return_value=("Asia/Tokyo", "ja-JP"),
        ) as m_geo:
            ctx_geo = launch_context(
                pw,
                binary=self.binary,
                geoip_db=db_path,
                geoip_ip="203.0.113.10",
                context_options={"timezone_id": "UTC", "locale": "fr-FR"},
            )
            m_geo.assert_called_once_with("203.0.113.10", db_path)
        self.assertNotIn("timezone_id", ctx_geo.ctx_kwargs)
        self.assertNotIn("locale", ctx_geo.ctx_kwargs)
        geo_args = pw.chromium.launch_calls[-1]["args"]
        self.assertIn("--fingerprint-timezone=Asia/Tokyo", geo_args)
        self.assertIn("--fingerprint-locale=ja-JP", geo_args)

    def test_persistent_context_strips_binary_routed_locale_and_timezone(self):
        pw = _StubPlaywright(is_async=False)
        profile = self.tmp / "persist-strip"
        launch_persistent_context(
            pw,
            profile,
            binary=self.binary,
            timezone="Asia/Tokyo",
            locale="ja-JP",
            timezone_id="UTC",
            context_options={
                "locale": "fr-FR",
                "timezone_id": "UTC",
                "color_scheme": "dark",
            },
        )
        _, pkwargs = pw.chromium.persistent_calls[-1]
        self.assertNotIn("timezone_id", pkwargs)
        self.assertNotIn("locale", pkwargs)
        self.assertEqual(pkwargs["color_scheme"], "dark")
        self.assertTrue(pkwargs["no_viewport"])
        self.assertIn("--fingerprint-timezone=Asia/Tokyo", pkwargs["args"])
        self.assertIn("--lang=ja-JP", pkwargs["args"])
        self.assertIn("--fingerprint-locale=ja-JP", pkwargs["args"])

        # Top-level timezone_id works as an alias and is routed to the binary flag.
        launch_persistent_context(
            pw, self.tmp / "persist-alias", binary=self.binary, timezone_id="Europe/Paris"
        )
        _, alias_kwargs = pw.chromium.persistent_calls[-1]
        self.assertNotIn("timezone_id", alias_kwargs)
        self.assertIn("--fingerprint-timezone=Europe/Paris", alias_kwargs["args"])

        # Without binary timezone/locale, context options are preserved.
        launch_persistent_context(
            pw,
            self.tmp / "persist-preserve",
            binary=self.binary,
            context_options={"timezone_id": "UTC", "locale": "fr-FR"},
        )
        _, preserve_kwargs = pw.chromium.persistent_calls[-1]
        self.assertEqual(preserve_kwargs["timezone_id"], "UTC")
        self.assertEqual(preserve_kwargs["locale"], "fr-FR")

    def test_sync_launch_context_and_persistent_humanize(self):
        pw = _StubPlaywright(is_async=False)
        browser = launch(
            pw,
            binary=self.binary,
            humanize=True,
            human_preset="careful",
            human_config={"sleep": False},
        )
        self.assertTrue(getattr(browser, "_humanized", False))
        ctx = browser.new_context()
        self.assertEqual(browser.ctx_kwargs[-1], {"no_viewport": True})
        page = ctx.new_page()
        self.assertTrue(hasattr(page, "_human_driver"))
        self.assertTrue(page._human_config.idle_between_actions)

        ctx2 = launch_context(pw, binary=self.binary, humanize=True, human_config={"sleep": False})
        self.assertTrue(getattr(ctx2, "_humanized", False))
        owned_browser = pw.chromium.launch_calls[-1]
        self.assertIn("executable_path", owned_browser)
        ctx2.close()
        self.assertTrue(ctx2.closed)

        profile = self.tmp / "persist"
        pctx = launch_persistent_context(
            pw, profile, binary=self.binary, humanize=True, human_config={"sleep": False}
        )
        self.assertTrue(getattr(pctx, "_humanized", False))
        _, pkwargs = pw.chromium.persistent_calls[-1]
        self.assertTrue(pkwargs["no_viewport"])


class TestWrapperAsync(unittest.IsolatedAsyncioTestCase):
    async def test_async_launch_helpers_and_humanize(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            binary = tmp / "chrome"
            binary.write_bytes(b"")
            pw = _StubPlaywright(is_async=True)

            browser = await launch_async(
                pw, binary=binary, humanize=True, human_config={"sleep": False}
            )
            self.assertTrue(getattr(browser, "_humanized", False))
            ctx = await browser.new_context()
            self.assertEqual(browser.ctx_kwargs[-1], {"no_viewport": True})
            page = await ctx.new_page()
            self.assertTrue(hasattr(page, "_human_driver"))

            ctx2 = await launch_context_async(
                pw, binary=binary, humanize=True, viewport={"width": 1440, "height": 900}
            )
            self.assertTrue(getattr(ctx2, "_humanized", False))
            await ctx2.close()
            self.assertTrue(ctx2.closed)

            pctx = await launch_persistent_context_async(
                pw, tmp / "persist-async", binary=binary, humanize=True, human_config={"sleep": False}
            )
            self.assertTrue(getattr(pctx, "_humanized", False))
            _, pkwargs = pw.chromium.persistent_calls[-1]
            self.assertTrue(pkwargs["no_viewport"])

    async def test_async_contexts_strip_binary_routed_locale_and_timezone(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            binary = tmp / "chrome"
            binary.write_bytes(b"")
            pw = _StubPlaywright(is_async=True)

            ctx = await launch_context_async(
                pw,
                binary=binary,
                timezone="America/New_York",
                locale="en-US",
                context_options={
                    "timezone_id": "UTC",
                    "locale": "fr-FR",
                    "color_scheme": "dark",
                },
            )
            self.assertNotIn("timezone_id", ctx.ctx_kwargs)
            self.assertNotIn("locale", ctx.ctx_kwargs)
            self.assertEqual(ctx.ctx_kwargs["color_scheme"], "dark")
            launch_kwargs = pw.chromium.launch_calls[-1]
            self.assertIn("--fingerprint-timezone=America/New_York", launch_kwargs["args"])
            self.assertIn("--lang=en-US", launch_kwargs["args"])

            ctx_preserved = await launch_context_async(
                pw,
                binary=binary,
                context_options={"timezone_id": "UTC", "locale": "fr-FR"},
            )
            self.assertEqual(ctx_preserved.ctx_kwargs["timezone_id"], "UTC")
            self.assertEqual(ctx_preserved.ctx_kwargs["locale"], "fr-FR")

            await launch_persistent_context_async(
                pw,
                tmp / "persist-async-strip",
                binary=binary,
                timezone="Asia/Tokyo",
                locale="ja-JP",
                context_options={
                    "timezone_id": "UTC",
                    "locale": "fr-FR",
                    "color_scheme": "dark",
                },
            )
            _, pkwargs = pw.chromium.persistent_calls[-1]
            self.assertNotIn("timezone_id", pkwargs)
            self.assertNotIn("locale", pkwargs)
            self.assertEqual(pkwargs["color_scheme"], "dark")
            self.assertIn("--fingerprint-timezone=Asia/Tokyo", pkwargs["args"])
            self.assertIn("--fingerprint-locale=ja-JP", pkwargs["args"])

            await launch_persistent_context_async(
                pw,
                tmp / "persist-async-preserve",
                binary=binary,
                context_options={"timezone_id": "UTC", "locale": "fr-FR"},
            )
            _, preserved = pw.chromium.persistent_calls[-1]
            self.assertEqual(preserved["timezone_id"], "UTC")
            self.assertEqual(preserved["locale"], "fr-FR")


if __name__ == "__main__":
    unittest.main()
