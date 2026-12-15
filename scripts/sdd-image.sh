#!/usr/bin/env bash
# Build the sdd command-line image (Dockerfile) if it is missing or older than the
# sources, then print its name. Used by scripts/sdd and scripts/new-project.sh.
#
# The image is labelled with a hash of the files it is built from: any change to them
# triggers a rebuild on the next run.
set -euo pipefail

SDD_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IMAGE="${SDD_IMAGE:-sdd}"

# The build inputs: what .dockerignore lets through, minus build output.
hash="$(
  cd "$SDD_DIR"
  find Dockerfile pyproject.toml README.md LICENSE src -type f \
    -not -path '*/__pycache__/*' \
    -not -regex '\./\?src/sdd/runtimes/[^/]*/\(tests/\)\?\(target\|node_modules\|bin\|obj\|build\|vendor\)/.*' \
    -not -name Cargo.lock -not -name package-lock.json -not -name composer.lock \
    -not -name Gemfile.lock -not -name go.sum -print0 |
    LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -c1-16
)"

current="$(docker image inspect -f '{{ index .Config.Labels "sdd.source" }}' "$IMAGE" 2>/dev/null || true)"
if [[ "$current" != "$hash" ]]; then
  echo "sdd: building the $IMAGE image (sources changed)..." >&2
  docker build -q --label "sdd.source=$hash" -t "$IMAGE" "$SDD_DIR" >/dev/null
fi
echo "$IMAGE"
