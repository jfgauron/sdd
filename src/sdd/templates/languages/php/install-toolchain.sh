#!/usr/bin/env bash
# Installs PHP (Debian's php-cli, 8.2 on bookworm, with the extensions PHPUnit needs) and
# Composer (official installer, signature checked) into /usr/local/bin.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends php-cli php-mbstring php-xml php-curl unzip
rm -rf /var/lib/apt/lists/*

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
expected="$(curl -fsSL https://composer.github.io/installer.sig)"
curl -fsSL https://getcomposer.org/installer -o "$work/composer-setup.php"
actual="$(php -r "echo hash_file('sha384', '$work/composer-setup.php');")"
if [[ "$expected" != "$actual" ]]; then
  echo "install-toolchain: Composer installer signature mismatch" >&2
  exit 1
fi
php "$work/composer-setup.php" --quiet --install-dir=/usr/local/bin --filename=composer
composer --version
