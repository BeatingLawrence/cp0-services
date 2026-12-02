# Release 0.2.3: local verification — 2026-12-02

Environment: macOS ARM64, Python 3.13, Pillow 13.0.0, native dpkg-deb 1.23.12.

- Unit tests: 50 passed, 0 skipped.
- Active store manifest passes the official metadata policy, blob
  `4a1b97327091e321a96678310f6ff5f09e10b306`.
- Nine listing illustrations and three icons across the projects were inspected;
  screenshots are 320x170 and icons are 256x256 PNGs.
- Titles and share codes were checked against the public catalog during preparation.
- Generated images use demo data or simulated hardware and remain outside Git.
- Existing GitHub initialization was merged; original release tags are unchanged.
- Workflow YAML syntax was checked locally; Linux CI runs after the GitHub push.

The isolated Debian migration test is included in the release workflow and
still needs its Linux CI result. The package uses existing sudo authorization
and retires only its former package-owned rule with remove-on-upgrade metadata.

No local test establishes device operation. First AppStore approval requires a
real-device demonstration video. See [release notes](RELEASE_NOTES.md).
