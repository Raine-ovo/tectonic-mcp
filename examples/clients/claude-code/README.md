# Claude Code

Claude Code supports both remote Streamable HTTP and local stdio MCP servers.

## Remote HTTP (recommended; `.mcp.json` in this folder)

Copy `.mcp.json` to your project root (or merge it into `~/.claude.json`), export the token,
and start Claude Code from that directory:

```bash
export TECTONIC_MCP_TOKEN="<your 32+ random byte token>"   # PowerShell: $env:TECTONIC_MCP_TOKEN="..."
claude
```

Claude Code expands `${TECTONIC_MCP_TOKEN}` in `.mcp.json` from the environment. The
`Authorization` header is sent to `https://mcp.example.com/mcp`.

Or register it directly:

```bash
claude mcp add --transport http tectonic https://mcp.example.com/mcp \
  --header "Authorization: Bearer $TECTONIC_MCP_TOKEN"
```

Verify with `/mcp` inside Claude Code; you should see `tectonic` connected with 26 tools.

## Local stdio

```bash
claude mcp add tectonic -- tectonic-mcp --workspace /absolute/path/to/papers
```

or add to `.mcp.json`:

```json
{
  "mcpServers": {
    "tectonic": {
      "type": "stdio",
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

- Use `--workspace` (or `TECTONIC_MCP_WORKSPACE`) so projects are discovered under the right
  root; omit it only when the client's working directory is the workspace.
- If `tectonic-mcp` is installed via `pipx`, make sure the pipx bin directory is on the PATH
  Claude Code sees (or use the absolute path, e.g. `~/.local/bin/tectonic-mcp`).
- A cold Tectonic build can exceed Claude Code's default tool timeout; run
  `tectonic-mcp warmup` once and, if your version exposes it, raise the MCP tool timeout.
- Remote deployment, TLS, and token handling: see [../../../docs/deployment.md](../../../docs/deployment.md).
