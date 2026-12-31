# Legal and clean-room notes

This repository (`cloakbrowser-open`) is original MIT-licensed code written for
this project. It contains:

* no CloakBrowser binary or vendor source code;
* no vendor license keys;
* no decrypted vendor persona data (the table tool only decrypts a blob from a
  binary path you supply at runtime, and writes output only if you ask);
* no vendor endpoints or telemetry.

## Using the offline patcher

The patcher in this repository modifies a copy of the CloakBrowser 159 Linux
binary that you supply. The vendor's `BINARY-LICENSE.md` states restrictions on
redistributing, reverse engineering, and modifying their binary (except to the
extent applicable law permits). If you choose to use the offline patcher, use
it only on a binary you are legally entitled to modify in your jurisdiction,
and do not redistribute the patched binary or vendor assets. This project does
not grant any rights to vendor binaries or data.

## Clean-room path

The long-term goal in `docs/clean-room-roadmap.md` is a fully open-source
implementation built from Chromium / ungoogled-chromium source plus original
code, an original persona dataset, and the MIT launcher/Docker tooling in this
repository. That path avoids vendor binaries and vendor data entirely.

## Third-party names

CloakBrowser, Chromium, and other names are trademarks of their respective
owners. This project is not affiliated with or endorsed by CloakHQ.

Nothing in this document is legal advice; consult counsel for your use case.
