#!/bin/sh
# Fetch Ubuntu/Debian's Firebird 4 packages and unpack them into a folder,
# without installing anything and without sudo. Firebird is needed only while
# an index is being built. Usage:
#   tools/setup-firebird-nosudo.sh <dir>      then:   . <dir>/env.sh
set -eu
D=$(mkdir -p "$1" && cd "$1" && pwd)
mkdir -p "$D/deb" "$D/root" "$D/lock" "$D/tmp"
chmod 700 "$D/lock" "$D/tmp"
( cd "$D/deb" && apt-get download firebird4.0-server-core firebird4.0-common \
    firebird4.0-common-doc firebird4.0-utils libfbclient2 libib-util libtommath1 libtomcrypt1 )
for f in "$D"/deb/*.deb; do dpkg -x "$f" "$D/root"; done
LIB=$(dirname "$(find "$D/root/usr/lib" -name 'libfbclient.so.2' | head -1)")
FB="$LIB/firebird/4.0"
# the packaged config files are symlinks into /etc; replace them with real files
for f in plugins.conf intl/fbintl.conf; do
  src="$D/root/etc/firebird/4.0/$(basename "$f")"
  [ -e "$src" ] && cp --remove-destination "$src" "${FB:?}/$f"
done
rm -f "${FB:?}/firebird.conf"
printf 'Providers = Engine13\nServerMode = Classic\n' > "$FB/firebird.conf"
cat > "$D/env.sh" <<EOT
export FIREBIRD="$FB"
export LD_LIBRARY_PATH="$LIB:$FB/lib\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
export FIREBIRD_LOCK="$D/lock" FIREBIRD_TMP="$D/tmp"
export FBCLIENT="$LIB/libfbclient.so.2"
EOT
echo "done. Run:  . $D/env.sh   then pass --fbclient \"\$FBCLIENT\" to the build"
