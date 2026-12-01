#!/usr/bin/env bash
# Install pinned gitleaks and trivy (Linux x86_64) into $1 (default ~/.local/bin), verifying SHA-256.
# Used by CI and by developers on WSL/Linux. Bump versions and checksums together, in their own PR.
set -euo pipefail

DEST="${1:-$HOME/.local/bin}"
GITLEAKS_VERSION="8.30.1"
GITLEAKS_SHA256="551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"
TRIVY_VERSION="0.77.0"
TRIVY_SHA256="c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6"

work="$(mktemp -d)"
trap 'rm -r -- "$work"' EXIT
mkdir -p "$DEST"

fetch() { # url sha256 out
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet - || { echo "checksum mismatch for $1" >&2; exit 1; }
}

fetch "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" \
  "$GITLEAKS_SHA256" "$work/gitleaks.tgz"
tar -xzf "$work/gitleaks.tgz" -C "$work" gitleaks
install -m 0755 "$work/gitleaks" "$DEST/gitleaks"

fetch "https://github.com/aquasecurity/trivy/releases/download/v${TRIVY_VERSION}/trivy_${TRIVY_VERSION}_Linux-64bit.tar.gz" \
  "$TRIVY_SHA256" "$work/trivy.tgz"
tar -xzf "$work/trivy.tgz" -C "$work" trivy
install -m 0755 "$work/trivy" "$DEST/trivy"

"$DEST/gitleaks" version
"$DEST/trivy" --version | head -1
