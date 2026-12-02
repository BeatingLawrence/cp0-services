# Services 0.2.2 verification — 2026-12-02

Environment: macOS ARM64, Python 3.13 and Pillow 13.0.0.

## Automated checks

`python3 -m unittest discover -s tests -v`: **50 passed**, **0 skipped**.
The added checks verify that the package installs no sudoers policy or maintainer
scripts, retains its root-owned validating helper and isolated source files,
marks only the old package rule for retirement, protects existing outputs and
does not fall back to direct control after sudo refuses an action.

## Debian package inspection

Built `build/cp0-services_0.2.2_all.deb` with the portable builder. Independently
read its Debian ar members and tar archives using the system `ar` utility:

- Debian 2.0 marker, package metadata and installed source bytes match.
- There are no installed files under `/etc/`.
- The control archive contains only `control` and `conffiles`; no setup scripts.
- `conffiles` contains `remove-on-upgrade /etc/sudoers.d/cp0-services`.
- `Pre-Depends: dpkg (>= 1.20.6)` declares the required format support.
- The package-scoped helper remains executable and owned by root.
- The previous release packages and source archives are preserved.

Current package hashes and reports are in ignored `build/verification.json`
and `build/store-path-check.json`.

## Store install paths

The official `install_path_issue` function from `CardputerZero/packages`, blob
`f2e27e99f7968260cd4076874d0b8d3daf7abd12`, was applied to every installed file.
**Passed:** no rejected installation paths. The old 0.2.1 sudoers path rejection
is resolved. No maintainer script creates or edits sudoers policy.

This checks the known package-path issue, not the complete store submission
process, listing metadata or actual device operation.

## Upgrade migration

The retirement marker uses Debian's documented
[remove-on-upgrade conffile flag](https://manpages.debian.org/trixie/dpkg-dev/deb-conffiles.5.en.html).
The [upstream dpkg migration tests](https://github.com/guillemj/dpkg/blob/main/tests/t-conffile-declarative-removal/Makefile)
confirm removal of unchanged files and backup of modified files as `.dpkg-old`.

`tests/test_package_upgrade.sh` adds independent fresh-install, unchanged-rule
upgrade and modified-rule upgrade scenarios while checking that a separately
managed local policy survives. Shell syntax validation passed. Runtime execution
could not be completed here: the Docker daemon was unavailable after startup.
The test must still run in a disposable Debian environment. No package was
installed on the user's computer or Cardputer Zero.

## Release source history

The three original ZIP snapshots and existing release tags are unchanged; their
source files and checksums were verified previously. Version 0.2.2 is developed
directly in Git without a new ZIP archive. See
[SOURCE_HISTORY.md](SOURCE_HISTORY.md).

## Remaining device checks

Verify the launcher's existing sudo permissions and system/user service actions
on the device. Where needed, an administrator must configure the optional local
rule before retiring the old package-owned rule. Store images, the real-device
demonstration and final submission remain separate work. See
[PUBLISHING.md](PUBLISHING.md).
