# Publication preparation

Publication author: **BeatingLawrence**. The project uses **MIT**.
Current application version: **0.2.1**. Nothing has been uploaded or submitted.

## Community route

Publish to the [CardputerZero AppStore](https://github.com/CardputerZero/Store)
using the [Developer Center](https://dev.cardputer.cc/) or
[AppBuilder / czdev](https://github.com/CardputerZero/AppBuilder).
The [official quickstart](https://github.com/CardputerZero/AppBuilder/blob/main/docs/QUICKSTART.md)
describes login and submission. The first store submission needs a short video
of the app running on the real device in the publication PR.

## Local preparation

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements-dev.txt
python3 -m unittest discover -s tests -v
python3 build_deb.py
```

The builder works on Linux and macOS without `dpkg-deb`. New packages go to
`build/`; originals stay in `build/releases/`. An existing output requires
`--replace`. These preparation builds retain the application version; before a
public release, assign a new version, update all version references, test, commit
and tag the reviewed release. Existing release tags must not be moved.

## Store listing draft

[packaging/app-builder.template.json](../packaging/app-builder.template.json)
is a draft, not an active build configuration. Before copying it to the project
root as `app-builder.json`, supply actual `screenshots/main.png` (320x170) and
`packaging/icon.png` (a square PNG, 256x256 recommended). Generated demo previews
stay ignored in `build/previews/`; they do not prove device operation. Choose
reviewed store images separately. The candidate share code `CZSV` is not
reserved; check its availability and the application title before submission.
Add the real public source repository URL after it exists. Confirm the permission
declarations against the final functionality. No remote is currently configured.

The [current listing schema](https://github.com/CardputerZero/AppBuilder/blob/main/docs/APP_BUILDER_JSON.md)
is stricter than the quickstart example; follow the schema for required fields.
The template does not integrate these custom Python builders into AppBuilder CI.
Use the local builder and submit its output. Do not assume online discovery alone
will package this repository correctly.

## Submission after release review

The web portal accepts the `.deb` and listing assets after GitHub login. For the
CLI route, install the upstream AppBuilder CLI separately, log in with `czdev login`,
and run from this project's root after activating the completed manifest:

```sh
/path/to/AppBuilder/czdev publish --deb build/cp0-services_0.2.1_all.deb
```

`publish` uploads the package and opens a publication PR. This command is a future
submission step, not a local validation command. `czdev` also needs `dpkg-deb`
(on macOS, available through Homebrew's `dpkg` package).

## Device verification before submission

Install on Cardputer Zero with Debian 13 ARM64. Verify launcher startup, keyboard
controls, exit and the features described in the README. Capture the required
video and store images using the reviewed release. Local simulated tests do not
replace device testing.

The package installs `/etc/sudoers.d/cp0-services` for the fixed, package-scoped
helper. Review this privileged integration during store submission and verify
start/stop/restart and autostart with both system and user app services on-device.
The app itself is an interactive frontend, not a background service.

## Confirmed store blocker

Applying the official
[install path policy](https://github.com/CardputerZero/packages/blob/main/.github/scripts/install_path_policy.py)
(blob `f2e27e99f7968260cd4076874d0b8d3daf7abd12`) rejects
`etc/sudoers.d/cp0-services`: the top-level configuration name `sudoers.d` does
not match `cp0-services`. The current package retains its existing authorization
behavior. Before submission, design and test a compliant authorization setup,
such as moving the rule to an explicit administrator setup step outside the
package, or obtain an approved integration from the store maintainers. Merely
renaming the directory would stop sudo from reading the rule.
