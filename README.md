# Services 0.2.3 — Cardputer Zero

A keyboard-driven service manager for installed Cardputer Zero apps. The
320×170 framebuffer UI lists package-owned systemd services, their state and
autostart setting. Four services fit on screen, with one compact footer:

**S Start/Stop · R Restart · B Boot · U Refresh**

Opening or closing Services does not change any service or boot setting.
All project content and UI text are in English.

## Install or upgrade

Copy `cp0-services_0.2.3_all.deb` to the Cardputer Zero, then run:

```sh
sudo apt install ./cp0-services_0.2.3_all.deb
```

Open **Services** from the launcher. The same command upgrades earlier versions.
Close the previous running instance before reopening the updated app. The
package uses architecture `all` because its Python code runs on the ARM64
device without compilation.

## Controls

- **F/X** or Up/Down: select a service.
- **S**: start a stopped service, or stop a running service.
- **R**: restart; also starts a stopped service.
- **B**: toggle persistent autostart, without starting or stopping the service.
- **U Refresh**: force a fresh app catalog and service-state scan, including from the error page.

These controls act immediately. Duplicate commands for a pending service are
ignored; other rows remain available. Actions are scoped to one app-owned
service. There is no global stop command.

**Enter** opens optional details: unit name, package, scope, PID and triggers.
**I** opens error details when available. These secondary keys are deliberately
omitted from the main footer. Short
**Esc** goes back; holding **Esc** for one second exits.

## State changes

Transitions appear in the affected row, with no global wait or scanning label:

- Start: **Stopped → Starting → Started**.
- Stop: **Started → Stopping → Stopped**.
- Restart: **Restarting → Started**, or the actual final state reported by systemd.
- Boot: **On... / Off... → On / Off**, independently of the running state.

**Failed** is a systemd failure; **Completed** is active/exited, such as a oneshot
service that finished successfully. A temporarily unreadable scope keeps its
previous rows with **Unknown** and **?**, rather than claiming they stopped or
dropping them from the list. An error indicator appears in the header; I shows
the diagnostic. Command errors open a dismissible error page.

Starting/Stopping/Restarting are shown immediately after the keypress. The UI
does not claim completion until a fresh systemd snapshot, taken after command
acceptance, reports a stable state with no queued job. An older scan cannot
overwrite a pending transition. Services does not impose its own deadline on
an accepted lifecycle job. A slow stop remains Stopping while systemd reports
it in progress, even beyond two minutes. Systemd uses the timeout configured
by the service itself. Other rows and U Refresh remain available.

## Background scanning

The regular service-state refresh runs every **five seconds**, without
overlapping scans. It is silent and uses a separate worker from service commands.
A command triggers an additional refresh after systemd accepts it. Scan results
preserve the current selection. Routine scans do not interrupt input or show
progress text.

Package discovery is cached using the dpkg database and launcher-directory
metadata. Only packages owning an APPLaunch desktop entry have their file lists
read. Unchanged catalogs do not trigger another dpkg search or a full pass over
all installed package file lists. An explicit U refresh bypasses the cache.
Privilege checks before actions always rebuild the catalog independently.

Service-state reads allow **30 seconds per command**, and package-catalog
queries allow **60 seconds each**. There is no short shared deadline across a
scope's queries or the catalog scan. A read timeout identifies the command that
did not respond; it does not mean the service has failed to start or stop.

Lifecycle commands use systemctl's `--no-block`: enqueue the operation, then
observe the real transition rather than waiting synchronously for it to finish.
The command submission/configuration step allows 60 seconds; this is separate
from the service's running or stopping time. The privileged helper has no
additional outer cutoff that could interrupt its own validation. Its individual
read and command steps retain their respective response timeouts.

The system and user scopes are queried in parallel. Inspection and command
workers are separate, so a delayed background read does not hold service actions
in the same queue. Pressing **U Refresh** cancels an outstanding read-only
inspection, discards its result, and starts a fresh forced scan. Repeated presses
coalesce instead of creating overlapping scans. Refresh never cancels service
commands or systemd jobs. Successful forced refresh clears older diagnostics;
new read failures remain available in error details. Closing Services also
cancels its read-only inspection instead of waiting for a long read timeout.

No network access, telemetry, recordings or Services autostart daemon is used.

## Which services appear

The filter uses actual dpkg ownership. An installed package must own both an
APPLaunch `.desktop` file in `/usr/share/APPLaunch/applications` and the managed
`.service` file. The fragment loaded by systemd must match the package file.
Services does not match arbitrary process names or executable prefixes.

System services and the current user's services are supported, including
inactive units and concrete instances of installed templates. APPLaunch and
Services itself are excluded. Generic OS services without an app entry are
excluded. If an app uses another package's service, that dependency is not
exposed automatically.

This identifies apps using the launcher/store package format, including apps
installed manually as `.deb` files. It does not distinguish historical Store
versus manual installation. It does not rely on Store `installed.json` records,
which may be absent or stale.

Scope remains systemd services supplied by apps. Standalone processes and
workers started directly without a `.service` are not listed. Services does not
create artificial boot units for graphical apps.

## Autostart semantics

- **On**: persistently enabled; **Off**: disabled.
- **Temp**: runtime-only enablement or a transient/linked runtime unit. B can
  disable an enabled-runtime service; the other temporary states are not toggles.
- **Static**, **Indirect**, **Alias**, **Linked**, **Auto**, **Masked**, **N/A**:
  the original systemd configuration cannot be represented by an On/Off switch.
  B is available only for enabled, disabled and enabled-runtime states.
- A masked service remains visible but must be unmasked by an administrator
  outside Services. The app does not unmask units automatically.
- For user services, enabled means activation at the user session. Starting at
  boot without login requires linger; Services does not change linger.
- Disabled does not prevent manual activation or activation through dependencies,
  sockets, timers or paths. Boot settings are not a guarantee of successful
  execution at the next boot. Available triggers appear in service details.

Stop does not disable autostart. Changing autostart does not start or stop a
service. Closing Services leaves each service in its current state.

## Permissions

The UI runs as the launcher's user and uses `systemctl --user` for user services.
System-service actions invoke `sudo -n` on one installed helper:
`/usr/lib/cp0-services/control`. Version 0.2.2 does not install a sudoers rule,
grant new sudo permissions or change group membership. Existing passwordless authorization for that helper
(or broader authorization already configured by the administrator) is used.
Password prompts are not shown on the framebuffer. Without suitable permission,
system actions report the sudo error; reading and user-service actions remain
available.

The helper accepts only start, stop, restart, enable or disable on one system
service. It independently rebuilds dpkg ownership and validates the loaded
fragment before issuing a command. It ignores the caller's environment and
loads isolated Python code from the root-managed `/usr/share/cp0-services`.
Do not run the entire UI with sudo; that would switch the user-service scope
away from the launcher user.

### Optional administrator setup

First review the launcher's existing sudo policy from a terminal logged in as
that same user:

```sh
sudo -n -ll -- /usr/lib/cp0-services/control
```

This lists permission for the helper without executing it or controlling a
service. Review whether the matching rule is `NOPASSWD`; listing successfully
with cached credentials alone does not establish passwordless access.
On an upgrade, the old package-owned rule may be the source of the current grant;
that rule alone will not provide authorization after it is retired.

Only if the device needs an additional grant, an administrator can use:

```sh
sudo visudo -f /etc/sudoers.d/cp0-services-local
```

For example, to authorize launcher user `pi`, add this single rule (replace `pi`
with the actual launcher account):

```sudoers
pi ALL=(root) NOPASSWD: /usr/lib/cp0-services/control
```

The rule authorizes this validating helper, without granting arbitrary shell or
systemctl commands. Keep the file owned by root with mode 0440, and validate the
complete sudo configuration with `sudo visudo -c`. The package does not create
this optional local rule and does not remove it on upgrade or uninstall.

### Upgrading from 0.2.1 or earlier

The old package-owned `/etc/sudoers.d/cp0-services` is marked `remove-on-upgrade`
in the Debian control metadata. dpkg removes the original rule during the upgrade
and saves local edits in `/etc/sudoers.d/cp0-services.dpkg-old`; no package script
writes a replacement. If the launcher relied on that rule, arrange the explicit local
authorization above before upgrading. Other sudo rules are unaffected. Debian 13
supports this mechanism; the package requires dpkg 1.20.6 or newer.

## Diagnostics and development

```sh
cp0-services --list
cp0-services --fb /dev/fb_lcd --keyboard /dev/input/eventN
```

`--list` prints JSON without controlling services. The app respects
`LV_LINUX_FBDEV_DEVICE` and `LV_LINUX_KEYBOARD_DEVICE`. Supported framebuffer:
320×170 RGB565, using driver-provided stride and offsets.

Development requires Python 3.9+ and Pillow. The device also needs evdev and
systemd. Run from the source directory:

```sh
python3 -m unittest discover -s tests -v
mkdir -p build/previews
python3 services.py --preview build/previews/preview-list.png
python3 services.py --preview build/previews/preview-transitions.png --screen transitions
python3 services.py --preview build/previews/preview-detail.png --screen detail
python3 services.py --preview build/previews/preview-errors.png --screen errors
python3 services.py --preview build/previews/preview-empty.png --screen empty
python3 build_deb.py
```

Previews use **demo data** and never inspect or control actual services. The
builder creates only the installable `.deb` using Python and Pillow, also
on macOS without dpkg-deb. Source history lives in Git; release ZIP backups are
not generated. Existing packages are protected unless `--replace` is supplied. Tests cover the
package contents, obsolete-rule retirement metadata, ownership filtering, privilege checks,
nonblocking actions, slow reads and stops, catalog caching, transitions, stale
scan results, forced refresh from errors, read cancellation, continued input
during a blocked read, polling and rendering.

The separate Debian migration test uses temporary installation roots and can
run in a disposable Debian container with the source mounted read-only:

```sh
docker run --rm --network none \
  --mount "type=bind,src=$PWD,dst=/work,readonly" \
  debian:trixie-slim sh /work/tests/test_package_upgrade.sh \
  /work/build/cp0-services_0.2.3_all.deb
```

It checks fresh installation, retirement of an unchanged old rule, preservation
of a modified rule as `.dpkg-old`, and preservation of an administrator's separate
local rule. It skips application dependency checks inside an empty test database
and never starts the app or any system service.

Version 0.1.0 was reported working on the user's Cardputer Zero. Version 0.2.2
has been tested locally with simulated services; the updated build still needs
validation on the real device. No connected device was available for this update.

## Compatibility references

- [APPLaunch package format](https://github.com/CardputerZero/AppBuilder#deb-package-structure)
- [Store installation metadata](https://github.com/CardputerZero/Store/blob/main/main/backend/appstore_native.cpp)
- [systemctl commands and state semantics](https://www.freedesktop.org/software/systemd/man/latest/systemctl.html)
- [dpkg-query ownership lookup](https://manpages.debian.org/trixie/dpkg/dpkg-query.1.en.html)

## Git workflow

This directory is an independent local Git repository on `main`. Existing release
snapshots were imported from their original archives and tagged by version;
the import commit messages record their archive provenance. These snapshots are
release-level history, not a reconstruction of every original editing step.

Use Git commits for source changes and tags for new releases. Build only the
installable `.deb`; no ZIP backup is generated automatically. Original release
archives are preserved outside this repository in `../release-archives/Services/`.
Packages, generated previews and caches are ignored.

```sh
git status
git log --oneline --decorate
git diff
```

## Repository layout

- Root: application modules, Debian builder, README, license and development dependencies.
- `tests/`: automated checks.
- `docs/`: publication notes and verified source history.
- `tools/`: reproducible store asset generation.
- `app-builder.json`: active AppStore listing metadata.
- `build/`: ignored new packages and local output.
- `build/releases/`: preserved original Debian packages.
- `build/previews/`: ignored generated UI previews.

See [publication preparation](docs/PUBLISHING.md) and
[verified source history](docs/SOURCE_HISTORY.md).

## Public releases

Source repository: https://github.com/BeatingLawrence/cp0-services

The GitHub release workflow tests and builds each new tagged version. Download
the `.deb` from Releases; generated packages and listing illustrations are kept
out of Git. Run `python3 tools/prepare_store.py` to reproduce the demo listing
images in `build/store/`. See [publishing](docs/PUBLISHING.md) and
[release notes](docs/RELEASE_NOTES.md) for the current review status.
