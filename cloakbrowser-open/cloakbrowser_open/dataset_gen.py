"""Clean-room deterministic open persona & calibration dataset generator.

Generates ``cloakbrowser_open/data/open-personas.json`` (schema_version 2)
covering all 11 table domains documented in ``docs/persona-schema.md`` plus
platform geometry, hardware, locale, battery, network, bluetooth, storage,
and Client Hints catalogs.

All entries are 100% original, derived from public hardware/OS specifications,
public PCI ID registries, and standard typographic/OpenType proportions.
No vendor calibration table or proprietary data is copied or referenced.

Run directly to regenerate the bundled open dataset:

    python3 -m cloakbrowser_open.dataset_gen
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2
DEFAULT_MAJOR_VERSION = 159
DEFAULT_FULL_VERSION = "159.0.8154.58"
DEFAULT_OUTPUT_PATH = Path(__file__).resolve().parent / "data" / "open-personas.json"

REQUIRED_PLATFORMS = ("windows", "macos", "linux")
REQUIRED_TABLE_DOMAINS = (
    "gpus",
    "voices",
    "fonts",
    "textmetrics",
    "canvas",
    "audio",
    "media_devices",
    "battery",
    "network_quality",
    "bluetooth",
    "storage_quota",
    "client_hints",
)

# ---------------------------------------------------------------------------
# 1. Public GPU catalog (58 desktop/laptop GPUs with public PCI IDs + WebGPU)
# ---------------------------------------------------------------------------

_ALLOWED_WEBGPU_ARCH: dict[str, frozenset[str]] = {
    "intel": frozenset({"gen-9", "gen-11", "gen-12lp", "xe-hpg", "xe-lpg", "xe2"}),
    "nvidia": frozenset({"turing", "ampere", "ada-lovelace", "blackwell"}),
    "amd": frozenset({"rdna-1", "rdna-2", "rdna-3", "rdna-4"}),
    "apple": frozenset({"metal-3", "common-3"}),
}

_PCI_VENDOR_IDS: dict[str, str] = {
    "intel": "0x8086",
    "nvidia": "0x10DE",
    "amd": "0x1002",
    "apple": "0x106B",
}


def _build_gpus() -> dict[str, list[dict[str, Any]]]:
    intel_specs = [
        ("Intel(R) UHD Graphics 620", "0x00005917", "gen-9", 16384),
        ("Intel(R) UHD Graphics 630", "0x00003E9B", "gen-9", 16384),
        ("Intel(R) UHD Graphics 730", "0x00004692", "gen-12lp", 16384),
        ("Intel(R) UHD Graphics 750", "0x00004C8A", "gen-12lp", 16384),
        ("Intel(R) UHD Graphics 770", "0x00004680", "gen-12lp", 16384),
        ("Intel(R) Iris(R) Plus Graphics", "0x00008A52", "gen-11", 16384),
        ("Intel(R) Iris(R) Xe Graphics", "0x00009A49", "gen-12lp", 16384),
        ("Intel(R) Iris(R) Xe Graphics (Alder Lake)", "0x000046A6", "gen-12lp", 16384),
        ("Intel(R) Arc(TM) A380 Graphics", "0x000056A5", "xe-hpg", 16384),
        ("Intel(R) Arc(TM) A580 Graphics", "0x000056A2", "xe-hpg", 16384),
        ("Intel(R) Arc(TM) A750 Graphics", "0x000056A1", "xe-hpg", 16384),
        ("Intel(R) Arc(TM) A770 Graphics", "0x000056A0", "xe-hpg", 16384),
    ]
    nvidia_specs = [
        ("NVIDIA GeForce GTX 1650", "0x00001F82", "turing", 32768),
        ("NVIDIA GeForce GTX 1660", "0x00002184", "turing", 32768),
        ("NVIDIA GeForce GTX 1660 SUPER", "0x000021C4", "turing", 32768),
        ("NVIDIA GeForce GTX 1660 Ti", "0x00002182", "turing", 32768),
        ("NVIDIA GeForce RTX 2060", "0x00001F08", "turing", 32768),
        ("NVIDIA GeForce RTX 2070", "0x00001F02", "turing", 32768),
        ("NVIDIA GeForce RTX 2070 SUPER", "0x00001E84", "turing", 32768),
        ("NVIDIA GeForce RTX 2080", "0x00001E82", "turing", 32768),
        ("NVIDIA GeForce RTX 2080 Ti", "0x00001E04", "turing", 32768),
        ("NVIDIA GeForce RTX 3060", "0x00002504", "ampere", 32768),
        ("NVIDIA GeForce RTX 3060 Ti", "0x00002486", "ampere", 32768),
        ("NVIDIA GeForce RTX 3070", "0x00002484", "ampere", 32768),
        ("NVIDIA GeForce RTX 3080", "0x0000220A", "ampere", 32768),
        ("NVIDIA GeForce RTX 3090", "0x00002204", "ampere", 32768),
        ("NVIDIA GeForce RTX 4060", "0x00002882", "ada-lovelace", 32768),
        ("NVIDIA GeForce RTX 4070", "0x00002786", "ada-lovelace", 32768),
        ("NVIDIA GeForce RTX 4070 Ti", "0x00002782", "ada-lovelace", 32768),
        ("NVIDIA GeForce RTX 4080", "0x00002704", "ada-lovelace", 32768),
        ("NVIDIA GeForce RTX 4090", "0x00002684", "ada-lovelace", 32768),
        ("NVIDIA GeForce RTX 5070", "0x00002F04", "blackwell", 32768),
        ("NVIDIA GeForce RTX 5080", "0x00002C02", "blackwell", 32768),
    ]
    amd_specs = [
        ("AMD Radeon RX 6600", "0x000073FF", "rdna-2", 16384),
        ("AMD Radeon RX 6650 XT", "0x000073EF", "rdna-2", 16384),
        ("AMD Radeon RX 6700 XT", "0x000073DF", "rdna-2", 16384),
        ("AMD Radeon RX 6800 XT", "0x000073BF", "rdna-2", 16384),
        ("AMD Radeon RX 6900 XT", "0x000073AF", "rdna-2", 16384),
        ("AMD Radeon RX 7600", "0x00007480", "rdna-3", 16384),
        ("AMD Radeon RX 7700 XT", "0x0000747E", "rdna-3", 16384),
        ("AMD Radeon RX 7800 XT", "0x00007470", "rdna-3", 16384),
        ("AMD Radeon RX 7900 XTX", "0x0000744C", "rdna-3", 16384),
    ]
    apple_models = [
        "M1", "M1 Pro", "M1 Max", "M1 Ultra",
        "M2", "M2 Pro", "M2 Max", "M2 Ultra",
        "M3", "M3 Pro", "M3 Max", "M3 Ultra",
        "M4", "M4 Pro", "M4 Max", "M4 Ultra",
    ]

    def _entry(vendor: str, model: str, dev_id: str | None, arch: str, max_tex: int) -> dict[str, Any]:
        return {
            "model": model,
            "device_id": dev_id,
            "pci_vendor_id": _PCI_VENDOR_IDS[vendor],
            "webgpu": {
                "vendor": vendor,
                "architecture": arch,
                "max_texture_2d": max_tex,
            },
        }

    return {
        "intel": [_entry("intel", m, d, a, t) for m, d, a, t in intel_specs],
        "nvidia": [_entry("nvidia", m, d, a, t) for m, d, a, t in nvidia_specs],
        "amd": [_entry("amd", m, d, a, t) for m, d, a, t in amd_specs],
        "apple": [_entry("apple", m, None, "metal-3", 16384) for m in apple_models],
    }


# ---------------------------------------------------------------------------
# 2. Public OS Voice catalogs (catalog + locale groups + profiles)
# ---------------------------------------------------------------------------


def _index_voices(catalog: list[list[Any]], base_indices: list[int]) -> dict[str, Any]:
    locales: dict[str, list[int]] = {}
    for idx, entry in enumerate(catalog):
        lang = str(entry[1])
        locales.setdefault(lang, []).append(idx)
    profiles: list[list[int]] = []
    # Base English profile + one profile per additional locale adding that locale's voices
    profiles.append(sorted(set(base_indices)))
    for lang, idxs in sorted(locales.items()):
        merged = sorted(set(base_indices + idxs))
        if merged not in profiles:
            profiles.append(merged)
    return {
        "catalog": catalog,
        "locales": locales,
        "profiles": profiles,
    }


def _build_voices() -> dict[str, dict[str, Any]]:
    win_catalog: list[list[Any]] = [
        ["Microsoft David - English (United States)", "en-US", True],
        ["Microsoft Mark - English (United States)", "en-US", True],
        ["Microsoft Zira - English (United States)", "en-US", True],
        ["Microsoft George - English (United Kingdom)", "en-GB", True],
        ["Microsoft Hazel - English (United Kingdom)", "en-GB", True],
        ["Microsoft Susan - English (United Kingdom)", "en-GB", True],
        ["Microsoft Catherine - English (Australia)", "en-AU", True],
        ["Microsoft James - English (Australia)", "en-AU", True],
        ["Microsoft Linda - English (Canada)", "en-CA", True],
        ["Microsoft Richard - English (Canada)", "en-CA", True],
        ["Microsoft Hedda - German (Germany)", "de-DE", True],
        ["Microsoft Katja - German (Germany)", "de-DE", True],
        ["Microsoft Stefan - German (Germany)", "de-DE", True],
        ["Microsoft Hortense - French (France)", "fr-FR", True],
        ["Microsoft Julie - French (France)", "fr-FR", True],
        ["Microsoft Paul - French (France)", "fr-FR", True],
        ["Microsoft Caroline - French (Canada)", "fr-CA", True],
        ["Microsoft Helena - Spanish (Spain)", "es-ES", True],
        ["Microsoft Laura - Spanish (Spain)", "es-ES", True],
        ["Microsoft Pablo - Spanish (Spain)", "es-ES", True],
        ["Microsoft Sabina - Spanish (Mexico)", "es-MX", True],
        ["Microsoft Cosimo - Italian (Italy)", "it-IT", True],
        ["Microsoft Elsa - Italian (Italy)", "it-IT", True],
        ["Microsoft Frank - Dutch (Netherlands)", "nl-NL", True],
        ["Microsoft Maria - Portuguese (Brazil)", "pt-BR", True],
        ["Microsoft Ayumi - Japanese (Japan)", "ja-JP", True],
        ["Microsoft Haruka - Japanese (Japan)", "ja-JP", True],
        ["Microsoft Ichiro - Japanese (Japan)", "ja-JP", True],
        ["Microsoft Heami - Korean (Korea)", "ko-KR", True],
        ["Microsoft Huihui - Chinese (Simplified, PRC)", "zh-CN", True],
        ["Microsoft Kangkang - Chinese (Simplified, PRC)", "zh-CN", True],
        ["Microsoft Yaoyao - Chinese (Simplified, PRC)", "zh-CN", True],
        ["Microsoft Irina - Russian (Russia)", "ru-RU", True],
        ["Microsoft Pavel - Russian (Russia)", "ru-RU", True],
        ["Microsoft Paulina - Polish (Poland)", "pl-PL", True],
        ["Microsoft Bengt - Swedish (Sweden)", "sv-SE", True],
        ["Microsoft Tolga - Turkish (Turkey)", "tr-TR", True],
        ["Microsoft Naayf - Arabic (Saudi Arabia)", "ar-SA", True],
    ]
    mac_catalog: list[list[Any]] = [
        ["Samantha", "en-US", True],
        ["Albert", "en-US", True],
        ["Fred", "en-US", True],
        ["Junior", "en-US", True],
        ["Kathy", "en-US", True],
        ["Ralph", "en-US", True],
        ["Daniel", "en-GB", True],
        ["Karen", "en-AU", True],
        ["Moira", "en-IE", True],
        ["Tessa", "en-ZA", True],
        ["Rishi", "en-IN", True],
        ["Anna", "de-DE", True],
        ["Thomas", "fr-FR", True],
        ["Amélie", "fr-CA", True],
        ["Mónica", "es-ES", True],
        ["Paulina", "es-MX", True],
        ["Alice", "it-IT", True],
        ["Ellen", "nl-BE", True],
        ["Xander", "nl-NL", True],
        ["Luciana", "pt-BR", True],
        ["Joana", "pt-PT", True],
        ["Kyoko", "ja-JP", True],
        ["Yuna", "ko-KR", True],
        ["Tingting", "zh-CN", True],
        ["Meijia", "zh-TW", True],
        ["Sinji", "zh-HK", True],
        ["Milena", "ru-RU", True],
        ["Zosia", "pl-PL", True],
        ["Alva", "sv-SE", True],
        ["Yelda", "tr-TR", True],
        ["Majed", "ar-SA", True],
    ]
    linux_catalog: list[list[Any]] = [
        ["English (America)", "en-US", True],
        ["English (Great Britain)", "en-GB", True],
        ["English (Australia)", "en-AU", True],
        ["German", "de-DE", True],
        ["French (France)", "fr-FR", True],
        ["Spanish (Spain)", "es-ES", True],
        ["Spanish (Latin America)", "es-MX", True],
        ["Italian", "it-IT", True],
        ["Dutch", "nl-NL", True],
        ["Portuguese (Brazil)", "pt-BR", True],
        ["Japanese", "ja-JP", True],
        ["Korean", "ko-KR", True],
        ["Chinese (Mandarin)", "zh-CN", True],
        ["Russian", "ru-RU", True],
        ["Polish", "pl-PL", True],
        ["Swedish", "sv-SE", True],
    ]
    return {
        "windows": _index_voices(win_catalog, [0, 1, 2]),
        "macos": _index_voices(mac_catalog, [0, 1, 2, 6, 7]),
        "linux": _index_voices(linux_catalog, [0, 1]),
    }


# ---------------------------------------------------------------------------
# 3. Comprehensive OS Font catalogs
# ---------------------------------------------------------------------------


def _build_fonts() -> dict[str, dict[str, Any]]:
    win_base = [
        "Arial", "Arial Black", "Arial Narrow", "Bahnschrift", "Calibri",
        "Calibri Light", "Cambria", "Cambria Math", "Candara", "Comic Sans MS",
        "Consolas", "Constantia", "Corbel", "Courier New", "Ebrima",
        "Franklin Gothic Medium", "Gabriola", "Gadugi", "Georgia", "Impact",
        "Ink Free", "Javanese Text", "Leelawadee UI", "Lucida Console",
        "Lucida Sans Unicode", "Malgun Gothic", "Marlett", "Microsoft Himalaya",
        "Microsoft JhengHei", "Microsoft New Tai Lue", "Microsoft PhagsPa",
        "Microsoft Sans Serif", "Microsoft Tai Le", "Microsoft YaHei",
        "Microsoft Yi Baiti", "MingLiU-ExtB", "Mongolian Baiti", "MS Gothic",
        "MS PGothic", "MS UI Gothic", "MV Boli", "Myanmar Text", "Nirmala UI",
        "Palatino Linotype", "Segoe MDL2 Assets", "Segoe Print", "Segoe Script",
        "Segoe UI", "Segoe UI Emoji", "Segoe UI Historic", "Segoe UI Symbol",
        "SimSun", "Sitka Text", "Sylfaen", "Symbol", "Tahoma",
        "Times New Roman", "Trebuchet MS", "Verdana", "Webdings", "Wingdings",
        "Yu Gothic",
    ]
    win11 = [
        "Cascadia Code", "Cascadia Mono", "Sans Serif Collection",
        "Segoe Fluent Icons", "Segoe UI Variable", "Sitka Banner",
        "Sitka Display", "Sitka Heading", "Sitka Small", "Sitka Subheading",
    ]
    win_office_core = [
        "Aptos", "Aptos Display", "Aptos Mono", "Aptos Narrow", "Aptos Serif",
        "Bierstadt", "Book Antiqua", "Bookman Old Style", "Century",
        "Century Gothic", "Garamond", "Grandview", "Seaford", "Skeena",
        "Tenorite", "Wingdings 2", "Wingdings 3",
    ]
    win_locale_packs = {
        "en": ["Segoe UI Light", "Segoe UI Semibold"],
        "de": ["Segoe UI Light", "Segoe UI Semibold"],
        "fr": ["Segoe UI Light", "Segoe UI Semibold"],
        "es": ["Segoe UI Light", "Segoe UI Semibold"],
        "it": ["Segoe UI Light", "Segoe UI Semibold"],
        "nl": ["Segoe UI Light", "Segoe UI Semibold"],
        "pt": ["Segoe UI Light", "Segoe UI Semibold"],
        "pl": ["Segoe UI Light", "Segoe UI Semibold"],
        "sv": ["Segoe UI Light", "Segoe UI Semibold"],
        "ru": ["Segoe UI Light", "Segoe UI Semibold"],
        "ja": ["Meiryo", "Meiryo UI", "MS Mincho", "MS PMincho", "Yu Mincho", "BIZ UDGothic", "BIZ UDMincho"],
        "zh": ["DengXian", "FangSong", "KaiTi", "NSimSun", "SimHei", "Microsoft YaHei UI"],
        "ko": ["Batang", "Dotum", "Gulim", "Gungsuh", "Malgun Gothic Semilight"],
        "ar": ["Aldhabi", "Andalus", "Arabic Typesetting", "Sakkal Majalla", "Simplified Arabic", "Traditional Arabic"],
        "he": ["Aharoni", "David", "FrankRuehl", "Gisha", "Levenim MT", "Miriam", "Narkisim"],
        "th": ["Angsana New", "Browallia New", "Cordia New", "DilleniaUPC", "Leelawadee"],
    }

    mac_standard = [
        "American Typewriter", "Andale Mono", "Apple Chancery", "Apple Color Emoji",
        "Apple SD Gothic Neo", "Apple Symbols", "AppleGothic", "Arial",
        "Arial Black", "Arial Hebrew", "Arial Narrow", "Arial Rounded MT Bold",
        "Avenir", "Avenir Next", "Avenir Next Condensed", "Baskerville",
        "Big Caslon", "Bodoni 72", "Bradley Hand", "Brush Script MT",
        "Chalkboard", "Chalkboard SE", "Chalkduster", "Charter", "Cochin",
        "Comic Sans MS", "Copperplate", "Courier", "Courier New", "Didot",
        "DIN Alternate", "DIN Condensed", "Futura", "Geneva", "Georgia",
        "Gill Sans", "Helvetica", "Helvetica Neue", "Herculanum", "Hoefler Text",
        "Impact", "Lucida Grande", "Marker Felt", "Menlo", "Monaco",
        "Noteworthy", "Optima", "Palatino", "Papyrus", "Phosphate",
        "PT Sans", "PT Serif", "Rockwell", "Savoye LET", "SF Compact",
        "SF Mono", "SF Pro Display", "SF Pro Rounded", "SF Pro Text",
        "SignPainter", "Skia", "Snell Roundhand", "STIXGeneral", "Tahoma",
        "Times", "Times New Roman", "Trebuchet MS", "Verdana", "Zapfino",
    ]
    mac_groups = {
        "default": ["Helvetica", "Helvetica Neue", "SF Pro Display", "SF Pro Text", "SF Mono", "Menlo", "Georgia"],
        "cjk": [
            "Hiragino Sans", "Hiragino Kaku Gothic ProN", "Hiragino Mincho ProN",
            "PingFang SC", "PingFang TC", "PingFang HK", "Heiti SC", "Heiti TC",
            "Songti SC", "AppleMyungjo", "Nanum Gothic", "YuGothic", "YuMincho",
        ],
        "regional": [
            "Geeza Pro", "Damascus", "Baghdad", "Al Nile", "Kohinoor Devanagari",
            "Kohinoor Bangla", "Thonburi", "Ayuthaya", "Kefa", "Raanana",
            "Corsiva Hebrew", "Devanagari Sangam MN", "Tamil Sangam MN",
        ],
    }

    linux_standard = [
        "Cantarell", "DejaVu Sans", "DejaVu Sans Condensed", "DejaVu Sans Mono",
        "DejaVu Serif", "Droid Sans", "Droid Sans Mono", "FreeMono", "FreeSans",
        "FreeSerif", "Liberation Mono", "Liberation Sans", "Liberation Sans Narrow",
        "Liberation Serif", "Nimbus Mono PS", "Nimbus Roman", "Nimbus Sans",
        "Noto Color Emoji", "Noto Mono", "Noto Sans", "Noto Sans Mono",
        "Noto Serif", "Ubuntu", "Ubuntu Condensed", "Ubuntu Mono",
        "URW Bookman", "URW Gothic",
    ]
    linux_locale_packs = {
        "ja": ["Noto Sans CJK JP", "Noto Serif CJK JP", "IPAGothic", "IPAMincho"],
        "zh": ["Noto Sans CJK SC", "Noto Serif CJK SC", "WenQuanYi Micro Hei"],
        "ko": ["Noto Sans CJK KR", "NanumGothic", "UnDotum"],
        "ar": ["Noto Naskh Arabic", "Noto Sans Arabic"],
    }

    return {
        "windows": {
            "base": win_base,
            "win11": win11,
            "office_core": win_office_core,
            "locale_packs": win_locale_packs,
        },
        "macos": {
            "standard": mac_standard,
            "groups": mac_groups,
        },
        "linux": {
            "standard": linux_standard,
            "locale_packs": linux_locale_packs,
        },
    }


# ---------------------------------------------------------------------------
# 4. Clean-room TextMetrics ratios (derived from standard OpenType proportions)
# ---------------------------------------------------------------------------

_PROBE_STRINGS = [
    "mmmmmmmmmmlli",
    "The quick brown fox jumps over the lazy dog",
    "0123456789",
    "MWQ@#%&",
]

# Publicly known average CSS/OpenType typographic ratios:
# (avg_char_width_ratio, ascent_ratio, descent_ratio, is_monospace)
_FONT_BASE_RATIOS: dict[str, tuple[float, float, float, bool]] = {
    "Arial": (0.518, 0.905, 0.212, False),
    "Arial Black": (0.615, 0.960, 0.240, False),
    "Arial Narrow": (0.425, 0.905, 0.212, False),
    "Avenir": (0.530, 0.920, 0.230, False),
    "Avenir Next": (0.525, 0.930, 0.235, False),
    "Bahnschrift": (0.505, 0.910, 0.220, False),
    "Calibri": (0.478, 0.750, 0.250, False),
    "Cambria": (0.492, 0.950, 0.222, False),
    "Candara": (0.486, 0.890, 0.225, False),
    "Cascadia Code": (0.585, 0.920, 0.245, True),
    "Cascadia Mono": (0.585, 0.920, 0.245, True),
    "Comic Sans MS": (0.545, 0.970, 0.290, False),
    "Consolas": (0.550, 0.743, 0.257, True),
    "Constantia": (0.495, 0.915, 0.235, False),
    "Corbel": (0.480, 0.885, 0.220, False),
    "Courier": (0.600, 0.750, 0.250, True),
    "Courier New": (0.600, 0.833, 0.300, True),
    "DejaVu Sans": (0.560, 0.928, 0.236, False),
    "DejaVu Sans Mono": (0.602, 0.928, 0.236, True),
    "DejaVu Serif": (0.552, 0.928, 0.236, False),
    "Futura": (0.510, 0.940, 0.245, False),
    "Geneva": (0.545, 0.960, 0.250, False),
    "Georgia": (0.525, 0.917, 0.219, False),
    "Helvetica": (0.520, 0.770, 0.230, False),
    "Helvetica Neue": (0.522, 0.952, 0.213, False),
    "Impact": (0.445, 0.985, 0.210, False),
    "Liberation Mono": (0.600, 0.833, 0.300, True),
    "Liberation Sans": (0.518, 0.905, 0.212, False),
    "Liberation Serif": (0.462, 0.891, 0.216, False),
    "Lucida Console": (0.602, 0.789, 0.211, True),
    "Lucida Grande": (0.555, 0.967, 0.211, False),
    "Menlo": (0.602, 0.928, 0.236, True),
    "Monaco": (0.600, 0.960, 0.250, True),
    "Noto Sans": (0.532, 0.968, 0.293, False),
    "Noto Sans Mono": (0.600, 0.968, 0.293, True),
    "Noto Serif": (0.515, 0.968, 0.293, False),
    "Palatino": (0.515, 0.900, 0.240, False),
    "Palatino Linotype": (0.518, 0.915, 0.245, False),
    "Segoe UI": (0.495, 1.079, 0.251, False),
    "Segoe UI Variable": (0.498, 1.060, 0.248, False),
    "SF Mono": (0.600, 0.945, 0.240, True),
    "SF Pro Display": (0.508, 0.952, 0.241, False),
    "SF Pro Text": (0.512, 0.952, 0.241, False),
    "Tahoma": (0.532, 1.000, 0.207, False),
    "Times": (0.458, 0.890, 0.215, False),
    "Times New Roman": (0.462, 0.891, 0.216, False),
    "Trebuchet MS": (0.512, 0.939, 0.222, False),
    "Ubuntu": (0.515, 0.932, 0.218, False),
    "Ubuntu Mono": (0.500, 0.932, 0.218, True),
    "Verdana": (0.592, 1.005, 0.210, False),
}

_OS_RASTER_FACTOR: dict[str, tuple[float, float]] = {
    # (width_scale, vertical_scale) reflecting DirectWrite / CoreText / FreeType hinting differences
    "windows": (1.000, 1.000),
    "macos": (0.992, 0.985),
    "linux": (1.008, 1.012),
}


def _char_advance_weight(ch: str, monospace: bool) -> float:
    if monospace:
        return 1.0
    if ch in "mMwW@%":
        return 1.48
    if ch in "iIljtf1|!.,:;":
        return 0.52
    if ch == " ":
        return 0.54
    if ch.isupper():
        return 1.24
    if ch.isdigit():
        return 1.04
    if ch in "#&":
        return 1.22
    return 0.96


def _compute_textmetrics_for_os(
    os_name: str,
    font_names: list[str],
    ref_px: int = 16,
) -> dict[str, Any]:
    w_scale, v_scale = _OS_RASTER_FACTOR[os_name]
    metrics: dict[str, dict[str, Any]] = {}
    selected_fonts: list[str] = []
    for name in font_names:
        if name not in _FONT_BASE_RATIOS:
            continue
        selected_fonts.append(name)
        wr, ar, dr, mono = _FONT_BASE_RATIOS[name]
        eff_w = round(wr * w_scale, 4)
        eff_a = round(ar * v_scale, 4)
        eff_d = round(dr * v_scale, 4)
        probe_widths = [
            round(sum(_char_advance_weight(c, mono) for c in s) * eff_w * ref_px, 2)
            for s in _PROBE_STRINGS
        ]
        metrics[name] = {
            "width_ratio": eff_w,
            "ascent_ratio": eff_a,
            "descent_ratio": eff_d,
            "monospace": mono,
            "probe_widths_px": probe_widths,
        }
    return {
        "fonts": selected_fonts,
        "metrics": metrics,
    }


def _build_textmetrics(fonts_table: dict[str, dict[str, Any]]) -> dict[str, Any]:
    win_candidates = sorted(
        set(fonts_table["windows"]["base"] + fonts_table["windows"]["win11"] + fonts_table["windows"]["office_core"])
    )
    mac_candidates = sorted(set(fonts_table["macos"]["standard"]))
    linux_candidates = sorted(set(fonts_table["linux"]["standard"]))
    return {
        "probe_strings": list(_PROBE_STRINGS),
        "reference_size_px": 16,
        "windows": _compute_textmetrics_for_os("windows", win_candidates),
        "macos": _compute_textmetrics_for_os("macos", mac_candidates),
        "linux": _compute_textmetrics_for_os("linux", linux_candidates),
    }


# ---------------------------------------------------------------------------
# 5 & 6. Clean-room Canvas & Audio calibration profiles
# ---------------------------------------------------------------------------


def _build_canvas() -> dict[str, dict[str, Any]]:
    return {
        "windows": {
            "rasterizer": "skia-directwrite",
            "antialiasing": "cleartype",
            "noise_amplitude": 1,
            "channel_mask": [1, 1, 1, 0],
            "pixel_delta_range": [-2, 2],
            "text_subpixel_jitter": 0.015,
            "profiles": [
                {"id": "win-d3d11-default", "noise_amplitude": 1, "pixel_delta_range": [-1, 1], "text_subpixel_jitter": 0.012, "weight": 0.70},
                {"id": "win-d3d11-cleartype", "noise_amplitude": 2, "pixel_delta_range": [-2, 2], "text_subpixel_jitter": 0.020, "weight": 0.30},
            ],
        },
        "macos": {
            "rasterizer": "skia-coregraphics",
            "antialiasing": "coregraphics-subpixel",
            "noise_amplitude": 1,
            "channel_mask": [1, 1, 1, 0],
            "pixel_delta_range": [-1, 1],
            "text_subpixel_jitter": 0.010,
            "profiles": [
                {"id": "mac-metal-retina", "noise_amplitude": 1, "pixel_delta_range": [-1, 1], "text_subpixel_jitter": 0.010, "weight": 0.80},
                {"id": "mac-metal-widegamut", "noise_amplitude": 1, "pixel_delta_range": [-2, 2], "text_subpixel_jitter": 0.014, "weight": 0.20},
            ],
        },
        "linux": {
            "rasterizer": "skia-freetype",
            "antialiasing": "freetype-lcd",
            "noise_amplitude": 1,
            "channel_mask": [1, 1, 1, 0],
            "pixel_delta_range": [-2, 2],
            "text_subpixel_jitter": 0.018,
            "profiles": [
                {"id": "linux-gl-default", "noise_amplitude": 1, "pixel_delta_range": [-1, 1], "text_subpixel_jitter": 0.015, "weight": 0.75},
                {"id": "linux-gl-lcd", "noise_amplitude": 2, "pixel_delta_range": [-2, 2], "text_subpixel_jitter": 0.022, "weight": 0.25},
            ],
        },
    }


def _build_audio() -> dict[str, dict[str, Any]]:
    return {
        "windows": {
            "backend": "wasapi",
            "sample_rate": 48000,
            "channel_count": 2,
            "base_latency": 0.01,
            "output_latency": 0.02,
            "delta_amplitude": 1.0e-7,
            "profiles": [
                {"id": "win-wasapi-48k", "sample_rate": 48000, "base_latency": 0.01, "oscillator_offset": 1.1e-7, "compressor_delta": -7.5e-8, "fft_delta": 3.0e-7, "weight": 0.75},
                {"id": "win-wasapi-44k", "sample_rate": 44100, "base_latency": 0.0116, "oscillator_offset": -8.5e-8, "compressor_delta": 6.2e-8, "fft_delta": -2.4e-7, "weight": 0.25},
            ],
        },
        "macos": {
            "backend": "coreaudio",
            "sample_rate": 48000,
            "channel_count": 2,
            "base_latency": 0.00533,
            "output_latency": 0.012,
            "delta_amplitude": 8.0e-8,
            "profiles": [
                {"id": "mac-coreaudio-48k", "sample_rate": 48000, "base_latency": 0.00533, "oscillator_offset": 7.2e-8, "compressor_delta": -4.8e-8, "fft_delta": 1.9e-7, "weight": 0.80},
                {"id": "mac-coreaudio-44k", "sample_rate": 44100, "base_latency": 0.0058, "oscillator_offset": -6.4e-8, "compressor_delta": 5.1e-8, "fft_delta": -1.6e-7, "weight": 0.20},
            ],
        },
        "linux": {
            "backend": "pipewire",
            "sample_rate": 44100,
            "channel_count": 2,
            "base_latency": 0.012,
            "output_latency": 0.025,
            "delta_amplitude": 1.2e-7,
            "profiles": [
                {"id": "linux-pipewire-48k", "sample_rate": 48000, "base_latency": 0.0107, "oscillator_offset": 1.0e-7, "compressor_delta": -8.0e-8, "fft_delta": 2.8e-7, "weight": 0.60},
                {"id": "linux-pulse-44k", "sample_rate": 44100, "base_latency": 0.0116, "oscillator_offset": -9.5e-8, "compressor_delta": 7.4e-8, "fft_delta": -2.6e-7, "weight": 0.40},
            ],
        },
    }


# ---------------------------------------------------------------------------
# 7. Media Devices (weighted per OS, including macOS air/pro groups)
# ---------------------------------------------------------------------------


def _build_media_devices() -> dict[str, dict[str, Any]]:
    mac_air = {
        "audioinput": [
            {"label": "MacBook Air Microphone (Built-in)", "weight": 0.78},
            {"label": "AirPods Pro (Bluetooth)", "weight": 0.14},
            {"label": "External Microphone (USB Audio)", "weight": 0.08},
        ],
        "audiooutput": [
            {"label": "MacBook Air Speakers (Built-in)", "weight": 0.74},
            {"label": "AirPods Pro (Bluetooth)", "weight": 0.18},
            {"label": "External Headphones (Built-in)", "weight": 0.08},
        ],
        "videoinput": [
            {"label": "FaceTime HD Camera", "weight": 0.88},
            {"label": "Studio Display Camera", "weight": 0.07},
            {"label": "Logitech Brio (USB)", "weight": 0.05},
        ],
    }
    mac_pro = {
        "audioinput": [
            {"label": "MacBook Pro Microphone (Built-in)", "weight": 0.68},
            {"label": "Studio Display Microphone", "weight": 0.14},
            {"label": "AirPods Pro (Bluetooth)", "weight": 0.12},
            {"label": "Blue Yeti Stereo Microphone (USB)", "weight": 0.06},
        ],
        "audiooutput": [
            {"label": "MacBook Pro Speakers (Built-in)", "weight": 0.62},
            {"label": "Studio Display Speakers", "weight": 0.16},
            {"label": "AirPods Pro (Bluetooth)", "weight": 0.14},
            {"label": "External Headphones (Built-in)", "weight": 0.08},
        ],
        "videoinput": [
            {"label": "FaceTime HD Camera", "weight": 0.80},
            {"label": "Studio Display Camera", "weight": 0.14},
            {"label": "Logitech C920 HD Pro Webcam", "weight": 0.06},
        ],
    }
    return {
        "windows": {
            "audioinput": [
                {"label": "Microphone (Realtek(R) Audio)", "weight": 0.42},
                {"label": "Microphone Array (Intel(R) Smart Sound Technology for Digital Microphones)", "weight": 0.26},
                {"label": "Microphone (Realtek High Definition Audio)", "weight": 0.14},
                {"label": "Headset Microphone (HyperX Cloud II Wireless)", "weight": 0.08},
                {"label": "Microphone (USB Audio Device)", "weight": 0.10},
            ],
            "audiooutput": [
                {"label": "Speakers (Realtek(R) Audio)", "weight": 0.46},
                {"label": "Speakers (Realtek High Definition Audio)", "weight": 0.18},
                {"label": "Headphones (Realtek(R) Audio)", "weight": 0.14},
                {"label": "DELL U2723QE (NVIDIA High Definition Audio)", "weight": 0.10},
                {"label": "Speakers (USB Audio Device)", "weight": 0.12},
            ],
            "videoinput": [
                {"label": "Integrated Webcam", "weight": 0.36},
                {"label": "HD User Facing", "weight": 0.24},
                {"label": "Logitech HD Pro Webcam C920", "weight": 0.22},
                {"label": "Integrated Camera", "weight": 0.18},
            ],
        },
        "macos": {
            "by_group": {
                "air": mac_air,
                "pro": mac_pro,
            },
            "audioinput": mac_pro["audioinput"] + [mac_air["audioinput"][0]],
            "audiooutput": mac_pro["audiooutput"] + [mac_air["audiooutput"][0]],
            "videoinput": mac_pro["videoinput"],
        },
        "linux": {
            "audioinput": [
                {"label": "Built-in Audio Analog Stereo", "weight": 0.48},
                {"label": "HD-Audio Generic Analog Stereo", "weight": 0.24},
                {"label": "USB Audio Device Mono", "weight": 0.16},
                {"label": "Logitech Webcam C920 Analog Stereo", "weight": 0.12},
            ],
            "audiooutput": [
                {"label": "Built-in Audio Analog Stereo", "weight": 0.50},
                {"label": "HDA Intel PCH Digital Stereo (HDMI)", "weight": 0.24},
                {"label": "USB Audio Device Analog Stereo", "weight": 0.16},
                {"label": "HD-Audio Generic Analog Stereo", "weight": 0.10},
            ],
            "videoinput": [
                {"label": "Integrated Camera (04f2:b6d9)", "weight": 0.44},
                {"label": "UVC Camera (046d:082d)", "weight": 0.30},
                {"label": "USB2.0 HD UVC WebCam", "weight": 0.26},
            ],
        },
    }


# ---------------------------------------------------------------------------
# 8-11. Battery, Network Quality, Bluetooth, Storage Quota, Client Hints
# ---------------------------------------------------------------------------


def _build_battery() -> dict[str, list[dict[str, Any]]]:
    return {
        "windows": [
            {"kind": "desktop-ac", "charging": True, "level_range": [1.0, 1.0], "charging_time": 0, "discharging_time": None, "weight": 0.52},
            {"kind": "laptop-charging", "charging": True, "level_range": [0.62, 0.99], "charging_time": 1800, "discharging_time": None, "weight": 0.24},
            {"kind": "laptop-battery", "charging": False, "level_range": [0.35, 0.94], "charging_time": None, "discharging_time": 14400, "weight": 0.24},
        ],
        "macos": [
            {"kind": "macbook-charging", "charging": True, "level_range": [0.75, 1.0], "charging_time": 1200, "discharging_time": None, "weight": 0.45},
            {"kind": "macbook-battery", "charging": False, "level_range": [0.40, 0.96], "charging_time": None, "discharging_time": 25200, "weight": 0.42},
            {"kind": "mac-desktop-ac", "charging": True, "level_range": [1.0, 1.0], "charging_time": 0, "discharging_time": None, "weight": 0.13},
        ],
        "linux": [
            {"kind": "desktop-ac", "charging": True, "level_range": [1.0, 1.0], "charging_time": 0, "discharging_time": None, "weight": 0.65},
            {"kind": "laptop-charging", "charging": True, "level_range": [0.60, 0.98], "charging_time": 2100, "discharging_time": None, "weight": 0.18},
            {"kind": "laptop-battery", "charging": False, "level_range": [0.35, 0.92], "charging_time": None, "discharging_time": 16200, "weight": 0.17},
        ],
    }


def _build_network_quality() -> dict[str, Any]:
    return {
        "profiles": [
            {"effective_type": "4g", "downlink": 10.0, "rtt": 50, "save_data": False, "weight": 0.56},
            {"effective_type": "4g", "downlink": 9.6, "rtt": 50, "save_data": False, "weight": 0.18},
            {"effective_type": "4g", "downlink": 7.5, "rtt": 100, "save_data": False, "weight": 0.14},
            {"effective_type": "4g", "downlink": 5.2, "rtt": 100, "save_data": False, "weight": 0.08},
            {"effective_type": "3g", "downlink": 1.8, "rtt": 150, "save_data": False, "weight": 0.04},
        ],
    }


def _build_bluetooth() -> dict[str, dict[str, Any]]:
    return {
        "windows": {
            "availability_rate": 0.74,
            "adapters": [
                "Intel(R) Wireless Bluetooth(R)",
                "Realtek Bluetooth 5.3 Adapter",
                "MediaTek Bluetooth Adapter",
                "Qualcomm QCA61x4A Bluetooth",
            ],
        },
        "macos": {
            "availability_rate": 0.98,
            "adapters": [
                "Apple Bluetooth Controller",
            ],
        },
        "linux": {
            "availability_rate": 0.55,
            "adapters": [
                "Intel Corp. AX201 Bluetooth",
                "Intel Corp. AX210 Bluetooth",
                "Realtek Semiconductor Corp. Bluetooth Radio",
            ],
        },
    }


def _build_storage_quota() -> dict[str, list[dict[str, Any]]]:
    gib = 1024 * 1024 * 1024
    return {
        "windows": [
            {"tier": "256GB", "quota_bytes": int(153 * gib), "usage_ratio_range": [0.001, 0.015], "weight": 0.22},
            {"tier": "512GB", "quota_bytes": int(307 * gib), "usage_ratio_range": [0.001, 0.012], "weight": 0.44},
            {"tier": "1TB", "quota_bytes": int(614 * gib), "usage_ratio_range": [0.0005, 0.008], "weight": 0.26},
            {"tier": "2TB", "quota_bytes": int(1228 * gib), "usage_ratio_range": [0.0003, 0.005], "weight": 0.08},
        ],
        "macos": [
            {"tier": "256GB", "quota_bytes": int(148 * gib), "usage_ratio_range": [0.001, 0.012], "weight": 0.25},
            {"tier": "512GB", "quota_bytes": int(298 * gib), "usage_ratio_range": [0.001, 0.010], "weight": 0.45},
            {"tier": "1TB", "quota_bytes": int(598 * gib), "usage_ratio_range": [0.0005, 0.007], "weight": 0.22},
            {"tier": "2TB", "quota_bytes": int(1196 * gib), "usage_ratio_range": [0.0003, 0.005], "weight": 0.08},
        ],
        "linux": [
            {"tier": "256GB", "quota_bytes": int(150 * gib), "usage_ratio_range": [0.001, 0.010], "weight": 0.25},
            {"tier": "512GB", "quota_bytes": int(302 * gib), "usage_ratio_range": [0.001, 0.009], "weight": 0.45},
            {"tier": "1TB", "quota_bytes": int(608 * gib), "usage_ratio_range": [0.0005, 0.006], "weight": 0.30},
        ],
    }


def _build_client_hints(major: int, full_version: str) -> dict[str, dict[str, Any]]:
    brands = [
        {"brand": "Chromium", "version": str(major)},
        {"brand": "Not-A.Brand", "version": "24"},
        {"brand": "Google Chrome", "version": str(major)},
    ]
    full_list = [
        {"brand": "Chromium", "version": full_version},
        {"brand": "Not-A.Brand", "version": "24.0.0.0"},
        {"brand": "Google Chrome", "version": full_version},
    ]
    return {
        "windows": {
            "platform": "Windows",
            "platform_versions": ["10.0.0", "15.0.0", "19.0.0"],
            "architecture": "x86",
            "bitness": "64",
            "mobile": False,
            "model": "",
            "wow64": False,
            "brands": brands,
            "full_version_list": full_list,
        },
        "macos": {
            "platform": "macOS",
            "platform_versions": ["14.6.1", "15.1.0", "15.3.1"],
            "architecture": "arm",
            "bitness": "64",
            "mobile": False,
            "model": "",
            "wow64": False,
            "brands": brands,
            "full_version_list": full_list,
        },
        "linux": {
            "platform": "Linux",
            "platform_versions": ["6.6.0", "6.8.0", "6.11.0"],
            "architecture": "x86",
            "bitness": "64",
            "mobile": False,
            "model": "",
            "wow64": False,
            "brands": brands,
            "full_version_list": full_list,
        },
    }


def _build_locale_profiles() -> list[dict[str, Any]]:
    return [
        {"locale": "en-US", "languages": ["en-US", "en"], "timezone": "America/New_York"},
        {"locale": "en-US", "languages": ["en-US", "en"], "timezone": "America/Chicago"},
        {"locale": "en-US", "languages": ["en-US", "en"], "timezone": "America/Denver"},
        {"locale": "en-US", "languages": ["en-US", "en"], "timezone": "America/Los_Angeles"},
        {"locale": "en-GB", "languages": ["en-GB", "en"], "timezone": "Europe/London"},
        {"locale": "en-CA", "languages": ["en-CA", "en"], "timezone": "America/Toronto"},
        {"locale": "en-AU", "languages": ["en-AU", "en"], "timezone": "Australia/Sydney"},
        {"locale": "de-DE", "languages": ["de-DE", "de", "en"], "timezone": "Europe/Berlin"},
        {"locale": "fr-FR", "languages": ["fr-FR", "fr", "en"], "timezone": "Europe/Paris"},
        {"locale": "es-ES", "languages": ["es-ES", "es", "en"], "timezone": "Europe/Madrid"},
        {"locale": "it-IT", "languages": ["it-IT", "it", "en"], "timezone": "Europe/Rome"},
        {"locale": "nl-NL", "languages": ["nl-NL", "nl", "en"], "timezone": "Europe/Amsterdam"},
        {"locale": "pl-PL", "languages": ["pl-PL", "pl", "en"], "timezone": "Europe/Warsaw"},
        {"locale": "sv-SE", "languages": ["sv-SE", "sv", "en"], "timezone": "Europe/Stockholm"},
        {"locale": "pt-BR", "languages": ["pt-BR", "pt", "en"], "timezone": "America/Sao_Paulo"},
        {"locale": "ja-JP", "languages": ["ja-JP", "ja", "en"], "timezone": "Asia/Tokyo"},
        {"locale": "ko-KR", "languages": ["ko-KR", "ko", "en"], "timezone": "Asia/Seoul"},
    ]


# ---------------------------------------------------------------------------
# Full Dataset Generation
# ---------------------------------------------------------------------------


def generate_open_dataset(
    *,
    major_version: int = DEFAULT_MAJOR_VERSION,
    full_version: str = DEFAULT_FULL_VERSION,
) -> dict[str, Any]:
    """Deterministically generate the full clean-room schema v2 open dataset."""
    gpus = _build_gpus()
    voices = _build_voices()
    fonts = _build_fonts()
    textmetrics = _build_textmetrics(fonts)
    canvas = _build_canvas()
    audio = _build_audio()
    media_devices = _build_media_devices()
    battery = _build_battery()
    network_quality = _build_network_quality()
    bluetooth = _build_bluetooth()
    storage_quota = _build_storage_quota()
    client_hints = _build_client_hints(major_version, full_version)
    locale_profiles = _build_locale_profiles()

    tables: dict[str, Any] = {
        "gpus": gpus,
        "voices": voices,
        "fonts": fonts,
        "textmetrics": textmetrics,
        "canvas": canvas,
        "audio": audio,
        "media_devices": media_devices,
        "battery": battery,
        "network_quality": network_quality,
        "bluetooth": bluetooth,
        "storage_quota": storage_quota,
        "client_hints": client_hints,
    }

    def _flat_voices(os_name: str) -> list[dict[str, Any]]:
        return [
            {"name": row[0], "lang": row[1], "local": bool(row[2])}
            for row in voices[os_name]["catalog"]
        ]

    platforms: dict[str, dict[str, Any]] = {
        "windows": {
            "major_version": major_version,
            "user_agent": (
                f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{major_version}.0.0.0 Safari/537.36"
            ),
            "navigator_platform": "Win32",
            "screens": [
                [1920, 1080, 1],
                [1920, 1080, 1.25],
                [1920, 1200, 1],
                [2560, 1440, 1],
                [2560, 1440, 1.25],
                [3440, 1440, 1],
                [3840, 2160, 1.5],
                [1600, 900, 1],
                [1366, 768, 1],
            ],
            "taskbar_heights": [40, 48],
            "dprs": [1, 1.25, 1.5],
            "hardware_concurrency": [4, 6, 8, 12, 16, 20, 24],
            "device_memory": [4, 8, 16, 32],
            "gpus": {
                "intel": gpus["intel"],
                "nvidia": gpus["nvidia"],
                "amd": gpus["amd"],
            },
            "gpu_vendor_weights": {"intel": 0.48, "nvidia": 0.38, "amd": 0.14},
            "fonts": list(fonts["windows"]["base"]),
            "voices": _flat_voices("windows"),
            "locale_profiles": list(locale_profiles),
            "client_hints": client_hints["windows"],
        },
        "macos": {
            "major_version": major_version,
            "user_agent": (
                f"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{major_version}.0.0.0 Safari/537.36"
            ),
            "navigator_platform": "MacIntel",
            "screens": [
                [1440, 900, 2],
                [1470, 956, 2],
                [1512, 982, 2],
                [1680, 1050, 2],
                [1728, 1117, 2],
                [2048, 1280, 2],
                [2560, 1440, 2],
                [2560, 1600, 2],
            ],
            "taskbar_heights": [25, 30, 37],
            "dprs": [2],
            "hardware_concurrency": [8, 10, 12, 14, 16, 18, 24],
            "device_memory": [8, 16, 24, 32],
            "gpus": {
                "apple": gpus["apple"],
            },
            "gpu_vendor_weights": {"apple": 1.0},
            "fonts": list(fonts["macos"]["standard"]),
            "voices": _flat_voices("macos"),
            "locale_profiles": list(locale_profiles),
            "client_hints": client_hints["macos"],
        },
        "linux": {
            "major_version": major_version,
            "user_agent": (
                f"Mozilla/5.0 (X11; Linux x86_64) "
                f"AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{major_version}.0.0.0 Safari/537.36"
            ),
            "navigator_platform": "Linux x86_64",
            "screens": [
                [1920, 1080, 1],
                [1920, 1200, 1],
                [2560, 1440, 1],
                [3840, 2160, 2],
                [1600, 900, 1],
            ],
            "taskbar_heights": [0, 28, 36],
            "dprs": [1, 2],
            "hardware_concurrency": [4, 8, 12, 16, 24],
            "device_memory": [4, 8, 16, 32],
            "gpus": {
                "intel": gpus["intel"],
                "nvidia": gpus["nvidia"],
                "amd": gpus["amd"],
            },
            "gpu_vendor_weights": {"intel": 0.42, "nvidia": 0.38, "amd": 0.20},
            "fonts": list(fonts["linux"]["standard"]),
            "voices": _flat_voices("linux"),
            "locale_profiles": list(locale_profiles),
            "client_hints": client_hints["linux"],
        },
    }

    dataset: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generator": "cloakbrowser_open.dataset_gen",
        "note": (
            "Original clean-room open-source persona and calibration dataset. "
            "All values are derived from public hardware/OS catalogs and standard "
            "OpenType proportions, never copied from any vendor table."
        ),
        "tables": tables,
        "platforms": platforms,
    }
    return dataset


# ---------------------------------------------------------------------------
# Dataset Validation (schema + cross-table coherence)
# ---------------------------------------------------------------------------

_HEX_PCI_RE = re.compile(r"^0x[0-9A-Fa-f]{4,8}$")
_BCP47_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}$")
_IANA_TZ_RE = re.compile(r"^[A-Za-z_]+/[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)?$")

_COUNTRY_TZ_PREFIX: dict[str, tuple[str, ...]] = {
    "US": ("America/", "Pacific/Honolulu"),
    "CA": ("America/",),
    "BR": ("America/",),
    "MX": ("America/",),
    "GB": ("Europe/London",),
    "DE": ("Europe/Berlin",),
    "FR": ("Europe/Paris",),
    "ES": ("Europe/Madrid",),
    "IT": ("Europe/Rome",),
    "NL": ("Europe/Amsterdam",),
    "PL": ("Europe/Warsaw",),
    "SE": ("Europe/Stockholm",),
    "AU": ("Australia/",),
    "JP": ("Asia/Tokyo",),
    "KR": ("Asia/Seoul",),
    "CN": ("Asia/Shanghai",),
}

_EXPECTED_CH_PLATFORM = {
    "windows": "Windows",
    "macos": "macOS",
    "linux": "Linux",
}


def validate_open_dataset(
    dataset: dict[str, Any],
    *,
    raise_on_error: bool = True,
) -> list[str]:
    """Validate schema structure and cross-table coherence of *dataset*.

    Returns an empty list on success; raises ``ValueError`` (when
    ``raise_on_error=True``) or returns the list of error strings on failure.
    """
    errors: list[str] = []
    if not isinstance(dataset, dict):
        errors.append("dataset root must be a JSON object")
        if raise_on_error:
            raise ValueError("; ".join(errors))
        return errors

    ver = dataset.get("schema_version")
    if ver not in (1, 2):
        errors.append(f"unsupported schema_version: {ver!r}")

    platforms = dataset.get("platforms")
    if not isinstance(platforms, dict):
        errors.append("missing or invalid 'platforms' mapping")
        platforms = {}
    else:
        for os_name in REQUIRED_PLATFORMS:
            if os_name not in platforms:
                errors.append(f"missing required platform: {os_name}")

    # Validate v2 tables when present (required for schema_version == 2).
    tables = dataset.get("tables")
    if ver == 2:
        if not isinstance(tables, dict):
            errors.append("schema_version 2 requires a 'tables' mapping")
            tables = {}
        else:
            for domain in REQUIRED_TABLE_DOMAINS:
                if domain not in tables or not tables[domain]:
                    errors.append(f"missing or empty table domain: {domain}")

            # 1. GPUs: count >= 45, valid PCI hex IDs, vendor <-> WebGPU arch coherence
            gpus = tables.get("gpus")
            if isinstance(gpus, dict):
                total_gpus = 0
                for vendor in ("intel", "nvidia", "amd", "apple"):
                    entries = gpus.get(vendor)
                    if not isinstance(entries, list) or not entries:
                        errors.append(f"tables.gpus.{vendor} must be a non-empty list")
                        continue
                    total_gpus += len(entries)
                    for idx, item in enumerate(entries):
                        if not isinstance(item, dict):
                            errors.append(f"tables.gpus.{vendor}[{idx}] must be an object")
                            continue
                        if not item.get("model"):
                            errors.append(f"tables.gpus.{vendor}[{idx}] missing model")
                        pci_vid = str(item.get("pci_vendor_id") or "")
                        if not _HEX_PCI_RE.match(pci_vid):
                            errors.append(f"tables.gpus.{vendor}[{idx}] invalid pci_vendor_id: {pci_vid!r}")
                        elif pci_vid.upper() != _PCI_VENDOR_IDS[vendor].upper():
                            errors.append(
                                f"tables.gpus.{vendor}[{idx}] pci_vendor_id {pci_vid} != {_PCI_VENDOR_IDS[vendor]}"
                            )
                        dev_id = item.get("device_id")
                        if vendor != "apple":
                            if not isinstance(dev_id, str) or not _HEX_PCI_RE.match(dev_id):
                                errors.append(f"tables.gpus.{vendor}[{idx}] invalid hex device_id: {dev_id!r}")
                        wg = item.get("webgpu")
                        if not isinstance(wg, dict):
                            errors.append(f"tables.gpus.{vendor}[{idx}] missing webgpu metadata")
                        else:
                            if wg.get("vendor") != vendor:
                                errors.append(
                                    f"tables.gpus.{vendor}[{idx}] webgpu.vendor {wg.get('vendor')!r} != {vendor!r}"
                                )
                            arch = wg.get("architecture")
                            if arch not in _ALLOWED_WEBGPU_ARCH[vendor]:
                                errors.append(
                                    f"tables.gpus.{vendor}[{idx}] incoherent webgpu.architecture {arch!r} for {vendor}"
                                )
                            max_tex = wg.get("max_texture_2d")
                            if not isinstance(max_tex, int) or max_tex < 8192:
                                errors.append(f"tables.gpus.{vendor}[{idx}] invalid max_texture_2d: {max_tex!r}")
                if total_gpus < 45:
                    errors.append(f"tables.gpus must contain at least 45 GPUs, found {total_gpus}")

            # 2. Voices: non-empty per OS, valid [name, lang, local] & in-bounds profile indices
            voices = tables.get("voices")
            if isinstance(voices, dict):
                for os_name in REQUIRED_PLATFORMS:
                    vc = voices.get(os_name)
                    if not isinstance(vc, dict):
                        errors.append(f"tables.voices.{os_name} missing")
                        continue
                    cat = vc.get("catalog")
                    if not isinstance(cat, list) or not cat:
                        errors.append(f"tables.voices.{os_name}.catalog empty")
                        continue
                    for idx, row in enumerate(cat):
                        if not (isinstance(row, list) and len(row) == 3 and isinstance(row[0], str) and row[0] and isinstance(row[1], str) and isinstance(row[2], bool)):
                            errors.append(f"tables.voices.{os_name}.catalog[{idx}] invalid shape")
                    for grp_name in ("locales", "profiles"):
                        grp = vc.get(grp_name)
                        if not grp:
                            errors.append(f"tables.voices.{os_name}.{grp_name} empty")
                        elif isinstance(grp, dict):
                            for loc, idxs in grp.items():
                                for i in idxs:
                                    if not (isinstance(i, int) and 0 <= i < len(cat)):
                                        errors.append(f"tables.voices.{os_name}.locales[{loc}] out-of-bounds index {i}")
                        elif isinstance(grp, list):
                            for p_i, idxs in enumerate(grp):
                                for i in idxs:
                                    if not (isinstance(i, int) and 0 <= i < len(cat)):
                                        errors.append(f"tables.voices.{os_name}.profiles[{p_i}] out-of-bounds index {i}")

            # 3. Fonts
            fonts = tables.get("fonts")
            if isinstance(fonts, dict):
                for key in ("base", "win11", "office_core", "locale_packs"):
                    if not (fonts.get("windows") or {}).get(key):
                        errors.append(f"tables.fonts.windows.{key} missing or empty")
                if not (fonts.get("macos") or {}).get("standard"):
                    errors.append("tables.fonts.macos.standard missing or empty")
                mac_groups = (fonts.get("macos") or {}).get("groups") or {}
                for grp in ("default", "cjk", "regional"):
                    if not mac_groups.get(grp):
                        errors.append(f"tables.fonts.macos.groups.{grp} missing or empty")
                if not (fonts.get("linux") or {}).get("standard"):
                    errors.append("tables.fonts.linux.standard missing or empty")

            # 4. TextMetrics
            tm = tables.get("textmetrics")
            if isinstance(tm, dict):
                probes = tm.get("probe_strings") or []
                if not probes:
                    errors.append("tables.textmetrics.probe_strings empty")
                for os_name in REQUIRED_PLATFORMS:
                    os_tm = tm.get(os_name)
                    if not isinstance(os_tm, dict) or not os_tm.get("fonts") or not os_tm.get("metrics"):
                        errors.append(f"tables.textmetrics.{os_name} missing fonts or metrics")
                        continue
                    for fname in os_tm["fonts"]:
                        m = os_tm["metrics"].get(fname)
                        if not isinstance(m, dict):
                            errors.append(f"tables.textmetrics.{os_name}.metrics missing {fname}")
                            continue
                        if not (m.get("width_ratio", 0) > 0 and m.get("ascent_ratio", 0) > 0 and m.get("descent_ratio", 0) > 0):
                            errors.append(f"tables.textmetrics.{os_name}.metrics[{fname}] non-positive ratios")
                        pwidths = m.get("probe_widths_px") or []
                        if len(pwidths) != len(probes) or any(w <= 0 for w in pwidths):
                            errors.append(f"tables.textmetrics.{os_name}.metrics[{fname}] invalid probe_widths_px")

            # 5 & 6. Canvas & Audio
            for domain in ("canvas", "audio"):
                dom = tables.get(domain)
                if isinstance(dom, dict):
                    for os_name in REQUIRED_PLATFORMS:
                        entry = dom.get(os_name)
                        if not isinstance(entry, dict) or not entry.get("profiles"):
                            errors.append(f"tables.{domain}.{os_name} missing profiles")

            # 7. Media devices
            md = tables.get("media_devices")
            if isinstance(md, dict):
                for os_name in REQUIRED_PLATFORMS:
                    os_md = md.get(os_name)
                    if not isinstance(os_md, dict):
                        errors.append(f"tables.media_devices.{os_name} missing")
                        continue
                    for kind in ("audioinput", "audiooutput", "videoinput"):
                        items = os_md.get(kind)
                        if not isinstance(items, list) or not items:
                            errors.append(f"tables.media_devices.{os_name}.{kind} empty")
                        elif any(not it.get("label") or float(it.get("weight", 0)) <= 0 for it in items):
                            errors.append(f"tables.media_devices.{os_name}.{kind} has invalid entry")
                by_group = (md.get("macos") or {}).get("by_group") or {}
                for grp in ("air", "pro"):
                    if grp not in by_group:
                        errors.append(f"tables.media_devices.macos.by_group missing {grp!r}")
                    else:
                        for kind in ("audioinput", "audiooutput", "videoinput"):
                            if not by_group[grp].get(kind):
                                errors.append(f"tables.media_devices.macos.by_group.{grp}.{kind} empty")

            # 8-11. Battery, Network, Bluetooth, Storage, Client Hints
            bat = tables.get("battery")
            if isinstance(bat, dict):
                for os_name in REQUIRED_PLATFORMS:
                    items = bat.get(os_name)
                    if not isinstance(items, list) or not items:
                        errors.append(f"tables.battery.{os_name} empty")
                    else:
                        for it in items:
                            lo, hi = it.get("level_range", (-1, -1))
                            if not (0.0 <= lo <= hi <= 1.0):
                                errors.append(f"tables.battery.{os_name} invalid level_range: {(lo, hi)}")
            nq = tables.get("network_quality")
            if not isinstance(nq, dict) or not nq.get("profiles"):
                errors.append("tables.network_quality.profiles empty")
            bt = tables.get("bluetooth")
            if isinstance(bt, dict):
                for os_name in REQUIRED_PLATFORMS:
                    entry = bt.get(os_name) or {}
                    rate = entry.get("availability_rate", -1)
                    if not (0.0 <= rate <= 1.0) or not entry.get("adapters"):
                        errors.append(f"tables.bluetooth.{os_name} invalid")
            sq = tables.get("storage_quota")
            if isinstance(sq, dict):
                for os_name in REQUIRED_PLATFORMS:
                    items = sq.get(os_name) or []
                    if not items or any(int(it.get("quota_bytes", 0)) <= 0 for it in items):
                        errors.append(f"tables.storage_quota.{os_name} invalid")
            ch = tables.get("client_hints")
            if isinstance(ch, dict):
                for os_name in REQUIRED_PLATFORMS:
                    entry = ch.get(os_name) or {}
                    if entry.get("platform") != _EXPECTED_CH_PLATFORM[os_name]:
                        errors.append(
                            f"tables.client_hints.{os_name}.platform {entry.get('platform')!r} "
                            f"!= {_EXPECTED_CH_PLATFORM[os_name]!r}"
                        )

    # Validate each platform section (v1 & v2)
    for os_name, p in platforms.items():
        if os_name not in REQUIRED_PLATFORMS:
            continue
        for req in (
            "user_agent", "navigator_platform", "screens", "taskbar_heights",
            "dprs", "hardware_concurrency", "device_memory", "gpus",
            "fonts", "voices", "locale_profiles",
        ):
            if not p.get(req):
                errors.append(f"platforms.{os_name}.{req} missing or empty")

        # GPU weights reference real GPU vendor keys
        weights = p.get("gpu_vendor_weights") or {}
        p_gpus = p.get("gpus") or {}
        if weights:
            if sum(float(v) for v in weights.values()) <= 0:
                errors.append(f"platforms.{os_name}.gpu_vendor_weights sum <= 0")
            for vk in weights:
                if vk not in p_gpus or not p_gpus[vk]:
                    errors.append(f"platforms.{os_name}.gpu_vendor_weights references missing vendor {vk!r}")

        # Locale <-> timezone <-> languages coherence
        for idx, lp in enumerate(p.get("locale_profiles") or ()):
            loc = str(lp.get("locale") or "")
            tz = str(lp.get("timezone") or "")
            langs = lp.get("languages") or []
            if not _BCP47_RE.match(loc):
                errors.append(f"platforms.{os_name}.locale_profiles[{idx}] invalid locale {loc!r}")
                continue
            if not _IANA_TZ_RE.match(tz):
                errors.append(f"platforms.{os_name}.locale_profiles[{idx}] invalid timezone {tz!r}")
            if not langs or langs[0] != loc:
                errors.append(
                    f"platforms.{os_name}.locale_profiles[{idx}] languages[0] must equal locale {loc!r}"
                )
            base_lang, country = loc.split("-", 1)
            if len(langs) >= 2 and langs[1] != base_lang:
                errors.append(
                    f"platforms.{os_name}.locale_profiles[{idx}] languages[1] {langs[1]!r} != base {base_lang!r}"
                )
            allowed_prefixes = _COUNTRY_TZ_PREFIX.get(country)
            if allowed_prefixes and not any(tz.startswith(pref) for pref in allowed_prefixes):
                errors.append(
                    f"platforms.{os_name}.locale_profiles[{idx}] timezone {tz!r} incoherent with locale {loc!r}"
                )

    if errors and raise_on_error:
        raise ValueError("invalid open persona dataset:\n- " + "\n- ".join(errors))
    return errors


def dataset_digest(dataset: dict[str, Any]) -> str:
    """Return a deterministic SHA-256 hex digest of the canonical JSON dataset."""
    raw = json.dumps(dataset, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def write_open_dataset(
    output_path: str | Path | None = None,
    *,
    major_version: int = DEFAULT_MAJOR_VERSION,
    full_version: str = DEFAULT_FULL_VERSION,
) -> Path:
    """Generate, validate, and write the open persona dataset JSON to *output_path*."""
    dataset = generate_open_dataset(major_version=major_version, full_version=full_version)
    validate_open_dataset(dataset, raise_on_error=True)
    target = Path(output_path) if output_path is not None else DEFAULT_OUTPUT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(dataset, indent=2, ensure_ascii=False) + "\n"
    target.write_text(text, encoding="utf-8")
    return target


def main() -> int:
    path = write_open_dataset()
    data = json.loads(path.read_text(encoding="utf-8"))
    gpu_count = sum(len(v) for v in data["tables"]["gpus"].values())
    print(
        f"wrote {path} (schema v{data['schema_version']}, "
        f"{gpu_count} GPUs, {len(data['tables'])} table domains, "
        f"sha256={dataset_digest(data)[:16]})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
