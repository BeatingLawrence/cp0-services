#!/bin/sh
# Exercise Debian conffile migration inside temporary package roots only.
set -eu

if ! command -v dpkg-deb >/dev/null || ! command -v dpkg >/dev/null; then
    echo 'Requires Linux dpkg and dpkg-deb.' >&2
    exit 77
fi
if [ "$(id -u)" != 0 ]; then
    echo 'Run inside a disposable Debian container as root.' >&2
    exit 77
fi
if [ "$#" != 1 ]; then
    echo 'Usage: sh tests/test_package_upgrade.sh /path/to/cp0-services.deb' >&2
    exit 2
fi

package=$(realpath "$1")
test "$(dpkg-deb -f "$package" Package)" = cp0-services
work=$(mktemp -d "${TMPDIR:-/tmp}/cp0-services-upgrade.XXXXXX")
trap 'rm -rf "$work"' EXIT HUP INT TERM
dpkg-deb -e "$package" "$work/new-control"
for script in preinst postinst prerm postrm; do
    test ! -e "$work/new-control/$script"
done

# A minimal old release reproduces its package-owned conffile independently
# of the current builder and without running application or service code.
mkdir -p "$work/old/DEBIAN" "$work/old/etc/sudoers.d"
cat > "$work/old/DEBIAN/control" <<'CONTROL'
Package: cp0-services
Version: 0.2.1
Architecture: all
Maintainer: Services test fixture <test@example.invalid>
Description: Isolated upgrade fixture
CONTROL
printf '%s\n' /etc/sudoers.d/cp0-services > "$work/old/DEBIAN/conffiles"
printf '%s\n' '%sudo ALL=(root) NOPASSWD: /usr/lib/cp0-services/control' > "$work/old/etc/sudoers.d/cp0-services"
chmod 0440 "$work/old/etc/sudoers.d/cp0-services"
dpkg-deb --root-owner-group --build "$work/old" "$work/old.deb" > "$work/build.log"

install_package() {
    # Dependencies are deliberately ignored in an empty test database. All
    # package paths and dpkg logs stay under the temporary root; no app runs.
    mkdir -p "$1/var/lib/dpkg" "$1/etc/sudoers.d"
    touch "$1/var/lib/dpkg/status"
    if ! dpkg --root="$1" --log="$work/dpkg.log" --force-depends --install "$2" > "$work/install.log" 2>&1; then
        cat "$work/install.log" >&2
        exit 1
    fi
}

local_policy() {
    printf '%s\n' '# Administrator-managed policy retained by the test.' > "$1/etc/sudoers.d/cp0-services-local"
    chmod 0440 "$1/etc/sudoers.d/cp0-services-local"
}

check_local_policy() {
    test "$(cat "$1/etc/sudoers.d/cp0-services-local")" = '# Administrator-managed policy retained by the test.'
}

fresh="$work/fresh"
mkdir -p "$fresh/etc/sudoers.d"
local_policy "$fresh"
install_package "$fresh" "$package"
test ! -e "$fresh/etc/sudoers.d/cp0-services"
check_local_policy "$fresh"
echo 'PASS: fresh install creates no sudoers rule and preserves local policy.'

upgrade="$work/upgrade"
install_package "$upgrade" "$work/old.deb"
local_policy "$upgrade"
install_package "$upgrade" "$package"
test ! -e "$upgrade/etc/sudoers.d/cp0-services"
check_local_policy "$upgrade"
echo 'PASS: upgrade retires the unmodified package rule and preserves local policy.'

modified="$work/modified"
install_package "$modified" "$work/old.deb"
local_policy "$modified"
printf '%s\n' '# Local administrator edit.' >> "$modified/etc/sudoers.d/cp0-services"
cp "$modified/etc/sudoers.d/cp0-services" "$work/modified-rule"
install_package "$modified" "$package"
test ! -e "$modified/etc/sudoers.d/cp0-services"
cmp "$work/modified-rule" "$modified/etc/sudoers.d/cp0-services.dpkg-old"
check_local_policy "$modified"
echo 'PASS: upgrade backs up the modified package rule and preserves local policy.'
