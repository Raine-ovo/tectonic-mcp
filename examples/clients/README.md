# Client configurations

Ready-to-copy configs for the MCP clients we support. **All values are placeholders** — replace
paths, hostnames, and tokens before use. Never commit a real token; `.env` and `.env.*` are
gitignored.

| Client | File | Transport shown | Token handling |
|---|---|---|---|
| Claude Desktop | [`claude-desktop/claude_desktop_config.json`](claude-desktop/claude_desktop_config.json) | stdio | n/a (local) |
| Claude Code | [`claude-code/.mcp.json`](claude-code/.mcp.json) + [README](claude-code/README.md) | HTTP (remote) | `${TECTONIC_MCP_TOKEN}` expanded by Claude Code |
| Cursor | [`cursor/mcp.json`](cursor/mcp.json) | HTTP + stdio | `${env:TECTONIC_MCP_TOKEN}` (Cursor interpolation) |
| VS Code / Copilot | [`vscode/mcp.json`](vscode/mcp.json) | HTTP + stdio | `${input:tectonic-token}` prompt (password input) |
| Cline | [`cline/cline_mcp_settings.json`](cline/cline_mcp_settings.json) | streamableHttp + stdio | `REPLACE_WITH_YOUR_TOKEN` placeholder |
| Codex CLI | [`codex/config.toml`](codex/config.toml) | HTTP + stdio | `bearer_token_env_var = "TECTONIC_MCP_TOKEN"` |
| DSH (DeepSeek Harness) | [`dsh/cordis.patch.yml`](dsh/cordis.patch.yml) | streamable-http | `!!js` template reading `process.env.TECTONIC_MCP_TOKEN` |

## Placeholders used in these files

- `/absolute/path/to/papers` — workspace root containing your LaTeX projects (must exist; the
  server refuses to start otherwise).
- `/absolute/path/to/tectonic` — Tectonic ≥ 0.16 binary (0.17.0 tested). If `tectonic` is on
  `PATH`, you can drop `TECTONIC_MCP_BIN`.
- `/absolute/path/to/tectonic-cache` — Tectonic cache directory (`TECTONIC_CACHE_DIR`).
  Prewarm it with `tectonic-mcp warmup` (online, once) before using `--offline`.
- `https://mcp.example.com/mcp` — your HTTPS MCP endpoint (reverse proxy in front of
  `tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000`).
- `TECTONIC_MCP_TOKEN` — your bearer token in the client's environment (32+ random bytes).
  On the server side this is passed as `TECTONIC_MCP_AUTH_TOKEN` (or `--auth-token-file`);
  the names differ on purpose so the client and server secrets are not confused.
- `REPLACE_WITH_YOUR_TOKEN` — literal placeholder for clients without verified env expansion;
  replace it in your local copy (Cline also lets you paste the header in its UI).

## Choosing a transport

- **Local / single user / stdio:** use the stdio entries. No port, no token, no TLS. The server
  runs as a child process of the client and inherits the workspace you pass.
- **Remote / shared machine / phone or web clients:** run the HTTP transport behind HTTPS
  (Caddy/nginx), set `TECTONIC_MCP_AUTH_TOKEN`, and add `--allowed-host mcp.example.com`
  (or `TECTONIC_MCP_ALLOWED_HOSTS`) on the server. See [../../docs/deployment.md](../../docs/deployment.md).
- **DSH:** Streamable HTTP with `serverName: tectonic` exposes tools as `mcp__tectonic__<tool>`;
  `toolCallTimeoutMs: 180000` is recommended because a cold Tectonic build can take minutes.
  DSH supports tools, resources, and image content (`pdf_render`), but **not MCP prompt
  templates**; the prompts in this server are optional conveniences, not required for the loop.

## Timeouts

Warm builds are ~1–3 s, but a cold build downloads the Tectonic bundle and can take minutes.
Set the client's tool timeout to at least 180 s where configurable:
`toolCallTimeoutMs: 180000` (DSH), `tool_timeout_sec = 180` (Codex), or the equivalent
per-client setting. Prefer running `tectonic-mcp warmup` once after installation.

## Verify a remote endpoint

```bash
curl -fsS https://mcp.example.com/healthz
# {"status":"ok","service":"tectonic-mcp","version":"0.1.0"}

# 401 without a token; 200 with a valid bearer token and MCP headers
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://mcp.example.com/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  --data '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'
```

Per-client notes, caveats, and the full configuration matrix: [../../docs/clients.md](../../docs/clients.md).
