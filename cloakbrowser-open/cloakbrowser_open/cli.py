"""Command-line interface for cloakbrowser-open."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .dataset_gen import (
    dataset_digest,
    generate_open_dataset,
    validate_open_dataset,
    write_open_dataset,
)
from .geoip import (
    DEFAULT_MMDB_PATH,
    DEFAULT_MMDB_URL,
    download_mmdb,
    resolve_exit_ip,
    resolve_geoip_from_db,
    resolve_proxy_geo,
)
from .human import HumanConfig, plan_mouse_move, plan_scroll, typing_schedule
from .launcher import LaunchConfig, launch as run_launch, prepare_launch
from .manager import ManagerServer
from .patcher import PatchError, apply_patch, inspect, revert_patch
from .persona import DEFAULT_OPEN_DATASET, generate_persona, load_open_dataset, persona_summary
from .profiles import SEED_MAX, SEED_MIN, VALID_GPU_BACKENDS, resolve_seed, write_seed
from .probe import probe_binary
from .tables import TableError, decrypt_tables, summarize_tables
from .target import Target, load_target
from .throttle import check_throttle


def _load_target(path: str | None) -> Target:
    return load_target(path)


def _cmd_status(args: argparse.Namespace) -> int:
    target = _load_target(args.target)
    result = inspect(args.binary, target)
    print(f"binary: {args.binary}")
    print(f"build:  {target.build}")
    print(f"sha256: {result.sha256}")
    print(f"state:  {result.state}")
    if result.reason:
        print(f"reason: {result.reason}")
    for line in result.sites:
        print(f"  {line}")
    return 0 if result.state in ("original", "patched") else 1


def _cmd_patch(args: argparse.Namespace) -> int:
    target = _load_target(args.target)
    before = inspect(args.binary, target)
    if before.state == "patched":
        print(f"already patched ({target.build}); nothing to do")
        return 0
    result = apply_patch(
        args.binary,
        target=target,
        force=args.force,
        upgrade=not args.no_upgrade,
    )
    print(
        f"patched {args.binary} ({target.build}): {len(target.edits)} edit(s), "
        f"{target.size} bytes"
    )
    print(f"sha256: {result.sha256}")
    return 0


def _cmd_revert(args: argparse.Namespace) -> int:
    sha = revert_patch(args.binary)
    print(f"restored {args.binary} from {args.binary}.orig (sha256 {sha})")
    return 0


def _cmd_tables(args: argparse.Namespace) -> int:
    target = _load_target(args.target)
    tables = decrypt_tables(
        args.binary,
        key_hex=args.key,
        target=target,
        backend=args.backend,
    )
    summary = summarize_tables(tables, build=target.build)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(tables, fh, ensure_ascii=False)
            fh.write("\n")
        print(f"wrote {args.output} ({summary.plaintext_bytes} JSON bytes)")
    if args.summary_only or not args.output:
        print(f"build: {target.build}")
        print(f"keys: {', '.join(summary.keys)}")
        for key, count in summary.counts.items():
            print(f"  {key}: {count}")
    return 0


def _cmd_seed(args: argparse.Namespace) -> int:
    profile = Path(args.profile)
    if args.set is not None:
        try:
            value = int(args.set)
        except ValueError:
            print(f"error: seed must be an integer in {SEED_MIN}..{SEED_MAX}", file=sys.stderr)
            return 2
        if not SEED_MIN <= value <= SEED_MAX:
            print(f"error: seed must be in {SEED_MIN}..{SEED_MAX}", file=sys.stderr)
            return 2
        write_seed(profile, value)
        print(value)
        return 0
    print(resolve_seed(profile))
    return 0


def _cmd_launch(args: argparse.Namespace) -> int:
    profile = Path(args.profile) if args.profile else Path.home() / ".cloakbrowser-open" / "profile"
    env = {}
    if args.widevine_cdm:
        env["CLOAKBROWSER_WIDEVINE_CDM"] = args.widevine_cdm
    config = LaunchConfig(
        binary=args.binary,
        profile_dir=profile,
        platform=args.platform,
        seed=args.seed,
        headless=not args.headed,
        no_sandbox=not args.sandbox,
        remote_debugging_port=args.port,
        screen_width=args.screen_width,
        screen_height=args.screen_height,
        url=args.url,
        windows_fonts_dir=args.windows_fonts,
        proxy=args.proxy,
        proxy_bypass=args.proxy_bypass,
        timezone=args.timezone,
        locale=args.locale,
        extensions=args.extension or [],
        webrtc_ip=args.webrtc_ip,
        search_engine=args.search_engine,
        allow_3p_cookies=args.allow_3p_cookies,
        portable_cookies=args.portable_cookies,
        hardware_gpu={"off": False, "on": True, "auto": "auto"}[args.hardware_gpu],
        gpu_backend=args.gpu_backend,
        extra_args=args.extra_arg or [],
        env=env,
    )
    if args.dry_run:
        argv, run_env, seed = prepare_launch(config)
        print(json.dumps({"seed": seed, "argv": argv, "env": run_env}, indent=2))
        return 0
    return run_launch(config)


def _cmd_persona(args: argparse.Namespace) -> int:
    persona = generate_persona(args.seed, args.platform, dataset_path=args.dataset)
    if args.json:
        print(json.dumps(persona, indent=1))
    else:
        print(persona_summary(persona))
    return 0


def _cmd_human_plan(args: argparse.Namespace) -> int:
    import random

    rng = random.Random(args.seed)
    cfg = HumanConfig()
    result = {}
    if args.text is not None:
        result["typing"] = [
            {
                "action": e.action,
                "key": e.key,
                "code": e.code,
                "vk": e.vk,
                "shift": e.shift,
                "delay_ms": round(e.delay_ms, 2),
                "text": e.text,
            }
            for e in typing_schedule(args.text, cfg=cfg, rng=rng)
        ]
    if args.end:
        try:
            sx, sy = (float(v) for v in args.start.split(","))
            ex, ey = (float(v) for v in args.end.split(","))
        except ValueError as exc:
            raise ValueError("--start/--end must be X,Y") from exc
        result["mouse"] = [
            {"x": x, "y": y, "delay_ms": round(dt, 2)}
            for x, y, dt in plan_mouse_move((sx, sy), (ex, ey), cfg=cfg, rng=rng)
        ]
    if args.delta_y is not None:
        result["scroll"] = [
            {"delta_y": dy, "delay_ms": round(dt, 2)}
            for dy, dt in plan_scroll(args.delta_y, cfg=cfg, rng=rng)
        ]
    print(json.dumps(result, indent=1))
    return 0


def _cmd_geoip(args: argparse.Namespace) -> int:
    downloaded_path: str | None = None
    if args.download_db:
        dest = download_mmdb(
            args.download_db,
            allow_network=args.allow_network,
            url=args.mmdb_url or DEFAULT_MMDB_URL,
            timeout=args.timeout,
        )
        downloaded_path = str(dest)
    if not args.ip and not args.resolve_exit_ip and not args.proxy:
        if downloaded_path is not None:
            print(json.dumps({"downloaded": downloaded_path}, indent=1))
            return 0
        raise ValueError(
            "provide --ip and --db (or --resolve-exit-ip / --download-db with --allow-network)"
        )
    payload: dict[str, object] = {}
    if downloaded_path is not None:
        payload["downloaded"] = downloaded_path
    if args.resolve_exit_ip and not args.db and not args.download_db:
        exit_ip = resolve_exit_ip(
            args.proxy,
            allow_network=args.allow_network,
            timeout=args.timeout,
        )
        payload["ip"] = exit_ip
        print(json.dumps(payload, indent=1))
        return 0
    if args.resolve_exit_ip or args.proxy:
        db = args.db or downloaded_path or DEFAULT_MMDB_PATH
        info = resolve_proxy_geo(
            args.proxy,
            db_path=db,
            ip=args.ip,
            allow_network=args.allow_network,
            allow_download=False,
            timeout=args.timeout,
        )
        payload.update(info)
        print(json.dumps(payload, indent=1))
        return 0
    db = args.db or downloaded_path
    if not args.ip or not db:
        raise ValueError(
            "provide --ip and --db (or --resolve-exit-ip / --download-db with --allow-network)"
        )
    tz, locale = resolve_geoip_from_db(args.ip, db)
    payload["ip"] = args.ip
    payload["timezone"] = tz
    payload["locale"] = locale
    print(json.dumps(payload, indent=1))
    return 0


def _cmd_dataset(args: argparse.Namespace) -> int:
    if args.dataset_cmd == "generate":
        if args.output:
            path = write_open_dataset(args.output)
            ds = load_open_dataset(path)
            print(
                json.dumps(
                    {
                        "output": str(path),
                        "schema_version": ds["schema_version"],
                        "digest": dataset_digest(ds),
                    },
                    indent=1,
                )
            )
        else:
            ds = generate_open_dataset()
            print(json.dumps(ds, indent=1))
        return 0
    target_path = Path(args.path) if args.path else DEFAULT_OPEN_DATASET
    ds = load_open_dataset(target_path)
    validate_open_dataset(ds)
    print(
        json.dumps(
            {
                "valid": True,
                "path": str(target_path),
                "schema_version": ds["schema_version"],
                "digest": dataset_digest(ds),
                "table_domains": sorted(ds.get("tables", {}).keys()),
            },
            indent=1,
        )
    )
    return 0


def _cmd_manager(args: argparse.Namespace) -> int:
    server = ManagerServer(
        host=args.host,
        port=args.port,
        profiles_dir=args.profiles_dir,
        binary=args.binary,
        mmdb_path=args.mmdb,
    )
    url = f"{server.url}/"
    print(f"cloakbrowser-open manager listening on {url}", flush=True)
    if args.open:
        import webbrowser

        webbrowser.open(url)
    server.serve_forever()
    return 0


def _cmd_probe(args: argparse.Namespace) -> int:
    result = probe_binary(
        args.binary,
        seed=args.seed,
        platform=args.platform,
        work_dir=args.work_dir,
        extra_args=args.extra_arg or [],
    )
    print(json.dumps(result, indent=1))
    return 0


def _cmd_throttle(args: argparse.Namespace) -> int:
    result = check_throttle(args.binary, seed=args.seed, platform=args.platform)
    print(json.dumps(result, indent=1))
    return 1 if result["sec_cloakbrowser"] else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cloakbrowser-open",
        description="Open-source offline patcher, table decryptor, launcher, and verifier for CloakBrowser 159.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", help="classify a binary's patch state")
    p.add_argument("binary")
    p.add_argument("--target", help="target manifest JSON (default: bundled 159)")
    p.set_defaults(func=_cmd_status)

    p = sub.add_parser("patch", help="apply the hardened 3-edit patch")
    p.add_argument("binary")
    p.add_argument("--target", help="target manifest JSON (default: bundled 159)")
    p.add_argument("--force", action="store_true", help="override hash-mismatch refusal")
    p.add_argument("--no-upgrade", action="store_true", help="do not auto-upgrade old 21-byte patch")
    p.set_defaults(func=_cmd_patch)

    p = sub.add_parser("revert", help="restore binary from <binary>.orig")
    p.add_argument("binary")
    p.set_defaults(func=_cmd_revert)

    p = sub.add_parser("tables", help="decrypt and summarize the persona table blob")
    p.add_argument("binary")
    p.add_argument("-o", "--output", help="write decrypted JSON to this file")
    p.add_argument("--key", help="override the 32-byte build key (hex)")
    p.add_argument("--backend", choices=("auto", "python", "cryptography"), default="auto")
    p.add_argument("--summary-only", action="store_true")
    p.add_argument("--target", help="target manifest JSON (default: bundled 159)")
    p.set_defaults(func=_cmd_tables)

    p = sub.add_parser("seed", help="show or set a profile's persisted fingerprint seed")
    p.add_argument("profile")
    p.add_argument("--set", help="set a 5-digit seed (10000-99999)")
    p.set_defaults(func=_cmd_seed)

    p = sub.add_parser("launch", help="launch a patched binary with hardened flags")  # noqa: E501
    p.add_argument("binary")
    p.add_argument("--profile", help="profile directory (default: ~/.cloakbrowser-open/profile)")
    p.add_argument("--seed", help="explicit fingerprint seed (does not modify seed file)")
    p.add_argument("--platform", choices=("windows", "macos", "linux"), default="windows")
    p.add_argument("--headed", action="store_true", help="run headed instead of --headless=new")
    p.add_argument("--sandbox", action="store_true", help="omit --no-sandbox")
    p.add_argument("--port", type=int, help="CDP remote-debugging-port")
    p.add_argument("--screen-width", type=int, help="pin fingerprint screen width")
    p.add_argument("--screen-height", type=int, help="pin fingerprint screen height")
    p.add_argument("--windows-fonts", help="directory of real Windows fonts (Windows persona)")
    p.add_argument("--proxy", help="HTTP/SOCKS proxy URL (inline credentials supported)")
    p.add_argument("--proxy-bypass", help="proxy bypass list")
    p.add_argument("--timezone", help="IANA timezone passed to --fingerprint-timezone")
    p.add_argument("--locale", help="locale passed to --lang/--fingerprint-locale")
    p.add_argument("--extension", action="append", help="unpacked extension directory (repeatable)")
    p.add_argument("--webrtc-ip", help="WebRTC persona IP passed to --fingerprint-webrtc-ip")
    p.add_argument("--search-engine", help="search engine persona override")
    p.add_argument("--allow-3p-cookies", action="store_true")
    p.add_argument("--portable-cookies", action="store_true")
    p.add_argument(
        "--hardware-gpu",
        choices=("off", "on", "auto"),
        default="off",
        help="opt in to hardware GPU ANGLE rendering (off, on, or auto-detect /dev/dri)",
    )
    p.add_argument(
        "--gpu-backend",
        choices=VALID_GPU_BACKENDS,
        default="gl",
        help="ANGLE backend used with --hardware-gpu (default: gl)",
    )
    p.add_argument("--widevine-cdm", help="user-supplied WidevineCdm directory (contains manifest.json)")
    p.add_argument("--url", default="about:blank")
    p.add_argument("--extra-arg", action="append", help="extra Chromium argument (repeatable)")
    p.add_argument("--dry-run", action="store_true", help="print argv/env JSON without launching")
    p.set_defaults(func=_cmd_launch)

    p = sub.add_parser("persona", help="generate an open-dataset persona from a seed")
    p.add_argument("--seed", default="42424")
    p.add_argument("--platform", choices=("windows", "macos", "linux"), default="windows")
    p.add_argument("--dataset", help="path to an open persona dataset JSON")
    p.add_argument("--json", action="store_true", help="print full persona JSON")
    p.set_defaults(func=_cmd_persona)

    p = sub.add_parser("human-plan", help="print humanized input timing plans (JSON)")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--text", help="text to type")
    p.add_argument("--start", default="0,0", help="start point X,Y")
    p.add_argument("--end", help="end point X,Y")
    p.add_argument("--delta-y", type=float, help="scroll delta in pixels")
    p.set_defaults(func=_cmd_human_plan)

    p = sub.add_parser("geoip", help="local MMDB GeoIP lookup (opt-in exit-IP / DB download)")
    p.add_argument("--ip", help="IP address to look up in local MMDB")
    p.add_argument("--db", help="path to MaxMind .mmdb file (pure-Python reader built in)")
    p.add_argument("--proxy", help="proxy URL for opt-in exit-IP lookup")
    p.add_argument("--resolve-exit-ip", action="store_true", help="resolve exit IP (requires --allow-network)")
    p.add_argument("--download-db", help="download GeoLite2-City.mmdb to this path (requires --allow-network)")
    p.add_argument("--mmdb-url", help="override MMDB download URL")
    p.add_argument("--allow-network", action="store_true", help="explicitly opt in to network requests")
    p.add_argument("--timeout", type=float, default=15.0)
    p.set_defaults(func=_cmd_geoip)

    p = sub.add_parser("dataset", help="generate or validate the clean-room open persona dataset")
    ds_sub = p.add_subparsers(dest="dataset_cmd", required=True)
    ds_gen = ds_sub.add_parser("generate", help="generate open-personas.json")
    ds_gen.add_argument("-o", "--output", help="write JSON to this path (default: stdout)")
    ds_val = ds_sub.add_parser("validate", help="validate a persona dataset JSON")
    ds_val.add_argument("path", nargs="?", help="dataset path (default: bundled open-personas.json)")
    p.set_defaults(func=_cmd_dataset)

    p = sub.add_parser("manager", help="run the offline local web Profile & Session Manager GUI")
    p.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="port (default: 8765)")
    p.add_argument("--profiles-dir", help="profiles root directory (default: ~/.cloakbrowser-open/profiles)")
    p.add_argument("--binary", help="default Chrome binary path")
    p.add_argument("--mmdb", help="default local MaxMind .mmdb path for GeoIP panel")
    p.add_argument("--open", action="store_true", help="open the manager UI in the default browser")
    p.set_defaults(func=_cmd_manager)

    p = sub.add_parser("probe", help="CDP fingerprint probe (needs websockets)")
    p.add_argument("binary")
    p.add_argument("--seed", default="42424")
    p.add_argument("--platform", choices=("windows", "macos", "linux"), default="windows")
    p.add_argument("--work-dir", help="directory for temporary profile (kept if given)")
    p.add_argument("--extra-arg", action="append", help="extra Chromium argument (repeatable)")
    p.set_defaults(func=_cmd_probe)

    p = sub.add_parser("check-throttle", help="verify Sec-CloakBrowser header is not sent")
    p.add_argument("binary")
    p.add_argument("--seed", default="42424")
    p.add_argument("--platform", choices=("windows", "macos", "linux"), default="windows")
    p.set_defaults(func=_cmd_throttle)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (PatchError, TableError, FileNotFoundError, PermissionError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
