# Deployment assets

| File | Purpose |
|---|---|
| [`systemd/tectonic-mcp.service`](systemd/tectonic-mcp.service) | Hardened systemd unit for a host install (non-root, `ProtectSystem=strict`, `PrivateTmp`, writable `/srv/papers` + state/cache dirs). |
| [`../Caddyfile`](../Caddyfile) | Caddy v2 reverse proxy: automatic TLS, HSTS/security headers, only `/mcp` + `/healthz`, SSE-safe (no compression, `flush_interval -1`), Host allowlist coordinated with `--allowed-host`. |
| [`../Dockerfile`](../Dockerfile) | Multi-arch (amd64/arm64) image with Python 3.12, pinned Tectonic 0.17.0, prewarmed bundle cache, non-root user, `/healthz` healthcheck. |
| [`../docker-compose.yml`](../docker-compose.yml) | Compose deployment: loopback-published port, required token, papers bind mount, named cache volume, stateless HTTP, hardening flags. |
| [`../.env.example`](../.env.example) | Every supported environment variable with comments and safe defaults. |
| [`../scripts/install-tectonic.sh`](../scripts/install-tectonic.sh) / [`../scripts/install-tectonic.ps1`](../scripts/install-tectonic.ps1) | Install Tectonic 0.17.0 and verify the pinned SHA-256 (Linux/macOS, Windows). |

Start with [docs/deployment.md](../docs/deployment.md), which walks through each option end to end.

Quick reference for the systemd + Caddy path:

```bash
# 1. OS user and directories
sudo useradd --system --home-dir /var/lib/tectonic-mcp --shell /usr/sbin/nologin tectonic-mcp
sudo mkdir -p /opt/tectonic-mcp /srv/papers /srv/tectonic-mcp /etc/tectonic-mcp
sudo python3 -m venv /opt/tectonic-mcp/venv
sudo /opt/tectonic-mcp/venv/bin/pip install /path/to/tectonic-mcp
sudo install -m 0755 scripts/install-tectonic.sh /tmp/ && sudo bash /tmp/install-tectonic.sh --dir /usr/local/bin
sudo chown -R tectonic-mcp:tectonic-mcp /srv/papers

# 2. Environment (token, workspace, allowed host, cache dir)
sudo cp .env.example /etc/tectonic-mcp/tectonic-mcp.env
sudo chmod 600 /etc/tectonic-mcp/tectonic-mcp.env
sudoedit /etc/tectonic-mcp/tectonic-mcp.env
#   TECTONIC_MCP_AUTH_TOKEN=<32+ random bytes>
#   TECTONIC_MCP_TRANSPORT=http
#   TECTONIC_MCP_HOST=127.0.0.1
#   TECTONIC_MCP_WORKSPACE=/srv/papers
#   TECTONIC_CACHE_DIR=/var/cache/tectonic-mcp
#   TECTONIC_MCP_BIN=/usr/local/bin/tectonic
#   TECTONIC_MCP_ALLOWED_HOSTS=mcp.example.com
#   TECTONIC_MCP_STATELESS_HTTP=true

# 3. Prewarm as the service user, then start the unit
sudo -u tectonic-mcp env $(grep -v '^#' /etc/tectonic-mcp/tectonic-mcp.env | grep -v '^$' | xargs) \
  /opt/tectonic-mcp/venv/bin/tectonic-mcp warmup
sudo cp deploy/systemd/tectonic-mcp.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now tectonic-mcp
curl http://127.0.0.1:8000/healthz

# 4. Caddy (TLS)
sudo cp Caddyfile /etc/caddy/Caddyfile   # replace mcp.example.com
sudo systemctl reload caddy
curl https://mcp.example.com/healthz
```

> The unit, Caddyfile, Dockerfile, and Compose file are provided as reviewed starting points.
> Paths, usernames, and the hostname must be adapted to your host. Docker was not available in the
> authoring environment; CI builds and smoke-tests the image.
