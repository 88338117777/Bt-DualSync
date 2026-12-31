#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=${1:?Pass a version such as 0.4.0 or 0.4.0-beta.1}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-(dev|alpha|beta|rc)\.[0-9]+)?$ ]] || exit 2
version=${version/-/\~}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root=$work/root
mkdir -p dist "$root/usr/share/bt-dualsync/dualsync"
install -Dm755 packaging/bt-dualsync "$root/usr/bin/bt-dualsync"
install -Dm644 LICENSE "$root/usr/share/licenses/bt-dualsync/LICENSE"
install -m644 dualsync/*.py "$root/usr/share/bt-dualsync/dualsync/"
rpmbuild -bb --define "_tmppath $work" --define "_topdir $work/rpm" --define "payload $root" \
  --define "app_version $version" packaging/bt-dualsync.spec
cp "$work"/rpm/RPMS/noarch/*.rpm dist/

mkdir -p "$work/control" "$root/usr/share/doc/bt-dualsync"
install -m644 LICENSE "$root/usr/share/doc/bt-dualsync/copyright"
cat > "$work/control/control" <<CONTROL
Package: bt-dualsync
Version: $version-1
Architecture: all
Maintainer: Bt-DualSync contributors <88338117777@users.noreply.github.com>
Depends: python3 (>= 3.10), bluez, chntpw
Section: utils
Priority: optional
Description: Sync Bluetooth pairing keys between Windows and Linux
CONTROL
out="$PWD/dist/bt-dualsync_${version}-1_all.deb"
printf '2.0\n' > "$work/debian-binary"
tar --owner=0 --group=0 -czf "$work/control.tar.gz" -C "$work/control" .
tar --owner=0 --group=0 -czf "$work/data.tar.gz" -C "$root" .
(cd "$work" && ar rcs "$out" debian-binary control.tar.gz data.tar.gz)
