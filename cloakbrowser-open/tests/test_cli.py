from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from cloakbrowser_open import cli, geoip
from tests.test_geoip import build_test_mmdb


def _city_mmdb_bytes() -> bytes:
    return build_test_mmdb(
        [
            (
                "8.8.8.0/24",
                {
                    "country": {"iso_code": "US"},
                    "location": {"time_zone": "America/Los_Angeles"},
                },
            )
        ],
        record_size=24,
        ip_version=6,
    )


def _fake_download(mmdb_bytes: bytes):
    def download(dest, *, allow_network=False, url=None, timeout=60.0):
        assert allow_network
        target = Path(dest)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(mmdb_bytes)
        return target

    return download


class TestCLIGeoip(unittest.TestCase):
    def test_download_db_only_returns_single_json_object(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "GeoLite2-City.mmdb"
            out = io.StringIO()
            with mock.patch.object(
                cli, "download_mmdb", side_effect=_fake_download(_city_mmdb_bytes())
            ) as m_dl:
                with redirect_stdout(out):
                    rc = cli.main(
                        [
                            "geoip",
                            "--download-db",
                            str(db_path),
                            "--allow-network",
                        ]
                    )

            self.assertEqual(rc, 0)
            m_dl.assert_called_once()
            self.assertEqual(
                json.loads(out.getvalue()), {"downloaded": str(db_path)}
            )

    def test_download_db_with_resolve_exit_ip_resolves_geoip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "GeoLite2-City.mmdb"
            out = io.StringIO()
            with mock.patch.object(
                cli, "download_mmdb", side_effect=_fake_download(_city_mmdb_bytes())
            ) as m_dl, mock.patch.object(
                geoip, "resolve_exit_ip", return_value="8.8.8.8"
            ) as m_ip:
                with redirect_stdout(out):
                    rc = cli.main(
                        [
                            "geoip",
                            "--download-db",
                            str(db_path),
                            "--resolve-exit-ip",
                            "--allow-network",
                        ]
                    )

            self.assertEqual(rc, 0)
            m_dl.assert_called_once()
            m_ip.assert_called_once_with(
                None,
                allow_network=True,
                endpoints=geoip.DEFAULT_IP_ECHO_URLS,
                timeout=15.0,
            )
            payload = json.loads(out.getvalue())
            self.assertEqual(
                payload,
                {
                    "downloaded": str(db_path),
                    "ip": "8.8.8.8",
                    "timezone": "America/Los_Angeles",
                    "locale": "en-US",
                    "country": "US",
                },
            )

    def test_download_db_with_ip_without_db_uses_downloaded_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "GeoLite2-City.mmdb"
            out = io.StringIO()
            with mock.patch.object(
                cli, "download_mmdb", side_effect=_fake_download(_city_mmdb_bytes())
            ) as m_dl:
                with redirect_stdout(out):
                    rc = cli.main(
                        [
                            "geoip",
                            "--download-db",
                            str(db_path),
                            "--ip",
                            "8.8.8.8",
                            "--allow-network",
                        ]
                    )

            self.assertEqual(rc, 0)
            m_dl.assert_called_once()
            payload = json.loads(out.getvalue())
            self.assertEqual(
                payload,
                {
                    "downloaded": str(db_path),
                    "ip": "8.8.8.8",
                    "timezone": "America/Los_Angeles",
                    "locale": "en-US",
                },
            )

    def test_resolve_exit_ip_without_db_still_returns_only_ip(self) -> None:
        out = io.StringIO()
        with mock.patch.object(cli, "resolve_exit_ip", return_value="198.51.100.7") as m_ip:
            with redirect_stdout(out):
                rc = cli.main(["geoip", "--resolve-exit-ip", "--allow-network"])
        self.assertEqual(rc, 0)
        m_ip.assert_called_once_with(None, allow_network=True, timeout=15.0)
        self.assertEqual(json.loads(out.getvalue()), {"ip": "198.51.100.7"})


if __name__ == "__main__":
    unittest.main()
