# Services 0.2.3

First public GitHub release prepared for the CardputerZero AppStore.

- English UI and documentation, MIT license, author BeatingLawrence.
- Complete imported release history and existing tags retained.
- Installable Debian package and reproducible listing assets attached separately from Git source.

Listing images use demonstration data or simulated devices. They are UI examples,
not evidence of device testing. Real-device verification and a short demonstration
video are still needed for the first AppStore review.

System-service actions reuse existing sudo authorization. The package installs
no sudoers rule; upgrading retires the old package-owned rule. See README before
upgrading if the launcher depended on it.
