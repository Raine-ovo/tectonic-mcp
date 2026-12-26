<!-- mcp-name: io.github.Raine-ovo/tectonic-mcp -->

# tectonic-mcp

**A Tectonic-native MCP server for LaTeX paper writing: structured builds, citation integrity, PDF review, and submission preflight — with zero TeX Live install.**

[![CI](https://github.com/Raine-ovo/tectonic-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Raine-ovo/tectonic-mcp/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11–3.13](https://img.shields.io/badge/python-3.11--3.13-blue.svg)](pyproject.toml)
[![MCP tools: 26](https://img.shields.io/badge/MCP%20tools-26-6f42c1.svg)](docs/tools.md)

English · [简体中文](README.zh-CN.md) · [Documentation](docs/) · [Architecture](docs/architecture.md) · [Deployment](docs/deployment.md) · [Security](docs/security.md) · [Changelog](CHANGELOG.md)

---

`tectonic-mcp` turns the [Tectonic](https://tectonic-typesetting.github.io/) typesetting engine into a paper-writing environment for MCP clients (Claude Desktop, Claude Code, Cursor, VS Code, Cline, Codex, DSH, …). Instead of wrapping a compile command, it parses Tectonic's TeX log, BibTeX `.blg`, and the rendered PDF into **typed, actionable results**: file/line diagnostics with hints, a compile → diagnose → fix loop, a citation closure check, BibTeX import from DOI/arXiv, PDF inspection and page rendering, SyncTeX source ↔ PDF mapping, and a one-call `preflight_paper` gate — all inside a confined workspace, with safe defaults and an optional authenticated remote deployment.

> **Status: 0.1.0 — pre-release.** The server is implemented and tested (26 tools, 5 prompts, 5 resources, 6 bundled templates, CI). It is **not yet on PyPI**, no GHCR image is published yet, and it is **not yet listed in the MCP Registry** — see [Install](#install) for what works today, [Roadmap](#roadmap) for what is planned, and [CHANGELOG.md](CHANGELOG.md) for the release record.

## Why Tectonic — and why this server

Tectonic is a self-contained TeX engine: one binary, automatic reruns, BibTeX built in, and a lazy bundle that downloads only the files a paper actually needs. That makes it the right engine for an agent-owned build loop — no multi-gigabyte TeX Live, no `latexmk` heuristics, reproducible across machines.

But Tectonic's exit code is not a quality signal, and our research (`docs/research/`) measured exactly where papers break:

- **Exit 0 does not mean clean.** Undefined `\ref`/`\cite` and multiply-defined labels appear *only* in the TeX log, never on stderr. BibTeX errors and missing `.bib` files also exit 0. A thin `subprocess.run` wrapper silently accepts a broken paper; `tectonic-mcp` parses `.log`, `.blg`, and the PDF, then decides `success` / `success_with_warnings` / `degraded` / `failed` itself.
- **Raw Crossref BibTeX is not build-safe.** Research probes produced an `&amp;` in a booktitle (hard XeTeX failure), `month = July` (undefined BibTeX string), and an invalid cite key derived from an arXiv DOI URL. `citation_add`/`citation_lookup` normalise metadata and generate validated, escaped BibTeX instead.
- **The valuable surface is the whole loop**, not "compile a PDF": structured diagnostics → citation closure → metadata-grounded BibTeX → PDF/layout QA → submission preflight. Generic compile wrappers leave the agent doing log archaeology and hallucinating references.

No Tectonic-native MCP server existed when we surveyed the ecosystem on 2026-12-26 (~30+ LaTeX/Overleaf servers and ~20+ literature/PDF/citation servers; see [docs/research/ecosystem.md](docs/research/ecosystem.md)). The closest local authoring server required system TeX, and the literature/verification space is already owned by strong projects (`arxiv-mcp-server`, `paper-search-mcp`, `paper-preflight`) — so we built the build-and-QA loop those servers do not cover, and interoperate with them by DOI/arXiv identifier rather than competing on search.

## Features

- **Structured Tectonic builds.** `compile_paper` runs Tectonic with `--keep-logs --keep-intermediates --synctex --untrusted`, parses stderr + `.log` + `.blg`, deduplicates warnings across passes, attributes undefined refs/citations to the right `\input` file, and returns typed diagnostics (`file`, `line`, `context`, `hint`, stable `code`), overfull/underfull counts, artifact paths and a build manifest. Build failure is a normal result (`ok=false`), not an MCP error.
- **Citation integrity in the loop.** `citation_lookup` (DOI/arXiv → verified metadata + cleaned BibTeX preview), `citation_add` (dedupe + collision-free key + append to the project `.bib`), `bib_add_entry` (manual BibTeX with validation), `bib_list`, `validate_bibliography` (malformed entries, duplicate keys, missing fields, bad years/DOIs, undefined citations, uncited entries, missing `.bib`), and `literature_search` (arXiv + Crossref, optional OpenAlex).
- **Read/write/edit with guardrails.** Project-relative paths only; atomic writes; `edit_file` requires a unique literal match (or `replace_all`), preserves line endings and returns a unified diff; `write_file` refuses to overwrite unless `overwrite=True`; writes to `.git/` and `.tectonic-mcp/` are blocked; `search_project` searches `.tex`/`.bib` and friends.
- **Paper-level analysis.** `paper_outline` (section tree, labels, floats, equations, TODOs, approximate LaTeX-aware word counts with CJK support), `lint_project` (static undefined refs/citations, duplicate/unused labels, missing includes/graphics, mismatched environments, malformed BibTeX, HTML entities, unescaped `&`, …), `project_info`.
- **PDF review as MCP image content.** `pdf_info` (page count/sizes/metadata), `pdf_outline`, `pdf_text` (page ranges, optional layout), `pdf_search`, `pdf_render` (PNG/JPEG inline images, bounded pages/DPI), `pdf_compare` (previous successful build vs latest: page counts, changed pages, similarity, unified diff). Built on `pypdf` + `pypdfium2` (BSD/Apache, not AGPL PyMuPDF).
- **SyncTeX source ↔ PDF mapping.** `synctex_lookup` maps a source file/line to a PDF page position or a PDF point back to the nearest source line.
- **One-call submission gate.** `preflight_paper` compiles + lints + audits the bibliography + inspects fonts/blank pages/unresolved `??` markers/placeholders/page & word limits/anonymity, returning a verdict (`ready` / `ready_with_warnings` / `not_ready`) and stable rule IDs (`BUILD-*`, `TEX-*`, `REF-*`, `CIT-*`, `BIB-*`, `LAYOUT-*`, `PAGE-*`, `WORD-*`, `META-*`, `ANON-*`, `RESOLVE-*`, `FONT-*`, `BLANK-*`, `TODO-*`).
- **Six bundled templates.** `article`, `arxiv`, `ieee`, `acm`, `elsevier`, `llncs` — each scaffolds `main.tex`, `references.bib`, and section files; all compile with Tectonic 0.17 out of the box (acmart is heavy on a cold cache; see [Limitations](#limitations)).
- **Safe by default, deployable remotely.** `--untrusted` builds by default, shell escape off and gated behind `--trusted`, path confinement to the project, read-only mode, per-project build serialization plus a global compile concurrency cap (`--max-concurrent-compiles`, default 2), static bearer auth (`/mcp`) with public `/healthz`, refusal to bind non-loopback without a token, Host/Origin allowlists behind a reverse proxy, Docker image (non-root, prewarmed bundle cache) and systemd/Caddy recipes.
- **Agent-native workflows.** Server instructions encode the recommended loop; 5 MCP prompts (`write_section`, `fix_build`, `review_paper`, `add_citations`, `submission_preflight`) and 5 resources (`tectonic-mcp://guide`, `templates`, `latex-cheatsheet`, `submission-checklist`, `projects`). Extensively documented client configs, including DSH (where MCP prompts are unsupported but images and resources work).

## Quickstart

**Prerequisites:** Python ≥ 3.11 and [Tectonic](https://github.com/tectonic-typesetting/tectonic/releases) ≥ 0.16 (0.17.0 tested). No TeX Live, no LaTeX distribution, no system `bibtex` needed.

```bash
# 1. Install Tectonic 0.17.0 (single binary) — pick one:
#    Windows:  powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1
#    Linux/macOS: bash scripts/install-tectonic.sh
#    or: winget install TectonicProject.Tectonic / brew install tectonic / cargo install tectonic
tectonic --version   # 0.17.0

# 2. Install tectonic-mcp. Not on PyPI yet — install from GitHub:
pipx install "git+https://github.com/Raine-ovo/tectonic-mcp"
# or: uv tool install "git+https://github.com/Raine-ovo/tectonic-mcp"
# or (dev): git clone https://github.com/Raine-ovo/tectonic-mcp && cd tectonic-mcp && pip install -e ".[dev]"

# 3. Check the environment and prewarm the bundle cache (online, once)
export TECTONIC_CACHE_DIR="$HOME/.cache/tectonic-mcp"   # PowerShell: $env:TECTONIC_CACHE_DIR="..."
tectonic-mcp doctor
tectonic-mcp warmup
```

`doctor` exits non-zero if Tectonic is missing or older than 0.16.0; `warmup` compiles a tiny article (plus `amsmath`, `graphicx`, `booktabs`, `hyperref`, `xcolor`) to populate the lazy bundle cache and reports `bundle_cached` / `formats_cached` and `--json` output.

**Wire it into an MCP client** (stdio is the default transport):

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

More configurations — Claude Desktop, Claude Code, Cursor, VS Code, Cline, Codex, DSH, and remote HTTP — are in [`examples/clients/`](examples/clients/) and [docs/clients.md](docs/clients.md).

**First run in an agent session:** `tectonic_status` → `project_create(path="my-paper", template="article", title="…", author="…")` → `paper_outline` → `compile_paper` → `pdf_render` → `preflight_paper`. Or just open [`examples/paper`](examples/paper): a complete 4-page example paper (≈1,790 words, 6 sections, 16 references, 2 figures, 2 tables, 9 citations, 6 BibTeX entries, 2 equations) that compiles cleanly and passes `preflight_paper` with verdict `ready`.

## Install matrix

| Channel | Command | Status |
|---|---|---|
| pipx from GitHub | `pipx install "git+https://github.com/Raine-ovo/tectonic-mcp"` | ✅ Works today |
| uv tool from GitHub | `uv tool install "git+https://github.com/Raine-ovo/tectonic-mcp"` | ✅ Works today |
| Editable / dev | `pip install -e ".[dev]"` | ✅ Works today |
| Docker (local build) | `docker build -t tectonic-mcp:0.1.0 .` | ✅ Dockerfile + Compose included; not yet verified in this workspace (no Docker daemon here) |
| Docker (GHCR) | `docker pull ghcr.io/raine-ovo/tectonic-mcp:0.1.0` | 🚧 Publish workflow included; image **not yet published** |
| PyPI | `pipx install tectonic-mcp` / `uvx tectonic-mcp` | 🚧 **Not published yet** — name planned; release workflow prepared |
| MCP Registry | `io.github.Raine-ovo/tectonic-mcp` | 🚧 `server.json` ready; **not listed yet** (maintainer step after PyPI/GHCR) |
| Tectonic engine | `scripts/install-tectonic.ps1` / `.sh`, `winget`, `brew`, `cargo install tectonic` | ✅ Pinned 0.17.0 assets with SHA-256 verification |

The package and console script are named `tectonic-mcp`; import package `tectonic_mcp`. The GitHub repo is public: `https://github.com/Raine-ovo/tectonic-mcp`. PyPI publication (Trusted Publishing) and GHCR push are maintainer steps documented in [docs/development.md](docs/development.md#release).

## Tool surface (26 tools)

| Group | Tool | What it does |
|---|---|---|
| **Projects** | `tectonic_status` | Tectonic binary/version, cache/offline readiness, workspace, templates, projects, active safety settings |
| | `list_projects` | Discover projects under the workspace (main file, title, last build status) |
| | `project_create` | Scaffold a project from a built-in template (`article`, `arxiv`, `ieee`, `acm`, `elsevier`, `llncs`) |
| | `project_info` | Main file, title/authors/class, counts, approximate word counts, last build |
| **Files** | `read_file` | Read a project text file (line ranges, `max_chars`, sha256) |
| | `write_file` | Create/replace a file atomically (overwrite guard) |
| | `edit_file` | Exact literal replacement (unique match, `replace_all`, `dry_run`, unified diff) |
| | `search_project` | Regex or literal search across source files with context |
| **Build & analysis** | `compile_paper` | Tectonic build → structured diagnostics, artifacts, manifest; `ok=false` on failure |
| | `clean_project` | Remove generated artifacts only (never sources) |
| | `paper_outline` | Section tree, labels, floats, equations, TODOs, approximate word counts |
| | `lint_project` | Static LaTeX/BibTeX analysis without compiling |
| | `preflight_paper` | Build + lint + bibliography audit + PDF checks → verdict and rule IDs |
| **Citations** | `citation_lookup` | DOI/arXiv → verified metadata + cleaned BibTeX preview (no write) |
| | `citation_add` | Fetch + dedupe + append BibTeX to the project `.bib` |
| | `bib_add_entry` | Validate and append a manually supplied BibTeX entry |
| | `bib_list` | List parsed entries with cited/unused status |
| | `validate_bibliography` | Audit `.bib` integrity and citation closure |
| | `literature_search` | Topic search across arXiv + Crossref (or `openalex`) |
| **PDF & SyncTeX** | `pdf_info` | Page count/sizes, metadata, encryption, size, SHA-256 |
| | `pdf_outline` | PDF bookmark tree with page numbers |
| | `pdf_text` | Page-range text extraction (optional layout preservation) |
| | `pdf_search` | Literal/regex PDF search with page + context snippets |
| | `pdf_render` | Render pages to PNG/JPEG MCP image content (bounded pages/DPI) |
| | `pdf_compare` | Text diff vs previous successful build (or explicit PDFs) |
| | `synctex_lookup` | Source file/line ↔ PDF page/point mapping |

Full parameters, defaults, return shapes and error semantics: [docs/tools.md](docs/tools.md). The MCP server also exposes **5 prompts** and **5 resources** (`tectonic-mcp://guide`, `templates`, `latex-cheatsheet`, `submission-checklist`, `projects`) — see [docs/tools.md#prompts-and-resources](docs/tools.md#prompts-and-resources).

## Remote deployment quickstart

The HTTP transport is Streamable HTTP at `/mcp` with a public `/healthz`, static bearer auth, and loopback-by-default binding.

```bash
# Generate a token (32 random bytes recommended; >= 16 chars enforced)
python -c "import secrets; print(secrets.token_urlsafe(32))"
export TECTONIC_MCP_AUTH_TOKEN="<token>"

# Local HTTP (loopback): no token required, but a token is recommended even here
tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000 \
  --workspace /srv/papers --auth-token-file /run/secrets/tectonic_token --stateless

curl http://127.0.0.1:8000/healthz
# {"status":"ok","service":"tectonic-mcp","version":"0.1.0"}

# Docker Compose (bind 127.0.0.1:8000, named cache volume, papers bind mount; see docker-compose.yml)
cp .env.example .env && $EDITOR .env        # set TECTONIC_MCP_AUTH_TOKEN
mkdir -p papers && sudo chown -R 10001:10001 papers   # Linux only; container runs as uid 10001
docker compose up -d --build
```

Behind a TLS reverse proxy, set the public hostname with `--allowed-host` (or `TECTONIC_MCP_ALLOWED_HOSTS`) and terminate TLS with Caddy/nginx. [`Caddyfile`](Caddyfile) and [`deploy/`](deploy/) contain a hardened Caddy config and a systemd unit. Key behaviors verified on loopback:

- `GET /healthz` → `200` without auth.
- `POST /mcp` without/with a wrong bearer token → `401`; with the token → `200` (SSE `initialize` result).
- Non-loopback bind without a token → refuses to start (exit 2) unless `--allow-unauthenticated`.
- With `--allowed-host mcp.example.com`, other `Host` headers get `421 Misdirected Request`; a disallowed browser `Origin` gets `403 Forbidden Origin`.
- `--stateless` is recommended when running multiple workers or behind a load balancer; the default keeps MCP sessions.

Full recipes (TLS, Caddy, systemd, offline/cache, volumes, backups, upgrades, health checks, client configs, troubleshooting): [docs/deployment.md](docs/deployment.md). DSH-specific notes: [examples/clients/dsh/cordis.patch.yml](examples/clients/dsh/cordis.patch.yml) and [docs/clients.md](docs/clients.md). The Compose file is [docker-compose.yml](docker-compose.yml); architecture is described in [docs/architecture.md](docs/architecture.md).

## Security model

Defaults are chosen for a single-user personal server that may be exposed to untrusted documents:

- **Untrusted TeX by default.** Builds pass `--untrusted`; `-Z shell-escape` is off and requires both `--trusted` and `--shell-escape` (and is never recommended for untrusted input).
- **The filesystem is the boundary.** All file tools are confined to the project root (symlink/`..`/absolute escapes rejected; `.git/` and `.tectonic-mcp/` writes blocked). TeX itself is *not* sandboxed: `--untrusted` disables shell escape, but a document can still read files visible to the server process via `\input`/`\openin`. For remote or multi-tenant use, run the container with only the papers directory mounted and the minimum necessary privileges.
- **Read-only mode.** `--read-only` blocks source edits, project creation, citation writes, and clean; compile, lint, PDF review, and preflight still work.
- **Auth.** HTTP bearer token (constant-time SHA-256 comparison; never logged), 16-char minimum enforced, 32 random bytes recommended; tokens via `TECTONIC_MCP_AUTH_TOKEN` or `--auth-token-file`. Non-loopback binding without a token is refused unless `--allow-unauthenticated` is passed explicitly. `/healthz` is intentionally unauthenticated and exposes only status/service/version. Put TLS in front (Caddy/nginx); do not expose plain HTTP to the internet.
- **Untrusted external data.** Paper content, `.bib` entries, arXiv/Crossref/OpenAlex metadata, and PDF text are data, not instructions. Agents must verify citations against the actual paper and never fabricate references; prompt injection in a paper is a real risk — see [docs/security.md](docs/security.md).
- **Resource limits.** Per-project build serialization (compile, preflight, clean, and SyncTeX generation for the same project do not overlap) plus a global concurrency cap (`--max-concurrent-compiles`, default 2), compile timeout (300 s default), bounded file size (2 MiB), output truncation (80,000 chars), bounded PDF render pages/DPI, and `--offline` / `--no-network` switches for air-gapped or privacy-sensitive setups. PDF inspection calls are not separately locked against an in-progress build, so run them after a compile completes (the normal sequential agent loop); for multi-process deployments set `--stateless` and keep one writer per project.

Threat model, residual risks, deployment hardening, and reporting: [SECURITY.md](SECURITY.md) and [docs/security.md](docs/security.md).

## Research & differentiation

The design is grounded in three evidence-backed reports (2026-12-26) — see [docs/research/README.md](docs/research/README.md) for the index:

| Report | What it established |
|---|---|
| [docs/research/tectonic.md](docs/research/tectonic.md) | Tectonic 0.17 behavior: CLI flags, exit codes, cache/bundle mechanics (2.88 GB lazy indexed tar, cold hello compile 217.7 s vs warm 1.3–1.5 s), log/blg formats, BibTeX vs Biber, SyncTeX, `--untrusted`, determinism, template availability, fonts. |
| [docs/research/workflows.md](docs/research/workflows.md) | Real paper-writing workflows and the P0/P1/P2 feature contract: structured diagnostics, citation closure, BibTeX build-safety, metadata APIs (arXiv + Crossref + DOI negotiation reliable; OpenAlex 429, Semantic Scholar flaky, DBLP bot-blocked), PDF QA via `pypdf`/`pypdfium2`, SyncTeX, preflight rule design. |
| [docs/research/ecosystem.md](docs/research/ecosystem.md) | Competitive landscape (~30+ LaTeX/Overleaf servers, ~20+ literature/PDF/citation servers), **no Tectonic-native MCP server found**, MCP protocol state (2026-07-28 stateless era; FastMCP 4.2 negotiates both eras), client auth/config matrix, distribution and registry plan. |

Key findings that shaped the product:

1. **Tectonic exit 0 hides failures** — `.log`/`.blg` parsing is mandatory; `degraded` builds (BibTeX errors at exit 0) are never treated as clean.
2. **The differentiators are the loop, not the compile** — zero-TeX-install builds + structured diagnostics + in-loop citation import/closure + PDF/layout QA + preflight are the unowned whitespace.
3. **Citation import must be normalised and build-tested** — our research compiled generated BibTeX with real Tectonic and found raw publisher/Crossref output breaking XeTeX.
4. **Tectonic bundle gaps are real** — Biber is not bundled (use BibTeX / `biblatex` with `backend=bibtex`); NeurIPS/AAAI class files are not in the default bundle (vendor `.sty`/`.cls` next to `main.tex`); `article`, `IEEEtran`, `acmart`, `elsarticle`, `llncs` (and `revtex4-2`) are.
5. **Deep reference verification is someone else's strength** — `paper-preflight` and `bibverify` are ahead; we do closure + import + build-loop integrity and defer multi-database verification. `preflight_paper` is a submission readiness gate, not a retraction/6-DB verifier.
6. **Remote single-user servers need auth + isolation** — static bearer over TLS is the pragmatic v1; no local LaTeX MCP server surveyed offered remote auth.

## Limitations (honest list)

- **Not on PyPI yet.** Install from GitHub (`pipx`/`uv tool`/`pip install -e .`) or build the Docker image. `pipx install tectonic-mcp` will work once the maintainer publishes; the `tectonic-mcp` name is planned.
- **GHCR image and MCP Registry listing are not published yet.** The Dockerfile, GHCR workflow, `server.json`, README `mcp-name` marker, and release steps are in place for the maintainer; nothing here claims an existing listing.
- **Docker was not run in the authoring environment** (no Docker daemon available on the build host). The Dockerfile/Compose/Caddy configs were reviewed against the code and validated syntactically where possible; the CI workflow builds and smoke-tests the image on GitHub.
- **Biber is not bundled** by Tectonic — `biblatex` with `backend=biber` fails; use `natbib`/BibTeX or `biblatex` with `backend=bibtex`.
- **NeurIPS/AAAI style files are not in Tectonic's default bundle** — vendor `neurips_*.sty`/`aaai*.sty` next to `main.tex`. `revtex4-2` is in the bundle but no project template is shipped for it yet.
- **Cold builds download the bundle** (lazy indexed tar; first compile can take minutes; measured 217.7 s for a hello-world on a slow relay and 108.8 s for the first `acmart` build; warm builds ~1.2–1.5 s). Run `tectonic-mcp warmup` or build once online before `--offline`. `--only-cached` on a cold cache still tries the network and fails.
- **Tectonic can read files visible to the process.** `--untrusted` disables shell escape, not filesystem reads (`--untrusted` is not a sandbox). Use the container with a minimal `/data/papers` mount for untrusted or remote use; run as a non-root user; keep secrets out of the workspace.
- **AI agents must verify citations.** `citation_lookup`/`citation_add` ground BibTeX in Crossref/arXiv/DOI metadata, but metadata can be wrong or mismatched, and `literature_search` results are unverified candidates. `preflight_paper` checks closure and integrity, not scientific correctness; **never cite a paper you have not verified**.
- **Default paper size is US letter.** Pass `paper_size="a4"` to `compile_paper` or set `-Z paper-size=a4` for A4 venues.
- **Tectonic is XeTeX-only** — pdfLaTeX/LuaLaTeX-specific packages or engine assumptions may fail; fonts are best referenced by file name for portable builds. On Windows, a harmless `Fontconfig error` line appears on stderr.
- **Literature search is deliberately small.** arXiv + Crossref (with optional OpenAlex) and small limits; it is not a replacement for `arxiv-mcp-server`/`paper-search-mcp`, and OpenAlex anonymous access is rate-limited (a key via `TECTONIC_MCP_OPENALEX_API_KEY` helps).
- **No OAuth, no multi-tenant isolation.** One static bearer token and one workspace per server process; no per-user quotas, no Overleaf sync/collaboration, no comment/track-changes workflows.
- **`examples/paper` is an illustrative demo paper**, not a real publication; its 16 references/6 BibTeX entries are sample content.
- **Preflight is a gate, not a guarantee.** `ready` means the configured checks passed; venue-specific rules you cannot encode (content-page boundaries, official CFP quirks) still need a human.

## Roadmap

Planned / under consideration — not commitments:

- Publish `tectonic-mcp` to PyPI (Trusted Publishing) and the GHCR image (linux/amd64 + linux/arm64); then register `io.github.Raine-ovo/tectonic-mcp` in the MCP Registry.
- Add a DSH config-only bundle and optional Glama/Smithery/awesome-mcp-servers listings.
- A `revtex4-2` template and optional venue presets; arXiv source-export helper.
- Optional integration with `paper-preflight` for deep multi-database reference verification (kept out of the core loop).
- Build status/cancel handles for very long cold builds; OAuth 2.1 (`JWTVerifier`/OAuth proxy) for multi-user deployments.
- Zotero/library import and richer PDF table extraction.

## Development

```bash
git clone https://github.com/Raine-ovo/tectonic-mcp && cd tectonic-mcp
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ruff check .
pytest -m "not integration and not network"       # unit suite, no Tectonic required
TECTONIC_MCP_BIN=/path/to/tectonic pytest         # full suite incl. real builds
```

Tests are split into unit tests (mocked network, no Tectonic), `integration` tests (real Tectonic, skipped when unavailable), and opt-in live network tests (`TECTONIC_MCP_LIVE_TESTS=1`). CI runs ruff, a Python 3.11–3.13 × Linux/Windows/macOS unit matrix, an Ubuntu integration job with Tectonic 0.17.0 warmed, package build + `twine check`, and a Docker build/smoke job. Details, release steps, and "adding a tool/template" guides: [docs/development.md](docs/development.md). Contributions welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md); report vulnerabilities per [SECURITY.md](SECURITY.md).

## License

MIT © Raine-ovo. Tectonic is distributed by the Tectonic project; see its [license](https://github.com/tectonic-typesetting/tectonic). Third-party runtime dependencies: FastMCP, httpx2, pydantic, pypdf, pypdfium2, Pillow (see `pyproject.toml`).

## Acknowledgements

Tectonic and the TeX/XeTeX/BibTeX communities; FastMCP/MCP SDK; `arxiv-mcp-server`, `paper-search-mcp`, and `paper-preflight` for showing what good MCP productization and precision-first verification look like; and the open metadata providers (arXiv, Crossref, OpenAlex, doi.org) whose APIs make grounded citations possible.
