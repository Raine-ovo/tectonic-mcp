# Security Policy

`tectonic-mcp` is a single-user MCP server that compiles LaTeX with Tectonic, edits a confined workspace, and can be exposed over authenticated HTTP. We take security reports seriously, especially around authentication, workspace confinement, shell escape, token handling, prompt injection, and container deployment.

## Supported versions

| Version | Supported |
|---|---|
| 0.1.x (pre-release) | ✅ current; security fixes land on `main` and the latest 0.1.x |
| < 0.1.0 | ❌ not released |

This is pre-1.0 software; security fixes may be released as patch/minor versions. There is no long-term support branch yet.

## Reporting a vulnerability

**Please do not open a public GitHub issue, discussion, or PR for a suspected vulnerability.**

Report privately via GitHub's [private vulnerability reporting](https://github.com/Raine-ovo/tectonic-mcp/security/advisories/new) (Security → Report a vulnerability) for the `Raine-ovo/tectonic-mcp` repository. If that is unavailable, contact the maintainer [@Raine-ovo](https://github.com/Raine-ovo) with a minimal report; do not include live tokens or private paper content.

Include:

- affected version/commit (`tectonic-mcp --version`, git SHA if known);
- deployment shape (stdio, loopback HTTP, TLS proxy, Docker/Compose, systemd) and relevant flags/env (redact secrets);
- a clear description of the issue, impact, and prerequisites;
- reproduction steps, proof-of-concept, or a test case (redacted);
- any suggested fix or mitigation you have in mind.

Please give us a reasonable window to investigate and ship a fix before public disclosure. We aim to acknowledge reports within **3 business days**, provide an initial assessment within **7 days**, and coordinate disclosure timing with you. We will credit reporters in the release notes unless you prefer otherwise. We do not currently run a paid bug bounty.

## In scope

Examples of issues we want to hear about:

- **Authentication/authorization:** bypassing the bearer-token check on `/mcp`; accessing tool calls without a token when auth is required; token comparison timing or token leakage in logs/errors; non-loopback bind without a token; Host/Origin guard bypass (`--allowed-host`/`--allowed-origin`); `/healthz` exposing more than status/service/version.
- **Workspace/path confinement:** reading/writing outside the project via MCP tools (`..`, absolute paths, symlinks, Windows drive/UNC paths, encoding tricks); writing into `.git/` or `.tectonic-mcp/`; overwriting files despite the `write_file` guard; `clean_project` deleting sources.
- **Command execution:** reaching `-Z shell-escape` or `\write18` without explicit `--trusted --shell-escape`; bypassing the `--untrusted` default; command injection via paths/arguments.
- **Tectonic/build handling:** a crafted document causing the server to execute code beyond TeX's documented untrusted behavior, leak files outside the project through diagnostics/PDF, or escape the container; denial of service that bypasses the documented limits (compile timeout, concurrency, file/output/PDF bounds).
- **Prompt injection / agent safety:** server behavior that turns untrusted content (paper, `.bib`, metadata, PDF text) into instructions or actions; misleading preflight/verdict behavior that could cause an agent to claim a paper is ready when it is not; citation fabrication enabled by our tooling.
- **Citation/metadata fetchers:** SSRF, arbitrary URL fetch, unsafe redirects, credential leakage, or header injection through identifiers or metadata.
- **PDF/SyncTeX parsing:** crashes, memory exhaustion, or file disclosure triggered by a crafted PDF or SyncTeX file.
- **Supply chain / packaging:** Dockerfile/install-script checksum bypass, unsafe extraction (tar/zip slip), secrets baked into images, GitHub Actions permission issues, or release artifacts not matching the source.
- **Container/systemd hardening:** default configuration that exposes the service, runs as root, mounts sensitive host paths, or drops the documented protections.

## Out of scope / known limitations

These are documented design limitations, not vulnerabilities — please don't report them unless you can show an impact beyond what is described:

- **Tectonic is not a sandbox.** `--untrusted` disables shell escape, but TeX can still read files visible to the server process (`\input`, `\openin`, absolute paths). Running untrusted documents on a host that holds secrets is an operator risk; use the container with a minimal papers mount. See [docs/security.md](docs/security.md).
- **Static bearer token, single tenant.** There is no OAuth, no per-user accounts, no role separation, and no audit log. Anyone with the token has the same workspace access (limited by `--read-only`).
- **No per-project build lock / no request rate limiting.** Concurrent builds of the same project can race; brute-force protection relies on a high-entropy token and proxy rate limits.
- **Missing security headers on the bare server.** TLS, HSTS, and proxy headers are the reverse proxy's job; the bundled Caddyfile shows the intended configuration.
- **`/healthz` is public by design** and exposes only `status`, `service`, `version`.
- **Preflight is not a truth oracle.** It checks build/lint/closure/layout/anonymity heuristics, not scientific correctness, retractions, or venue policy; deep reference verification is out of scope.
- **Prompt injection is an inherent LLM risk.** We document it and avoid making paper content load-bearing; a client/model that follows injected instructions in a paper is outside the server's control.
- **Denial of service by expensive-but-allowed work:** a large paper or slow network can consume CPU until the configured timeout; set container limits and proxy rate limits.
- **Dependency vulnerabilities without a practical exploit path** in this server's usage; still report them — we track dependency updates.
- **Research-documented behavior** (e.g. Tectonic's exit-0 behavior) is not a vulnerability.

## Security model and hardening

Read [docs/security.md](docs/security.md) for the threat model, residual risks, and an operator checklist. Quick summary of intended defaults:

- `--untrusted` builds; shell escape requires `--trusted --shell-escape`.
- HTTP non-loopback requires a token (≥ 16 chars; 32 random bytes recommended); `/mcp` bearer auth; `/healthz` public; Host/Origin allowlists behind a proxy.
- Workspace path confinement for all MCP file tools; writes blocked to `.git/` and `.tectonic-mcp/`; `--read-only` blocks mutations.
- Docker: non-root uid 10001, `cap_drop: ALL`, `no-new-privileges`, loopback-published port, required token, pinned Tectonic SHA-256, `/tmp` tmpfs.
- No telemetry; paper content is not sent to external APIs. `--offline`/`--no-network` stop bundle downloads and metadata calls.

## Safe harbor

We support good-faith security research on your own deployments and the public repository. If you act in good faith, avoid privacy violations, data destruction, and disruption to others, and give us reasonable time to fix before disclosure, we will not pursue legal action or ask GitHub to suspend your account. Do not test against other people's servers or workspaces, and do not exfiltrate data beyond what is needed to demonstrate the issue.

## After a fix

Security fixes are noted in [CHANGELOG.md](CHANGELOG.md) (with credit if desired) and, for advisories, in GitHub Security Advisories. Operators should upgrade the server and, if a token may have leaked, rotate `TECTONIC_MCP_AUTH_TOKEN`/the token file and update clients.
