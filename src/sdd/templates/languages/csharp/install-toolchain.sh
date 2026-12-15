#!/usr/bin/env bash
# Installs the .NET SDK (10.0, the current LTS) into DOTNET_ROOT with Microsoft's
# dotnet-install.sh. Its native dependencies (libicu, libssl, zlib) are already in the image.
set -euo pipefail
curl --proto '=https' --tlsv1.2 -sSfL https://dot.net/v1/dotnet-install.sh -o /tmp/dotnet-install.sh
bash /tmp/dotnet-install.sh --channel 10.0 --install-dir "$DOTNET_ROOT" --no-path
rm /tmp/dotnet-install.sh
chmod -R a+rX "$DOTNET_ROOT"
dotnet --version
