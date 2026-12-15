#!/usr/bin/env bash
# Installs Ruby (built from source with ruby-build) into /usr/local/ruby, with gems in
# GEM_HOME (/usr/local/bundle, writable by every user so `bundle install` works as vscode).
set -euo pipefail
RUBY_VERSION="4.0.10"
RUBY_BUILD_VERSION="20261209"
PREFIX="/usr/local/ruby"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  autoconf bison build-essential libffi-dev libgmp-dev libreadline-dev libssl-dev \
  libyaml-dev zlib1g-dev
rm -rf /var/lib/apt/lists/*

work="$(mktemp -d)"
curl -fsSL "https://github.com/rbenv/ruby-build/archive/refs/tags/v${RUBY_BUILD_VERSION}.tar.gz" \
  | tar -xz -C "$work"
RUBY_CONFIGURE_OPTS="--disable-install-doc" MAKE_OPTS="-j$(nproc)" \
  "$work/ruby-build-${RUBY_BUILD_VERSION}/bin/ruby-build" "$RUBY_VERSION" "$PREFIX"
rm -rf "$work"

mkdir -p "${GEM_HOME:-/usr/local/bundle}"
chmod -R a+w "${GEM_HOME:-/usr/local/bundle}"
"$PREFIX/bin/ruby" --version
"$PREFIX/bin/bundle" --version
