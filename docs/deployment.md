# Deployment guide

`tectonic-mcp` runs in four shapes:

| Shape | Transport | Auth | Best for |
|---|---|---|---|
| Local stdio | stdio | none (process boundary) | Claude Desktop, Claude Code, Cursor, VS Code, Cline, Codex on your own machine |
| Local HTTP on loopback | Streamable HTTP | optional (recommended) | Local agent runtimes, DSH, browser/remote clients on the same host |
| HTTP + TLS reverse proxy | Streamable HTTP | **required** | Personal remote server (VPS/home server), Claude connectors, DSH, remote clients |
| Docker / Compose | Streamable HTTP (or stdio) | **required** on the default bind | Reproducible deployment with Tectonic + prewarmed cache bundled |

Everything below was verified against 0.1.0 on Windows + Linux-compatible tooling. Docker was not available in the authoring environment; the Dockerfile, Compose file, and Caddyfile are reviewed starting points and are built/smoke-tested in CI. See [Security](security.md) before exposing anything to the internet.

## Prerequisites

- **Python 3.11–3.13** and `pip`/`pipx`/`uv` (host install), or Docker with BuildKit.
- **Tectonic ≥ 0.16**, tested with 0.17.0. Install with `scripts/install-tectonic.sh` / `.ps1` (pinned + SHA-256 verified), `winget`, `brew`, `cargo install tectonic`, or use the Docker image which bundles it.
- A **workspace directory** containing (or ready to contain) LaTeX projects. It must exist before the server starts.
- A **cache directory** for Tectonic (optional but strongly recommended): `TECTONIC_CACHE_DIR`. Prewarm it with `tectonic-mcp warmup` while online.

Install the server today (not on PyPI yet):

```bash
pipx install "git+https://github.com/Raine-ovo/tectonic-mcp"
# or
uv tool install "git+https://github.com/Raine-ovo/tectonic-mcp"
# or from a checkout (dev): pip install -e ".[dev]"
```

Verify:

```bash
tectonic-mcp --version
tectonic-mcp doctor --workspace /srv/papers --tectonic /usr/local/bin/tectonic
```

`doctor` exits 0 only when Tectonic is found and supported; it reports cache state, safety settings, templates, and projects. Add `--json` for machine-readable output.

## 1. Local stdio

stdio is the default transport and needs no ports or tokens:

```bash
TECTONIC_CACHE_DIR="$HOME/.cache/tectonic-mcp" tectonic-mcp --workspace /absolute/path/to/papers
```

Client config (see [`examples/clients/`](../examples/clients/) for every client):

```json
{
  "mcpServers": {
    "tectonic": {
      "command": "tectonic-mcp",
      "args": ["--workspace", "/absolute/path/to/papers"],
      "env": {
        "TECTONIC_CACHE_DIR": "/absolute/path/to/tectonic-cache",
        "TECTONIC_MCP_BIN": "/absolute/path/to/tectonic"
      }
    }
  }
}
```

Notes:

- stdout is reserved for the MCP protocol; logs go to stderr. Never write diagnostics to stdout.
- `--workspace` (or `TECTONIC_MCP_WORKSPACE`) must point at an existing directory; the default is the process working directory.
- If `tectonic` is on `PATH`, `TECTONIC_MCP_BIN` is optional. `TECTONIC_MCP_TECTONIC_PATH` and `TECTONIC_BIN` are accepted aliases.
- Run `tectonic-mcp warmup` once so the first agent build is not a cold download.
- A cold Tectonic build can exceed a client's default tool timeout; set 180 s where configurable (see [clients.md](clients.md#timeouts-and-long-builds)).

## 2. HTTP on loopback

```bash
# Generate a token: 32 random bytes recommended; >= 16 characters enforced.
python -c "import secrets; print(secrets.token_urlsafe(32))"

export TECTONIC_MCP_AUTH_TOKEN="<token>"
tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000 \
  --workspace /srv/papers --stateless
```

Or keep the token in a file (better for systemd/Docker secrets):

```bash
install -m 600 /dev/null /run/secrets/tectonic_token
printf '%s' "$TOKEN" > /run/secrets/tectonic_token
tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000 \
  --workspace /srv/papers --auth-token-file /run/secrets/tectonic_token --stateless
```

Endpoint behavior (verified on loopback):

| Request | Result |
|---|---|
| `GET /healthz` | `200 {"status":"ok","service":"tectonic-mcp","version":"0.1.0"}` — no auth |
| `POST /mcp` with no token | `401` |
| `POST /mcp` with wrong token | `401` (`invalid_token`) |
| `POST /mcp` with valid `Authorization: Bearer <token>` + `Content-Type: application/json` + `Accept: application/json, text/event-stream` | `200`; `initialize` returns an SSE `message` event |
| `GET /mcp` (session mode, no session) | `400 Missing session ID`; with `--stateless`, `405 Method Not Allowed` |
| non-loopback host without token | process refuses to start, exit code 2 |
| `--allowed-host` set + unlisted `Host` | `421 Misdirected Request` |
| browser `Origin` not allowed | `403 Forbidden Origin` |

`--stateless` is recommended for reverse proxies, container restarts, and multiple workers; session mode (default) is fine for a single local client.

## 3. Reverse proxy and TLS

Never expose plain HTTP on a public interface. The intended setup:

```
client ──HTTPS(443)──> Caddy/nginx ──HTTP(127.0.0.1:8000)──> tectonic-mcp
```

1. Point `mcp.example.com` at the host and open ports 80/443.
2. Start the server bound to loopback **with the public hostname allowed**:

   ```bash
   TECTONIC_MCP_AUTH_TOKEN="$(cat /run/secrets/tectonic_token)" \
   tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000 \
     --workspace /srv/papers --stateless \
     --allowed-host mcp.example.com
   ```

   `--allowed-host` is repeatable; `TECTONIC_MCP_ALLOWED_HOSTS=mcp.example.com,www.mcp.example.com` is the env equivalent. Setting any allowed host enables strict Host validation: unlisted `Host` headers get `421`. Loopback hosts and the bind host remain allowed.
3. Install [Caddy](https://caddyserver.com/) and adapt [`Caddyfile`](../Caddyfile): replace `mcp.example.com`, keep `flush_interval -1` (SSE), do **not** enable response compression on `/mcp`, and keep the `/healthz` route. Caddy obtains and renews TLS certificates automatically. Reload with `caddy reload --config /etc/caddy/Caddyfile` or `systemctl reload caddy`.
4. Verify:

   ```bash
   curl -fsS https://mcp.example.com/healthz
   curl -s -o /dev/null -w '%{http_code}\n' -X POST https://mcp.example.com/mcp \
     -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
     --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'
   # 401 without a token; 200 with -H "Authorization: Bearer $TOKEN"
   ```

5. Browser-based MCP clients: add `--allowed-origin https://app.example.com` (repeatable / `TECTONIC_MCP_ALLOWED_ORIGINS`) for the exact origin; other origins get `403`. Non-browser clients normally send no `Origin` and need nothing.

Notes:

- **Claude custom connectors** require a public HTTPS endpoint on port **443** reachable from Anthropic's network (no localhost/VPN), with OAuth, API-key, or custom-header sign-in. A personal server behind Caddy on 443 with an `Authorization: Bearer` header or API-key connector works; OAuth is not implemented in v1.
- **nginx alternative:** proxy_pass `http://127.0.0.1:8000` with `proxy_buffering off`, `proxy_read_timeout 300s`, `client_max_body_size 16m`, TLS via certbot; forward the original `Host` header and set `TECTONIC_MCP_ALLOWED_HOSTS`.
- **Caddy in Compose:** add a `caddy` service on the same network, mount this `Caddyfile`, publish `80:80`/`443:443`, and set `TECTONIC_MCP_UPSTREAM=tectonic-mcp:8000` (the Caddyfile reads `{$TECTONIC_MCP_UPSTREAM:127.0.0.1:8000}`). The `tectonic-mcp` service should **not** publish port 8000 to the host in that case, and `TECTONIC_MCP_ALLOWED_HOSTS` must be set to the public hostname.
- Caddy's standard distribution has no rate limiter; add an IP allowlist, a rate-limit plugin, or nginx `limit_req` if the endpoint is broadly exposed. The server already caps compile concurrency, file size, output size, and PDF work.
- Do not log request bodies or `Authorization` headers at the proxy.

## 4. Docker and Compose

The image (`linux/amd64` and `linux/arm64`):

- Python 3.12-slim + the package installed from source;
- Tectonic 0.17.0 official musl asset, SHA-256 pinned in the Dockerfile and verified at build;
- prewarmed Tectonic bundle cache baked into `/data/cache` (build-time network required);
- runs as non-root `tectonic` (uid/gid 10001);
- workspace `/data/papers`, cache `/data/cache`, HTTP on `0.0.0.0:8000/mcp`, `/healthz` healthcheck;
- **requires** a bearer token at runtime: the default bind is non-loopback, so the server refuses to start without `TECTONIC_MCP_AUTH_TOKEN`/`TECTONIC_MCP_AUTH_TOKEN_FILE` (or an explicit `TECTONIC_MCP_ALLOW_UNAUTHENTICATED=true`).

> The GHCR image is **not published yet**; build locally or use the provided publish workflow. Docker was not available in the authoring environment — CI builds and smoke-tests the image.

### Compose (recommended)

```bash
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"   # put it in .env as TECTONIC_MCP_AUTH_TOKEN
$EDITOR .env

mkdir -p papers
# Linux only: the container runs as uid 10001; make the bind mount writable for it.
sudo chown -R 10001:10001 papers

docker compose up -d --build
docker compose ps
curl http://127.0.0.1:8000/healthz
docker compose logs -f tectonic-mcp
```

What Compose does:

- publishes `127.0.0.1:${TECTONIC_MCP_HOST_PORT:-8000}:8000` only (never `0.0.0.0`);
- fails fast if `TECTONIC_MCP_AUTH_TOKEN` is unset/empty (`${VAR:?message}` interpolation);
- mounts `${TECTONIC_MCP_PAPERS_DIR:-./papers}` at `/data/papers` (bind mount) and a named volume `tectonic-mcp-cache` at `/data/cache` (seeded from the image's prewarmed cache on first creation);
- sets stateless HTTP (`TECTONIC_MCP_STATELESS_HTTP=true`), container env `TECTONIC_MCP_TRANSPORT=http`, `TECTONIC_MCP_HOST=0.0.0.0`, `TECTONIC_MCP_PORT=8000`, `TECTONIC_CACHE_DIR=/data/cache`;
- passes through `TECTONIC_MCP_ALLOWED_HOSTS` (set it to your public hostname when behind Caddy), `TECTONIC_MCP_ALLOWED_ORIGINS`, `TECTONIC_MCP_READ_ONLY`, `TECTONIC_MCP_OFFLINE`, timeouts, concurrency, log level, contact email;
- hardens the container: `init`, `no-new-privileges`, `cap_drop: ALL`, tmpfs `/tmp`, healthcheck;
- on Linux, if the papers directory is root-owned, `project_create`/writes fail with permission errors — fix ownership (`chown -R 10001:10001 papers`) or use a named volume instead.

### `docker run` without Compose

```bash
# 1. Build
docker build -t tectonic-mcp:0.1.0 .
#    arm64 host: docker build --platform linux/arm64 -t tectonic-mcp:0.1.0 .

# 2. Run HTTP (token required)
TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker run -d --name tectonic-mcp --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  -e TECTONIC_MCP_AUTH_TOKEN="$TOKEN" \
  -e TECTONIC_MCP_ALLOWED_HOSTS=mcp.example.com \
  -v "$PWD/papers:/data/papers" \
  -v tectonic-cache:/data/cache \
  tectonic-mcp:0.1.0
curl http://127.0.0.1:8000/healthz

# 3. Or run over stdio (e.g. a stdio-only client launching the container)
docker run -i --rm -e TECTONIC_MCP_TRANSPORT=stdio \
  -v "$PWD/papers:/data/papers" tectonic-mcp:0.1.0
```

The image defaults to HTTP because that is the remote-deployment story; `-e TECTONIC_MCP_TRANSPORT=stdio` switches to stdio (stdin/stdout; no port/token needed).

### Image details and volumes

| Path | Content | Persistence |
|---|---|---|
| `/data/papers` | LaTeX workspace | Bind mount or named volume — **back this up** (or keep papers in git) |
| `/data/cache` | Tectonic bundle/format cache (prewarmed) | Named volume recommended; disposable/re-downloadable. A named volume is seeded from the image's prewarmed cache on first use |
| `/tmp` | Tectonic/Python temp files | tmpfs; not persistent |
| `/app` | Installed Python package | Image layer, read-only for the runtime user |

- `VOLUME ["/data/papers", "/data/cache"]` is declared so the prewarmed cache is not lost when running without explicit mounts; named volumes are still recommended.
- Backups: back up source files (git or file backup), not the cache. To move a deployment, copy sources + rebuild/re-warm the cache (or copy the cache volume).
- Upgrades: `git pull` (or switch version), then `docker compose build --pull && docker compose up -d`; for `docker run`, rebuild and recreate the container. Re-run `tectonic-mcp warmup` if the Tectonic version changes. The cache volume survives container recreation.
- Publish (maintainer): the `Publish container image (GHCR)` workflow builds multi-arch and pushes `ghcr.io/raine-ovo/tectonic-mcp:<version>` + `:latest` + `:sha-...` on `v*` tags or manual dispatch, then smoke-tests the published amd64 image. Image visibility on GHCR defaults to private — set the package to public if you want anonymous pulls, or document `docker login ghcr.io`.

## 5. systemd (host install)

A hardened unit is provided at [`deploy/systemd/tectonic-mcp.service`](../deploy/systemd/tectonic-mcp.service). Sketch:

```bash
# Dedicated user + directories
sudo useradd --system --home-dir /var/lib/tectonic-mcp --shell /usr/sbin/nologin tectonic-mcp
sudo mkdir -p /opt/tectonic-mcp /srv/papers /srv/tectonic-mcp /etc/tectonic-mcp

# Install server into its own venv and Tectonic into /usr/local/bin
sudo python3 -m venv /opt/tectonic-mcp/venv
sudo /opt/tectonic-mcp/venv/bin/pip install /path/to/tectonic-mcp   # or git+https://github.com/Raine-ovo/tectonic-mcp
sudo bash scripts/install-tectonic.sh --dir /usr/local/bin
sudo chown -R tectonic-mcp:tectonic-mcp /srv/papers

# Environment file (chmod 600): token + HTTP settings + paths
sudo cp .env.example /etc/tectonic-mcp/tectonic-mcp.env
sudo chmod 600 /etc/tectonic-mcp/tectonic-mcp.env
sudoedit /etc/tectonic-mcp/tectonic-mcp.env
#   TECTONIC_MCP_AUTH_TOKEN=<32+ random bytes>
#   TECTONIC_MCP_TRANSPORT=http
#   TECTONIC_MCP_HOST=127.0.0.1
#   TECTONIC_MCP_PORT=8000
#   TECTONIC_MCP_WORKSPACE=/srv/papers
#   TECTONIC_CACHE_DIR=/var/cache/tectonic-mcp
#   TECTONIC_MCP_BIN=/usr/local/bin/tectonic
#   TECTONIC_MCP_ALLOWED_HOSTS=mcp.example.com
#   TECTONIC_MCP_STATELESS_HTTP=true

# Prewarm as the service user (online), then enable the unit
sudo mkdir -p /var/cache/tectonic-mcp && sudo chown tectonic-mcp:tectonic-mcp /var/cache/tectonic-mcp
sudo -u tectonic-mcp TECTONIC_CACHE_DIR=/var/cache/tectonic-mcp TECTONIC_MCP_BIN=/usr/local/bin/tectonic \
  /opt/tectonic-mcp/venv/bin/tectonic-mcp warmup --workspace /srv/papers
sudo cp deploy/systemd/tectonic-mcp.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now tectonic-mcp
systemctl status tectonic-mcp
journalctl -u tectonic-mcp -f
curl http://127.0.0.1:8000/healthz
```

The unit uses `User=tectonic-mcp`, `StateDirectory`/`CacheDirectory`, `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp`, `NoNewPrivileges`, and `ReadWritePaths=/srv/papers /var/lib/tectonic-mcp /var/cache/tectonic-mcp`. Adjust paths/user if you change the layout. To run the **stdio** transport under systemd (e.g. for a socket-activated agent), override `ExecStart` and remove the HTTP env; that is unusual — prefer HTTP for services.

## 6. Tokens and authentication

- Generate: `python -c "import secrets; print(secrets.token_urlsafe(32))"` (32 random bytes). Minimum 16 characters; shorter tokens are rejected at startup.
- Sources: `TECTONIC_MCP_AUTH_TOKEN` env, `TECTONIC_MCP_AUTH_TOKEN_FILE` (file contents, whitespace stripped), `--auth-token`, `--auth-token-file`. Precedence: `--auth-token` clears any file; otherwise file beats env token. Prefer env/file over `--auth-token` (argv is visible via `ps`).
- Required for any non-loopback bind. Loopback (`127.0.0.1`, `localhost`, `::1`) may run without a token, with a warning. `--allow-unauthenticated` / `TECTONIC_MCP_ALLOW_UNAUTHENTICATED=true` is an explicit escape hatch when a proxy enforces auth — never use it on a directly exposed interface.
- `/healthz` is always public; it returns only `{"status","service","version"}`.
- Rotate: generate a new token, update the server env/secret and every client, restart. No sessions persist in stateless mode; tokens live only in memory.
- One token = full access to the configured workspace (read/write/compile/clean unless `--read-only`). There are no per-user roles or audit trails.
- Client-side token env var: the configs use `TECTONIC_MCP_TOKEN`; do not confuse it with the server's `TECTONIC_MCP_AUTH_TOKEN`.

## 7. Offline, cache, and air-gapped operation

- **Warmup:** `tectonic-mcp warmup --workspace /srv/papers --cache-dir /var/cache/tectonic-mcp` compiles a small article (plus `amsmath`, `amssymb`, `graphicx`, `booktabs`, `hyperref`, `xcolor`) and reports `{ok, duration_ms, version, cache_dir, bundle_cached, formats_cached, pdf_bytes, stderr_tail}` in `--json` mode. The warm article cache is roughly tens of MB; templates such as `acmart`/`IEEEtran`/`elsarticle`/`llncs` pull a few more files on first build (hundreds of MB of lazy bundle index is *not* downloaded in full; only needed files).
- **Cache location:** `TECTONIC_CACHE_DIR` env or `--cache-dir` (CLI also exports it to child builds). Docker bakes `/data/cache` and Compose mounts a named volume there. `tectonic_status`/`doctor` report `bundle_cached`, `formats_cached`, `offline_ready`.
- **Offline mode:** `--offline` / `TECTONIC_MCP_OFFLINE=true` passes `--only-cached` to Tectonic **and** disables external citation/literature APIs (`network=false`). Compile, lint, outline, preflight (with `compile=true`), PDF tools, SyncTeX, and local bibliography tools all keep working; `citation_lookup`, `citation_add`, and `literature_search` fail with a network-unavailable error, and `bib_add_entry` remains available for manual BibTeX.
- **No-network mode:** `--no-network` / `TECTONIC_MCP_NETWORK=false` disables only the external metadata APIs; Tectonic may still download bundle files if the cache is cold.
- **Air-gapped:** warm the cache on a connected machine (same platform/architecture), copy the cache directory (or Docker volume) to the offline host, then run with `--offline`. Note that `--only-cached` on a cold cache still tries to fetch the bundle index and fails after ~13 s; always verify `offline_ready=true` from `doctor` before cutting the network.
- **Cold-build warning:** the first build downloads the bundle and can take minutes (measured 217.7 s on a slow relay; acmart cold 108.8 s). `--compile-timeout` defaults to 300 s; if your relay is slower, raise it or prewarm thoroughly.
- **Tectonic version caching:** the cache is keyed by bundle; changing Tectonic versions may re-download. Pin Tectonic 0.17.0 in Docker and scripts; keep the cache volume across upgrades.

## 8. Health checks, logs, monitoring

- HTTP: `GET /healthz` (no auth) → `200` with JSON. Use it for uptime checks, load balancers, and the Docker `HEALTHCHECK` (30 s interval, 5 s timeout, 20 s start period).
- Docker: `docker inspect --format '{{.State.Health.Status}}' tectonic-mcp`; Compose `docker compose ps`.
- systemd: `systemctl status tectonic-mcp`, `journalctl -u tectonic-mcp -f`.
- Logs go to stderr (uvicorn access logs + `tectonic_mcp` logger). `TECTONIC_MCP_LOG_LEVEL=DEBUG` for troubleshooting; avoid debug in production.
- A healthy process does not mean Tectonic works: after deploy, call `tectonic_status` through the client (or `tectonic-mcp doctor` as the service user) to verify `available=true`, `version_supported=true`, `offline_ready=true` if offline.
- Important: a build failure is a normal tool result, not a server error — `/healthz` stays 200 during TeX failures. Monitor tool results/agent feedback for build quality.

## 9. Volumes, backups, upgrades

| Data | Where | Back up? |
|---|---|---|
| Paper sources, `.bib`, figures | workspace (`/data/papers`, `/srv/papers`) | **Yes** — git or file backup |
| Build artifacts, history, renders, manifest | `<project>/.tectonic-mcp/` | No (disposable; `clean_project` removes) |
| Tectonic cache | `TECTONIC_CACHE_DIR` (`/data/cache` volume, `/var/cache/tectonic-mcp`) | Optional — rebuildable; copy to avoid cold downloads |
| Server config/token | `.env`, `/etc/tectonic-mcp/tectonic-mcp.env`, secret file | Securely (password manager/secret store), never in git |

Upgrade paths:

- **pipx/uv:** `pipx upgrade tectonic-mcp` won't work until PyPI publication; currently `pipx install --force "git+https://github.com/Raine-ovo/tectonic-mcp"` or `pipx reinstall`; dev checkouts: `git pull && pip install -e ".[dev]"`.
- **Docker:** `docker compose build --pull && docker compose up -d` (or `docker pull ghcr.io/raine-ovo/tectonic-mcp:<version>` once published) and recreate. Keep the cache volume.
- **systemd:** update the venv install, `systemctl restart tectonic-mcp`, re-run `warmup` if Tectonic changed.
- **Schema/metadata changes:** `server.json` version and `CHANGELOG.md` move with the package version in `pyproject.toml`; release steps are in [development.md](development.md#release).
- Roll back by redeploying the previous version tag; the workspace format (`.tectonic-mcp/`) is internal and disposable, so downgrades only need a rebuild. Existing source projects remain compatible.

## 10. Client connections

See [clients.md](clients.md) and [`examples/clients/`](../examples/clients/). For DSH, the remote config is:

```yaml
- insert:
    - id: mcp-tectonic
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: tectonic
        transport: streamable-http
        url: https://mcp.example.com/mcp
        headers:
          Authorization: !!js '`Bearer ${process.env.TECTONIC_MCP_TOKEN}`'
        toolCallTimeoutMs: 180000
        toolLoading: on-demand
        failOnStartupError: false
```

Tools appear as `mcp__tectonic__<tool>`; resources and images work; MCP prompts are unsupported in DSH (optional in this server).

## 11. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `error: Refusing to bind HTTP to a non-loopback address without authentication` (exit 2) | `--host 0.0.0.0` (or Docker) without token | Set `TECTONIC_MCP_AUTH_TOKEN`/`--auth-token-file`, or bind `127.0.0.1`, or explicitly `--allow-unauthenticated` behind an auth proxy |
| `HTTP auth token is too short` (exit 2) | Token < 16 chars | Use 32 random bytes |
| 401 on `/mcp` | Missing/wrong bearer token; token file empty/unreadable | Check `Authorization: Bearer …`; `TECTONIC_MCP_AUTH_TOKEN_FILE` contents; restart after changes |
| `Invalid Content-Type header` (400) | Missing `Content-Type: application/json` on POST | Clients set this automatically; curl must pass it plus `Accept: application/json, text/event-stream` |
| 421 Misdirected Request | `--allowed-host` set, but the `Host` header differs (proxy rewrites Host, or wrong hostname) | Add the public hostname to `--allowed-host`/`TECTONIC_MCP_ALLOWED_HOSTS`; configure the proxy to preserve the original Host |
| 403 Forbidden Origin | Browser client sends an `Origin` not in `--allowed-origin` | Add the exact browser origin with `--allowed-origin` (or remove Origin-sending intermediary) |
| `Tectonic binary not found` / `doctor` reports NOT FOUND | Tectonic not installed/on PATH or wrong path | Run `scripts/install-tectonic.*`; pass `--tectonic`/`TECTONIC_MCP_BIN`; in Docker it is `/usr/local/bin/tectonic` |
| `Tectonic 0.15.x is too old` | Tectonic < 0.16 | Install 0.17.0 |
| First compile times out | Cold bundle download; slow relay | `tectonic-mcp warmup`, raise `--compile-timeout`/`timeout_seconds` (up to 1800), raise client timeout (`toolCallTimeoutMs: 180000`) |
| `--offline` build fails with missing files | Cache cold or incomplete | Warm online first; check `offline_ready` in `doctor`; then run offline |
| `biblatex` fails with `program not found` / biber | Biber is not bundled | Use `natbib`/BibTeX or `biblatex` with `backend=bibtex` |
| `File 'neurips_2024.sty' not found` | NeurIPS/AAAI classes are not in Tectonic's default bundle | Vendor the `.sty`/`.cls` next to `main.tex` (and any dependent files) |
| `Permission denied` writing projects in Docker | Bind-mounted `papers` not writable by uid 10001 | `sudo chown -R 10001:10001 papers` (Linux) or use a named volume |
| `/healthz` works but `/mcp` 404 | Wrong path/proxy route | Default path is `/mcp` (`--path` / `TECTONIC_MCP_PATH`); Caddyfile routes only `/mcp*` and `/healthz` |
| PDF tools refuse with stale-PDF error | Last build failed; only an older PDF exists | Recompile successfully, or pass an explicit `pdf` path |
| `syncTeX not available` | Last build ran with `synctex=False` or failed | `compile_paper(synctex=True)` and retry |
| `network unavailable` on citation tools | `--offline` / `--no-network` / `TECTONIC_MCP_NETWORK=false` | Enable network or use `bib_add_entry`/`bib_list` offline |
| OpenAlex returns 429 / limited results | Anonymous rate limiting | Use `source="auto"`/`"arxiv"`/`"crossref"`, set `TECTONIC_MCP_CONTACT_EMAIL` and/or `TECTONIC_MCP_OPENALEX_API_KEY` |
| Docker build fails in warmup | No network to Tectonic relay during build, or relay outage | Build with network; retry; check `docker build` logs. The image build requires downloading the bundle |
| `docker compose` errors `Set TECTONIC_MCP_AUTH_TOKEN in .env` | Missing token in `.env` | `cp .env.example .env`, set the token |
| Caddy certificate not issued | DNS not pointing to host, ports 80/443 blocked | Check DNS/firewall; use `tls internal` for LAN-only; `journalctl -u caddy` |
| SSE responses buffered/truncated through proxy | Proxy compression/buffering | Remove `encode`/gzip on `/mcp`; Caddy `flush_interval -1`; nginx `proxy_buffering off` |
| `doctor` shows `trusted`/`shell_escape` unexpectedly | Env `TECTONIC_MCP_TRUSTED`/`TECTONIC_MCP_SHELL_ESCAPE` set | Unset them; shell escape is only for fully trusted documents |

If you hit something not listed here, run `tectonic-mcp doctor --json`, capture the server stderr logs, and open an issue with the version, transport, and redacted config.
