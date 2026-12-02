# Publishing Services

Source: https://github.com/BeatingLawrence/cp0-services
Author: BeatingLawrence. License: MIT. Current release: 0.2.3.

`app-builder.json` is the active listing manifest. Generated package files, icons
and demo screenshots stay in ignored `build/`; no ZIP backup is generated.

## Build and validate

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m unittest discover -s tests -v
python3 build_deb.py
python3 tools/prepare_store.py
```

The `build/store/` images are native UI renders with demo data, not device-test
proof. They can be used as listing illustrations and are identified in the
listing description. The generated images are attached to GitHub Releases.
A clean checkout must run `tools/prepare_store.py` before using local `czdev`.
The web portal cannot fetch these ignored images from Git; upload the release
assets manually there. The manifest does not integrate this custom builder into
upstream AppBuilder CI.

## GitHub release

Push `main` and the new version tag. The release workflow checks out the tag,
runs the tests, builds the Debian package and listing assets, and uploads them
with SHA-256 checksums. Historical tags are preserved. Release notes explicitly
state the pending hardware verification. Do not move or replace published tags
or old assets; use a new version for subsequent changes.

## AppStore submission

Use https://dev.cardputer.cc/ or the official
[AppBuilder CLI](https://github.com/CardputerZero/AppBuilder). Authenticate as
BeatingLawrence. For CLI submission, generate the assets first and pass the exact
new `.deb` with `czdev publish --deb PATH`. The uploader creates the publication
PR and uploads its package buffer. Submission is not approval.

The first submission requires a short video of the app running on the actual
Cardputer Zero in the PR comments. Verify title and share-code availability and
review the declared permissions. The video cannot be substituted with generated
screenshots. See [release notes](RELEASE_NOTES.md) and [verification](VERIFICATION.md).
