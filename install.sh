#!/usr/bin/env bash
# Install the `sdd` command: a small wrapper that runs sdd's Docker image on the current
# directory, as you. Docker is the only requirement; nothing else is installed.
#
#   curl -fsSL https://raw.githubusercontent.com/jfgauron/sdd/main/install.sh | bash
#
# Settings (environment variables):
#   SDD_VERSION      image version to pin (default below)
#   SDD_IMAGE        full image name, overrides SDD_VERSION
#   SDD_INSTALL_DIR  where to put the command (default ~/.local/bin)
set -euo pipefail

SDD_VERSION="${SDD_VERSION:-0.1.0}"
SDD_IMAGE="${SDD_IMAGE:-ghcr.io/jfgauron/sdd:$SDD_VERSION}"
SDD_INSTALL_DIR="${SDD_INSTALL_DIR:-$HOME/.local/bin}"

fail() { echo "sdd install: $*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || fail "docker is required: install Docker, then rerun."
docker info >/dev/null 2>&1 || fail "docker is installed but not running (or you lack permission to use it)."

if ! docker image inspect "$SDD_IMAGE" >/dev/null 2>&1; then
  echo "Pulling $SDD_IMAGE..."
  docker pull --quiet "$SDD_IMAGE" >/dev/null || fail "could not pull $SDD_IMAGE."
fi

mkdir -p "$SDD_INSTALL_DIR"
target="$SDD_INSTALL_DIR/sdd"
cat >"$target" <<EOF
#!/usr/bin/env bash
# sdd, run from its Docker image on the current directory (installed by sdd's install.sh).
# Paths must be inside the current directory: only it is mounted.
set -euo pipefail
tty=()
if [[ -t 0 && -t 1 ]]; then tty=(-it); fi
exec docker run --rm \${tty[@]+"\${tty[@]}"} \\
  -u "\$(id -u):\$(id -g)" \\
  -v "\$PWD":"\$PWD" -w "\$PWD" \\
  -e NO_COLOR \\
  "\${SDD_IMAGE:-$SDD_IMAGE}" "\$@"
EOF
chmod +x "$target"

echo "Installed $target (image $SDD_IMAGE)."
case ":$PATH:" in
  *":$SDD_INSTALL_DIR:"*) echo "Try: sdd --help" ;;
  *) echo "Add $SDD_INSTALL_DIR to your PATH, e.g. in ~/.bashrc or ~/.zshrc:"
     echo "  export PATH=\"$SDD_INSTALL_DIR:\$PATH\"" ;;
esac
