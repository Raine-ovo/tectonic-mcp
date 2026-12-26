# Client guide

`tectonic-mcp` speaks standard MCP over **stdio** (default) or **Streamable HTTP** (`serve --transport http`). This page lists the clients we verified configuration shapes for (2026-12-26 research, see [research/ecosystem.md](research/ecosystem.md) §5.4), how to wire each one, and client-specific caveats.

Copy-ready files live in [`examples/clients/`](../examples/clients/). All values there are placeholders — replace paths, hostname, and token; never commit a real token.

## Support matrix

| Client | Remote HTTP | Auth options | Local stdio | Config file / shape |
|---|---|---|---|---|
| **Claude Desktop** | ✅ custom connectors (remote MCP) | OAuth, API key, custom header | ✅ | `claude_desktop_config.json` → `{"mcpServers": {"tectonic": {"command": …, "args": […], "env": {…}}}}` |
| **Claude Code** | ✅ `--transport http` | `--header "Authorization: Bearer …"`, OAuth | ✅ | `.mcp.json` / `~/.claude.json` / `claude mcp add` |
| **Cursor** | ✅ | `headers`, OAuth 2.1 | ✅ | `.cursor/mcp.json` or `~/.cursor/mcp.json` → `{"mcpServers": {…}}`; `${env:NAME}` interpolation |
| **VS Code / Copilot** | ✅ | headers, `inputs` prompt, OAuth | ✅ | `.vscode/mcp.json` → `{"inputs": […], "servers": {…}}` (top-level `servers`, not `mcpServers`) |
| **Cline** | ✅ Streamable HTTP | headers, OAuth via UI | ✅ | `cline_mcp_settings.json` → `{"mcpServers": {…}}`; **must** set `"type": "streamableHttp"` |
| **OpenAI Codex** | ✅ | `bearer_token_env_var`, `http_headers`, OAuth | ✅ | `~/.codex/config.toml` → `[mcp_servers.tectonic]` |
| **DSH (DeepSeek Harness)** | ✅ Streamable HTTP | `headers` (static/bearer, `!!js` templates), OAuth | ✅ | `@deepseek-ai/dsh-mcp-client` config (`cordis.patch.yml` / bundle) |
| **Generic MCP client** | ✅ | Bearer/OAuth | ✅ | `{"mcpServers": {"tectonic": {"type": "http", "url": "…", "headers": {…}}}}` |

All remote configs assume `https://mcp.example.com/mcp`, a valid token in the client's environment, and TLS termination in front of the server. See [deployment.md](deployment.md#3-reverse-proxy-and-tls).

## Common placeholders

| Placeholder | Meaning |
|---|---|
| `/absolute/path/to/papers` | Workspace root (must exist; contains projects) |
| `/absolute/path/to/tectonic` | Tectonic ≥ 0.16 binary (0.17.0 tested); omit if on `PATH` |
| `/absolute/path/to/tectonic-cache` | `TECTONIC_CACHE_DIR`; prewarm with `tectonic-mcp warmup` |
| `https://mcp.example.com/mcp` | HTTTP endpoint behind TLS |
| `TECTONIC_MCP_TOKEN` | Client-side env var holding the bearer token (server-side name is `TECTONIC_MCP_AUTH_TOKEN`) |
| `REPLACE_WITH_YOUR_TOKEN` | Literal placeholder for clients without verified env expansion (Cline) |

On Windows, prefer forward slashes or escaped backslashes in JSON (`C:/Users/you/papers`); if `tectonic-mcp` is installed with pipx, use the full path to the console script (`%USERPROFILE%\.local\bin\tectonic-mcp.exe`) when the client does not inherit your shell `PATH`.

## Claude Desktop

**Local stdio** — copy [`examples/clients/claude-desktop/claude_desktop_config.json`](../examples/clients/claude-desktop/claude_desktop_config.json) into `%APPDATA%\Claude\claude_desktop_config.json` (Windows) or `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS), then restart Claude Desktop. Edit `command`/`args`/`env` as needed. `command` must be an executable on PATH or an absolute path.

**Remote** — Claude Desktop's remote MCP support uses **custom connectors**, configured through the Claude UI (Settings → Connectors → Add custom connector), not JSON:

- Requires a **public HTTPS endpoint on port 443** reachable from Anthropic's network. `localhost`, VPN-only hosts, and non-443 ports do not work.
- Sign-in options: OAuth (not implemented by this server in v1), **API key**, or **custom header**. For a personal server behind [Caddy](../Caddyfile), choose the custom-header/API-key option and send `Authorization: Bearer <token>`.
- The connector talks to `/mcp`; `/healthz` is useful for pre-checks but is not the MCP endpoint.
- Claude's connector list may cache tools; reconnect after upgrading the server if the tool surface changed.

## Claude Code

Remote (recommended):

```bash
export TECTONIC_MCP_TOKEN="<token>"
claude mcp add --transport http tectonic https://mcp.example.com/mcp \
  --header "Authorization: Bearer $TECTONIC_MCP_TOKEN"
```

Or copy [`examples/clients/claude-code/.mcp.json`](../examples/clients/claude-code/.mcp.json) into the project root; Claude Code expands `${TECTONIC_MCP_TOKEN}` from the environment. Local stdio:

```bash
claude mcp add tectonic -- tectonic-mcp --workspace /absolute/path/to/papers
```

Details and notes: [`examples/clients/claude-code/README.md`](../examples/clients/claude-code/README.md). Verify with `/mcp` inside Claude Code.

## Cursor

Copy [`examples/clients/cursor/mcp.json`](../examples/clients/cursor/mcp.json) to `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global). It contains both:

- `tectonic` — remote HTTP using `Authorization: Bearer ${env:TECTONIC_MCP_TOKEN}`; export `TECTONIC_MCP_TOKEN` in the environment Cursor runs in.
- `tectonic-local` — stdio. Delete the entry you do not use.

Cursor supports `${env:NAME}` interpolation and OAuth 2.1 for servers that advertise it (this server uses static bearer tokens in v1).

## VS Code / GitHub Copilot

Copy [`examples/clients/vscode/mcp.json`](../examples/clients/vscode/mcp.json) to `.vscode/mcp.json`. VS Code uses a top-level `servers` object (and `inputs`), unlike the `mcpServers` shape of most other clients:

- `tectonic` — remote HTTP; the token is prompted for once via a password `inputs` entry (`${input:tectonic-token}`) rather than stored in the file.
- `tectonic-local` — stdio; delete if unused.

Open the MCP servers view in VS Code (Command Palette → "MCP: List Servers") to start/trust the server, then use Agent mode. Keep the secret out of the JSON by using the input prompt.

## Cline

Copy [`examples/clients/cline/cline_mcp_settings.json`](../examples/clients/cline/cline_mcp_settings.json) into Cline's MCP settings file (or paste the entries in the Cline MCP UI). Key points:

- For remote HTTP you **must** set `"type": "streamableHttp"`; omitting `type` makes Cline fall back to legacy SSE.
- Replace `REPLACE_WITH_YOUR_TOKEN` in your local copy (or configure the header through the Cline UI). The token is not env-expanded in this example because Cline expansion behavior was not verified.
- `tectonic-local` is included as a disabled stdio alternative (`"disabled": true`); enable it and disable `tectonic` if you prefer local runs.
- `autoApprove` is empty on purpose: keep approvals on for write/clean tools, especially on a remote server.

CLI alternative: `cline mcp add tectonic https://mcp.example.com/mcp --transport http --header "Authorization: Bearer <token>"` (flags depend on your Cline version).

## OpenAI Codex

Merge [`examples/clients/codex/config.toml`](../examples/clients/codex/config.toml) into `~/.codex/config.toml`:

```toml
[mcp_servers.tectonic]
url = "https://mcp.example.com/mcp"
bearer_token_env_var = "TECTONIC_MCP_TOKEN"
tool_timeout_sec = 180
```

Export `TECTONIC_MCP_TOKEN` before launching Codex; `bearer_token_env_var` keeps the token out of config and logs. A local stdio variant is included as comments. Codex also supports `http_headers`, `env_http_headers`, and OAuth; `bearer_token_env_var` is the cleanest for a static token.

## DSH (DeepSeek Harness)

Copy/merge [`examples/clients/dsh/cordis.patch.yml`](../examples/clients/dsh/cordis.patch.yml):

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

DSH-specific behavior (from the installed `@deepseek-ai/dsh-mcp-client` documentation, 2026-12-26):

- Tools appear as `mcp__tectonic__<tool>` (e.g. `mcp__tectonic__compile_paper`). Server names must be unique; `serverName: tectonic` is the intended key.
- **`toolCallTimeoutMs: 180000`** overrides the 60 s default. Cold Tectonic builds can exceed 60 s; warm builds are 1–3 s. Keep the server warmed to stay under the default.
- **`toolLoading: on-demand`** exposes one loader plus a one-line catalog per tool instead of putting all 26 schemas in every prompt. Use `eager` if you prefer all tools listed up front. There is also an `mcp__tectonic__load_tools` loader; no server tool is named `load_tools`, so there is no collision.
- **Images are supported** (when the model accepts image input and attachments are enabled): `pdf_render` page images reach the model as MCP image content. Text-only clients still get saved render paths and metadata.
- **MCP prompts are not supported** by DSH. This server's `write_section`, `fix_build`, `review_paper`, `add_citations`, and `submission_preflight` prompts are optional conveniences — the same workflow is encoded in the server instructions, the `tectonic-mcp://guide` resource, and the tool descriptions.
- **Resources are read on demand**; `tectonic-mcp://guide`, `templates`, `latex-cheatsheet`, `submission-checklist`, and `projects` are available where the client exposes resources.
- DSH negotiates protocol version `2026-07-28` when available and validates `structuredContent` against each tool's `outputSchema`; this server advertises output schemas for all 26 tools and returns validated structured results.
- The server instructions are well under DSH's 32 KiB cap; `mask_error_details` keeps tool errors concise.
- DSH scrubs ambient `*KEY*`, `*SECRET*`, `*TOKEN*`, and `DSH_*` env vars for stdio servers; explicit `env` survives. For remote HTTP, the `!!js` template reads `process.env.TECTONIC_MCP_TOKEN` in DSH's own environment; `expandTemplates: true` + `${credential:REF}` is an alternative for DSH's credentials provider.
- `failOnStartupError: false` lets DSH start even if the server is temporarily unreachable (e.g. while your VPS reboots); tools will error until it reconnects (DSH retries with exponential backoff).

Local DSH stdio is possible in principle but the verified configuration is remote Streamable HTTP; use the documented DSH stdio fields (`command`/`args`/`env`) if you need it.

## Timeouts and long builds

Warm builds are ~1–3 s; a **cold** build downloads the Tectonic bundle and can take minutes (measured 217.7 s on a slow relay; first `acmart` build 108.8 s). Mitigations:

1. Run `tectonic-mcp warmup` on the server after installation/upgrade (the Docker image does this at build time).
2. Build each project/template once online before relying on it (the ACM template pulls the most files).
3. Set the client tool timeout to at least 180 s where configurable: `toolCallTimeoutMs: 180000` (DSH), `tool_timeout_sec = 180` (Codex), or the client's equivalent.
4. Raise `--compile-timeout` / `TECTONIC_MCP_COMPILE_TIMEOUT` (default 300 s, max 1800 s per call) if your relay is slow.
5. If a call still times out, the server kills the Tectonic process tree and returns a `compile-timeout` diagnostic; rerun after warming.

## Tools, resources, and prompts across clients

- All clients get the **26 tools**; clients that render structured output get both the JSON result and a short text summary.
- **PDF images:** `pdf_render` returns MCP image content. Clients with image support (Claude Desktop/Code, Cursor, VS Code, Cline, DSH with image input enabled, Codex where supported) show pages inline; others can read the saved paths under `.tectonic-mcp/renders/`.
- **Prompts:** supported by Claude Desktop/Code, Cursor, VS Code, Cline, Codex (as slash commands/commands where exposed), **not** by DSH. They are optional.
- **Resources:** supported by most clients including DSH; optional.
- **Tool names are a stable contract**; treat `tectonic_status`, `compile_paper`, `preflight_paper`, etc. as API. See [tools.md](tools.md).

## Troubleshooting by client

| Symptom | Check |
|---|---|
| Client cannot spawn `tectonic-mcp` | Is it on the client's PATH? Use an absolute path or the pipx venv script; on Windows include `.exe` / full path |
| `Tectonic binary not found` from a stdio server | Set `TECTONIC_MCP_BIN` in the client's `env` block, or install Tectonic and restart the client so PATH refreshes |
| 401 from a remote client | Token env var set in the client's environment; header is `Authorization: Bearer …`; server was restarted with the same token |
| 421 / 403 from a remote client | Server `--allowed-host` / `--allowed-origin` must match the public hostname/origin; proxy must preserve the `Host` header |
| Tool call times out | Run `warmup`; raise the client tool timeout; check server logs for a `compile-timeout` result |
| Client shows "no tools" | Reconnect/refresh the MCP server; DSH: check `serverName` and logs; Claude Code: `/mcp`; VS Code: MCP servers view |
| Cline remote server fails | Ensure `"type": "streamableHttp"` is set (not omitted, not `sse`) |
| DSH prompts missing | Expected: DSH does not support MCP prompts. Use tools/resources |
| Images not visible in DSH | Enable image input/attachments in DSH; check the model accepts images; inspect saved render paths |

For server-side issues (401, 421, cache, Docker permissions) see [deployment.md](deployment.md#11-troubleshooting).
