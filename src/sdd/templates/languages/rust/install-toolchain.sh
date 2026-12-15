#!/usr/bin/env bash
# Installs the Rust toolchain (rustup, stable, rustfmt, clippy) into RUSTUP_HOME/CARGO_HOME.
set -euo pipefail
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs \
  | sh -s -- -y --no-modify-path --profile minimal --default-toolchain stable \
      --component rustfmt --component clippy
chmod -R a+w "$RUSTUP_HOME" "$CARGO_HOME"
