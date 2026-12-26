# syntax=docker/dockerfile:1.7
#
# tectonic-mcp — Tectonic-native MCP server for LaTeX paper writing.
#
# Build:
#   docker build -t tectonic-mcp:0.1.0 .
#   docker build --platform linux/arm64 -t tectonic-mcp:0.1.0 .   # aarch64 musl asset
#
# Run (HTTP on 0.0.0.0:8000; a bearer token is REQUIRED because the bind is non-loopback):
#   docker run --rm -p 127.0.0.1:8000:8000 \
#     -e TECTONIC_MCP_AUTH_TOKEN="$(openssl rand -hex 32)" \
#     -v "$PWD/papers:/data/papers" \
#     tectonic-mcp:0.1.0
#
# Run over stdio instead (e.g. for a stdio-only client; no port/token needed):
#   docker run -i --rm -e TECTONIC_MCP_TRANSPORT=stdio \
#     -v "$PWD/papers:/data/papers" tectonic-mcp:0.1.0
#
# The image bundles Tectonic 0.17.0 (official musl Linux asset, SHA-256 pinned below),
# the Python package, and a prewarmed Tectonic bundle cache under /data/cache.
# Build-time network access is required to install dependencies and prewarm the cache.

ARG PYTHON_VERSION=3.12
FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

# Bash is present in the Debian slim base; -o pipefail makes checksum pipes fail closed.
SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ARG TECTONIC_VERSION=0.17.0
# BuildKit sets TARGETARCH (amd64 / arm64); default keeps plain `docker build` working.
ARG TARGETARCH=amd64

# SHA-256 of the official Tectonic 0.17.0 Linux musl release assets:
# https://github.com/tectonic-typesetting/tectonic/releases/tag/tectonic%400.17.0
#   tectonic-0.17.0-x86_64-unknown-linux-musl.tar.gz
#   tectonic-0.17.0-aarch64-unknown-linux-musl.tar.gz
ARG TECTONIC_SHA256_AMD64=8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7
ARG TECTONIC_SHA256_ARM64=b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8

LABEL org.opencontainers.image.title="tectonic-mcp" \
      org.opencontainers.image.description="Tectonic-native MCP server for LaTeX paper writing: structured builds, citations, PDF review, and submission preflight." \
      org.opencontainers.image.source="https://github.com/Raine-ovo/tectonic-mcp" \
      org.opencontainers.image.url="https://github.com/Raine-ovo/tectonic-mcp" \
      org.opencontainers.image.documentation="https://github.com/Raine-ovo/tectonic-mcp/blob/main/docs/deployment.md" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.version="0.1.0" \
      io.modelcontextprotocol.server.name="io.github.Raine-ovo/tectonic-mcp"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TECTONIC_CACHE_DIR=/data/cache \
    TECTONIC_MCP_WORKSPACE=/data/papers \
    TECTONIC_MCP_TRANSPORT=http \
    TECTONIC_MCP_HOST=0.0.0.0 \
    TECTONIC_MCP_PORT=8000 \
    TECTONIC_MCP_PATH=/mcp \
    TECTONIC_MCP_STATELESS_HTTP=true \
    TECTONIC_MCP_LOG_LEVEL=INFO

# 1. Tectonic binary (static musl build; verified against the pinned SHA-256) + CA roots
#    for bundle downloads and citation APIs. curl is only needed for this download.
# hadolint ignore=DL3008
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl; \
    rm -rf /var/lib/apt/lists/*; \
    case "${TARGETARCH}" in \
      amd64) TECTONIC_ARCH="x86_64";  TECTONIC_SHA256="${TECTONIC_SHA256_AMD64}" ;; \
      arm64) TECTONIC_ARCH="aarch64"; TECTONIC_SHA256="${TECTONIC_SHA256_ARM64}" ;; \
      *) echo "Unsupported TARGETARCH '${TARGETARCH}' (supported: amd64, arm64)" >&2; exit 1 ;; \
    esac; \
    TECTONIC_ASSET="tectonic-${TECTONIC_VERSION}-${TECTONIC_ARCH}-unknown-linux-musl.tar.gz"; \
    TECTONIC_URL="https://github.com/tectonic-typesetting/tectonic/releases/download/tectonic%40${TECTONIC_VERSION}/${TECTONIC_ASSET}"; \
    echo "Downloading ${TECTONIC_URL}"; \
    curl -fsSL --retry 3 --retry-delay 2 -o "/tmp/${TECTONIC_ASSET}" "${TECTONIC_URL}"; \
    echo "${TECTONIC_SHA256}  /tmp/${TECTONIC_ASSET}" | sha256sum -c -; \
    tar -xzf "/tmp/${TECTONIC_ASSET}" -C /usr/local/bin tectonic; \
    chmod 0755 /usr/local/bin/tectonic; \
    rm -f "/tmp/${TECTONIC_ASSET}"; \
    tectonic --version

# 2. Python package from source (pyproject.toml + README.md + LICENSE are required by hatchling).
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
# hadolint ignore=DL3013
RUN set -eux; \
    python -m pip install --no-cache-dir --upgrade pip; \
    python -m pip install --no-cache-dir .; \
    rm -rf src; \
    tectonic-mcp --version

# 3. Non-root runtime user; writable workspace and cache directories.
RUN set -eux; \
    groupadd --gid 10001 tectonic; \
    useradd --uid 10001 --gid tectonic --home-dir /home/tectonic --create-home --shell /usr/sbin/nologin tectonic; \
    mkdir -p /data/papers /data/cache; \
    chown -R tectonic:tectonic /data
USER tectonic

# 4. Prewarm the Tectonic lazy bundle cache at build time (needs network). The cache is
#    baked into the image; a named volume mounted at /data/cache is seeded from it on first use.
RUN set -eux; \
    tectonic-mcp warmup --workspace /data/papers --cache-dir /data/cache --json; \
    test -d /data/cache/bundles; \
    test -d /data/cache/formats; \
    du -sh /data/cache

EXPOSE 8000
VOLUME ["/data/papers", "/data/cache"]

# /healthz is public (no bearer token) and returns only status/service/version.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).status == 200 else 1)"]

# With the baked env this serves Streamable HTTP on 0.0.0.0:8000/mcp. It refuses to start
# unless TECTONIC_MCP_AUTH_TOKEN (or TECTONIC_MCP_AUTH_TOKEN_FILE) is provided, because the
# default bind is non-loopback. Set TECTONIC_MCP_TRANSPORT=stdio for a stdio transport.
CMD ["tectonic-mcp", "serve"]
