#!/usr/bin/env bash
# Check one language end to end. Needs only Docker.
#
#   scripts/check-language.sh <language>
#
# 1. Generates a project with scripts/new-project.sh and builds the image from its
#    own .devcontainer (the image users get).
# 2. In that image, runs sdd's language tests for <language> (tests/test_languages.py):
#    the runtime's own tests, the generated project's strict suite, lint, and a
#    deliberately broken copy that must fail.
# 3. In a clean container that sees only the generated project, runs its
#    postCreateCommand, its tests, and checks the coverage line.
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 <language>" >&2
  exit 2
fi
LANGUAGE="$1"
SDD_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
CACHE="$SDD_DIR/.cache/check/$LANGUAGE"
mkdir -p "$CACHE/root" "$CACHE/sdd"
OWNER="$(id -u):$(id -g)"

echo "== generating a $LANGUAGE project"
"$SDD_DIR/scripts/new-project.sh" "$WORK/demo" --language "$LANGUAGE" >/dev/null
DEVCONTAINER="$WORK/demo/.devcontainer"
if [[ -f "$DEVCONTAINER/Dockerfile" ]]; then
  IMAGE="sdd-check-$LANGUAGE"
  echo "== building its devcontainer image ($IMAGE)"
  docker build -q -t "$IMAGE" "$DEVCONTAINER" >/dev/null
else
  IMAGE="$(sed -n 's/.*"image": "\(.*\)".*/\1/p' "$DEVCONTAINER/devcontainer.json")"
fi
POST_CREATE="$(sed -n 's/.*"postCreateCommand": "\(.*\)",*$/\1/p' "$DEVCONTAINER/devcontainer.json")"
TEST_COMMAND="$(sed -n 's/^Next: .* run `\(.*\)`\.$/\1/p' <<<"$("$SDD_DIR/scripts/new-project.sh" "$WORK/probe" --language "$LANGUAGE")")"

echo "== sdd language tests for $LANGUAGE"
docker run --rm \
  -v "$SDD_DIR":/opt/sdd-src:ro \
  -v "$CACHE/root":/root \
  -v "$CACHE/sdd":/opt/sdd-cache \
  -e SDD_LANGUAGES="$LANGUAGE" -e OWNER="$OWNER" \
  "$IMAGE" bash -c '
    set -e
    mkdir /tmp/sdd
    tar -C /opt/sdd-src --exclude=./.cache --exclude=target --exclude=node_modules -cf - . | tar -C /tmp/sdd -xf -
    ln -s /opt/sdd-cache /tmp/sdd/.cache
    pip install -q --disable-pip-version-check --root-user-action=ignore -e "/tmp/sdd[dev]"
    cd /tmp/sdd
    status=0
    python -m pytest -q -p no:cacheprovider -rs tests/test_languages.py || status=$?
    chown -R "$OWNER" /root /opt/sdd-cache
    exit $status
  '

echo "== clean container: postCreateCommand, then \`$TEST_COMMAND\`"
docker run --rm -v "$WORK/demo":/work -w /work -e OWNER="$OWNER" "$IMAGE" bash -c "
  set -e
  { $POST_CREATE ; } >/tmp/post-create.log 2>&1 || { cat /tmp/post-create.log; exit 1; }
  status=0
  $TEST_COMMAND >/tmp/test.log 2>&1 || status=\$?
  chown -R \"\$OWNER\" /work
  if [[ \$status -ne 0 ]] || ! grep -q 'greeting: 3/3 spec items covered' /tmp/test.log; then
    cat /tmp/test.log; exit 1
  fi
  grep 'spec items covered' /tmp/test.log
"
echo "== $LANGUAGE: OK"
