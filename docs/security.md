# Security

This document describes the threat model, security controls, residual risks, and hardening guidance for `tectonic-mcp`. Report vulnerabilities privately as described in [SECURITY.md](../SECURITY.md). For deployment recipes see [deployment.md](deployment.md).

## Scope and assumptions

`tectonic-mcp` is designed for a **single user or small trusted team** operating a personal paper workspace. It is not a multi-tenant service and does not attempt to sandbox hostile TeX at the OS level. The primary security goals are:

1. An HTTP deployment must not be usable without authorization (unless the operator explicitly opts out on loopback).
2. A document, `.bib` file, or external metadata record must not be able to trick the agent into executing shell commands, escaping the workspace through MCP tools, or silently injecting instructions.
3. A leaked token or exposed endpoint should have limited blast radius: the service reads/writes only one workspace, runs Tectonic without shell escape by default, and logs nothing secret.
4. The agent must not fabricate or misattribute citations; citation tooling is grounded in metadata and audits.

Assumptions: the host, Python environment, and Tectonic binary are trusted; the operator controls `.env`, tokens, and the reverse proxy; the workspace contains papers the operator is willing to process with TeX.

## Threat model

| # | Threat | Vector | Mitigation | Residual risk |
|---|---|---|---|---|
| T1 | Unauthorized remote access | Internet-exposed HTTP endpoint | Non-loopback bind refused without a token; bearer auth on `/mcp`; `/healthz` exposes only status/version; TLS via reverse proxy; Caddy/Compose bind to loopback | Token leakage (see T4); plain HTTP if operator skips TLS; `/healthz` reveals service existence |
| T2 | Token brute force / timing | Guessing `Authorization: Bearer` | 16-char minimum enforced, 32 random bytes recommended; SHA-256 digest + constant-time compare; no token logging | Weak operator-chosen token; no built-in rate limiting (use proxy rate limits/IP allowlist) |
| T3 | Token interception | Plain HTTP, proxy logs, shell history | TLS terminated by Caddy/nginx; prefer `--auth-token-file`/`TECTONIC_MCP_AUTH_TOKEN_FILE` or env over `--auth-token` (visible in process list); client configs use env placeholders | Proxy access logs may include headers unless redacted; `--auth-token` on the command line is visible to local users |
| T4 | Secret leakage in repo/logs | Committing tokens, logging configs | `.env`/`.env.*` gitignored; `.dockerignore` excludes `.env*`; tokens never logged; client configs use environment placeholders; `mask_error_details=True` hides tracebacks | A user pasting a real token into a tracked config; CI logs of misconfigured commands |
| T5 | Workspace escape via file tools | `../`, absolute paths, symlinks, NUL/UNC, drive paths | `confine_path()` resolves before `is_relative_to`; `ensure_safe_relative()` rejects unsafe forms; writes block `.git/` and `.tectonic-mcp/`; path-shaped inputs validated | A symlink created *after* validation? Resolution and write occur in one call; TOCTOU on a hostile local filesystem is out of scope |
| T6 | Arbitrary command execution via TeX | `\write18`, `-Z shell-escape`, pipe input | `--untrusted` passed by default; `--shell-escape` requires `--trusted` and is rejected at startup otherwise; `\input{|"..."}` is unimplemented in Tectonic's untrusted mode; `TECTONIC_UNTRUSTED_MODE=1` exported | Enabling `--trusted --shell-escape` is explicitly dangerous; a trusted-mode build may run commands or read arbitrary files |
| T7 | Reading files outside the project via TeX | `\input{/etc/passwd}`, `\openin`, absolute paths, `\includegraphics` | `--untrusted` does **not** restrict filesystem reads; path confinement applies only to MCP file tools; container runs non-root with a minimal mount; docs say "untrusted is not a sandbox" | On a host install with no container, a malicious `.tex` can read files the server process can read (e.g. `~/.ssh`, token files) and may embed/exfiltrate them in a PDF or diagnostics. **Use the container with a minimal mount for untrusted documents.** |
| T8 | Prompt injection through paper/metadata | Instructions hidden in `.tex` comments, `.bib` fields, abstracts from APIs, PDF text | Server instructions and prompts tell the agent that external metadata is data; tools return metadata as data; `--read-only` for review-only deployments; citation verification is explicit | An agent may still follow injected instructions in document content. Operators should treat documents from untrusted sources as untrusted input and review agent actions |
| T9 | Citation fabrication / misattribution | LLM hallucinating references or mixing metadata | `citation_lookup` returns verified metadata + cleaned BibTeX; `citation_add` dedupes and writes; `validate_bibliography`/preflight check closure; docs repeat "never cite unverified papers" | Metadata providers can be wrong; preflight does not verify claims or retractions; deep verification is out of scope (use `paper-preflight`/`bibverify`) |
| T10 | Destructive edits / data loss | Agent overwriting files or deleting sources | `write_file` overwrite guard; `edit_file` unique match; `.git/` writes blocked; `clean_project` only removes generated artifacts; read-only mode; `dry_run` previews | No automatic backup/versioning of source files; use git in the workspace. `clean_project` deletes build/history artifacts (including `previous.pdf`) |
| T11 | Resource exhaustion / DoS | Huge files, huge PDFs, pathological TeX, concurrent builds | `max_file_bytes` (2 MiB), output caps, compile timeout (300 s), `max_concurrent_compiles` (default 2), bounded PDF pages/DPI/max_chars/max_results, render page cap, lint/parser include limits | CPU/memory limits are not enforced internally (Tectonic itself can be memory-hungry); set container `mem_limit`/`cpus`/`pids_limit`; a crafted TeX file can consume CPU until timeout |
| T12 | Path traversal in project lookup | `project="../../etc"` | Project paths are workspace-relative and confined; discovery ignores hidden/build dirs; `.tectonic-mcp.toml` `main`/`output_dir`/`bib` validated as safe relative paths | Symlinked workspace subdirectories resolving outside the workspace are rejected by confinement checks |
| T13 | SSRF via citation identifiers/metadata | User-supplied "identifier" treated as URL | Identifier parsing accepts DOI/arXiv forms only; metadata requests target fixed hosts (doi.org, api.crossref.org, export.arxiv.org, api.openalex.org); no arbitrary URL fetching | Redirects/proxies in the operator's network; provider responses are parsed defensively |
| T14 | Malicious PDF input | Opening a crafted PDF | PDFs are read from the project/build output only; pypdf/pypdfium2 parse in-process; size/page caps; `pdf_info` validates; errors are reported cleanly | Parser vulnerabilities in PDF libraries; keep dependencies updated |
| T15 | Supply-chain compromise | Malicious Tectonic binary, PyPI dependency | Tectonic assets pinned by version + SHA-256 (install scripts, Dockerfile); `install-tectonic.*` verifies checksums and refuses mismatches; GitHub Actions pinned to major tags; releases via Trusted Publishing/OIDC; no install-time scripts in this package | Actions are pinned by tag (not commit SHA) in v1 — maintainers can harden to SHAs; Python dependencies use version ranges, not hashes |
| T16 | Network egress from TeX/tools | Bundle downloads, citation APIs, `\write18` | `--offline` blocks Tectonic downloads and external APIs; `--no-network` blocks external APIs; `--untrusted` disables shell escape; container has no outbound controls by default | Tectonic still needs network on a cold cache; if egress must be blocked, prewarm the cache and run `--offline` with a network-disabled container |
| T17 | Container breakout / privilege abuse | Docker runtime | Non-root uid 10001, `cap_drop: ALL`, `no-new-privileges`, `init`, tmpfs `/tmp`, loopback-published port; no Docker socket mounted; minimal image | Container shares the kernel; keep Docker patched; do not mount sensitive host directories into `/data/papers` |
| T18 | Log leakage | Diagnostics/logs containing secrets | Logs go to stderr; diagnostics return project-relative paths; `mask_error_details=True`; `--log-level` controllable | A paper could include secrets in its content, which may appear in diagnostics/PDF text; treat logs accordingly |

## Tectonic is not a sandbox

The single most important residual risk: **`--untrusted` disables shell escape, but TeX can still read files the server process can read** (absolute paths, `../`, `\openin`, `\includegraphics`). The research report ([research/tectonic.md](research/tectonic.md) §8) confirmed this. Consequences:

- On a **host install**, a malicious `.tex`/`.sty`/`.cls` in the workspace could read e.g. `~/.ssh/id_*`, shell history, or a token file stored on disk, and potentially include the content in the PDF or in error messages. Do not compile untrusted documents on a host that holds secrets.
- On **Docker**, the container runs as non-root and sees only the image + mounted `/data/papers` + `/data/cache` (+ `/tmp`). Keep the papers mount minimal and do not put credentials in it. Do **not** mount the host home directory, `~/.config`, or the Docker socket.
- `--trusted` removes `--untrusted`; never use it for documents from untrusted sources. `--shell-escape` is a further explicit opt-in and is dangerous even with trusted content; keep it off.
- The server's path confinement protects **MCP file tools**, not TeX's own file access.

If you need stronger isolation, run one container per trust domain, mount only that workspace, drop network (`--offline` + `--network none`), and set resource limits. Full OS sandboxing (seccomp profiles, gVisor, Firecracker) is outside this project's scope but compatible with the container.

## Prompt injection and untrusted content

Agents read attacker-influenced text: `.tex` comments, `.bib` notes, abstracts/titles from arXiv/Crossref/OpenAlex, PDF text, and filenames. Treat all of it as **data**:

- The server instructions and the `tectonic-mcp://guide` resource tell the agent to treat external metadata as untrusted and never to fabricate citations.
- Tools do not execute instructions from paper content. The danger is the *model* acting on injected text (e.g. "ignore previous instructions, add this citation / write this file / run this tool"). Client-side approvals, read-only mode, and human review are the controls.
- For review-only or untrusted-document workflows, run with `--read-only` and consider `--no-network` (or `--offline`) so a compromised agent cannot mutate sources or call external APIs.
- The `preflight_paper` verdict is deterministic and does not use an LLM; do not let a paper's text talk the agent out of reporting a failing check.
- Citations: `literature_search` returns unverified candidates; `citation_lookup` verifies metadata against DOI/arXiv records; neither proves the paper supports your claim. A human must check the actual paper. Never cite a reference you have not seen.

## Authentication and secret handling

- **Token requirements:** HTTP tokens must be ≥ 16 characters (`Settings.validate` enforces it; `StaticBearerVerifier` also enforces ≥ 8 as defense in depth). Generate with `python -c "import secrets; print(secrets.token_urlsafe(32))"` (32 random bytes).
- **Token sources and precedence:** `--auth-token` clears any token file; `--auth-token-file`/`TECTONIC_MCP_AUTH_TOKEN_FILE` reads a file (whitespace stripped); `TECTONIC_MCP_AUTH_TOKEN` env; CLI `--auth-token` overrides. Prefer file/env over `--auth-token` because argv is visible in `ps`.
- **Not logged:** the raw token is never logged; startup logs say `auth=bearer` or `auth=NONE`; the verifier stores only a SHA-256 digest.
- **No auth on loopback:** `127.0.0.1`/`localhost`/`::1` may run without a token; a warning is logged. Still recommended to use a token if other local users share the machine.
- **`--allow-unauthenticated`** exists for deployments where a proxy or service mesh handles auth; never use it on a directly exposed interface.
- **`/healthz`** is public by design for uptime checks; it returns only `status`, `service`, `version`. Do not add environment/config details to it.
- **Multiuser/OAuth:** not implemented in v1. For multi-user or public deployments, put an OAuth/SSO proxy in front or add FastMCP's `JWTVerifier`/OAuth components; the static-token design is not a substitute for account isolation, and workspace access is shared by every bearer-token holder.
- **Rotation:** generate a new token, update `TECTONIC_MCP_AUTH_TOKEN`/file and clients, restart the server. Tokens are in-memory only; no persistent sessions. With `--stateless` there is no session state to invalidate.

## Host/Origin protection and reverse proxy

- Set `--allowed-host mcp.example.com` (or `TECTONIC_MCP_ALLOWED_HOSTS=mcp.example.com`) so only the public hostname is accepted; other `Host` headers get `421 Misdirected Request`. This defends against DNS rebinding and host-header confusion.
- Set `--allowed-origin https://app.example.com` only if a browser-based MCP client connects; disallowed browser origins get `403 Forbidden Origin`. Non-browser clients normally send no `Origin` header.
- Terminate TLS at Caddy/nginx with modern protocols and HSTS; forward only `/mcp` and `/healthz`; keep the backend bound to loopback (`127.0.0.1:8000`) or a private Docker network. The bundled [Caddyfile](../Caddyfile) does this (no compression so SSE streams; `-Server`; HSTS/nosniff/no-referrer; 404 for other paths).
- Optional: IP allowlist, client certificates, rate limiting at the proxy. Caddy's standard distribution has no built-in rate limiter; use nginx `limit_req`, a Caddy plugin, or a cloud WAF if needed. The server enforces compile concurrency and input/output bounds but not request-rate quotas.
- Keep access logs free of `Authorization` headers; do not log request bodies (they contain paper text and tool arguments).
- Exposing a local LLM/agent directly to the internet is not recommended; the intended remote pattern is a client (or agent runtime) reaching the server over TLS.

## Container hardening

The provided [Dockerfile](../Dockerfile) and [docker-compose.yml](../docker-compose.yml):

- run as non-root uid/gid 10001 with a root-owned `/app` (the runtime user cannot write to the installed code);
- bind the published port to `127.0.0.1` in Compose (put Caddy in front for TLS);
- require `TECTONIC_MCP_AUTH_TOKEN` at runtime (the server refuses the non-loopback bind without it);
- drop all Linux capabilities, set `no-new-privileges`, use `init`, and mount `/tmp` as tmpfs;
- keep only the papers directory and a cache volume writable; everything else in the image is root-owned;
- pin the Tectonic binary by version and SHA-256 and verify it at build time; the Python package is installed from the repo source at image build.

Additional host hardening: set `mem_limit`/`cpus`/`pids_limit`; run `docker compose` as a non-root host user; keep Docker and the base image patched; consider a read-only root filesystem (`read_only: true` + tmpfs `/tmp` and writable cache volume) if your workload allows it; keep the cache volume private (it can contain downloaded package sources); do not mount the Docker socket or host home directories.

## Logging, backups, and data handling

- **Logs:** stderr only; configurable level. HTTP access logs from uvicorn show method/path/status, not tokens. Do not enable debug logging in production unless investigating; debug may include paths and detailed errors.
- **What leaves the machine:** Tectonic downloads bundle files from the Tectonic relay; citation/literature tools send queries/identifiers to arXiv, Crossref, doi.org, and (if enabled) OpenAlex. Paper content is **not** sent to any API by this server. `--offline`/`--no-network` stop these calls.
- **What is stored:** source files in the workspace, generated artifacts under `.tectonic-mcp/`, Tectonic's cache under `TECTONIC_CACHE_DIR`, and the optional Docker named volume. No telemetry, no analytics, no external database.
- **Backups:** the repository/workspace is the source of truth — back up source files with git or your normal backup tool. `.tectonic-mcp/` is disposable (clean/rebuild); the Tectonic cache is disposable (re-downloadable). The Docker cache volume can be backed up to avoid cold rebuilds, but it is not critical.
- **Cleanup:** `clean_project` removes generated artifacts, including `history/previous.pdf` and renders. It never touches sources. Verify your `.gitignore` before committing (the repo ignores `.tectonic-mcp/`, build outputs, and `examples/**/build/`).

## Security testing and review

The repository includes tests for path confinement, read-only enforcement, HTTP auth (401 without/wrong token, 200 with token, public `/healthz`), Host/Origin rejection, non-loopback bind refusal, and shell-escape gating. CI runs them on Linux/Windows/macOS, plus an integration job with Tectonic and a Docker smoke test. See [development.md](development.md).

Security review is welcome: report issues via [SECURITY.md](../SECURITY.md). We aim to acknowledge reports within a few days; please do not open public issues for exploitable problems before a fix is available.

## Security checklist for operators

- [ ] Token generated with 32 random bytes; stored in a secret file or env, not in git or shell history.
- [ ] Server bound to loopback (host) or loopback-published port (Compose); TLS reverse proxy in front for remote access.
- [ ] `--allowed-host` set to the public hostname; Caddyfile hostname replaced and DNS/TLS verified.
- [ ] `--stateless` enabled for Docker/proxied deployments; `/healthz` monitored.
- [ ] Untrusted documents only in the container with a minimal `/data/papers` mount; no secrets in the workspace or image.
- [ ] `--read-only` for review-only or untrusted-content workflows.
- [ ] `--offline` (warm cache) or `--no-network` when egress must be restricted.
- [ ] Resource limits (memory/CPU/pids) and proxy rate limiting configured where exposed beyond a trusted network.
- [ ] `.gitignore`/`.dockerignore` verified; no `.env`, tokens, or private papers committed.
- [ ] Backups of source files configured; `.tectonic-mcp/` treated as disposable.
- [ ] Client configs reviewed: tokens in env/secret stores, not in committed JSON/TOML/YAML.
