#!/usr/bin/env bash
# Install the pinned Tectonic release (0.17.0) for Linux or macOS.
#
# Downloads the official release asset, verifies its SHA-256 against the value pinned
# below, and installs the single `tectonic` binary. No TeX Live / no root required.
#
# Usage:
#   bash scripts/install-tectonic.sh [--dir DIR] [--force]
#
# Options:
#   --dir DIR    Install directory (default: $TECTONIC_INSTALL_DIR or ~/.local/bin)
#   --force      Reinstall even if the target already reports version 0.17.0
#   -h, --help   Show this help
#
# Supported platforms: Linux x86_64/aarch64 (musl static build), macOS x86_64/arm64.
# Windows: use scripts/install-tectonic.ps1 instead.
#
# Environment:
#   TECTONIC_INSTALL_DIR   Default install directory.
#
# After install, make sure the install directory is on PATH:
#   export PATH="$HOME/.local/bin:$PATH"

set -euo pipefail

VERSION="0.17.0"
RELEASE_TAG="tectonic%40${VERSION}"
RELEASE_BASE="https://github.com/tectonic-typesetting/tectonic/releases/download/${RELEASE_TAG}"

# SHA-256 of the official Tectonic 0.17.0 assets (verified against the GitHub release).
SHA_LINUX_X86_64="8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7"
SHA_LINUX_AARCH64="b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8"
SHA_DARWIN_X86_64="7c90ef5b6ddb1eb1937e4337add5237b79338e4b9676459fa91187d24d6cdf80"
SHA_DARWIN_ARM64="a3f1cac7c5678f01661a92212f58480ae3b0634115d880dbc59e2953ded45667"

INSTALL_DIR="${TECTONIC_INSTALL_DIR:-$HOME/.local/bin}"
FORCE=0

usage() {
  sed -n '2,25p' "$0" | sed 's/^# \{0,1\}//'
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dir)
      if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
        echo "error: --dir requires a directory" >&2
        exit 2
      fi
      INSTALL_DIR="$2"
      shift 2
      ;;
    --dir=*)
      INSTALL_DIR="${1#*=}"
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [ -z "$INSTALL_DIR" ]; then
  echo "error: install directory is empty" >&2
  exit 2
fi

OS="$(uname -s)"
ARCH="$(uname -m)"
ASSET=""
SHA=""

case "$OS" in
  Linux)
    case "$ARCH" in
      x86_64|amd64)
        ASSET="tectonic-${VERSION}-x86_64-unknown-linux-musl.tar.gz"
        SHA="$SHA_LINUX_X86_64"
        ;;
      aarch64|arm64)
        ASSET="tectonic-${VERSION}-aarch64-unknown-linux-musl.tar.gz"
        SHA="$SHA_LINUX_AARCH64"
        ;;
      *)
        echo "error: unsupported Linux architecture: $ARCH (supported: x86_64, aarch64)" >&2
        exit 1
        ;;
    esac
    ;;
  Darwin)
    case "$ARCH" in
      x86_64|amd64)
        ASSET="tectonic-${VERSION}-x86_64-apple-darwin.tar.gz"
        SHA="$SHA_DARWIN_X86_64"
        ;;
      arm64|aarch64)
        ASSET="tectonic-${VERSION}-aarch64-apple-darwin.tar.gz"
        SHA="$SHA_DARWIN_ARM64"
        ;;
      *)
        echo "error: unsupported macOS architecture: $ARCH (supported: x86_64, arm64)" >&2
        exit 1
        ;;
    esac
    ;;
  MINGW*|MSYS*|CYGWIN*)
    echo "error: this script is for Linux/macOS. On Windows run:" >&2
    echo "  powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1" >&2
    exit 1
    ;;
  *)
    echo "error: unsupported operating system: $OS" >&2
    exit 1
    ;;
esac

TARGET="${INSTALL_DIR}/tectonic"

if [ -x "$TARGET" ] && [ "$FORCE" -ne 1 ]; then
  CURRENT="$("$TARGET" --version 2>/dev/null | awk '{print $2}' || true)"
  if [ "$CURRENT" = "$VERSION" ]; then
    echo "Tectonic ${VERSION} is already installed at ${TARGET} (use --force to reinstall)."
    exit 0
  fi
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/tectonic-install.XXXXXX")"
cleanup() {
  rm -rf "$TMP"
}
trap cleanup EXIT

URL="${RELEASE_BASE}/${ASSET}"
echo "Downloading Tectonic ${VERSION} (${ASSET})..."
if command -v curl >/dev/null 2>&1; then
  curl -fsSL --retry 3 --retry-delay 2 -o "${TMP}/${ASSET}" "$URL"
elif command -v wget >/dev/null 2>&1; then
  wget -q -O "${TMP}/${ASSET}" "$URL"
else
  echo "error: curl or wget is required to download Tectonic" >&2
  exit 1
fi

echo "Verifying SHA-256..."
if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL="$(sha256sum "${TMP}/${ASSET}" | awk '{print $1}')"
elif command -v shasum >/dev/null 2>&1; then
  ACTUAL="$(shasum -a 256 "${TMP}/${ASSET}" | awk '{print $1}')"
else
  echo "error: neither sha256sum nor shasum is available for checksum verification" >&2
  exit 1
fi
if [ "$ACTUAL" != "$SHA" ]; then
  echo "error: SHA-256 mismatch for ${ASSET}" >&2
  echo "  expected: ${SHA}" >&2
  echo "  actual:   ${ACTUAL}" >&2
  echo "Refusing to install an unverified binary." >&2
  exit 1
fi
echo "SHA-256 OK: ${ACTUAL}"

tar -xzf "${TMP}/${ASSET}" -C "$TMP" tectonic
mkdir -p "$INSTALL_DIR"
install -m 0755 "${TMP}/tectonic" "$TARGET"

INSTALLED="$("$TARGET" --version 2>&1 || true)"
echo "Installed: ${TARGET} (${INSTALLED})"

case ":${PATH}:" in
  *":${INSTALL_DIR}:"*)
    ;;
  *)
    echo
    echo "NOTE: ${INSTALL_DIR} is not on PATH. Add it, e.g.:"
    echo "  export PATH=\"${INSTALL_DIR}:\$PATH\""
    ;;
esac

echo "Next steps:"
echo "  tectonic --version"
echo "  tectonic-mcp doctor"
echo "  tectonic-mcp warmup"
