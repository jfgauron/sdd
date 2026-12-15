#!/usr/bin/env bash
# Installs the latest stable Go from go.dev into /usr/local/go. GOPATH stays per user
# (~/go), so the toolchain works for non-root users too.
set -euo pipefail
version="$(curl -fsSL 'https://go.dev/VERSION?m=text' | head -n 1)"
arch="$(dpkg --print-architecture)"
case "$arch" in
  amd64 | arm64 | armhf | i386) ;;
  *) echo "unsupported architecture: $arch" >&2; exit 1 ;;
esac
[[ "$arch" == armhf ]] && arch=armv6l
[[ "$arch" == i386 ]] && arch=386
rm -rf /usr/local/go
curl -fsSL "https://go.dev/dl/${version}.linux-${arch}.tar.gz" | tar -C /usr/local -xz
/usr/local/go/bin/go version
