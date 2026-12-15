#!/usr/bin/env bash
# Installs the C/C++ toolchain from Debian: GCC, CMake, Ninja, clang-format, and the
# libraries of sdd's C++ test runtime (GoogleTest, nlohmann/json, valijson).
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  g++ gcc cmake ninja-build gdb clang-format \
  libgtest-dev libgmock-dev nlohmann-json3-dev libvalijson-dev
rm -rf /var/lib/apt/lists/*
