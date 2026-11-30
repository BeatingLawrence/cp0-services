# Changelog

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
