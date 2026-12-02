# Local verification — 2026-12-02

Environment: macOS ARM64, Python 3.13, Pillow 13.0.0, NumPy 2.5.5 for Voice FX.

## Release source history

Verified **3** original archives against their separate tagged import commits.
Every source file matched byte for byte and every original archive SHA-256
matched its import commit message. No existing commit or release tag was changed.
See [source-history.json](source-history.json) for the full import record.

## Automated checks

`python3 -m unittest discover -s tests -v`: **45 passed**, **0 skipped**.

## Debian package inspection

Built the current package with `python3 build_deb.py`. Independently read the
Debian archive with the system `ar` utility and inspected both tar members:

- Debian 2.0 marker, package name, version, architecture and maintainer match.
- Installed application source bytes match the working source files.
- The APPLaunch desktop entry points to the installed executable.
- MIT license is included; files have root ownership and expected modes.
- A second build refuses to overwrite an existing output.
- A build into another output directory produces identical bytes.
- Preserved original archives, packages and previews retain their checksums.

The reports and current package hashes are in ignored `build/verification.json`
and `build/store-path-check.json`. Package contents were inspected without
installing or executing them. `dpkg-deb` is not installed here; this is not the
full official store submission preflight.

## Store install paths

The official `install_path_issue` function from `CardputerZero/packages`, blob
`f2e27e99f7968260cd4076874d0b8d3daf7abd12`, was applied to every non-directory
member of the package data tar.

**Blocked:** `etc/sudoers.d/cp0-services` fails the current store path policy.

## Remaining release work

No device test, store upload, remote repository creation or publication occurred.
Store metadata is a draft; listing images, a real-device demonstration, naming
availability and final release review remain necessary. See
[PUBLISHING.md](PUBLISHING.md) for the project-specific release conditions.
