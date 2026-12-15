#!/usr/bin/env bash
# Installs the current Node.js LTS line (with npm) from nodejs.org into /usr/local/node,
# checking the download against the published SHA-256 sums.
set -euo pipefail
LINE=latest-v24.x
case "$(dpkg --print-architecture)" in
  amd64) ARCH=x64 ;;
  arm64) ARCH=arm64 ;;
  *) echo "unsupported architecture" >&2; exit 1 ;;
esac
BASE="https://nodejs.org/dist/$LINE"
cd /tmp
curl -fsSLO "$BASE/SHASUMS256.txt"
TARBALL="$(grep -o "node-v[0-9.]*-linux-$ARCH.tar.xz" SHASUMS256.txt | head -1)"
curl -fsSLO "$BASE/$TARBALL"
grep " $TARBALL\$" SHASUMS256.txt | sha256sum -c -
mkdir -p /usr/local/node
tar -xJf "$TARBALL" -C /usr/local/node --strip-components=1
rm -f "$TARBALL" SHASUMS256.txt
/usr/local/node/bin/node --version
