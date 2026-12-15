#!/usr/bin/env bash
# Create a new self-contained project that uses sdd. Needs only Docker: sdd runs in its
# image (Dockerfile, built when needed) and copies itself into the project (vendor/sdd).
#
#   scripts/new-project.sh <target-dir> [--name NAME] [--language NAME] [--force]
#
# Same as `scripts/sdd init <dir> ...`, except that the target may be anywhere.
set -euo pipefail

if [[ $# -lt 1 || "$1" == -* ]]; then
  echo "usage: $0 <target-dir> [--name NAME] [--language NAME] [--force]" >&2
  exit 2
fi

SDD_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="$1"
shift
mkdir -p "$TARGET"
TARGET="$(cd "$TARGET" && pwd)"
IMAGE="$("$SDD_DIR/scripts/sdd-image.sh")"

docker run --rm -u "$(id -u):$(id -g)" -v "$TARGET":"$TARGET" \
  "$IMAGE" init "$TARGET" --name "$(basename "$TARGET")" "$@"
