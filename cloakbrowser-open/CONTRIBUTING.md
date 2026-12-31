# Contributing

Thanks for helping build a clean-room open-source implementation.

## Rules

1. **No vendor binaries, vendor persona data, or vendor source code.** Do not
   commit `chrome`, `chrome.orig`, decrypted persona JSON, or copied vendor
   patches/code. Tests that need a binary use `CLOAKBROWSER_ORIG` and skip when
   it is unset.
2. **No license keys or personal data.** Do not commit `purchased_license_key*`,
   profiles, netlogs, or real license keys (the dummy `cb_0011...` test value is
   fine in docs/tests).
3. **Original code only.** For `chromium/` patches, write clean-room diffs from
   specifications against ungoogled-chromium; see `docs/clean-room-roadmap.md`.
4. **Run the tests:** `python3 -m unittest discover -s tests -v`. Optional
   integration: set `CLOAKBROWSER_ORIG=/path/to/chrome.orig` (takes a few
   seconds for pure-Python table decryption).
5. **Style:** stdlib-only runtime code; keep Docker/shell POSIX-sh; update docs
   and CHANGELOG for behavior changes.
