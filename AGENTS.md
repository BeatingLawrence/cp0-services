# Project language

All shipped UI, documentation, comments and examples must be in English.
Conversation replies may use the user's preferred language.

# Version control and releases

This subproject has its own local Git repository on main. Record meaningful
changes as Git commits and tag releases. Build installable Debian packages;
do not create ZIP backups unless the user explicitly requests an archive.
Keep prior versioned release files intact on disk. Generated packages, previews
and caches are ignored by Git. Do not initialize a shared parent repository.

# Repository layout

Keep application modules and build_deb.py at the root and automated checks in
`tests/`. Use `docs/` for publication/history records and `app-builder.json` for listing
metadata. Store asset generation belongs in `tools/`. Write generated packages to `build/` and previews to `build/previews/`.
Preserve original packages in `build/releases/`; original ZIPs are kept outside
this repository in the workspace's `release-archives/` directory. Do not import
an archived version again if its verified source commit and release tag exist.
