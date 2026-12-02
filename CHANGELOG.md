# Changelog

## 0.2.3

- Prepare the first public GitHub release and active AppStore listing metadata.
- Include reproducible store images rendered from demonstration data.
- Build, test and attach the Debian package through the release workflow.
- Preserve previous source commits, version tags and release artifacts.

## 0.2.2

- Stop installing a sudoers rule; system actions use the device's existing sudo authorization.
- Keep the fixed-purpose helper and independent package/service ownership checks.
- Retire the old package-owned rule with dpkg's remove-on-upgrade conffile flag; preserve local edits as .dpkg-old.
- Document optional administrator authorization for the launcher user.
- Add packaging checks for permission policy, installed helpers and protected release outputs.
- Add isolated Debian fresh-install and upgrade migration checks.

- Use an independent Git repository for source history and release tags.
- Build Debian packages without generating ZIP backups; preserve existing artifacts.

## 0.2.1

- Replace two-second read timeouts with 30-second state reads and 60-second catalog queries.
- Remove shared 2.5/3-second scan deadlines and the extra outer helper cutoff.
- Leave service lifecycle timing to systemd instead of expiring UI transitions after two minutes.
- Add U Refresh to the compact footer and make it work from error details.
- Force refresh cancels only the current read, discards its result and rebuilds the catalog.
- Coalesce repeated refresh requests and preserve pending service operations.
- Cancel read-only inspection on exit and include the command name in timeout diagnostics.
- Clear old diagnostics after a successful forced refresh.

## 0.2.0

- Use English throughout the UI, CLI, diagnostics, documentation and previews.
- Show four services and one footer: S Start/Stop, R Restart, B Boot.
- Remove persistent help, scan messages and the global wait indicator.
- Toggle start/stop with S and apply row actions directly.
- Show Starting, Stopping and Restarting in the affected row until systemd confirms the result.
- Show boot-setting transitions separately from the service's running state.
- Refresh silently every five seconds using a separate background worker.
- Cache unchanged app catalogs and read only app-package file lists.
- Bound read commands and query system/user scopes concurrently.
- Enqueue lifecycle actions with systemctl --no-block.
- Preserve unavailable services as Unknown instead of losing rows on a read timeout.
- Preserve selection, reject outdated transition results, and retain error details.

## 0.1.0

Initial package-owned systemd service discovery, service control, autostart
control, framebuffer UI, CLI listing and Debian packaging. The original build
was reported working on a Cardputer Zero.
