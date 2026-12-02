# Verified source history

Each original release is represented by a separate commit and version tag.
All archived source files were compared byte for byte with their tagged Git
trees. Every archive SHA-256 also matches its import commit message. Existing
commits and tags were retained. Packages and generated previews are not source
history.

| Release | Tag | Import commit | Original archive |
| --- | --- | --- | --- |
| 0.1.0 | `v0.1.0` | `06bb448` | `Services-0.1.0.zip` |
| 0.2.0 | `v0.2.0` | `ddd3c70` | `Services-0.2.0.zip` |
| 0.2.1 | `v0.2.1` | `2a5b03a` | `Services-0.2.1.zip` |

The full commit IDs and checksums are in [source-history.json](source-history.json).
Original ZIPs are preserved outside this repository in
`../release-archives/Services/` (relative to the project root).

## Releases developed directly in Git

Version 0.2.2 (`v0.2.2`) removes automatic sudoers installation and retires the
old package-owned rule through Debian conffile metadata. Its changes are recorded
in Git after the imported snapshots; no release ZIP was created.

## Public release preparation 0.2.3

Version 0.2.3 (`v0.2.3`) adds the public source URL, active store manifest,
reproducible listing assets and the GitHub release workflow. The initial GitHub
license commit was merged without replacing the existing local release history.
The prior version tags retain their original commits.
