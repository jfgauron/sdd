#!/usr/bin/env bash
# Installs a JDK (Eclipse Temurin 25 LTS) in /opt/java and Apache Maven in /opt/maven.
# Shared by Java and Kotlin (the Kotlin compiler comes from Maven); a second run is a no-op.
set -euo pipefail
JDK_FEATURE=25
MAVEN_VERSION=3.9.16

download() { # url sha_tool checksum
  local file
  file="$(mktemp)"
  curl -fsSL --retry 3 -o "$file" "$1"
  echo "$3  $file" | "$2" -c - >/dev/null
  echo "$file"
}

if [[ ! -x /opt/java/bin/java ]]; then
  case "$(uname -m)" in
    x86_64) arch=x64 ;;
    aarch64 | arm64) arch=aarch64 ;;
    *) echo "unsupported architecture: $(uname -m)" >&2; exit 1 ;;
  esac
  read -r url sum < <(
    curl -fsSL --retry 3 \
      "https://api.adoptium.net/v3/assets/latest/${JDK_FEATURE}/hotspot?architecture=${arch}&image_type=jdk&os=linux&vendor=eclipse" \
      | python3 -c 'import json, sys; p = json.load(sys.stdin)[0]["binary"]["package"]; print(p["link"], p["checksum"])'
  )
  jdk="$(download "$url" sha256sum "$sum")"
  mkdir -p /opt/java
  tar -xzf "$jdk" -C /opt/java --strip-components=1
  rm -f "$jdk"
fi

if [[ ! -x /opt/maven/bin/mvn ]]; then
  base="https://repo1.maven.org/maven2/org/apache/maven/apache-maven/${MAVEN_VERSION}/apache-maven-${MAVEN_VERSION}-bin.tar.gz"
  sum="$(curl -fsSL --retry 3 "$base.sha512" | cut -d' ' -f1)"
  maven="$(download "$base" sha512sum "$sum")"
  mkdir -p /opt/maven
  tar -xzf "$maven" -C /opt/maven --strip-components=1
  rm -f "$maven"
fi

chmod -R a+rX /opt/java /opt/maven
